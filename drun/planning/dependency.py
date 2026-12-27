from __future__ import annotations

from pathlib import Path
from drun.loader.collector import find_project_root, resolve_invoke_path
from drun.loader.yaml_loader import load_yaml_file
from drun.utils.errors import LoadError


def validate_calls(case, file: Path, stack=()) -> None:
    file = file.resolve()
    if file in stack:
        raise LoadError("Invoke cycle: " + " → ".join(p.name for p in (*stack, file)))
    for step in case.steps:
        if not step.invoke:
            continue
        target = resolve_invoke_path(step.invoke, find_project_root(file) or Path.cwd())
        if not target:
            raise LoadError(f"Missing invoke target {step.invoke} in {file.name}")
        cases, _ = load_yaml_file(target)
        names = set(step.invoke_case_names or ([step.invoke_case_name] if step.invoke_case_name else []))
        missing = names - {child.config.name for child in cases}
        if missing:
            raise LoadError(f"Missing invoke selections {sorted(missing)} in {target}")
        for child in cases if names else cases[:1]:
            if not names or child.config.name in names:
                validate_calls(child, target, (*stack, file))


def impact(file: Path, changed: set[Path], recursive: bool, seen=()) -> str | None:
    """Resolve dependencies before applying the caller's directory filter."""
    from drun.loader.hooks import find_hooks
    from drun.loader.parameters import _resolve_csv_path
    from drun.loader.yaml_loader import _parse_yaml_document

    if file in changed:
        return "changed"
    if not changed or file in seen:
        return None
    hook = find_hooks(file)
    if hook and hook.resolve() in changed:
        return "dhook.py"
    _, _, doc = _parse_yaml_document(file)
    if not isinstance(doc, dict):
        return None
    config = doc.get("config")
    if isinstance(config, dict):
        for spec in config.get("parameters") or []:
            csv = spec.get("csv") if isinstance(spec, dict) else None
            name = csv.get("path") if isinstance(csv, dict) else csv
            if isinstance(name, str) and _resolve_csv_path(name, file).resolve() in changed:
                return f"csv: {name}"
    root = find_project_root(file) or Path.cwd()
    for step in doc.get("steps") or doc.get("caseflow") or []:
        name = step.get("invoke") if isinstance(step, dict) else None
        if not isinstance(name, str):
            continue
        target = resolve_invoke_path(name, root)
        if target:
            child = target.resolve()
            if child in changed or (recursive and impact(child, changed, True, (*seen, file))):
                return f"invoke: {name}"
        elif any(p.stem == Path(name).stem and not p.exists() for p in changed):
            return f"deleted: {name}"
    return None
