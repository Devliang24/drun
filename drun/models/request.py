from __future__ import annotations

from typing import Any, Dict, Optional, Literal
from pydantic import BaseModel, Field
from pydantic.config import ConfigDict


class StepRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")
    method: str
    path: str
    params: Optional[Dict[str, Any]] = None
    headers: Optional[Dict[str, str]] = None
    # Request body (JSON or raw), previously named 'json' in YAML
    body: Optional[Any] = Field(default=None, alias="json")
    data: Optional[Any] = None
    files: Optional[Any] = None
    auth: Optional[Dict[str, str]] = None  # {type: basic|bearer, username, password, token}
    timeout: Optional[float] = None
    verify: Optional[bool] = None
    allow_redirects: Optional[bool] = None
    stream: bool = False  # Enable streaming mode for SSE
    stream_protocol: Literal["chat", "responses", "generic", "auto"] | None = None
    stream_limit: int | None = Field(default=None, gt=0)
    stream_deadline: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    stream_timeout: Optional[float] = None  # Streaming timeout in seconds
