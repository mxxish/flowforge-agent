from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flowforge.api import create_app
from flowforge.dag import CycleError, topological_sort
from flowforge.engine import WorkflowEngine
from flowforge.schema import StepSpec, WorkflowSpec, load_workflow
from flowforge.store import RunStore
from flowforge.tools import ToolRegistry, build_default_registry, safe_eval_math


def test_safe_eval_math_blocks_code_execution():
    assert safe_eval_math("(2 + 3) * 4 - 1") == 19.0
    assert safe_eval_math("2 ** 5") == 32.0
    with pytest.raises(ValueError):
        safe_eval_math("__import__('os').system('echo pwned')")
    with pytest.raises(ValueError):
        safe_eval_math("9 ** 999")


def test_cycle_detection():
    wf = WorkflowSpec(
        name="Cyclic",
        steps=[
            StepSpec(id="a", name="A", tool="math.eval", depends_on=["b"]),
            StepSpec(id="b", name="B", tool="math.eval", depends_on=["a"]),
        ],
    )
    with pytest.raises(CycleError):
        topological_sort(wf)


def test_approval_pause_and_resume(tmp_path: Path):
    wf = load_workflow(Path("workflows/release_readiness.yaml"))
    store = RunStore(tmp_path / "ff.db")
    engine = WorkflowEngine(store=store, sandbox_root=tmp_path / "sandboxes")

    first = engine.run(wf, initial_inputs={"topic": "v2.4 Launch"})
    assert first.status == "awaiting_approval"
    assert first.paused_step == "publish_report"

    resumed = engine.resume(first.run_id, approve_step="publish_report")
    assert resumed.status == "completed"
    report = tmp_path / "sandboxes" / "release_demo" / "reports" / "release_brief.md"
    assert report.is_file()
    assert "Risk Score: 15.0" in report.read_text(encoding="utf-8")


def test_retry_succeeds_on_transient_failure(tmp_path: Path):
    attempts = {"count": 0}
    reg = build_default_registry()

    def flaky_tool(params, ctx):
        attempts["count"] += 1
        if attempts["count"] < 2:
            raise RuntimeError("transient network hiccup")
        return {"output": "ok"}

    reg.register("flaky.op", flaky_tool)
    wf = WorkflowSpec(
        name="Retry Test",
        steps=[StepSpec(id="s1", name="Flaky", tool="flaky.op", retries=2, retry_delay_s=0.0)],
    )
    res = WorkflowEngine(registry=reg, store=RunStore(tmp_path / "r.db"), sandbox_root=tmp_path).run(wf)
    assert res.status == "completed"
    assert attempts["count"] == 2


def test_file_sandbox_blocks_traversal(tmp_path: Path):
    wf = WorkflowSpec(
        name="Escape Test",
        sandbox_dir="isolated",
        steps=[StepSpec(id="bad", name="Escape", tool="file.write", params={"path": "../escape.txt", "content": "x"})],
    )
    res = WorkflowEngine(store=RunStore(tmp_path / "e.db"), sandbox_root=tmp_path).run(wf)
    assert res.status == "failed"
    assert "escapes sandbox" in (res.error or "")


def test_api_run_and_approve(tmp_path: Path):
    app = create_app(db_path=tmp_path / "api.db", workflows_dir=Path("workflows"))
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    wfs = client.get("/api/workflows").json()["workflows"]
    assert len(wfs) == 2

    sla = next(w["spec"] for w in wfs if w["file"] == "sla_estimator.yaml")
    run = client.post("/api/runs", json={"workflow": sla}).json()
    assert run["status"] == "completed"
    assert abs(run["context"]["calc_minutes"]["result"] - 43.2) < 0.01
