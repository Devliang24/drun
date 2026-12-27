"""Stable, content-free diagnostics (never print a file body or an exception)."""

MESSAGES = {
    1: "Unsupported agent or scope. Check drun skill --help.",
    2: "Invalid built-in skill. Reinstall this version of Drun.",
    3: "Unsafe path. Choose an existing root and remove links from the target path.",
    4: "Local edits detected. Save your edits separately and restore the originals first.",
    5: "Ownership conflict. Check the installation record and local files.",
    6: "Permission denied. Check access to the target and .drun/skills.",
    7: "Version conflict. Upgrade Drun or run drun skill update for an older skill.",
    8: "Integrity check failed. For missing documents use drun skill update --repair.",
    9: "Target is busy or changed during planning. Retry after the other writer exits.",
    10: "Interrupted transaction. Inspect the journal and backup under .drun/skills before restoring.",
    11: "Confirmation required. Review --dry-run, then specify --yes. Use --agent shared for shared paths.",
    12: "Unknown installation. Run drun skill install or explicitly adopt a verified copy with --adopt.",
}


class SkillError(Exception):
    def __init__(self, number, *, data=None, message=None, exit_code=None):
        self.number = number
        self.code = f"DRUN-SKILL-{number:03d}"
        self.exit_code = exit_code or (2 if number in (1, 2) else 1)
        self.data = data
        super().__init__(message or MESSAGES[number])
