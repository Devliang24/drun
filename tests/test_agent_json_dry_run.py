from __future__ import annotations

import json
from pathlib import Path
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli


class AgentJsonDryRunTests(unittest.TestCase):
    def test_run_dry_run_json_outputs_agent_envelope_without_human_preview(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=https://example.test\n", encoding="utf-8"
            )
            Path("tc_dry.yaml").write_text(
                """config:
  name: Dry run case
  base_url: ${ENV(BASE_URL)}
  variables:
    tenant: blue

steps:
  - name: Get profile
    request:
      method: GET
      path: /users/${tenant}
      headers:
        X-Tenant: ${tenant}
    check:
      - eq: [status_code, 200]
""",
                encoding="utf-8",
            )

            result = runner.invoke(
                cli.app,
                [
                    "r",
                    "tc_dry.yaml",
                    "-env-file",
                    "demo.env",
                    "-dry-run",
                    "--json",
                    "--quiet",
                ],
            )

        self.assertEqual(result.exit_code, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["outcome"], "passed")
        self.assertIsNone(payload["error"])
        self.assertTrue(payload["data"]["plan"]["dry_run"])
        self.assertEqual(payload["data"]["plan"]["http_requests_sent"], 0)
        self.assertEqual(payload["data"]["plan"]["files_count"], 1)
        self.assertEqual(payload["data"]["plan"]["cases_count"], 1)
        case = payload["data"]["cases"][0]
        self.assertEqual(case["name"], "Dry run case")
        self.assertEqual(case["source_file"], "tc_dry.yaml")
        step = case["instances"][0]["steps"][0]
        self.assertEqual(step["type"], "request")
        self.assertEqual(step["name"], "Get profile")
        self.assertEqual(step["request"]["method"], "GET")
        self.assertEqual(step["request"]["path"], "/users/blue")
        self.assertEqual(step["source_line"], 8)
        self.assertNotIn("DRY RUN", result.stdout)
        self.assertNotIn("[PLAN]", result.stdout)


if __name__ == "__main__":
    unittest.main()
