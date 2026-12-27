"""Bounded SSE collection and deterministic release on slow or incomplete replies."""
import time
from types import SimpleNamespace
from unittest import TestCase

import httpx

from drun.engine.http import HTTPClient
from drun.runner.response_capture import _build_report_response


class Wire(httpx.SyncByteStream):
    def __init__(self, pieces):
        self.pieces = pieces
        self.released = False
        self.reads = 0

    def __iter__(self):
        for piece in self.pieces:
            self.reads += 1
            if isinstance(piece, Exception):
                raise piece
            yield piece

    def close(self):
        self.released = True


class StreamResourcesTests(TestCase):
    def stream(self, pieces, **options):
        wire = Wire(pieces)
        client = HTTPClient.__new__(HTTPClient)
        client.headers = {}
        client.timeout, client.verify = 1, True
        client.client = httpx.Client(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, stream=wire)))
        try:
            data = client.request(dict(path="https://local.invalid", stream=True, **options))
            self.assertTrue(wire.released)
            return wire, data
        finally:
            client.close()

    def test_limits_stop_reading_and_release(self):
        for chunk, reason in [(b"x" * 400, "bytes"), (b"\n" * 150000, "lines"),
                              (b"data: a\n\n" * 10001, "events"),
                              (b"data: [" + b"{}, " * 100001 + b"{}]\n\n", "json_structure"),
                              (b"data: " + b"[" * 81 + b"]" * 81 + b"\n\n", "json_structure")]:
            wire, result = self.stream([chunk, b"unexpected"], stream_limit=300 if reason == "bytes" else 4194304)
            summary = result["stream_summary"]
            self.assertEqual(wire.reads, 1)
            self.assertEqual(summary["error"], "stream_limit")
            self.assertEqual(summary["limit_reason"], reason)
            self.assertEqual(summary["received_bytes"], len(chunk))

    def test_fragmented_data_and_clean_release(self):
        line = b'data: {"v":"' + b"," * 200001 + b'"}\r\n\r\n'
        _, result = self.stream([line[:-3], b"\n\r", b"\n"], stream_limit=len(line))
        self.assertTrue(result["stream_summary"]["completed"])
        self.assertEqual(result["body_size"], len(line))
        self.assertEqual(len(result["stream_events"][0]["data"]["v"]), 200001)

    def test_slow_progress_and_timeouts(self):
        def slow():
            yield b": ping\n\n"
            time.sleep(0.025)
            yield b": ping\n\n"
            yield b"unreachable"
        wire, result = self.stream(slow(), stream_deadline=0.01)
        self.assertLessEqual(wire.reads, 2)
        self.assertEqual(result["stream_summary"]["error"], "stream_deadline")
        for pieces, error in [([httpx.ReadTimeout("test")], "first_event_timeout"),
                              ([b"data: a\n\n", httpx.ReadTimeout("test")], "stream_timeout"),
                              ([b"data: a"], "interrupted")]:
            _, result = self.stream(pieces)
            self.assertEqual(result["stream_summary"]["error"], error)

    def test_report_is_trimmed_without_damaging_assertion_input(self):
        _, raw = self.stream([b'data: {"choices":[{"delta":{"content":"hidden"}}]}\n\ndata: [DONE]\n\n'])
        out = _build_report_response(runner=SimpleNamespace(reveal=False, max_response_size=100), resp_obj=raw)
        self.assertNotIn("hidden", str(out))
        self.assertTrue(out["truncated"])
        self.assertNotIn("stream_events", out)
        self.assertEqual(raw["stream_summary"]["output_text"], "hidden")

    def test_deadline_applies_at_eof_and_invalid_budgets_are_rejected(self):
        from drun.models.request import StepRequest

        def delayed_eof():
            yield b"data: ok\n\n"
            time.sleep(0.025)

        _, raw = self.stream(delayed_eof(), stream_deadline=0.01)
        self.assertEqual(raw["stream_summary"]["error"], "stream_deadline")
        for value in [0, -1, float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                StepRequest(path="/events", method="GET", stream=True, stream_deadline=value)
