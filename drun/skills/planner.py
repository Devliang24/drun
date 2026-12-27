"""Three-way comparison of baseline, current files and desired resources."""

from .errors import SkillError


def differences(state, desired):
    current, owned = state.hashes, state.owned
    added = desired.keys() - owned.keys()
    conflicts = (added & current.keys()) | (desired.keys() & set(state.dirs))
    if conflicts or "references" in current:
        raise SkillError(5, data=state.describe())
    common = desired.keys() & owned.keys()
    return {
        "added": sorted(added),
        "updated": sorted(n for n in common if desired[n] != current.get(n)),
        "removed": sorted(owned.keys() - desired.keys()),
        "unchanged": sorted(n for n in common if desired[n] == current.get(n)),
    }


def plan(command, state, bundle, *, adopt, repair):
    if state.problem or state.modified:
        raise SkillError(state.problem or 4, data=state.describe())
    if state.status == "newer":
        raise SkillError(7)
    if state.missing and not repair:
        raise SkillError(8, data=state.describe())
    if command == "install":
        if state.status == "unmanaged" and adopt and state.known_version and state.dirs == ["references"]:
            return "adopt", {}
        if state.status == "not_installed" and not adopt:
            return "install", differences(state, bundle.hashes)
        if state.status == "outdated":
            raise SkillError(7)
    if not state.record:
        raise SkillError(12)
    if command == "uninstall":
        return "uninstall", differences(state, {})
    if command == "update":
        from .manifest import version

        if version(state.known_version) > version(bundle.version):
            raise SkillError(7)
        if state.status != "installed":
            return "update", differences(state, bundle.hashes)
    return "unchanged", {}
