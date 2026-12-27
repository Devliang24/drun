from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from tests.cli_runner import CliRunner

import drun.cli as cli
from tests.test_quick_check import _FakeHTTPClient


class AgentJsonQuickCommandTests(unittest.TestCase):
    def test_quick_json_outputs_agent_envelope_with_response_shape(self) -> None:
        runner = CliRunner()

        with patch("drun.engine.http.HTTPClient", _FakeHTTPClient):
            result = runner.invoke(
                cli.app,
                ["q", "https://example.test/ping", "--json"],
            )

        self.assertEqual(result.exit_code, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "quick")
        self.assertEqual(payload["outcome"], "passed")
        self.assertIsNone(payload["error"])
        data = payload["data"]
        self.assertEqual(data["status_code"], 200)
        self.assertEqual(data["headers"], {"content-type": "application/json"})
        self.assertEqual(data["body"], {"ok": True})
        self.assertEqual(data["elapsed_ms"], 1.0)
        self.assertIsInstance(data["size_bytes"], int)
        self.assertGreater(data["size_bytes"], 0)
        self.assertNotIn("Status:", result.stdout)
        self.assertNotIn("Body:", result.stdout)

    def test_quick_json_outputs_error_envelope_for_invalid_url(self) -> None:
        runner = CliRunner()

        result = runner.invoke(cli.app, ["q", "/relative/path", "--json"])

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "quick")
        self.assertEqual(payload["outcome"], "error")
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["error"]["type"], "argument_error")
        self.assertIn("url must start", payload["error"]["message"])
        self.assertNotIn("[ERROR]", result.stdout)

    def test_quick_json_outputs_error_envelope_for_invalid_header(self) -> None:
        runner = CliRunner()

        result = runner.invoke(
            cli.app,
            ["q", "https://example.test/ping", "-H", "broken", "--json"],
        )

        self.assertEqual(result.exit_code, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["command"], "quick")
        self.assertEqual(payload["error"]["type"], "argument_error")
        self.assertIn("Invalid header", payload["error"]["message"])


if __name__ == "__main__":
    unittest.main()
