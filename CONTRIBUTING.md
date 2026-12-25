# Contributing to FlowForge Agent

1. Branch from `main`, implement your tool or orchestrator improvement, and add unit tests in `tests/`.
2. Never add unsafe `eval`/`exec` or un-sandboxed filesystem access to tools.
3. Run `pytest -v` before opening a PR.
