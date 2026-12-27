from __future__ import annotations

import json
from pathlib import Path
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli


class AgentJsonCheckCommandTests(unittest.TestCase):
    def test_check_json_quiet_outputs_failure_diagnostics_only(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("tc_bad.yaml").write_text(
                """config:
  name: Bad URL
steps:
  - name: wrong field
    request:
      method: GET
      url: /api/users
""",
                encoding="utf-8",
            )
            Path("tc_ok.yaml").write_text(
                """config:
  name: OK
steps:
  - name: ping
    request:
      method: GET
      path: https://example.test/ping
""",
                encoding="utf-8",
            )

            result = runner.invoke(cli.app, ["c", ".", "--json", "--quiet"])

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "check")
        self.assertEqual(payload["outcome"], "failed")
        self.assertEqual(payload["data"]["ok"], 1)
        self.assertEqual(payload["data"]["failed"], 1)
        self.assertEqual(len(payload["data"]["errors"]), 1)
        error = payload["data"]["errors"][0]
        self.assertEqual(error["code"], "DRUN-YAML-003")
        self.assertTrue(error["file"].endswith("tc_bad.yaml"))
        self.assertEqual(error["line"], 7)
        self.assertNotIn("tc_ok.yaml", result.stdout)
        self.assertNotIn("FAIL", result.stdout)
        self.assertNotIn("OK", result.stdout)

    def test_check_json_outputs_error_envelope_when_no_yaml_files_found(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("empty").mkdir()
            result = runner.invoke(cli.app, ["c", "empty", "--json", "--quiet"])

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "check")
        self.assertEqual(payload["outcome"], "error")
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["error"]["type"], "target_error")
        self.assertIn("No YAML test files found", payload["error"]["message"])
        self.assertNotIn("No YAML test files found.", result.stdout.strip().splitlines()[0])


if __name__ == "__main__":
    unittest.main()
