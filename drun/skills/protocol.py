"""The skill protocol is independent of test and asset envelopes."""

from .errors import MESSAGES

SCHEMA = "drun.skill.v1"
COMMANDS = ["install", "update", "uninstall", "list", "doctor"]
TYPES = [
    "invalid_argument",
    "unsupported_agent",
    "resource_unavailable",
    "unsafe_path",
    "local_modification",
    "ownership_conflict",
    "permission_denied",
    "version_conflict",
    "integrity_failure",
    "target_busy",
    "recovery_required",
    "confirmation_required",
    "unmanaged_installation",
    "execution_error",
]


def failure(number, message, data=None):
    return {
        "type": TYPES[number],
        "code": f"DRUN-SKILL-{number:03d}",
        "message": message,
        "files": (data or {}).get("modified") or (data or {}).get("missing", []),
        "hint": "Review drun skill update --dry-run." if number == 4 else MESSAGES.get(number, message),
    }


def envelope(command, data=None, error=None):
    return {
        "schema_version": SCHEMA,
        "command": "skill." + command if command in COMMANDS else "skill",
        "ok": error is None,
        "data": data,
        "error": error,
    }


def schema():
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema_version", "command", "ok", "data", "error"],
        "properties": {
            "schema_version": {"const": SCHEMA},
            "command": {"enum": ["skill"] + ["skill." + c for c in COMMANDS]},
            "ok": {"type": "boolean"},
            "data": {"type": ["object", "null"]},
            "error": {
                "type": ["object", "null"],
                "required": ["type", "code", "message", "hint", "files"],
                "properties": {
                    "type": {"enum": TYPES},
                    "code": {"pattern": "^DRUN-SKILL-[0-9]{3}$", "type": "string"},
                    "message": {"type": "string"},
                    "hint": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "if": {"properties": {"ok": {"const": True}}},
        "then": {"properties": {"error": {"type": "null"}, "data": {"type": "object"}}},
        "else": {"properties": {"error": {"type": "object"}}},
    }
