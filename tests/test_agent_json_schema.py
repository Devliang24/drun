from __future__ import annotations

import json
import unittest

from tests.cli_runner import CliRunner

import drun.cli as cli


class AgentJsonSchemaTests(unittest.TestCase):
    def test_schema_json_outputs_agent_schema_envelope(self) -> None:
        runner = CliRunner()

        result = runner.invoke(cli.app, ["schema", "--json"])

        self.assertEqual(result.exit_code, 0)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema_version"], "drun.agent.v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["command"], "schema")
        self.assertEqual(payload["outcome"], "passed")
        self.assertIsNone(payload["error"])
        envelope_schema = payload["data"]["schemas"]["agent_envelope"]
        self.assertEqual(envelope_schema["type"], "object")
        self.assertIn("schema_version", envelope_schema["required"])
        self.assertIn("ok", envelope_schema["required"])
        self.assertIn("command", envelope_schema["required"])
        self.assertIn("outcome", envelope_schema["required"])
        self.assertIn("data", envelope_schema["required"])
        self.assertIn("error", envelope_schema["required"])
        self.assertIn("run", payload["data"]["commands"])
        self.assertIn("check", payload["data"]["commands"])
        self.assertIn("quick", payload["data"]["commands"])
        self.assertIn("dry_run", payload["data"]["commands"])


if __name__ == "__main__":
    unittest.main()
