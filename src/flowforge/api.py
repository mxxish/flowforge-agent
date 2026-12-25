"""FastAPI REST API & interactive trace viewer for FlowForge Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .dag import CycleError, validate_dag
from .engine import WorkflowEngine
from .schema import WorkflowSpec, load_workflow
from .store import RunStore
from .tools import build_default_registry

STATIC_DIR = Path(__file__).parent / "static"


class RunRequest(BaseModel):
    workflow: WorkflowSpec
    inputs: dict[str, Any] = Field(default_factory=dict)
    auto_approve: bool = False


class ApproveRequest(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=64)


def create_app(db_path: Path | None = None, workflows_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="FlowForge Agent", version="1.0.0")
    store = RunStore(db_path or Path("data/flowforge.db"))
    registry = build_default_registry()
    engine = WorkflowEngine(registry=registry, store=store)
    wf_dir = workflows_dir or Path("workflows")

    app.state.store = store
    app.state.engine = engine
    app.state.registry = registry

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
        )
        return resp

    @app.get("/")
    def index():
        page = STATIC_DIR / "index.html"
        return FileResponse(page) if page.is_file() else JSONResponse({"status": "ok"})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "tools": registry.names(), "runs": len(store.list_runs(limit=100))}

    @app.get("/api/workflows")
    def list_workflows():
        items = []
        if wf_dir.is_dir():
            for p in sorted(wf_dir.glob("*.yaml")):
                try:
                    spec = load_workflow(p)
                    items.append({"file": p.name, "spec": spec.model_dump()})
                except Exception:
                    continue
        return {"workflows": items}

    @app.get("/api/runs")
    def list_runs():
        return {"runs": store.list_runs()}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        rec = store.get_run(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        return rec

    @app.post("/api/runs")
    def start_run(payload: RunRequest):
        try:
            validate_dag(payload.workflow)
        except (CycleError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = engine.run(payload.workflow, initial_inputs=payload.inputs, auto_approve=payload.auto_approve)
        return store.get_run(result.run_id)

    @app.post("/api/runs/{run_id}/approve")
    def approve_run(run_id: str, payload: ApproveRequest):
        try:
            result = engine.resume(run_id, approve_step=payload.step_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (CycleError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return store.get_run(result.run_id)

    return app


app = create_app()
