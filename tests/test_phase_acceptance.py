"""Regression gates for the task API, using synthetic data and isolated storage."""
from __future__ import annotations

import json
from pathlib import Path
import time
from unittest import TestCase
from unittest.mock import MagicMock, patch

import httpx
import yaml
from jsonschema import validate

from drun.cli import app
from drun.commands.schema import build_schema_payload
from drun.engine.session import Actor
from drun.engine.sse import parse_stream
from drun.models.case import Case
from drun.runner.runner import Runner
from drun.tasks.history import compare_runs, inspect_run
from tests.cli_runner import CliRunner


class PhaseAcceptanceTests(TestCase):
    def setUp(self):
        self.cli = CliRunner()
        directory = self.cli.isolated_filesystem()
        directory.__enter__()
        self.addCleanup(directory.__exit__, None, None, None)
        Path(".env").write_text("DEMO=1")
        self.path = Path("tc_demo.yaml")
        self.source = {
            "config": {"id": "DEMO", "name": "read"},
            "steps": [{"id": "GET", "name": "read", "request": {
                "method": "GET", "path": "https://example.invalid/read"},
                "check": [{"id": "HTTP", "eq": ["status_code", 200]}]}],
        }
        self.step = self.source["steps"][0]

    def invoke(self, *options, code=0):
        self.path.write_text(yaml.safe_dump(self.source))
        result = self.cli.invoke(app, ["r", str(self.path), "--json", "-snippet", "off", *options])
        self.assertEqual(result.exit_code, code, (result.exception, result.stdout[:400]))
        payload = json.loads(result.stdout)
        validate(payload, build_schema_payload()["data"]["schemas"]["agent_envelope"])
        return payload["data"]

    @patch("drun.engine.http.HTTPClient.request")
    def test_preview_hundred_and_rename(self, request):
        self.source["config"]["parameters"] = [{"i": list(range(100))}]
        self.step["request"]["path"] += "/${i}"
        preview = self.invoke("-dry-run")
        self.assertEqual(preview["plan"]["case_instances_count"], 100)
        request.assert_not_called()
        self.path = Path("tc_renamed.yaml")
        request.return_value = {"status_code": 200}
        actual = self.invoke("--record", "--all")
        self.assertEqual(actual["summary"]["passed"], 100)
        self.assertEqual([c["instance_id"] for c in actual["cases"]],
                         [f"DEMO#{i}" for i in range(1, 101)])
        self.assertEqual(request.call_count, 100)
        self.assertEqual(preview["cases"][0]["instances"][0]["instance_id"], "DEMO#1")
        self.assertEqual(request.call_args_list[0].args[0]["path"], "https://example.invalid/read/0")

    @patch("drun.engine.http.HTTPClient.request")
    def test_preview_never_imports_hooks(self, request):
        Path("dhook.py").write_text("open('called', 'w').close()\ndef lookup(): return 'live'\n")
        self.step["request"]["path"] += "/${lookup()}"
        item = self.invoke("-dry-run")["cases"][0]["instances"][0]
        self.assertEqual(item["steps"][0]["runtime_only"], ["lookup"])
        self.assertFalse(Path("called").exists())
        request.assert_not_called()

    @patch("drun.engine.http.HTTPClient.request")
    def test_masked_artifacts(self, request):
        self.step["request"].update(headers={"X-Api-Key": "SENTINEL"}, params={"accessToken": "SENTINEL"})
        request.return_value = {"status_code": 200, "headers": {"Set-Cookie": "SENTINEL"},
                                "body": {"accessToken": "SENTINEL", "items": [{"apiKey": "SENTINEL"}]}}
        for flags in (["-dry-run"], ["--record", "--all", "-html", "out.html", "-report", "out.json"]):
            data = self.invoke("-secrets", "mask", *flags)
            self.assertNotIn("SENTINEL", json.dumps(data))
        self.assertEqual(request.call_args.args[0]["headers"]["X-Api-Key"], "SENTINEL")
        for file in Path(".").rglob("*"):
            if file.is_file() and file != self.path:
                self.assertNotIn(b"SENTINEL", file.read_bytes(), str(file))

    @patch("drun.engine.http.HTTPClient.request")
    def test_history_comparison_includes_persistent_failures(self, request):
        self.source["config"]["parameters"] = [{"i": [1, 2, 3]}]
        request.side_effect = [{"status_code": value} for value in (200, 400, 400, 400, 200, 400)]
        first, second = [self.invoke("--record", code=1)["summary"]["run_id"] for _ in range(2)]
        diff = compare_runs(first, second)
        self.assertEqual(diff["new_failures"], ["DEMO#1"])
        self.assertEqual(diff["recovered"], ["DEMO#2"])
        self.assertEqual(diff["persistent_failures"], ["DEMO#3"])
        self.assertEqual(inspect_run(first)["summary"]["failed"], 2)

    @patch("drun.engine.http.HTTPClient.request")
    def test_disable_retries_even_when_declared(self, request):
        self.step["retry"] = 3
        request.return_value = {"status_code": 503}
        data = self.invoke("--no-retry", code=1)
        self.assertEqual(data["cases"][0]["steps"][0]["attempt_total"], 1)
        request.assert_called_once()

    @patch("drun.engine.http.HTTPClient.request")
    def test_failed_attempt_cannot_change_next_request_or_append_twice(self, request):
        self.source["config"]["variables"] = {"cursor": "original"}
        self.step.update(retry=2, extract={"cursor": "$.cursor"},
                         export={"csv": {"data": "$.rows", "file": "rows.csv", "mode": "append"}})
        self.step["request"]["path"] += "/${cursor}"
        request.side_effect = [{"status_code": code, "body": {"cursor": mark, "rows": [{"item": mark}]}}
                               for code, mark in ((503, "first"), (503, "second"), (200, "final"))]
        self.invoke("--all")
        self.assertEqual([call.args[0]["path"].split("/")[-1] for call in request.call_args_list],
                         ["original"] * 3)
        self.assertEqual(Path("rows.csv").read_text().splitlines(), ["item", "final"])

    def test_actor_auth_stops_following_requests(self):
        case = Case(steps=[dict(name="read", actor="a", request={"method": "GET", "path": "/x"})
                           for _ in range(2)])
        with patch("drun.engine.session.ActorClient.request", return_value={"status_code": 401}) as send:
            result = Runner(log=None, actors={"a": Actor(base_url="https://a.invalid")}).run_case(case, {}, {})
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.steps[0].category, "authentication_error")
            send.assert_called_once()

    def test_stream_bound_before_newline_and_timeout(self):
        def oversized():
            yield b"x" * 100
            self.fail("should have stopped at first chunk")

        def timeout():
            raise httpx.ReadTimeout("timeout")
            yield b""

        for stream, error in [(oversized(), "stream_limit"), (timeout(), "first_event_timeout")]:
            summary = parse_stream(httpx.Response(200, content=stream), time.perf_counter(),
                                   limit=64)["stream_summary"]
            self.assertEqual(summary["error"], error)
            self.assertFalse(summary["completed"])

    def test_fragmented_stream_and_malformed_event(self):
        def parse(*chunks):
            return parse_stream(httpx.Response(200, content=iter(chunks)), time.perf_counter(),
                                protocol="chat")["stream_summary"]
        chunks = 'data: {"choices":[{"delta":{"content":"好"}}]}\r\n\r\ndata: [DONE]\r\n\r\n'.encode()
        result = parse(*(bytes([v]) for v in chunks))
        self.assertEqual(result["output_text"], "好")
        self.assertTrue(result["completed"])
        self.assertEqual(parse(b"data: invalid\n\ndata: [DONE]\n\n")["error"], "malformed_event")

    @patch("drun.engine.http.HTTPClient.request")
    def test_actor_limits_progress_and_global_limit(self, send):
        Path("roles.yaml").write_text("actors: {reader: {base_url: https://example.invalid}}")
        self.step.update(actor="reader")
        self.step["request"]["path"] = "/orders"
        self.source["config"]["parameters"] = [{"n": [1, 2]}]
        send.return_value = {"status_code": 200}
        for flags in (["--actor-rate", "100"], ["--rate", "100", "--actor-rate", "100"]):
            result = self.invoke("-env-file", "roles.yaml", "--progress", "--workers", "2", *flags)
            self.assertEqual(result["summary"]["passed"], 2)
        self.assertEqual(send.call_count, 4)

    @patch("drun.engine.http.HTTPClient.request")
    def test_reject_unsafe_and_conflicting_options_before_http(self, send):
        for flags in (["--resume", "x", "--rerun", "y"], ["--rate", "inf"],
                      ["--workers", "2", "-failfast"]):
            self.invoke(*flags, code=2)
        Path("dhook.py").write_text("def f(): return 1")
        self.invoke("--workers", "2", code=2)
        send.assert_not_called()

    def test_original_result_survives_delivery_failure_and_standalone_retry(self):
        from drun.commands.delivery import deliver
        from drun.models.report import RunReport
        import os
        run = RunReport(summary={"failed": 1}, cases=[{"status": "failed", "name": "case"}])
        channels = {"FEISHU_WEBHOOK": "https://example.invalid/f", "DINGTALK_WEBHOOK": "https://example.invalid/d",
                    "SMTP_HOST": "example.invalid", "MAIL_TO": "test@example.invalid"}
        args = dict(notify_only="always", notify_attach_html=True, default_log=None, log=MagicMock())
        with patch.dict(os.environ, channels, clear=True), patch("drun.notifier.FeishuNotifier.send", return_value=False), \
             patch("drun.notifier.EmailNotifier.send", return_value=True), \
             patch("drun.notifier.DingTalkNotifier.send", side_effect=OSError("offline")), \
             patch("drun.engine.http.HTTPClient.request") as http:
            result = deliver(run, notify="", html_target="retry.html", **args)
            self.assertEqual({r.channel: r.status for r in result},
                             {"email": "success", "dingtalk": "failed", "feishu": "failed"})
            self.assertEqual(run.cases[0].status, "failed")
            Path("report.json").write_text(run.model_dump_json())
            for channel, expected in (("email", 0), ("feishu", 1)):
                self.assertEqual(self.cli.invoke(app, ["notify", "report.json", channel, "--send"]).exit_code,
                                 expected)
            http.assert_not_called()
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(deliver(run, notify="feishu,email,dingtalk", html_target=None, **args))

    def test_source_locations_do_not_cross_step_or_request_boundaries(self):
        from drun.loader import source_map as sm
        text = """steps:
  - name: a
    sleep: 20
  - name: b

    request:

      method: GET
      path: /x
    check:

      - eq: [status_code, 200]
      - eq: [status_code, 201]
    retry: 1
"""
        self.assertIsNone(sm.source_line(text, 0))
        self.assertIsNone(sm.source_line(text, 100))
        self.assertIsNone(sm.find_top_level_key_location(None, "steps"))
        self.assertEqual(sm.find_top_level_key_location(text, "steps"), 1)
        self.assertEqual(sm.find_request_subfield_location(text, 1, "path")[0], 9)
        self.assertEqual(sm.find_step_child_location(text, 1, "check")[0], 10)
        self.assertEqual(sm.find_step_check_item_location(text, 1, 1)[0], 13)
        self.assertEqual(sm.find_step_field_location(text, 1, "method")[:3], (8, 6, 4))
        for index in (0, 1, 2):
            self.assertIsNone(sm.find_step_field_location(text, index, "retry"))
            self.assertIsNone(sm.find_request_subfield_location(text, index, "retry"))
            self.assertIsNone(sm.find_step_child_location(text, index, "unknown"))
            fallback = sm.find_step_check_item_location(text, index, 7)
            self.assertEqual(fallback, (10, "    check:") if index == 1 else None)

    def test_never_replay_missing_or_changed_dependencies(self):
        from drun.planning.dependency import impact, validate_calls
        from drun.tasks.history import input_digests
        from drun.planning.planner import ExecutionPlan
        from drun.utils.errors import LoadError
        from drun.loader.yaml_loader import load_yaml_file
        self.path.write_text("config: {name: parent}\nsteps:\n  - name: call\n    invoke: tc_removed\n")
        parent = self.path.resolve()
        removed = Path("tc_removed.yaml").resolve()
        self.assertEqual(impact(parent, {removed}, False), "deleted: tc_removed")
        with self.assertRaisesRegex(LoadError, "Missing invoke"):
            validate_calls(load_yaml_file(parent)[0][0], parent)
        csv = Path("data.csv").resolve()
        csv.write_text("x\n1\n")
        self.source["config"]["parameters"] = [{"csv": {"path": "data.csv"}}]
        parent.write_text(yaml.safe_dump(self.source))
        self.assertEqual(impact(parent, {csv}, False), "csv: data.csv")
        case = load_yaml_file(parent)[0][0]
        plan = ExecutionPlan([(case, {"file": str(parent)}, [{}])], None, {}, {})
        old = input_digests(plan)
        csv.write_text("x\n2\n")
        self.assertNotEqual(old["dependencies"], input_digests(plan)["dependencies"])
        hook = Path("dhook.py").resolve()
        hook.write_text("def f(): return 1")
        self.assertEqual(impact(parent, {hook}, False), "dhook.py")
        self.assertIsNone(impact(parent, {Path("other")}, True))

    def test_poll_limits_and_auth_failure(self):
        from drun.runner.polling import Poll, poll_request, retry_after
        from datetime import datetime, timezone, timedelta
        from email.utils import format_datetime
        from pydantic import ValidationError
        until = [{"eq": ["status_code", 200]}]
        with self.assertRaises(ValidationError):
            Poll(interval="0s", until=until)
        self.assertEqual(retry_after({"Retry-After": "n/a"}), 0)
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60))
        self.assertGreater(retry_after({"Retry-After": future}), 50)
        client = MagicMock(timeout=1)
        for code, error in ((403, "authentication_error"), (202, "poll_timeout")):
            client.request.return_value = {"status_code": code}
            result = poll_request(client, {}, Poll(until=until, max_attempts=1, respect_retry_after=False),
                                  lambda *_: [], MagicMock())
            self.assertEqual(result["poll_error"], error)
        with patch("drun.runner.polling.time.monotonic", side_effect=[0, 40]):
            result = poll_request(client, {}, Poll(until=until), lambda *_: [])
            self.assertEqual(result["polls"], [])
        with patch("drun.runner.polling.time.monotonic", side_effect=[0, 1, 40]):
            result = poll_request(client, {}, Poll(until=until), lambda *_: [])
            self.assertEqual(len(result["polls"]), 1)

    def test_actor_rejects_absolute_or_ambiguous_urls(self):
        from drun.engine.session import ActorClient
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            Actor(base_url="https://example.invalid/?q=x")
        client = ActorClient(base_url="https://example.invalid")
        self.addCleanup(client.close)
        for path in ("https://other.invalid", "//other.invalid", "/\\other.invalid"):
            with self.assertRaises(ValueError):
                client.request({"method": "GET", "path": path})

    @patch("drun.engine.http.HTTPClient.request")
    def test_nested_invoke_propagates_empty_values(self, request):
        folder = Path("tcases")
        folder.mkdir()
        self.path = folder / "tc_parent.yaml"
        observed = {"flag": False, "amount": 0, "note": ""}
        self.source["config"]["variables"] = {k: "previous" for k in observed}
        self.source["steps"] = [dict(name="child", invoke="tc_child", export=list(observed))]
        child = dict(config=dict(name="child"), steps=[dict(name="read",
                     request={"method": "GET", "path": "https://example.invalid/child"},
                     extract={k: "$." + k for k in observed})])
        (folder / "tc_child.yaml").write_text(yaml.safe_dump(child))
        request.return_value = {"status_code": 200, "body": observed}
        result = self.invoke("--all")
        self.assertEqual(result["cases"][0]["steps"][0]["extracts"], observed)

    @patch("drun.engine.http.HTTPClient.request")
    def test_request_check_and_result_use_same_attempt_limit(self, request):
        self.step["retry"] = 2
        self.step["request"]["path"] += "/${attempt}/${attempt_total}"
        self.step["check"].append({"id": "LIMIT", "eq": ["$.limit", "${attempt_total}"]})
        request.side_effect = [{"status_code": status, "body": {"limit": 3}} for status in (503, 503, 200)]
        step = self.invoke("--all")["cases"][0]["steps"][0]
        self.assertEqual([item.args[0]["path"].split("/")[-2:] for item in request.call_args_list],
                         [["1", "3"], ["2", "3"], ["3", "3"]])
        self.assertEqual(step["attempt_total"], 3)
        self.assertEqual(step["checks"][1]["expect"], 3)

    @patch("drun.commands.run.subprocess.run")
    def test_git_failure_not_reported_as_empty_selection(self, git):
        from drun.commands.run import _git_changed_yaml_files
        from drun.utils.errors import LoadError
        git.return_value.returncode = 128
        with self.assertRaisesRegex(LoadError, "Git query failed"):
            _git_changed_yaml_files()

    def test_check_exception_closes_client_and_calls_teardown(self):
        from drun.models.checks import Check
        case = Case(steps=[dict(name="read", request={"method": "GET", "path": "/x"},
                                check=[Check(check="status_code", comparator="eq", expect=200)])])
        client = MagicMock()
        client.request.return_value = {"status_code": 200}
        runner = Runner(log=None, client_factory=lambda _: client)
        with patch.object(runner, "_execute_teardown_hooks", return_value=[]) as teardown, \
             patch("drun.runner.checking.compare", side_effect=RuntimeError("invalid")):
            with self.assertRaisesRegex(RuntimeError, "invalid"):
                runner.run_case(case, {}, {})
            teardown.assert_called_once()
            client.close.assert_called_once()

    def test_failed_instance_rebuilds_only_its_read_only_session(self):
        self.source["config"]["parameters"] = [{"n": [1, 2]}]
        self.step["request"]["path"] += "/${n}"
        self.source["steps"].insert(0, {"id": "OPEN", "name": "prepare session",
            "request": {"method": "GET", "path": "https://example.invalid/open/${n}"}})
        seen = []

        def serve(request):
            path = request.url.path
            seen.append(path)
            number = path[-1]
            if path.startswith("/open/"):
                self.assertNotIn("cookie", request.headers)
                return httpx.Response(200, headers={"Set-Cookie": f"session={number}; Path=/"})
            self.assertEqual(request.headers.get("cookie"), f"session={number}")
            return httpx.Response(503 if len(seen) == 4 else 200)

        from drun.engine.http import HTTPClient
        original = HTTPClient.__init__

        def init(client, *args, **kwargs):
            original(client, *args, **kwargs)
            client.client.close()
            client.client = httpx.Client(transport=httpx.MockTransport(serve))

        with patch.object(HTTPClient, "__init__", init):
            parent = self.invoke("--record", code=1)["summary"]
            self.assertEqual(parent["passed"], 1)
            child = self.invoke("--rerun", parent["run_id"], "--all")
            self.assertEqual([c["instance_id"] for c in child["cases"]], ["DEMO#2"])
            self.assertEqual(seen, ["/open/1", "/read/1", "/open/2", "/read/2", "/open/2", "/read/2"])
