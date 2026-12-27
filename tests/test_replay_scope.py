"""No network. Exercise replay through the same CLI used to record a run."""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import yaml

from drun.cli import app
from drun.models.case import Case
from drun.tasks.history import inspect_run
from tests.cli_runner import CliRunner


class ReplayScopeTests(TestCase):
    def setUp(self):
        self.cli = CliRunner()
        fs = self.cli.isolated_filesystem()
        fs.__enter__()
        self.addCleanup(fs.__exit__, None, None, None)
        Path(".env").write_text("KEEP=1\n")
        self.steps = [
            dict(id="create", name="create", request=dict(method="POST", path="https://local.invalid/create")),
            dict(id="read", name="read", depends_on=[], request=dict(method="GET", path="https://local.invalid/read"),
                 extract={"item": "$.id"}),
            dict(id="unrelated", name="other", request=dict(method="GET", path="https://local.invalid/other")),
            dict(id="audit", name="audit", depends_on=["read"],
                 request=dict(method="GET", path="https://local.invalid/audit/${item}"),
                 check=[{"id": "ok", "eq": ["status_code", 200]}]),
        ]
        self.calls = []
        self.status = 503
        def send(req):
            self.calls.append(req["path"].split(".invalid")[-1])
            return {"status_code": self.status if "/audit" in req["path"] else 200,
                    "json": {"id": "private-item"}, "body": {"id": "private-item"}}
        mocked = patch("drun.engine.http.HTTPClient.request", side_effect=send)
        mocked.start()
        self.addCleanup(mocked.stop)

    def invoke(self, *args, code=0):
        Path("tc_root.yaml").write_text(yaml.safe_dump(dict(config=dict(name="root", id="root"), steps=self.steps)))
        result = self.cli.invoke(app, ["r", "tc_root.yaml", "--json", "-snippet", "off", "--no-retry", *args])
        self.assertEqual(result.exit_code, code, (result.exception, result.stdout[:450]))
        if code != 2:
            return json.loads(result.stdout)["data"]["summary"]["run_id"]

    def test_read_slice_rebuilds_extract_without_repeating_writes(self):
        first = self.invoke("--record", code=1)
        self.assertEqual(self.calls, ["/create", "/read", "/other", "/audit/private-item"])
        self.assertEqual(Path(".env").read_text(), "KEEP=1\n")
        self.assertNotIn("private-item", json.dumps(inspect_run(first)))
        self.assertEqual(inspect_run(first)["decisions"]["root#1"]["steps"], ["read", "audit"])
        second = self.invoke("--rerun", first, code=1)
        self.status = 200
        third = self.invoke("--rerun", second)
        self.assertEqual(self.calls[4:], ["/read", "/audit/private-item"] * 2)
        self.assertEqual(inspect_run(third)["parent"], second)

    def test_unsafe_closure_refused_before_any_request(self):
        self.steps[1]["depends_on"] = ["create"]
        first = self.invoke("--record", code=1)
        self.calls.clear()
        self.invoke("--rerun", first, code=2)
        self.assertEqual(self.calls, [])

    def test_invoke_exports_and_drift(self):
        Path("tcases").mkdir()
        child = Path("tcases/tc_child.yaml")
        child.write_text(yaml.safe_dump(dict(config={"name": "child"}, steps=[self.steps[1]])))
        self.steps[1] = dict(id="read", name="lookup", depends_on=[], invoke="tc_child", export=["item"])
        first = self.invoke("--record", code=1)
        self.calls.clear()
        self.status = 200
        self.invoke("--rerun", first)
        self.assertEqual(self.calls, ["/read", "/audit/private-item"])
        child.write_text(child.read_text().replace("GET", "POST"))
        self.invoke("--rerun", first, code=2)
        self.assertEqual(len(self.calls), 2)

    def test_invalid_graph(self):
        for deps in (["unknown"], ["audit"]):
            self.steps[1]["depends_on"] = deps
            with self.assertRaises(ValueError):
                Case(steps=self.steps[:2])

    def test_filtered_omitted_producer_is_not_replayed(self):
        self.steps[0]["extract"] = {"item": "$.id"}
        self.steps = [self.steps[0], self.steps[-1]]
        self.steps[-1]["depends_on"] = []
        first = self.invoke("--record", code=1)
        self.assertEqual(inspect_run(first)["decisions"]["root#1"]["reason"], "write_request")
        self.calls.clear()
        self.invoke("--rerun", first, code=2)
        self.assertEqual(self.calls, [])

    def test_exact_instance_selection(self):
        first = self.invoke("--record", code=1)
        self.calls.clear()
        self.invoke("--rerun", first, "--instance", "root#9", code=2)
        self.invoke("--instance", "root#1", code=2)
        self.assertFalse(self.calls)
        self.status = 200
        self.invoke("--rerun", first, "--instance", "root#1")
        self.assertEqual(self.calls, ["/read", "/audit/private-item"])

    def handoff(self, run):
        result = self.cli.invoke(app, ["history", run, "--handoff"])
        self.assertEqual(result.exit_code, 0, result.exception)
        return json.loads(result.stdout)

    def test_handoff_after_partial_replay(self):
        first = self.invoke("--record", code=1)
        before = self.handoff(first)
        self.assertEqual((before["execution"], before["outcome"]), ("finished", "failed"))
        self.assertEqual(before["next_actions"][0]["action"], "rerun")
        self.assertEqual(before["evidence"][0]["failed"], ["ok"])
        self.status = 200
        second = self.invoke("--rerun", first)
        after = self.handoff(second)
        self.assertEqual(after["lineage"], [first, second])
        self.assertEqual(after["outcome"], "passed")
        self.assertEqual(after["next_actions"], [])
        self.assertNotIn("private-item", json.dumps(after))

    def test_unknown_outcome_remains_in_lineage(self):
        from drun.planning.planner import ExecutionPlan
        from drun.tasks.history import Journal
        case = Case(config={"id": "sample"}, steps=[self.steps[1]])
        plan = ExecutionPlan([(case, {}, [{}, {}])], None, {}, {})
        rows = list(plan.instances())
        root = Journal(plan, rows)
        root.mark(rows[0])
        child = Journal(plan, rows, resume=root.run_id)
        child.mark(rows[1])
        run = self.handoff(child.run_id)
        self.assertEqual(run["summary"]["unknown_outcome"], 2)
        self.assertEqual(run["execution"], "incomplete")
        self.assertTrue(all(item["action"] == "check_receipt" for item in run["next_actions"]))
        self.assertEqual(self.calls, [])

    def test_handoff_rejects_cleanup_combination(self):
        run = self.invoke("--record", code=1)
        result = self.cli.invoke(app, ["history", run, "--handoff", "--delete", "--older-than", "1"])
        self.assertEqual(result.exit_code, 2)
        self.assertIn("root#1", inspect_run(run)["results"])

    def test_interrupted_case_retains_completed_write_receipt(self):
        from drun.planning.planner import ExecutionPlan
        from drun.runner.runner import Runner
        from drun.tasks.execution import execute
        case = Case(config={"id": "test", "name": "test"}, steps=self.steps[:2])
        plan = ExecutionPlan([(case, {}, [{}])], None, {}, {})
        with patch("drun.engine.http.HTTPClient.request", side_effect=[
                {"status_code": 201, "headers": {"X-Request-ID": "r-123", "X-Trace-ID": "sk-unsafe"}},
                KeyboardInterrupt()]) as send:
            with self.assertRaises(KeyboardInterrupt):
                execute(plan, Runner(log=None), failfast=False, record=True, path=".")
            run = next(Path(".drun/runs").iterdir()).name
            report = self.handoff(run)
            self.assertEqual(report["evidence"][0]["request_id"], "r-123")
            self.assertNotIn("sk-unsafe", json.dumps(report))
            self.assertEqual(report["next_actions"][0]["action"], "check_receipt")
            from drun.utils.errors import LoadError
            for flag in ["resume", "rerun"]:
                with self.assertRaises(LoadError):
                    execute(plan, Runner(log=None), failfast=False, path=".", **{flag: run})
            self.assertEqual(send.call_count, 2)

    def test_replay_failure_before_original_target(self):
        self.steps[1]["check"] = [{"eq": ["status_code", 200]}]
        first = self.invoke("--record", code=1)
        with patch("drun.engine.http.HTTPClient.request", return_value={"status_code": 503}):
            second = self.invoke("--rerun", first, code=1)
        self.assertEqual(self.handoff(second)["next_actions"][0]["steps"], ["read", "audit"])
        self.status = 200
        self.calls.clear()
        third = self.invoke("--rerun", second)
        self.assertEqual(self.calls, ["/read", "/audit/private-item"])
        self.assertEqual(self.handoff(third)["outcome"], "passed")

    def test_implicit_invoke_export_cannot_hide_write(self):
        Path("tcases").mkdir()
        self.steps[0]["extract"] = {"item": "$.id"}
        Path("tcases/tc_child.yaml").write_text(yaml.safe_dump(dict(steps=[self.steps[0]])))
        self.steps = [dict(id="write", name="write", invoke="tc_child"), self.steps[-1]]
        self.steps[-1]["depends_on"] = []
        first = self.invoke("--record", code=1)
        self.assertEqual(self.handoff(first)["next_actions"][0]["reason"], "invoke_write_request")
        self.calls.clear()
        self.invoke("--rerun", first, code=2)
        self.assertFalse(self.calls)

    def test_handoff_drilldown_and_schema(self):
        from drun.commands.schema import build_schema_payload
        run = self.invoke("--record", code=1)
        args = ["history", run, "--handoff", "--instance"]
        detail = json.loads(self.cli.invoke(app, [*args, "root#1"]).stdout)
        schema = build_schema_payload()["data"]["schemas"]["handoff"]
        self.assertTrue(set(schema["required"]).issubset(detail))
        self.assertEqual([s["id"] for s in detail["evidence"]], ["create", "read", "unrelated", "audit"])
        self.assertEqual(len(self.handoff(run)["evidence"]), 1)
        self.assertEqual(self.cli.invoke(app, [*args, "root#2"]).exit_code, 2)
        self.assertEqual(self.cli.invoke(app, ["history", run, "--instance", "root#1"]).exit_code, 2)

    def test_passed_slice_does_not_clear_unobserved_tail(self):
        self.steps.append(dict(id="tail", name="tail", request=dict(method="POST", path="https://local.invalid/end")))
        first = self.invoke("--record", "-failfast", code=1)
        self.status = 200
        second = self.invoke("--rerun", first)
        report = self.handoff(second)
        self.assertEqual(report["outcome"], "review")
        self.assertEqual(report["next_actions"][0]["missing"], ["tail"])
        self.assertNotIn("/end", self.calls)

    def test_record_with_persistence_is_rejected_before_first_write(self):
        self.invoke("--record", "-persist-env", ".env", code=2)
        self.assertFalse(self.calls)
        self.assertEqual(Path(".env").read_text(), "KEEP=1\n")
