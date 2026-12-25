"""Pydantic workflow & step schema definitions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator


class StepSpec(BaseModel):
    id: str = Field(..., pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    name: str = Field(..., min_length=1, max_length=120)
    tool: str = Field(..., min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    retries: int = Field(default=0, ge=0, le=5)
    retry_delay_s: float = Field(default=0.05, ge=0.0, le=10.0)
    requires_approval: bool = False
    when_contains: str | None = None

    @field_validator("depends_on")
    @classmethod
    def no_self_dependency(cls, value: list[str], info) -> list[str]:
        step_id = info.data.get("id")
        if step_id and step_id in value:
            raise ValueError(f"Step '{step_id}' cannot depend on itself.")
        return value


class WorkflowSpec(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    version: str = Field(default="1.0")
    description: str = Field(default="")
    sandbox_dir: str = Field(default="sandbox_workspace")
    steps: list[StepSpec] = Field(..., min_length=1)

    @field_validator("steps")
    @classmethod
    def unique_step_ids(cls, value: list[StepSpec]) -> list[StepSpec]:
        seen: set[str] = set()
        for step in value:
            if step.id in seen:
                raise ValueError(f"Duplicate step id '{step.id}'.")
            seen.add(step.id)
        return value


def load_workflow(path: Path) -> WorkflowSpec:
    """Load and validate a YAML or JSON workflow definition."""
    if not path.is_file():
        raise FileNotFoundError(f"Workflow file not found: {path}")
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("Workflow file must parse into a mapping/object.")
    return WorkflowSpec.model_validate(data)
