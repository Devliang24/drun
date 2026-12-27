from __future__ import annotations

import json
from typing import Any, Dict

import typer


AGENT_SCHEMA_VERSION = "drun.agent.v1"


def _agent_envelope_schema() -> Dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "drun agent envelope",
        "type": "object",
        "required": ["schema_version", "ok", "command", "outcome", "data", "error"],
        "properties": {
            "schema_version": {"const": AGENT_SCHEMA_VERSION},
            "ok": {"type": "boolean"},
            "command": {
                "type": "string",
                "enum": ["run", "check", "quick", "schema"],
            },
            "outcome": {
                "type": "string",
                "enum": ["passed", "failed", "error"],
            },
            "data": {"type": ["object", "null"]},
            "error": {
                "anyOf": [
                    {"type": "null"},
                    {
                        "type": "object",
                        "required": ["type", "message"],
                        "properties": {
                            "type": {"type": "string"},
                            "code": {"type": ["string", "null"]},
                            "message": {"type": "string"},
                            "file": {"type": ["string", "null"]},
                            "line": {"type": ["integer", "null"]},
                            "path": {"type": ["string", "null"]},
                            "hint": {"type": ["string", "null"]},
                            "source_line": {"type": ["string", "null"]},
                        },
                        "additionalProperties": True,
                    },
                ]
            },
        },
        "allOf": [
            {"if": {"properties": {"ok": {"const": False}}},
             "then": {"properties": {"outcome": {"const": "error"}, "data": {"type": "null"},
                                     "error": {"type": "object"}}},
             "else": {"properties": {"error": {"type": "null"}, "data": {"type": "object"},
                                     "outcome": {"enum": ["passed", "failed"]}}}},
            *[{"if": {"properties": {"command": {"const": command}, "ok": {"const": True}}},
               "then": {"properties": {"data": schema}}} for command, schema in _commands().items()],
        ],
        "additionalProperties": True,
    }


def _commands():
    return {
        "check": {"required": ["ok", "failed", "errors"],
                  "properties": {"ok": {"type": "integer"}, "failed": {"type": "integer"},
                                 "errors": {"type": "array"}}},
        "run": {"oneOf": [
            {"required": ["plan", "cases"],
             "properties": {"plan": {"type": "object", "required": ["target", "case_instances_count"]},
                            "cases": {"type": "array", "items": {"type": "object", "required": ["name"]}},
                            "summary": {"type": "object", "required": ["total", "failed"]}}},
            {"required": ["case_id", "step_id", "checks"], "properties": {"checks": {"type": "array"}}}]},
        "quick": {"required": ["status_code"], "properties": {"status_code": {"type": "integer"}}},
        "schema": {"required": ["commands", "schemas"]},
    }


def _step_result_schema() -> Dict[str, Any]:
    return {
        "type": "object",
        "required": ["name", "status"],
        "properties": {
            "step_id": {"type": ["string", "null"]},
            "actor": {"type": ["string", "null"]},
            "category": {"type": ["string", "null"]},
            "name": {"type": "string"},
            "status": {"type": "string", "enum": ["passed", "failed", "skipped"]},
            "source_file": {"type": ["string", "null"]},
            "source_line": {"type": ["integer", "null"]},
            "attempt": {"type": ["integer", "null"]},
            "attempt_total": {"type": ["integer", "null"]},
            "request": {"type": "object"},
            "response": {"type": "object"},
            "checks": {"type": "array"},
            "extracts": {"type": "object"},
            "error": {"type": ["string", "null"]},
            "contract": {"type": ["object", "null"]},
            "sub_steps": {"type": "array"},
            "attempts": {"type": "array"},
        },
        "additionalProperties": True,
    }


def build_schema_payload() -> Dict[str, Any]:
    from drun.skills import protocol
    return {
        "schema_version": AGENT_SCHEMA_VERSION,
        "ok": True,
        "command": "schema",
        "outcome": "passed",
        "data": {
            "commands": {
                "run": {
                    "description": "drun r --json envelope. Defaults to failures-only; pass --all for all cases.",
                    "flags": [
                        "--json",
                        "--quiet",
                        "--all",
                        "--max-response-size",
                        "--changed",
                        "--changed-recursive",
                        "--record",
                        "--progress",
                        "--resume",
                        "--rerun",
                        "--instance",
                        "--summary-only",
                        "--workers",
                        "--rate",
                        "--impacted",
                        "--base-ref",
                        "--contract",
                    ],
                },
                "api": {
                    "commands": [
                        "list",
                        "show",
                        "check",
                        "import",
                        "sync",
                        "refs",
                        "scaffold",
                        "diff",
                        "impact",
                    ],
                    "schema_version": "drun.assets.v1",
                    "flags": ["--json", "--apply", "--base-ref"],
                },
                "skill": {
                    "commands": protocol.COMMANDS,
                    "schema_version": protocol.SCHEMA,
                    "flags": ["--agent", "--scope", "--project-root", "--dry-run", "--json",
                              "--yes", "--adopt", "--repair", "--strict"],
                },
                "coverage": {
                    "commands": ["design", "report", "diff", "gaps"],
                    "schema_version": "drun.assets.v1",
                    "flags": ["--json", "--run", "--since", "--min-sent"],
                },
                "history": {
                    "description": "Local run receipts. --handoff returns drun.handoff.v1 for a run lineage.",
                    "flags": ["--handoff", "--instance", "--diff", "--older-than", "--delete"],
                },
                "dry_run": {
                    "description": "drun r -dry-run --json envelope with static execution preview.",
                    "flags": ["-dry-run", "--json", "--quiet"],
                },
                "check": {
                    "description": "drun c --json diagnostics envelope.",
                    "flags": ["--json", "--quiet"],
                },
                "quick": {
                    "description": "drun q --json response envelope.",
                    "flags": ["--json"],
                },
            },
            "schemas": {
                "skill_envelope": protocol.schema(),
                "assets_envelope": {
                    "type": "object",
                    "required": ["schema_version", "command", "ok", "data", "error"],
                    "properties": {
                        "schema_version": {"const": "drun.assets.v1"},
                        "command": {"type": "string"},
                        "ok": {"type": "boolean"},
                        "data": {"type": ["object", "array", "null"]},
                        "error": {"type": ["object", "null"]},
                    },
                },
                "agent_envelope": _agent_envelope_schema(),
                "step_result": _step_result_schema(),
                "handoff": {
                    "type": "object",
                    "required": [
                        "schema_version",
                        "run_id",
                        "root_run_id",
                        "lineage",
                        "plan_id",
                        "execution",
                        "outcome",
                        "summary",
                        "next_actions",
                        "evidence",
                    ],
                    "properties": {
                        "schema_version": {"const": "drun.handoff.v1"},
                        "execution": {"enum": ["finished", "incomplete"]},
                        "outcome": {"enum": ["passed", "failed", "review"]},
                        "next_actions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["instance", "run_id", "action"],
                                "properties": {
                                    "action": {"enum": ["check_receipt", "review", "rerun", "resume"]}
                                },
                            },
                        },
                    },
                },
                "command_data": _commands(),
            },
        },
        "error": None,
    }


def run_schema(*, json_output: bool = False) -> None:
    payload = build_schema_payload()
    if json_output:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    typer.echo("drun agent schema")
    typer.echo(f"schema_version: {AGENT_SCHEMA_VERSION}")
    typer.echo("Use `drun schema --json` for machine-readable schemas.")
