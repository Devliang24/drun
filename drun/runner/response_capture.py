from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Dict

from drun.runner.protocols import RunnerProtocol
from drun.utils.mask import mask_body


@dataclass
class StepResponseCapture:
    raw_response: Dict[str, Any]
    report_response: Dict[str, Any]


def capture_step_response(*, runner: RunnerProtocol, resp_obj: Dict[str, Any]) -> StepResponseCapture:
    return StepResponseCapture(
        raw_response=resp_obj,
        report_response=_build_report_response(runner=runner, resp_obj=resp_obj),
    )


def _response_size_bytes(body: Any) -> int:
    if body is None:
        return 0
    if isinstance(body, bytes):
        return len(body)
    if isinstance(body, bytearray):
        return len(body)
    if isinstance(body, memoryview):
        return len(body.tobytes())
    if isinstance(body, str):
        return len(body.encode("utf-8"))
    try:
        return len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    except Exception:
        return len(str(body).encode("utf-8"))


def _truncate_body_by_bytes(body: Any, max_bytes: int | None) -> tuple[Any, bool]:
    if max_bytes is None:
        return body, False
    if max_bytes < 0:
        max_bytes = 0
    if isinstance(body, bytes):
        if len(body) <= max_bytes:
            return body, False
        return body[:max_bytes], True
    if isinstance(body, bytearray):
        if len(body) <= max_bytes:
            return body, False
        return body[:max_bytes], True
    if isinstance(body, memoryview):
        raw = body.tobytes()
        if len(raw) <= max_bytes:
            return raw, False
        return raw[:max_bytes], True
    if isinstance(body, str):
        encoded = body.encode("utf-8")
        if len(encoded) <= max_bytes:
            return body, False
        truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
        return truncated, True
    if isinstance(body, (dict, list)):
        text = json.dumps(body, ensure_ascii=False)
        encoded = text.encode("utf-8")
        if len(encoded) <= max_bytes:
            return body, False
        truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
        return truncated, True
    text = str(body)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return body, False
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated, True


def _build_report_response(*, runner: RunnerProtocol, resp_obj: Dict[str, Any]) -> Dict[str, Any]:
    body_masked = resp_obj.get("body")
    if not runner.reveal:
        body_masked = mask_body(body_masked)

    size_bytes = _response_size_bytes(body_masked)
    max_response_size = getattr(runner, "max_response_size", None)
    body_masked, truncated = _truncate_body_by_bytes(body_masked, max_response_size)

    response_dict: Dict[str, Any] = {
        "status_code": resp_obj.get("status_code"),
    }

    headers = {k.lower(): v for k, v in (resp_obj.get("headers") or {}).items()}
    for key, field in (("x-request-id", "request_id"), ("x-trace-id", "trace_id"),
                       ("traceparent", "traceparent")):
        if key in headers:
            response_dict[field] = headers[key]

    if resp_obj.get("is_stream"):
        response_dict["is_stream"] = True
        response_dict["stream_events"] = resp_obj.get("stream_events", [])
        response_dict["stream_summary"] = dict(resp_obj.get("stream_summary") or {})
        response_dict["stream_raw_chunks"] = resp_obj.get("stream_raw_chunks", [])
        if not runner.reveal:
            response_dict.pop("stream_raw_chunks", None)
            response_dict["stream_summary"].pop("output_text", None)
            response_dict["stream_events"] = [
                {k: v for k, v in event.items() if k != "data"}
                for event in response_dict["stream_events"]
            ]
            response_dict = mask_body(response_dict)
        if max_response_size is not None and _response_size_bytes(response_dict) > max_response_size:
            response_dict.pop("stream_raw_chunks", None)
            response_dict.pop("stream_events", None)
            response_dict["stream_summary"].pop("output_text", None)
            response_dict["truncated"] = True
            if _response_size_bytes(response_dict) > max_response_size:
                response_dict["stream_summary"].pop("usage", None)
        return response_dict

    if isinstance(body_masked, (dict, list)):
        response_dict["body"] = body_masked
    elif body_masked is None:
        response_dict["body"] = None
    elif isinstance(body_masked, (str, bytes)):
        if isinstance(body_masked, bytes):
            text = body_masked.decode("utf-8", errors="replace")
        else:
            text = body_masked
        response_dict["body"] = text
    elif isinstance(body_masked, (bool, int, float)):
        response_dict["body"] = body_masked
    else:
        response_dict["body"] = str(body_masked)

    if resp_obj.get("content_type") is not None:
        response_dict["content_type"] = resp_obj.get("content_type")
    if resp_obj.get("body_size") is not None:
        response_dict["body_size"] = resp_obj.get("body_size")
    if runner.reveal and resp_obj.get("body_bytes_b64") is not None and (
            max_response_size is None or len(resp_obj["body_bytes_b64"]) <= max_response_size):
        response_dict["body_bytes_b64"] = resp_obj.get("body_bytes_b64")
    if resp_obj.get("saved_body_to") is not None:
        response_dict["saved_body_to"] = resp_obj.get("saved_body_to")
    if resp_obj.get("save_error") is not None:
        response_dict["save_error"] = resp_obj.get("save_error")
    response_dict["size_bytes"] = size_bytes
    if truncated:
        response_dict["truncated"] = True
        response_dict["max_response_size"] = max_response_size

    return response_dict
