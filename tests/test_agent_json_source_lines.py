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


class _LargeBodyHTTPClient:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def request(self, req):
        return {
            "status_code": 500,
            "headers": {"content-type": "text/plain"},
            "body": "abcdefghij",
            "elapsed_ms": 1.0,
            "url": "https://example.test/ping",
            "method": req.get("method", "GET"),
        }

    def close(self) -> None:
        return None


class AgentJsonSourceLineTests(unittest.TestCase):
    def test_failed_step_and_check_include_yaml_source_location(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=https://example.test\n", encoding="utf-8"
            )
            Path("tc_status.yaml").write_text(
                """config:
  name: Status check
  base_url: https://example.test

steps:
  - name: Failing status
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
                        "tc_status.yaml",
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
        self.assertEqual(step["source_file"], "tc_status.yaml")
        self.assertEqual(step["source_line"], 6)
        self.assertIsInstance(step["response"]["size_bytes"], int)
        self.assertGreater(step["response"]["size_bytes"], 0)
        check = step["checks"][0]
        self.assertEqual(check["source_file"], "tc_status.yaml")
        self.assertEqual(check["source_line"], 11)
    def test_run_json_respects_max_response_size(self) -> None:
        runner = CliRunner()

        with runner.isolated_filesystem():
            Path("demo.env").write_text(
                "BASE_URL=https://example.test\n", encoding="utf-8"
            )
            Path("tc_large.yaml").write_text(
                """config:
  name: Large body
  base_url: https://example.test

steps:
  - name: Failing status
    request:
      method: GET
      path: /ping
    check:
      - eq: [status_code, 200]
""",
                encoding="utf-8",
            )

            with patch("drun.runner.runner.HTTPClient", _LargeBodyHTTPClient):
                result = runner.invoke(
                    cli.app,
                    [
                        "r",
                        "tc_large.yaml",
                        "-env-file",
                        "demo.env",
                        "-snippet",
                        "off",
                        "--json",
                        "--quiet",
                        "--max-response-size",
                        "5",
                    ],
                )

        self.assertEqual(result.exit_code, 1)
        payload = json.loads(result.stdout)
        response = payload["data"]["cases"][0]["steps"][0]["response"]
        self.assertEqual(response["body"], "abcde")
        self.assertEqual(response["size_bytes"], 10)
        self.assertTrue(response["truncated"])
        self.assertEqual(response["max_response_size"], 5)


if __name__ == "__main__":
    unittest.main()
