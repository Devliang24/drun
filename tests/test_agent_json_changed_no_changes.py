from __future__ import annotations

import json
from pathlib import Path
import subprocess
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli


class AgentJsonChangedNoChangesTests(unittest.TestCase):
    def test_run_changed_json_reports_no_changed_yaml(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=http://localhost:8000\n", encoding="utf-8"
            )
            Path("tcases").mkdir()
            Path("tcases/tc_only.yaml").write_text(
                """config:
  name: Only Case
  base_url: http://example.com

steps:
  - name: ping
    request:
      method: GET
      path: /ping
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

            result = runner.invoke(
                cli.app,
                [
                    "r",
                    ".",
                    "-env-file",
                    "demo.env",
                    "--changed",
                    "--json",
                    "--quiet",
                ],
            )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "run")
        self.assertEqual(payload["outcome"], "error")
        self.assertEqual(payload["error"]["type"], "changed_error")
        self.assertIn("No changed YAML", payload["error"]["message"])


if __name__ == "__main__":
    unittest.main()
