from __future__ import annotations

import re
from typing import Any

_SECRET = re.compile(r"(?:authorization|cookie|password|passwd|secret|token|api[-_]?key|credentials?)$", re.I)
_URL = re.compile(r"(https?://)[^/\s@]+@")
_QUERY = re.compile(r"((?:^|[?&])[^=&\s]*(?:token|key|secret|password)=)[^&#\s]+", re.I)


def mask_body(data: Any) -> Any:
    """Produce a separate presentation copy, never alter a transport payload."""
    if isinstance(data, dict):
        result = {k: "***" if _SECRET.search(str(k)) else mask_body(v)
                  for k, v in data.items()}
        if _SECRET.search(str(data.get("check", ""))):
            for field in ("expect", "actual", "message"):
                if field in result:
                    result[field] = "***"
        return result
    if isinstance(data, (list, tuple)):
        return [mask_body(v) for v in data]
    if isinstance(data, str):
        return _QUERY.sub(r"\1***", _URL.sub(r"\1***@", data))
    return data


def mask_headers(headers: dict[str, Any]) -> dict[str, Any]:
    return mask_body(headers or {})
