"""DAG validation and deterministic topological ordering."""

from __future__ import annotations

from collections import deque

from .schema import StepSpec, WorkflowSpec


class CycleError(ValueError):
    """Raised when a workflow dependency graph contains a cycle."""


def validate_dag(workflow: WorkflowSpec) -> dict[str, StepSpec]:
    step_map = {s.id: s for s in workflow.steps}
    for step in workflow.steps:
        for dep in step.depends_on:
            if dep not in step_map:
                raise ValueError(f"Step '{step.id}' depends on unknown step '{dep}'.")
    _ = topological_sort(workflow)
    return step_map


def topological_sort(workflow: WorkflowSpec) -> list[StepSpec]:
    """Kahn's algorithm with lexicographic tie-breaking for reproducible execution."""
    step_map = {s.id: s for s in workflow.steps}
    in_degree: dict[str, int] = {s.id: 0 for s in workflow.steps}
    dependents: dict[str, list[str]] = {s.id: [] for s in workflow.steps}

    for step in workflow.steps:
        for dep in step.depends_on:
            if dep not in step_map:
                raise ValueError(f"Step '{step.id}' depends on unknown step '{dep}'.")
            in_degree[step.id] += 1
            dependents[dep].append(step.id)

    ready = deque(sorted(sid for sid, deg in in_degree.items() if deg == 0))
    ordered: list[StepSpec] = []

    while ready:
        current = ready.popleft()
        ordered.append(step_map[current])
        next_ready: list[str] = []
        for child in dependents[current]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                next_ready.append(child)
        if next_ready:
            ready = deque(sorted(list(ready) + next_ready))

    if len(ordered) != len(workflow.steps):
        remaining = sorted(sid for sid, deg in in_degree.items() if deg > 0)
        raise CycleError(f"Workflow contains a dependency cycle involving: {remaining}")

    return ordered
