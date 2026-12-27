"""Plan first. No paths are created on dry runs, conflicts or repeated installs."""
from .bundle import NAME
from .errors import SkillError
from .manifest import scan
from .storage import apply


def plan_install(state, adopt):
    if state.status == "installed":
        return "unchanged"
    if state.status == "not_installed":
        if adopt:
            raise SkillError(12)
        return "install"
    if state.status == "unmanaged":
        if adopt and state.known_version and state.dirs == ["references"]:
            return "adopt"
        raise SkillError(12)
    raise SkillError(7)


def manage(command, target, bundle, *, agent="shared", dry_run=False, adopt=False):
    state = scan(target, bundle)
    info = state.describe()
    if state.problem or state.modified or state.missing:
        raise SkillError(state.problem or (4 if state.modified else 8), data=info)
    action = plan_install(state, adopt)
    changed = action != "unchanged"
    if changed and not dry_run:
        apply(state, bundle, action)
        info = scan(target, bundle).describe()
    return dict(**info, skill=NAME, action=action, agent=agent, target_version=bundle.version,
                dry_run=dry_run, changed=changed and not dry_run, would_change=changed,
                files_installed=len(bundle.documents) if action == "install" and not dry_run else 0,
                integrity_verified=info["status"] in ("installed", "outdated"))
