"""Plan first. No paths are created on dry runs, conflicts or repeated installs."""

from .bundle import NAME
from .errors import SkillError
from .manifest import scan
from .planner import plan
from .storage import apply


def manage(
    command,
    target,
    bundle,
    *,
    agent="shared",
    dry_run=False,
    adopt=False,
    repair=False,
    yes=False,
    confirm=None,
):
    state = scan(target, bundle)
    action, changes = plan(command, state, bundle, adopt=adopt, repair=repair)
    changed = action != "unchanged"
    info = state.describe()
    if changed and not dry_run:
        if action == "uninstall":
            if len(target.aliases) > 1 and agent != "shared":
                raise SkillError(11, data=info)
            if not yes and not (confirm and confirm(info, changes)):
                raise SkillError(11, data=info)
        apply(state, bundle, action, changes)
        info = scan(target, bundle).describe()
    return dict(
        **info,
        skill=NAME,
        action=action,
        agent=agent,
        target_version=bundle.version,
        previous_version=state.known_version,
        files=changes,
        dry_run=dry_run,
        changed=changed and not dry_run,
        would_change=changed,
        files_installed=len(changes.get("added", [])) if not dry_run else 0,
        integrity_verified=info["status"] in ("installed", "outdated"),
    )
