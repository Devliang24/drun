from __future__ import annotations

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.cli_runner import CliRunner

import drun.cli as cli


class _RetryHTTPClient:
    outcomes = [503, 502, 500]

    def __init__(self, *args, **kwargs) -> None:
        pass

    def request(self, req):
        status = self.outcomes.pop(0)
        return {
            "status_code": status,
            "headers": {"content-type": "application/json"},
            "body": {"status": status},
            "elapsed_ms": float(status),
            "url": "https://example.test/retry",
            "method": req.get("method", "GET"),
        }

    def close(self) -> None:
        return None


class AgentJsonRetryTests(unittest.TestCase):
    def test_failed_retry_step_includes_attempt_results(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=https://example.test\n", encoding="utf-8"
            )
            Path("tc_retry.yaml").write_text(
                """config:
  name: Retry case
  base_url: https://example.test

steps:
  - name: Poll status
    retry: 2
    request:
      method: GET
      path: /retry
    check:
      - eq: [status_code, 200]
""",
                encoding="utf-8",
            )

            _RetryHTTPClient.outcomes = [503, 502, 500]
            with patch("drun.runner.runner.HTTPClient", _RetryHTTPClient):
                result = runner.invoke(
                    cli.app,
                    [
                        "r",
                        "tc_retry.yaml",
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
        step = payload["data"]["cases"][0]["steps"][0]
        self.assertEqual(step["status"], "failed")
        self.assertEqual(step["attempt"], 3)
        self.assertEqual(step["attempt_total"], 3)
        self.assertEqual([a["attempt"] for a in step["attempts"]], [1, 2, 3])
        self.assertEqual(
            [a["response"]["status_code"] for a in step["attempts"]],
            [503, 502, 500],
        )


if __name__ == "__main__":
    unittest.main()
