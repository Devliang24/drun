from __future__ import annotations

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from tests.cli_runner import CliRunner

import drun.cli as cli
from tests.test_run_outputs import _StubRunner


class AgentJsonChangedTests(unittest.TestCase):
    def test_run_changed_includes_changed_yaml_and_direct_invokers_only(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=http://localhost:8000\n", encoding="utf-8"
            )
            Path("tcases").mkdir()
            Path("tsuites").mkdir()
            Path("tcases/tc_child.yaml").write_text(
                """config:
  name: Child Case
  base_url: http://example.com

steps:
  - name: child ping
    request:
      method: GET
      path: /child
""",
                encoding="utf-8",
            )
            Path("tsuites/ts_parent.yaml").write_text(
                """config:
  name: Parent Suite
caseflow:
  - name: call child
    invoke: tc_child
""",
                encoding="utf-8",
            )
            Path("tsuites/ts_grandparent.yaml").write_text(
                """config:
  name: Grandparent Suite
caseflow:
  - name: call parent
    invoke: ts_parent
""",
                encoding="utf-8",
            )
            Path("tcases/tc_unrelated.yaml").write_text(
                """config:
  name: Unrelated Case
  base_url: http://example.com

steps:
  - name: unrelated ping
    request:
      method: GET
      path: /unrelated
""",
                encoding="utf-8",
            )
            subprocess.run(["git", "init"], check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "add", "."], check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=drun-test",
                    "-c",
                    "user.email=drun-test@example.com",
                    "commit",
                    "-m",
                    "initial",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            Path("tcases/tc_child.yaml").write_text(
                Path("tcases/tc_child.yaml").read_text(encoding="utf-8")
                + "# changed\n",
                encoding="utf-8",
            )

            with (
                patch("drun.commands.run.Runner", _StubRunner),
                patch("drun.commands.run.get_functions_for", return_value={}),
            ):
                result = runner.invoke(
                    cli.app,
                    [
                        "r",
                        ".",
                        "-env-file",
                        "demo.env",
                        "-snippet",
                        "off",
                        "--changed",
                        "--json",
                        "--quiet",
                        "--all",
                    ],
                )

        self.assertEqual(result.exit_code, 0)
        payload = json.loads(result.stdout)
        case_names = [case["name"] for case in payload["data"]["cases"]]
        self.assertEqual(set(case_names), {"Child Case", "Parent Suite"})
        self.assertNotIn("Grandparent Suite", case_names)
        self.assertNotIn("Unrelated Case", case_names)
        self.assertEqual(payload["data"]["plan"]["files_count"], 2)


if __name__ == "__main__":
    unittest.main()
