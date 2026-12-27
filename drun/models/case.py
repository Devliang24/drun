from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator

from .config import Config
from .step import Step


class Case(BaseModel):
    config: Config = Field(default_factory=Config)
    parameters: Optional[Any] = None  # list[dict] or dict[str, list]
    steps: List[Step]
    setup_hooks: List[str] = Field(default_factory=list)
    teardown_hooks: List[str] = Field(default_factory=list)
    # inherited from suite (loader will fill)
    suite_setup_hooks: List[str] = Field(default_factory=list)
    suite_teardown_hooks: List[str] = Field(default_factory=list)


    @model_validator(mode="after")
    def unique_steps(self):
        ids = [step.id or f"S{i}" for i, step in enumerate(self.steps, 1)]
        if any(step.depends_on is not None for step in self.steps):
            seen = set()
            for step in self.steps:
                if not step.id:
                    raise ValueError("All steps need explicit IDs when using depends_on")
                if set(step.depends_on or ()) - seen:
                    raise ValueError("depends_on must reference earlier step IDs")
                seen.add(step.id)
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate step id")
        return self


class Suite(BaseModel):
    config: Config = Field(default_factory=Config)
    cases: List[Case]
    setup_hooks: List[str] = Field(default_factory=list)
    teardown_hooks: List[str] = Field(default_factory=list)
