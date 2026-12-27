from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli
from tests.test_run_outputs import _StubRunner


class AgentJsonRunCommandTests(unittest.TestCase):
    def _write_two_cases(self) -> None:
        Path("demo.env").write_text(
            "BASE_URL=http://localhost:8000\n", encoding="utf-8"
        )
        Path("tcases").mkdir()
        Path("tcases/tc_passing.yaml").write_text(
            """config:
  name: Passing Case
  base_url: http://example.com

steps:
  - name: Ping
    request:
      method: GET
      path: /ping
""",
            encoding="utf-8",
        )
        Path("tcases/tc_broken.yaml").write_text(
            """config:
  name: Broken Case
  base_url: http://example.com

steps:
  - name: Fails
    request:
      method: GET
      path: /fails
""",
            encoding="utf-8",
        )

    def _invoke_run_json(
        self,
        runner: CliRunner,
        extra_args: list[str] | None = None,
        *,
        quiet: bool = True,
    ):
        args = [
            "r",
            "tcases",
            "-env-file",
            "demo.env",
            "-snippet",
            "off",
            "--json",
        ]
        if quiet:
            args.append("--quiet")
        args.extend(extra_args or [])
        with (
            patch("drun.commands.run.Runner", _StubRunner),
            patch("drun.commands.run.get_functions_for", return_value={}),
        ):
            return runner.invoke(cli.app, args)

    def test_run_json_quiet_outputs_agent_envelope_with_failures_only_by_default(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            self._write_two_cases()
            result = self._invoke_run_json(runner)

        self.assertEqual(result.exit_code, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["outcome"], "failed")
        self.assertIsNone(payload["error"])
        self.assertIn("plan", payload["data"])
        self.assertIn("summary", payload["data"])
        case_names = [case["name"] for case in payload["data"]["cases"]]
        self.assertEqual(case_names, ["Broken Case"])
        self.assertNotIn("[SUMMARY]", result.stdout)
        self.assertNotIn("[FAILED CASES]", result.stdout)

    def test_run_json_all_includes_passing_and_failed_cases(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            self._write_two_cases()
            result = self._invoke_run_json(runner, ["--all"])

        self.assertEqual(result.exit_code, 1)
        payload = json.loads(result.stdout)
        case_names = [case["name"] for case in payload["data"]["cases"]]
        self.assertEqual(set(case_names), {"Passing Case", "Broken Case"})
        self.assertEqual(payload["data"]["summary"]["total"], 2)

    def test_run_json_without_quiet_still_keeps_stdout_as_json(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            self._write_two_cases()
            result = self._invoke_run_json(runner, quiet=False)

        self.assertEqual(result.exit_code, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertNotIn("[RUN PLAN]", result.stdout)
        self.assertNotIn("[SUMMARY]", result.stdout)

    def test_run_json_outputs_error_envelope_when_environment_is_missing(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("tc_case.yaml").write_text(
                """config:
  name: Missing env
  base_url: http://example.com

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
                ["r", "tc_case.yaml", "--json", "--quiet"],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["outcome"], "error")
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["error"]["type"], "environment_error")
        self.assertIn("Environment not found", payload["error"]["message"])
        self.assertNotIn("[ERROR]", result.stdout)

    def test_run_json_outputs_error_envelope_when_target_has_no_yaml_files(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text("BASE_URL=http://localhost:8000\n", encoding="utf-8")
            Path("empty").mkdir()
            result = runner.invoke(
                cli.app,
                ["r", "empty", "-env-file", "demo.env", "--json", "--quiet"],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["error"]["type"], "target_error")
        self.assertIn("No YAML test files found", payload["error"]["message"])

    def test_run_json_outputs_error_envelope_for_yaml_diagnostic(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=http://localhost:8000\n", encoding="utf-8"
            )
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
            result = runner.invoke(
                cli.app,
                [
                    "r",
                    "tc_bad.yaml",
                    "-env-file",
                    "demo.env",
                    "--json",
                    "--quiet",
                ],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["outcome"], "error")
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["error"]["type"], "yaml_diagnostic")
        self.assertEqual(payload["error"]["code"], "DRUN-YAML-003")
        self.assertTrue(payload["error"]["file"].endswith("tc_bad.yaml"))
        self.assertEqual(payload["error"]["line"], 7)


if __name__ == "__main__":
    unittest.main()
