from __future__ import annotations

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.cli_runner import CliRunner

import drun.cli as cli


class _FailingHTTPClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def request(self, req):
        return {
            "status_code": 500,
            "headers": {"content-type": "application/json"},
            "body": {"ok": False},
            "elapsed_ms": 1.0,
            "url": "https://example.test/ping",
            "method": req.get("method", "GET"),
        }

    def close(self) -> None:
        return None


class AgentJsonInvokeTests(unittest.TestCase):
    def test_run_json_represents_invoke_as_parent_step_with_sub_steps(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=https://example.test\n", encoding="utf-8"
            )
            Path("ts_parent.yaml").write_text(
                """config:
  name: Parent suite
caseflow:
  - name: Invoke child flow
    invoke: tc_child
""",
                encoding="utf-8",
            )
            Path("tcases").mkdir()
            Path("tcases/tc_child.yaml").write_text(
                """config:
  name: Child case
  base_url: https://example.test

steps:
  - name: Child failing status
    request:
      method: GET
      path: /ping
    check:
      - eq: [status_code, 200]
""",
                encoding="utf-8",
            )

            with patch("drun.runner.runner.HTTPClient", _FailingHTTPClient):
                result = runner.invoke(
                    cli.app,
                    [
                        "r",
                        "ts_parent.yaml",
                        "-env-file",
                        "demo.env",
                        "-snippet",
                        "off",
                        "--json",
                        "--quiet",
                    ],
                )

        self.assertEqual(result.exit_code, 1)
        payload = json.loads(result.stdout)
        steps = payload["data"]["cases"][0]["steps"]
        self.assertEqual(len(steps), 1)
        invoke_step = steps[0]
        self.assertEqual(invoke_step["name"], "Invoke child flow")
        self.assertEqual(invoke_step["status"], "failed")
        self.assertEqual(len(invoke_step["sub_steps"]), 1)
        child_step = invoke_step["sub_steps"][0]
        self.assertEqual(child_step["name"], "Child failing status")
        self.assertEqual(child_step["status"], "failed")
        self.assertEqual(child_step["source_file"], "tcases/tc_child.yaml")


if __name__ == "__main__":
    unittest.main()
