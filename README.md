# FlowForge Agent

Deterministic **AI Agent DAG Workflow Orchestrator** with sandboxed tool calling, retry/backoff, human-in-the-loop approval gates, SQLite checkpoint persistence, REST API, CLI, and an interactive execution trace dashboard.

## Architecture

```mermaid
flowchart TD
    YAML["YAML / JSON Workflow Spec"] --> Val["Pydantic Schema & DAG Validator"]
    Val --> Topo["Deterministic Kahn Topological Sort"]
    Topo --> Engine["Execution Engine ({{step.field}} Templating)"]
    Engine --> Gate{"Approval Gate?"}
    Gate -->|Yes| Pause["Checkpoint to SQLite (awaiting_approval)"]
    Gate -->|No| Tools["Sandboxed Tool Registry"]
    Tools --> Store["SQLite Step Trace Store"]
    Store --> UI["FastAPI + Trace Dashboard"]
```

## Key Features

- **DAG validation & deterministic ordering:** Detects cycles and missing dependencies with lexicographic Kahn's algorithm.
- **Sandboxed tools:** `math.eval` (pure AST evaluator — no `eval()`), `file.read`/`file.write` (strictly jailed to `sandbox_dir`), `text.transform`, `json.extract`, `notify.log`, and `llm.prompt` (local deterministic fallback + optional OpenAI-compatible adapter).
- **Human-in-the-loop approval gates:** Pause workflows safely before side-effecting steps and resume via API or CLI.
- **Fault tolerance:** Configurable per-step retries with linear backoff.
- **Persistent audit traces:** Every run and step attempt is stored in SQLite with timings, outputs, and errors.

## Quick Start

```bash
python -m venv .venv
pip install -e ".[dev]"

flowforge validate workflows/release_readiness.yaml
flowforge run workflows/sla_estimator.yaml
flowforge serve --port 8010
```

## Testing

```bash
pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
