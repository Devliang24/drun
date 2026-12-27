from __future__ import annotations

import json
from pathlib import Path
import time
from unittest import TestCase
from unittest.mock import patch, MagicMock

import httpx
from drun.cli import app
from drun.commands.schema import build_schema_payload
from drun.engine.session import Actor
from drun.engine.sse import parse_stream
from drun.models.case import Case
from drun.runner.runner import Runner
from drun.tasks.history import inspect_run
from tests.cli_runner import CliRunner


class AdvancedExecutionTests(TestCase):
    def test_agent_contract(self):
        from jsonschema import validate
        for args in (["r", "--no-such-option"], ["c", "absent.yaml"], ["q", "invalid"], ["schema"]):
            result = CliRunner().invoke(app, args + ["--json"])
            payload = json.loads(result.stdout)
            validate(payload, build_schema_payload()["data"]["schemas"]["agent_envelope"])
            self.assertEqual(payload["ok"], result.exit_code == 0)

    def test_actors_preserve_their_clients(self):
        actors = {v: Actor(base_url=f"https://{v}.invalid", variables={"tenant": v}) for v in "abc"}
        case = Case(steps=[dict(name=v, actor=v, request=dict(method="GET", path="/${tenant}")) for v in "abca"])
        runner = Runner(log=None, actors=actors)
        seen = []
        def request(client, req):
            seen.append((client, req["path"]))
            return {"status_code": 200}
        with patch("drun.engine.session.ActorClient.request", request):
            runner.run_case(case, {}, {})
        self.assertEqual([s[1] for s in seen], ["/a", "/b", "/c", "/a"])
        self.assertEqual(len({s[0] for s in seen}), 3)
        self.assertTrue(all(c.client.is_closed for c, _ in seen))

    def test_poll_terminal_conditions(self):
        case = Case(steps=[dict(name="read", request={"method":"GET","path":"/status"},
                                poll={"interval":"1ms", "timeout":"5s",
                                      "until":[{"eq":["$.state", "done"]}],
                                      "fail_when":[{"eq":["$.state","failed"]}]})])
        for state in ("failed", "done"):
            client = MagicMock(timeout=4)
            client.request.side_effect = [{"status_code":202, "headers":{"Retry-After":"1"}},
                                          {"status_code":200, "body":{"state":state}}]
            with patch("drun.runner.polling.time.sleep") as sleep:
                result = Runner(log=None, client_factory=lambda _:client).run_case(case, {}, {})
            sleep.assert_called_once_with(1)
            self.assertEqual(len(result.steps[0].response["polls"]), 2)
            self.assertEqual(result.status, "passed" if state == "done" else "failed")

    def test_stream_protocols_and_limits(self):
        def parse(data, **kwargs):
            return parse_stream(httpx.Response(200, text=data), time.perf_counter(), **kwargs)["stream_summary"]
        resp = 'event: response.output_text.delta\ndata: {"delta":"ok"}\n\n'
        self.assertTrue(parse(resp)["interrupted"])
        final = parse(resp + 'event: response.completed\ndata: {"response":{"usage":{"total_tokens":9}}}\n\n')
        self.assertEqual(final["usage"]["total_tokens"], 9)
        self.assertEqual(final["output_text"], "ok")
        self.assertTrue(final["completed"])
        self.assertGreaterEqual(final["first_token_ms"], final["first_event_ms"])
        self.assertEqual(parse(resp, limit=8)["error"], "stream_limit")
        self.assertTrue(parse(': hi\ndata: Hello\ndata: there\n\n', protocol="generic")["completed"])
        self.assertTrue(parse('data: {"choices":[]}\n\n')["interrupted"])
        self.assertTrue(parse('data: {"choices":[]}\n\ndata: [DONE]\n\n')["completed"])

    def test_history_resume_rerun_and_changed_inputs(self):
        cli = CliRunner()
        with cli.isolated_filesystem(), patch("drun.engine.http.HTTPClient.request") as request:
            Path(".env").write_text("X=1")
            Path("tc_task.yaml").write_text("""config:
  name: Task
  id: T
  parameters: [{n: [1, 2, 3]}]
steps:
  - name: GET
    request:
      method: GET
      path: https://example.invalid/${n}
    check: [{eq: [status_code, 200]}]
""")
            def run(*flags):
                result = cli.invoke(app, ["r", "tc_task.yaml", "--json", "-snippet", "off", *flags])
                return json.loads(result.stdout)
            request.return_value = {"status_code": 503}
            summary = run("--record", "-failfast")["data"]["summary"]
            first = summary["run_id"]
            self.assertEqual(inspect_run(first)["results"]["T#2"]["status"], "not_started")
            request.return_value = {"status_code": 200}
            self.assertEqual(run("--resume", first, "--workers", "2")["data"]["summary"]["passed"], 2)
            self.assertEqual(run("--rerun", first)["data"]["summary"]["passed"], 1)
            Path(".env").write_text("X=2")
            self.assertFalse(run("--rerun", first)["ok"])
            self.assertEqual(request.call_count, 4)

    def test_actor_preflight_and_duplicate_case_ids(self):
        from drun.planning.planner import ExecutionPlan
        from drun.utils.errors import LoadError
        case = Case(config={"id": "C"}, steps=[dict(name="get", actor="user",
                    request={"method": "GET", "path": "https://other.invalid/read"})])
        group = (case, {}, [{}])
        env = {"actors": {"user": {"base_url": "https://example.invalid"}}}
        with self.assertRaisesRegex(LoadError, "relative"):
            ExecutionPlan([group], None, {}, env).validate()
        with self.assertRaisesRegex(LoadError, "Duplicate"):
            ExecutionPlan([group, group], None, {}, env).validate()

    def test_history_preserves_unknown_and_denies_write_replay(self):
        from drun.tasks.history import Journal, prune
        from drun.planning.planner import ExecutionPlan
        from drun.utils.errors import LoadError
        from types import SimpleNamespace
        with CliRunner().isolated_filesystem():
            case = Case(config={"id": "C"}, steps=[dict(name="send",
                        request={"method": "POST", "path": "https://other.invalid/write"})])
            plan = ExecutionPlan([(case, {}, [{}, {}])], None, {}, {})
            rows = list(plan.instances())
            run = Journal(plan, rows)
            run.mark(rows[0])
            results = inspect_run(run.run_id)["results"]
            self.assertEqual(results["C#1"]["status"], "unknown_outcome")
            with self.assertRaises(LoadError):
                Journal(plan, rows, resume=run.run_id)
            with patch("time.time", return_value=time.time() + 172800):
                self.assertEqual(prune(1, True)["deleted"], [])
                for row in rows:
                    run.mark(row, SimpleNamespace(status="failed", duration_ms=3, steps=[]))
                with self.assertRaises(LoadError):
                    Journal(plan, rows, rerun=run.run_id)
                self.assertEqual(prune(1, False)["eligible"], [run.run_id])
                self.assertTrue(run.folder.exists())
                self.assertEqual(prune(1, True)["deleted"], [run.run_id])

    def test_notification_preview_and_environment_scope(self):
        from drun.utils.config import config_defaults, get_env_clean
        import os
        with patch.dict(os.environ, {}, clear=True):
            with config_defaults({"PROJECT_NAME": "sandbox"}):
                self.assertEqual(get_env_clean("PROJECT_NAME"), "sandbox")
                self.assertNotIn("PROJECT_NAME", os.environ)
            self.assertIsNone(get_env_clean("PROJECT_NAME"))
        cli = CliRunner()
        with cli.isolated_filesystem(), patch("drun.commands.delivery.deliver") as send:
            Path("report.json").write_text('{"summary": {}, "cases": []}')
            self.assertEqual(cli.invoke(app, ["notify", "report.json", "email"]).exit_code, 0)
            send.assert_not_called()

    def test_changed_dependency_chain_and_cycle(self):
        from drun.planning.dependency import impact, validate_calls
        from drun.loader.yaml_loader import load_yaml_file
        from drun.utils.errors import LoadError
        with CliRunner().isolated_filesystem():
            folder = Path("tcases").resolve()
            folder.mkdir()
            top, mid, leaf = [folder / f"tc_{name}.yaml" for name in ("top", "mid", "leaf")]
            invoke = "config: {name: test}\nsteps:\n  - name: child\n    invoke: "
            top.write_text(invoke + "tc_mid")
            mid.write_text(invoke + "tc_leaf")
            leaf.write_text(invoke + "tc_top")
            self.assertIsNone(impact(top, {leaf}, False))
            self.assertEqual(impact(top, {leaf}, True), "invoke: tc_mid")
            with self.assertRaisesRegex(LoadError, "cycle"):
                validate_calls(load_yaml_file(top)[0][0], top)

    def test_actor_never_auto_injects_default_token(self):
        actors = {"reader": Actor(base_url="https://reader.invalid")}
        case = Case(steps=[dict(name="read", actor="reader",
                                request={"method": "GET", "path": "/read"})])
        with patch("drun.engine.session.ActorClient.request", return_value={"status_code": 200}) as read:
            Runner(log=None, actors=actors).run_case(case, {"token": "SENTINEL"}, {})
            self.assertNotIn("SENTINEL", str(read.call_args))

    def test_embedded_transport_only(self):
        from drun.agent.embedded import observe
        with CliRunner().isolated_filesystem(), patch("drun.engine.http.HTTPClient.request") as default:
            path = Path("tc_observe.yaml")
            source = """config: {id: CASE, name: Observe}
steps:
  - name: Read
    id: READ
    actor: reader
    request: {method: GET, path: /count}
    check: [{id: COUNT, eq: ['$.count', 0]}]
"""
            path.write_text(source)
            read = MagicMock(return_value={"body": {"count": 0}})
            result = observe(path, read)
            self.assertEqual(result["outcome"], "passed")
            path.write_text(source.replace("GET", "POST"))
            with self.assertRaises(ValueError):
                observe(path, read)
            read.assert_called_once_with("/count", "reader")
            default.assert_not_called()
