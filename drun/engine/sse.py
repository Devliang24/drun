"""Bounded SSE collection, including generic streams and OpenAI terminal events."""
from __future__ import annotations

import codecs
import io
import json
import re
import time


class _StreamLimit(Exception):
    pass


class _Deadline(Exception):
    pass


def _lines(response, limit, deadline, stats):
    decoder = codecs.getincrementaldecoder("utf-8-sig")("replace")
    pending = io.StringIO()
    cr = False
    for chunk in response.iter_bytes():
        if deadline is not None and time.perf_counter() >= deadline:
            raise _Deadline
        stats["received_bytes"] += len(chunk)
        if stats["received_bytes"] > limit:
            raise _StreamLimit("bytes")
        # Splitting a single newline-heavy transport chunk can allocate millions
        # of list entries before the parser sees its first line.
        for offset in range(0, len(chunk), 16384):
            text = decoder.decode(chunk[offset:offset + 16384])
            if not text:
                continue
            if cr:
                text = text.removeprefix("\n")
            cr = text.endswith("\r")
            parts = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            pending.write(parts[0])
            if len(parts) > 1:
                yield pending.getvalue()
                pending = io.StringIO()
                yield from parts[1:-1]
                pending.write(parts[-1])
    if deadline is not None and time.perf_counter() >= deadline:
        raise _Deadline
    pending.write(decoder.decode(b"", final=True))
    if pending.tell():
        yield pending.getvalue()


_STRUCTURE = re.compile(r'["{}\[\],]')


def _json_budget(text, remaining):
    """Bound dense container expansion before json.loads, ignoring quoted punctuation."""
    if not text.lstrip().startswith(("{", "[")):
        return remaining
    upper = text.count(",") + text.count("{") + text.count("[")
    if upper <= remaining and upper < 80:
        return remaining - upper
    pos = depth = 0
    while match := _STRUCTURE.search(text, pos):
        char, pos = match.group(), match.end()
        if char == '"':
            try:
                _, pos = json.decoder.scanstring(text, pos)
            except ValueError:
                break
        elif char in "]}":
            depth -= 1
        else:
            remaining -= 1
            if char in "{[":
                depth += 1
            if remaining < 0 or depth > 80:
                raise _StreamLimit("json_structure")
    return remaining


def parse_stream(response, started: float, protocol: str = "auto", limit: int = 4_194_304,
                 deadline_seconds: float | None = None) -> dict:
    deadline = started + deadline_seconds if deadline_seconds is not None else None
    stats = {"received_bytes": 0, "limit_reason": None}
    budget = 200_000
    events, lines, data, output = [], [], [], []
    error = first_token = usage = None
    terminal = False
    name = ""
    try:
        for line in _lines(response, limit, deadline, stats):
            if len(lines) >= 100_000:
                raise _StreamLimit("lines")
            lines.append(line + "\n")
            if line:
                field, _, value = line.partition(":")
                if field == "event":
                    name = value.strip()
                elif field == "data":
                    data.append(value.removeprefix(" "))
                continue
            if not data:
                name = ""
                continue
            if len(events) >= 10_000:
                raise _StreamLimit("events")
            elapsed = (time.perf_counter() - started) * 1000
            text = "\n".join(data)
            data = []
            budget = _json_budget(text, budget)
            done = text.strip() == "[DONE]"
            try:
                payload = None if done else json.loads(text)
            except ValueError:
                payload = text
            obj = payload if isinstance(payload, dict) else {}
            kind = name or obj.get("type") or ("done" if done else "message")
            events.append(dict(index=len(events), timestamp_ms=elapsed, event=kind, data=payload))
            name = ""
            if protocol == "auto":
                if str(kind).startswith("response."):
                    protocol = "responses"
                elif "choices" in obj or done:
                    protocol = "chat"
            if protocol in ("chat", "responses") and not done and not isinstance(payload, dict):
                error = "malformed_event"
            if kind in ("error", "response.failed", "response.incomplete") or obj.get("error"):
                error = "stream_error"
            if protocol == "responses":
                content = obj.get("delta") if kind == "response.output_text.delta" else None
                if kind == "response.completed":
                    details = obj.get("response") or {}
                    terminal = details.get("status", "completed") == "completed"
                    usage = details.get("usage") or usage
            elif protocol == "chat":
                choices = obj.get("choices") or [{}]
                content = (choices[0].get("delta") or {}).get("content")
                usage = obj.get("usage") or usage
                terminal |= done
            else:
                content = None
            if content and isinstance(content, str):
                if first_token is None:
                    first_token = elapsed
                output.append(content)
    except _Deadline:
        error = "stream_deadline"
    except _StreamLimit as exc:
        stats["limit_reason"] = str(exc)
        error = "stream_limit"
    except Exception as exc:
        if "timeout" in type(exc).__name__.lower():
            error = "stream_timeout" if events else "first_event_timeout"
        else:
            error = type(exc).__name__
    if data or not events or (protocol in ("responses", "chat") and not terminal):
        error = error or "interrupted"
    elapsed = (time.perf_counter() - started) * 1000
    summary = dict(**stats, event_count=len(events), first_chunk_ms=events[0]["timestamp_ms"] if events else 0,
                   first_event_ms=events[0]["timestamp_ms"] if events else None,
                   last_chunk_ms=events[-1]["timestamp_ms"] if events else 0, duration_ms=elapsed,
                   first_token_ms=first_token, completed=not error, interrupted=bool(error),
                   output_text="".join(output), output_text_length=sum(map(len, output)),
                   usage=usage, error=error, protocol=protocol)
    return dict(stream_events=events, stream_summary=summary, stream_raw_chunks=lines,
                progressive_content=[{"index": len(output), "timestamp_ms": summary["last_chunk_ms"],
                                      "content": summary["output_text"]}] if output else [],
                body_size=stats["received_bytes"], elapsed_ms=elapsed)
