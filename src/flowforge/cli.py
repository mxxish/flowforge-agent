"""CLI runner for FlowForge Agent."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .dag import topological_sort
from .engine import WorkflowEngine
from .schema import load_workflow
from .store import RunStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="flowforge", description="Deterministic DAG AI workflow orchestrator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_val = sub.add_parser("validate", help="Validate workflow YAML and print execution order")
    p_val.add_argument("workflow", type=Path)

    p_run = sub.add_parser("run", help="Execute a workflow YAML")
    p_run.add_argument("workflow", type=Path)
    p_run.add_argument("--db", type=Path, default=Path("data/flowforge.db"))
    p_run.add_argument("--auto-approve", action="store_true")
    p_run.add_argument("--input", action="append", default=[], help="key=value input")

    p_res = sub.add_parser("approve", help="Approve a paused step and resume a run")
    p_res.add_argument("run_id")
    p_res.add_argument("step_id")
    p_res.add_argument("--db", type=Path, default=Path("data/flowforge.db"))

    p_srv = sub.add_parser("serve", help="Start FlowForge trace dashboard & API")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8010)

    args = parser.parse_args(argv)

    if args.cmd == "validate":
        wf = load_workflow(args.workflow)
        order = topological_sort(wf)
        print(f"Valid DAG '{wf.name}' ({len(order)} steps):")
        for idx, step in enumerate(order, 1):
            deps = f" <- [{', '.join(step.depends_on)}]" if step.depends_on else ""
            print(f"  {idx}. {step.id} ({step.tool}){deps}")
        return 0

    if args.cmd == "run":
        wf = load_workflow(args.workflow)
        inputs = {}
        for item in args.input:
            k, _, v = item.partition("=")
            inputs[k.strip()] = v.strip()
        engine = WorkflowEngine(store=RunStore(args.db))
        res = engine.run(wf, initial_inputs=inputs, auto_approve=args.auto_approve)
        print(json.dumps({"run_id": res.run_id, "status": res.status, "paused_step": res.paused_step, "error": res.error}, indent=2))
        return 0 if res.status in {"completed", "awaiting_approval"} else 1

    if args.cmd == "approve":
        engine = WorkflowEngine(store=RunStore(args.db))
        res = engine.resume(args.run_id, approve_step=args.step_id)
        print(json.dumps({"run_id": res.run_id, "status": res.status, "error": res.error}, indent=2))
        return 0 if res.status in {"completed", "awaiting_approval"} else 1

    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("flowforge.api:app", host=args.host, port=args.port)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
