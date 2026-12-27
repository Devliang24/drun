from __future__ import annotations

import base64
from os import PathLike
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_serializer


def to_report_safe(value: Any) -> Any:
    if isinstance(value, memoryview):
        value = value.tobytes()
    elif isinstance(value, bytearray):
        value = bytes(value)

    if isinstance(value, bytes):
        return {
            "type": "bytes",
            "length": len(value),
            "base64": base64.b64encode(value).decode("ascii"),
        }

    if isinstance(value, PathLike):
        return str(value)

    if hasattr(value, "read"):
        return {
            "type": "file-like",
            "name": getattr(value, "name", None),
        }

    if isinstance(value, list):
        return [to_report_safe(item) for item in value]

    if isinstance(value, tuple):
        return [to_report_safe(item) for item in value]

    if isinstance(value, dict):
        return {str(key): to_report_safe(item) for key, item in value.items()}

    return value


class NotifyResult(BaseModel):
    channel: str   # feishu, email, dingtalk
    status: str    # success, failed


class CheckResult(BaseModel):
    assertion_id: str | None = None
    check: str
    comparator: str
    expect: Any
    actual: Any
    passed: bool
    message: Optional[str] = None
    source_file: Optional[str] = None
    source_line: Optional[int] = None


class StepResult(BaseModel):
    contract: Optional[Dict[str, Any]] = None
    step_id: str | None = None
    actor: str | None = None
    category: str | None = None
    name: str
    source_file: Optional[str] = None
    source_line: Optional[int] = None
    origin_step_name: Optional[str] = None
    attempt: Optional[int] = None
    attempt_total: Optional[int] = None
    request: Dict[str, Any] = Field(default_factory=dict)
    response: Dict[str, Any] = Field(default_factory=dict)
    checks: List[CheckResult] = Field(default_factory=list)
    extracts: Dict[str, Any] = Field(default_factory=dict)
    curl: Optional[str] = None
    status: str  # passed|failed|skipped
    duration_ms: float = 0.0
    error: Optional[str] = None
    sub_steps: List["StepResult"] = Field(default_factory=list)
    attempts: List["StepResult"] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _keep_legacy_shape(self, handler):
        value = handler(self)
        if self.contract is None:
            value.pop("contract", None)
        return value


class CaseInstanceResult(BaseModel):
    case_id: str | None = None
    instance_id: str | None = None
    name: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    steps: List[StepResult] = Field(default_factory=list)
    status: str  # passed|failed|skipped
    duration_ms: float = 0.0
    # Optional source file path for better reporting grouping (e.g., Allure suite label)
    source: Optional[str] = None
    # Notification info
    notify_channels: List[str] = Field(default_factory=list)
    notify_results: List[NotifyResult] = Field(default_factory=list)


class RunReport(BaseModel):
    summary: Dict[str, Any]
    cases: List[CaseInstanceResult]
    environment: Optional[str] = None  # 环境名称 (如: dev, staging, prod)
