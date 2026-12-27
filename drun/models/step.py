from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, Field, model_validator
from pydantic.config import ConfigDict

from .request import StepRequest
from .retry import RetryConfig
from drun.runner.polling import Poll
from .checks import Check, normalize_checks


class StepResponseConfig(BaseModel):
    save_body_to: Optional[str] = None


class Step(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str | None = Field(default=None, min_length=1)
    depends_on: List[str] | None = None
    actor: str | None = Field(default=None, min_length=1)
    name: str
    variables: Dict[str, Any] = Field(default_factory=dict)
    binding: Any = Field(default=None, exclude=True, repr=False)
    request: Optional[StepRequest] = None
    sleep: Optional[Union[int, float, str]] = None
    response: Optional[StepResponseConfig] = None
    invoke: Optional[str] = None
    invoke_case_name: Optional[str] = None
    invoke_case_names: List[str] = Field(default_factory=list)
    extract: Dict[str, str] = Field(default_factory=dict)
    export: Optional[Union[Dict[str, Any], List[str]]] = None
    checks: List[Check] = Field(default_factory=list, alias="check")
    setup_hooks: List[str] = Field(default_factory=list)
    teardown_hooks: List[str] = Field(default_factory=list)
    skip: Optional[str | bool] = None
    poll: Poll | None = None
    share: List[str] = Field(default_factory=list)
    retry: Union[int, RetryConfig, None] = None
    source_file: Optional[str] = Field(default=None, exclude=True)
    source_line: Optional[int] = Field(default=None, exclude=True)
    check_source_lines: Dict[int, int] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_validate(cls, data: Any) -> Any:
        if isinstance(data, dict) and "repeat" in data:
            raise ValueError("repeat was removed. Use retry for failures or parameters for fixed runs.")
        if isinstance(data, dict) and "validate" in data:
            raise ValueError("'validate' has been renamed to 'check'.")
        return data

    @model_validator(mode="after")
    def check_request_or_invoke(self) -> "Step":
        """Ensure step has exactly one executable target."""
        active_targets = [
            name
            for name, enabled in (
                ("request", self.request is not None),
                ("invoke", self.invoke is not None),
                ("sleep", self.sleep is not None),
            )
            if enabled
        ]
        if len(active_targets) > 1:
            raise ValueError(
                "Step cannot combine 'request', 'invoke', and 'sleep'. Use exactly one."
            )
        if not active_targets:
            raise ValueError("Step must have one of 'request', 'invoke', or 'sleep'.")

        if self.share and any(any(part in key.lower() for part in ("token", "auth", "cookie", "password", "secret", "api_key")) for key in self.share):
            raise ValueError("Cannot share credential extracts")
        if self.actor and not self.request:
            raise ValueError("actor applies to request only")
        if self.poll and (not self.request or self.request.method.upper() not in ("GET", "HEAD")
                          or self.request.stream or self.retry is not None):
            raise ValueError("poll requires GET/HEAD, without retry or stream")
        if self.share and (not self.actor or not set(self.share) <= self.extract.keys()):
            raise ValueError("share requires named actor extracts")
        ids = [check.id for check in self.checks if check.id]
        if self.binding and not set(self.binding.policy.get("verifies", {}).values()) <= set(ids):
            raise ValueError("Unknown contract.verifies assertion ID")
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate assertion id")
        has_single_case_selector = self.invoke_case_name is not None
        has_multi_case_selector = bool(self.invoke_case_names)

        if self.request is not None and (has_single_case_selector or has_multi_case_selector):
            raise ValueError("Step with 'request' cannot use 'invoke_case_name' or 'invoke_case_names'.")
        if self.sleep is not None and (has_single_case_selector or has_multi_case_selector):
            raise ValueError("Step with 'sleep' cannot use 'invoke_case_name' or 'invoke_case_names'.")
        if has_single_case_selector and has_multi_case_selector:
            raise ValueError("Use either 'invoke_case_name' or 'invoke_case_names', not both.")
        if has_single_case_selector:
            cleaned_name = self.invoke_case_name.strip() if isinstance(self.invoke_case_name, str) else ""
            if not cleaned_name:
                raise ValueError("'invoke_case_name' must be a non-empty string.")
            self.invoke_case_name = cleaned_name
        if self.invoke_case_names:
            deduped_names: List[str] = []
            seen: set[str] = set()
            for name in self.invoke_case_names:
                cleaned_name = name.strip() if isinstance(name, str) else ""
                if not cleaned_name:
                    raise ValueError("'invoke_case_names' entries must be non-empty strings.")
                if cleaned_name in seen:
                    continue
                seen.add(cleaned_name)
                deduped_names.append(cleaned_name)
            self.invoke_case_names = deduped_names

        if self.sleep is not None:
            if isinstance(self.sleep, bool):
                raise ValueError("'sleep' must be a number or expression string, not boolean.")
            if isinstance(self.sleep, (int, float)):
                if not math.isfinite(float(self.sleep)):
                    raise ValueError("'sleep' must be a finite number.")
                if float(self.sleep) < 0:
                    raise ValueError("'sleep' must be >= 0.")
            elif isinstance(self.sleep, str):
                cleaned_sleep = self.sleep.strip()
                if not cleaned_sleep:
                    raise ValueError("'sleep' must be a non-empty number or expression string.")
                self.sleep = cleaned_sleep
            else:
                raise ValueError("'sleep' must be a number or expression string.")

            incompatible_fields: List[str] = []
            if self.response is not None:
                incompatible_fields.append("response")
            if self.extract:
                incompatible_fields.append("extract")
            if self.export is not None:
                incompatible_fields.append("export")
            if self.checks:
                incompatible_fields.append("check")
            if self.retry is not None:
                incompatible_fields.append("retry")
            if incompatible_fields:
                joined = ", ".join(f"'{field}'" for field in incompatible_fields)
                raise ValueError(f"Step with 'sleep' cannot use {joined}.")

        return self

    @classmethod
    def model_validate_obj(cls, data: Dict[str, Any]) -> "Step":
        if "validate" in data:
            raise ValueError("'validate' has been renamed to 'check'.")
        if "check" in data:
            data = {**data, "check": normalize_checks(data["check"])}
        if "sql_validate" in data:
            raise ValueError(
                "'sql_validate' is no longer supported in steps. Use setup/teardown hooks to perform SQL checks."
            )
        return cls.model_validate(data)
