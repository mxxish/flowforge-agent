"""Deterministic DAG execution engine with templating, retries, and approval gates."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dag import topological_sort
from .schema import WorkflowSpec
from .store import RunStore
from .tools import ToolContext, ToolRegistry, build_default_registry

_TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")


def _lookup_path(context: dict[str, Any], dotted: str) -> str:
    parts = dotted.split(".")
    cur: Any = context
    for part in parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return ""
    return str(cur)


def render_params(params: Any, context: dict[str, Any]) -> Any:
    if isinstance(params, str):
        return _TEMPLATE_RE.sub(lambda m: _lookup_path(context, m.group(1)), params)
    if isinstance(params, dict):
        return {k: render_params(v, context) for k, v in params.items()}
    if isinstance(params, list):
        return [render_params(item, context) for item in params]
    return params


@dataclass
class RunResult:
    run_id: str
    workflow_name: str
    status: str  # completed | awaiting_approval | failed
    context: dict[str, Any]
    paused_step: str | None = None
    error: str | None = None


class WorkflowEngine:
    def __init__(
        self,
        registry: ToolRegistry | None = None,
        store: RunStore | None = None,
        sandbox_root: Path | None = None,
    ) -> None:
        self.registry = registry or build_default_registry()
        self.store = store or RunStore()
        self.sandbox_root = sandbox_root or Path("data/sandboxes")

    def run(
        self,
        workflow: WorkflowSpec,
        initial_inputs: dict[str, Any] | None = None,
        auto_approve: bool = False,
    ) -> RunResult:
        run_id = uuid.uuid4().hex[:12]
        self.store.create_run(run_id, workflow.name, workflow.model_dump_json(), status="running")
        context: dict[str, Any] = {"inputs": initial_inputs or {}}
        return self._execute_from(run_id, workflow, context, completed_steps=set(), approved_steps=set(), auto_approve=auto_approve)

    def resume(self, run_id: str, approve_step: str | None = None) -> RunResult:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run '{run_id}' not found.")
        workflow = WorkflowSpec.model_validate(record["workflow"])
        context: dict[str, Any] = record["context"]
        completed = {t["step_id"] for t in record["traces"] if t["status"] in {"completed", "skipped"}}
        approved = {approve_step} if approve_step else set()
        return self._execute_from(run_id, workflow, context, completed_steps=completed, approved_steps=approved, auto_approve=False)

    def _execute_from(
        self,
        run_id: str,
        workflow: WorkflowSpec,
        context: dict[str, Any],
        completed_steps: set[str],
        approved_steps: set[str],
        auto_approve: bool,
    ) -> RunResult:
        ordered = topological_sort(workflow)
        sandbox_dir = str((self.sandbox_root / Path(workflow.sandbox_dir).name).resolve())
        ctx = ToolContext(sandbox_dir=sandbox_dir, env_vars={})

        for step in ordered:
            if step.id in completed_steps:
                continue

            if step.requires_approval and not auto_approve and step.id not in approved_steps:
                self.store.record_step(run_id, step.id, step.tool, "awaiting_approval", 0, 0.0)
                self.store.update_run(run_id, "awaiting_approval", context)
                return RunResult(
                    run_id=run_id,
                    workflow_name=workflow.name,
                    status="awaiting_approval",
                    context=context,
                    paused_step=step.id,
                )

            if step.when_contains is not None:
                serialized = str(context)
                if step.when_contains.lower() not in serialized.lower():
                    context[step.id] = {"skipped": True, "output": ""}
                    self.store.record_step(run_id, step.id, step.tool, "skipped", 0, 0.0, {"skipped": True})
                    continue

            rendered = render_params(step.params, context)
            attempts = 0
            last_error: str | None = None
            t0 = time.perf_counter()

            while attempts <= step.retries:
                attempts += 1
                try:
                    output = self.registry.call(step.tool, rendered, ctx)
                    duration_ms = (time.perf_counter() - t0) * 1000.0
                    context[step.id] = output
                    self.store.record_step(run_id, step.id, step.tool, "completed", attempts, duration_ms, output)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    if attempts <= step.retries and step.retry_delay_s > 0:
                        time.sleep(step.retry_delay_s * attempts)

            if last_error is not None:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                self.store.record_step(run_id, step.id, step.tool, "failed", attempts, duration_ms, None, last_error)
                self.store.update_run(run_id, "failed", context)
                return RunResult(
                    run_id=run_id,
                    workflow_name=workflow.name,
                    status="failed",
                    context=context,
                    error=last_error,
                )

        self.store.update_run(run_id, "completed", context)
        return RunResult(run_id=run_id, workflow_name=workflow.name, status="completed", context=context)
