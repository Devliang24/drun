from __future__ import annotations

import json
from pathlib import Path
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli


class AgentJsonRunCliValidationTests(unittest.TestCase):
    def test_run_json_invalid_secrets_value_is_json(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text("BASE_URL=http://example.test\n", encoding="utf-8")
            Path("tc.yaml").write_text(
                """config:
  name: Demo
  base_url: http://example.test

steps:
  - name: ping
    request:
      method: GET
      path: /ping
""",
                encoding="utf-8",
            )

            result = runner.invoke(
                cli.app,
                [
                    "r",
                    "tc.yaml",
                    "-env-file",
                    "demo.env",
                    "-secrets",
                    "hidden",
                    "--json",
                    "--quiet",
                ],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["error"]["type"], "argument_error")
        self.assertIn("Invalid -secrets", payload["error"]["message"])
        self.assertNotIn("[ERROR]", result.stdout)

    def test_run_json_invalid_snippet_value_is_json(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text("BASE_URL=http://example.test\n", encoding="utf-8")
            Path("tc.yaml").write_text(
                """config:
  name: Demo
  base_url: http://example.test

steps:
  - name: ping
    request:
      method: GET
      path: /ping
""",
                encoding="utf-8",
            )

            result = runner.invoke(
                cli.app,
                [
                    "r",
                    "tc.yaml",
                    "-env-file",
                    "demo.env",
                    "-snippet",
                    "ruby",
                    "--json",
                    "--quiet",
                ],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["error"]["type"], "argument_error")
        self.assertIn("Invalid -snippet", payload["error"]["message"])
        self.assertNotIn("[ERROR]", result.stdout)


if __name__ == "__main__":
    unittest.main()
