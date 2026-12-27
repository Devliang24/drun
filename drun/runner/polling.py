from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import time

from pydantic import BaseModel, ConfigDict, Field, field_validator

from drun.models.checks import Check, normalize_checks
from drun.runner.retry import parse_duration


class Poll(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interval: str = "1s"
    timeout: str = "30s"
    max_attempts: int = Field(default=60, ge=1)
    respect_retry_after: bool = True
    until: list[Check] = Field(min_length=1)
    fail_when: list[Check] = Field(default_factory=list)

    @field_validator("interval", "timeout")
    @classmethod
    def duration(cls, value):
        seconds = parse_duration(value)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Expected a positive finite duration")
        return value

    @field_validator("until", "fail_when", mode="before")
    @classmethod
    def checks(cls, value):
        return normalize_checks(value)


def retry_after(headers: dict) -> float:
    value = next((str(v) for k, v in headers.items() if k.lower() == "retry-after"), "")
    try:
        if value.isdigit():
            return float(value)
        return max(0., (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 0.


def poll_request(client, request, policy, evaluate, gate=None, observe=None):
    deadline = time.monotonic() + parse_duration(policy.timeout)
    events = []
    response = {}
    reason = "poll_timeout"
    for index in range(policy.max_attempts):
        if gate:
            gate()
        left = deadline - time.monotonic()
        if left <= 0:
            break
        timeout = min(left, request.get("timeout") or getattr(client, "timeout", None) or 10.)
        response = client.request(dict(request, timeout=timeout))
        failed = evaluate(policy.fail_when, response)
        done = evaluate(policy.until, response)
        events.append({"index": index + 1, "status": response.get("status_code"),
                       "duration_ms": response.get("elapsed_ms"), "conditions": [
                           c.model_dump() for c in failed + done]})
        if observe:
            from drun.contracts.validation import blocked

            events[-1]["contract"] = observe(response)
            if blocked(events[-1]["contract"]):
                reason = "response_contract"
                break
        if time.monotonic() >= deadline:
            break
        if response.get("status_code") in (401, 403):
            reason = "authentication_error"
            break
        if any(c.passed for c in failed):
            reason = "poll_failed"
            break
        if done and all(c.passed for c in done):
            reason = None
            break
        delay = parse_duration(policy.interval)
        if policy.respect_retry_after:
            delay = max(delay, retry_after(response.get("headers") or {}))
        if time.monotonic() + delay >= deadline or index + 1 == policy.max_attempts:
            break
        time.sleep(delay)
    return dict(response, polls=events, poll_error=reason)
