from __future__ import annotations

import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tests.cli_runner import CliRunner
from drun.cli import app
from drun.models.case import Case
from drun.runner.runner import Runner


def example(**extra):
    return Case(config={"id": "C", "name": "sample", "base_url": "https://example.invalid",
                        "variables": {"tenant": "A"}},
                steps=[dict(id="S", name="query", request={"method": "POST", "path": "/${tenant}",
                       "headers": {"Authorization": "Bearer SENTINEL"}}, **extra)])


class TaskTests(TestCase):
    def setUp(self):
        self.runner = Runner(log=None, reveal_secrets=False)
        self.client = MagicMock()
        self.runner._build_client = lambda _: self.client
        self.client.request.side_effect = lambda _: {"status_code": 201, "body": {"token": "SENTINEL"}}

    def test_save_error_does_not_replay(self):
        case = example(retry=2, response={"save_body_to": "unused"})
        save = MagicMock(side_effect=OSError("disk full"))
        self.runner._save_response_body = save
        result = self.runner.run_case(case, {}, {"tenant": "B"})
        self.assertEqual(self.client.request.call_count, 1)
        self.assertEqual(save.call_args.kwargs["variables"]["attempt_total"], 3)
        self.assertEqual(result.steps[0].category, "artifact_error")
        self.assertNotIn("SENTINEL", result.model_dump_json())
        self.assertEqual(self.client.request.call_args.args[0]["path"], "/B")

    def test_retry_evidence(self):
        self.client.request.side_effect = [{"status_code": 503}, {"status_code": 201}]
        result = self.runner.run_case(example(retry=2, check=[{"id": "OK", "check": "status_code", "expect": 201, "comparator": "eq"}]), {}, {})
        step = result.steps[0]
        self.assertEqual((result.case_id, step.step_id, step.checks[0].assertion_id), ("C", "S", "OK"))
        self.assertEqual(step.status, "passed")
        self.assertEqual(step.attempts[0].response["status_code"], 503)

    def test_preview_mask_and_override(self):
        cli = CliRunner()
        with cli.isolated_filesystem():
            Path("tc_a.yaml").write_text("""config:
  name: sample
  variables: {tenant: A}
  parameters: [{tenant: [B]}]
steps:
  - name: test
    request:
      method: GET
      path: /${tenant}
      headers: {Authorization: SENTINEL}
""")
            for mode in ([], ["--json"]):
                result = cli.invoke(app, ["r", "tc_a.yaml", "-dry-run", "-secrets", "mask", *mode])
                self.assertEqual(result.exit_code, 0, result.stdout)
                self.assertNotIn("SENTINEL", result.stdout)
                self.assertIn("/B", result.stdout)

    def test_preflight_and_failfast(self):
        cli = CliRunner()
        with cli.isolated_filesystem(), patch("drun.engine.http.HTTPClient.request") as request:
            Path("tcases").mkdir()
            Path(".env").write_text("X=1")
            template = """config:
  name: sample
  parameters: [{{k: [1, 2]}}]
steps:
  - name: get
    request: {{method: GET, path: {}}}
    check: [{{eq: [status_code, 201]}}]
"""
            a, b = Path("tcases/tc_a.yaml"), Path("tcases/tc_b.yaml")
            a.write_text(template.format("https://example.invalid/a"))
            b.write_text(template.format("/b"))
            args = ["r", "tcases", "--json", "-failfast"]
            result = cli.invoke(app, args)
            if not result.stdout and result.exception:
                raise result.exception
            self.assertEqual(json.loads(result.stdout)["outcome"], "error")
            request.assert_not_called()
            b.write_text(a.read_text())
            request.return_value = {"status_code": 404}
            result = cli.invoke(app, args)
            if not result.stdout and result.exception:
                raise result.exception
            self.assertEqual(json.loads(result.stdout)["data"]["summary"]["not_started"], 3)
            request.assert_called_once()
