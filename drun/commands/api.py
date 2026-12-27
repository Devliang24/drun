from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
import yaml

from drun.api.catalog import CATALOG, Catalog, root_for
from drun.api.storage import atomic
from drun.utils.errors import LoadError

app = typer.Typer(help="Offline API catalog, references and changes.")


def output(command, as_json, work):
    try:
        result = work()
        value = dict(
            schema_version="drun.assets.v1",
            command=command,
            ok=True,
            data=result,
            error=None,
        )
    except (LoadError, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        message = (
            str(exc)
            if isinstance(exc, LoadError)
            else f"Invalid asset input ({type(exc).__name__})"
        )
        value = dict(
            schema_version="drun.assets.v1",
            command=command,
            ok=False,
            data=None,
            error={"message": message},
        )
    typer.echo(
        json.dumps(
            value if as_json else value["data"] if value["ok"] else value["error"],
            indent=2,
            ensure_ascii=False,
        )
    )
    if not value["ok"]:
        raise typer.Exit(2)


def catalog():
    return Catalog(root_for(Path.cwd()))


def details(op):
    # Map keys are user data, even when they coincide with schema annotations.
    named_maps = {
        "responses",
        "properties",
        "patternProperties",
        "dependentSchemas",
        "definitions",
        "$defs",
        "headers",
        "default_headers",
        "query",
        "header",
        "path",
        "cookie",
        "formData",
    }

    def clean(value, named=False):
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {
                key: clean(v, not named and key in named_maps)
                for key, v in value.items()
                if named or key not in ("example", "examples", "default", "description")
            }
        return value

    return dict(
        **op.summary(), definition=clean(op.definition), **{"$defs": clean(op.refs)}
    )


@app.command("list")
def list_apis(json_output: bool = typer.Option(False, "--json")):
    output(
        "api.list",
        json_output,
        lambda: [a.summary() for a in catalog().operations.values()],
    )


@app.command()
def show(api: str, json_output: bool = typer.Option(False, "--json")):
    output("api.show", json_output, lambda: details(catalog().get(api)))


@app.command()
def check(json_output: bool = typer.Option(False, "--json")):
    output("api.check", json_output, lambda: {"operations": len(catalog().operations)})


def sync_catalog(spec, namespace, apply):
    from drun.api.catalog import local, parse

    root = root_for(Path.cwd())
    target = local(root, CATALOG)
    original = target.read_bytes() if target.exists() else None
    config = (
        parse(original, target)
        if original is not None
        else {"version": 1, "sources": []}
    )
    if spec:
        rel = local(root, Path(spec).resolve()).relative_to(root).as_posix()
        source = dict(namespace=namespace or Path(rel).stem, type="openapi", path=rel)
        if source not in config["sources"]:
            config["sources"].append(source)
    cat = Catalog(root, config)
    if not cat.operations:
        raise LoadError("Empty API catalog")
    lock = local(root, "apis/catalog.lock.json")
    old = parse(lock.read_bytes(), lock) if lock.exists() else {}
    current = {a.id: a.fingerprint for a in cat.operations.values()}
    diff = {
        k: sorted(v)
        for k, v in dict(
            added=current.keys() - old.keys(),
            removed=old.keys() - current.keys(),
            changed={
                key for key in old.keys() & current.keys() if old[key] != current[key]
            },
        ).items()
    }
    if apply:
        if diff["removed"]:
            raise LoadError("Review removed APIs before updating catalog.lock.json")
        if spec and (not original or parse(original, target) != config):
            if original != (target.read_bytes() if target.exists() else None):
                raise LoadError("Concurrent catalog edit")
            atomic(target, yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
        if current != old:
            atomic(lock, json.dumps(current, sort_keys=True, indent=2) + "\n")
    return dict(**diff, applied=apply, total=len(current))


@app.command("import")
def register(
    spec: str,
    namespace: Optional[str] = None,
    apply: bool = False,
    json_output: bool = typer.Option(False, "--json"),
):
    output("api.import", json_output, lambda: sync_catalog(spec, namespace, apply))


@app.command()
def sync(apply: bool = False, json_output: bool = typer.Option(False, "--json")):
    output("api.sync", json_output, lambda: sync_catalog(None, None, apply))


@app.command()
def scaffold(api: str, json_output: bool = typer.Option(False, "--json")):
    """Print YAML only. Never overwrite an existing case."""
    try:
        op = catalog().get(api)
    except LoadError as e:
        if json_output:

            def fail():
                raise LoadError(message)

            message = str(e)
            return output("api.scaffold", True, fail)
        raise typer.BadParameter(str(e))
    request = {"api": op.id}
    for where, field in [
        ("path", "path_params"),
        ("query", "params"),
        ("header", "headers"),
    ]:
        for key, p in op.definition["parameters"].get(where, {}).items():
            if where == "path" or p.get("required"):
                request.setdefault(field, {})[key] = "$" + key.replace("-", "_")
    if op.definition["requestBody"].get("required"):
        request["body"] = "$body"
    success = next(
        (
            int(s)
            for s in op.definition["responses"]
            if s.startswith("2") and s.isdigit()
        ),
        200,
    )
    text = yaml.safe_dump(
        dict(
            config=dict(name=api, base_url="${ENV(BASE_URL)}"),
            steps=[
                dict(
                    name=api,
                    request=request,
                    check=[dict(eq=["status_code", success])],
                )
            ],
        ),
        sort_keys=False,
    )
    if json_output:
        output("api.scaffold", True, lambda: dict(yaml=text))
    else:
        typer.echo(text)


@app.command()
def refs(
    api: str, path: str = "tcases", json_output: bool = typer.Option(False, "--json")
):
    def references():
        from drun.loader.collector import discover
        from drun.loader.yaml_loader import load_yaml_file

        op = catalog().get(api)
        return [
            dict(file=str(f), case=c.config.name, line=s.source_line)
            for f in discover([path])
            for c in load_yaml_file(f)[0]
            for s in c.steps
            if s.binding and s.binding.op.id == op.id
        ]

    output("api.refs", json_output, references)


@app.command()
def diff(
    base: Optional[Path] = None,
    head: Optional[Path] = None,
    base_ref: Optional[str] = None,
    json_output: bool = typer.Option(False, "--json"),
):
    from drun.contracts.diff import baseline, compare, standalone

    def work():
        if base and head and not base_ref:
            return compare(standalone(base), standalone(head))
        if base or head:
            raise LoadError("Choose --base and --head, or --base-ref")
        current = catalog()
        return compare(baseline(current.root, base_ref or "HEAD"), current)

    output("api.diff", json_output, work)


@app.command()
def impact(
    path: str = "tcases",
    base_ref: str = "HEAD",
    json_output: bool = typer.Option(False, "--json"),
):
    from drun.planning.impact import analyze

    output("api.impact", json_output, lambda: analyze(path, base_ref))
