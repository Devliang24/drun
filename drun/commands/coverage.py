from __future__ import annotations

from typing import Optional

import typer

from drun.commands.api import catalog, output
from drun.coverage.evidence import design as analyze
from drun.coverage.evidence import load, reports
from drun.utils.errors import LoadError

app = typer.Typer(help="Catalog design and recorded execution coverage.")


@app.command()
def design(path: str = "tcases", json_output: bool = typer.Option(False, "--json")):
    output("coverage.design", json_output, lambda: analyze(catalog(), path))


@app.command()
def gaps(
    path: str = "tcases", run: Optional[str] = None, json_output: bool = typer.Option(False, "--json")
):
    output(
        "coverage.gaps",
        json_output,
        lambda: (
            {k: v["missing"] for k, v in reports(run, None)["metrics"].items()}
            if run
            else analyze(catalog(), path)
        ),
    )


@app.command()
def report(
    run: Optional[str] = None,
    since: Optional[str] = None,
    min_sent: Optional[float] = typer.Option(None, "--min-sent", min=0, max=100),
    json_output: bool = typer.Option(False, "--json"),
):
    failed = False

    def work():
        nonlocal failed
        result = reports(run, since)
        if min_sent is not None:
            if not run:
                raise LoadError("Gate needs --run")
            ratio = result["metrics"]["sent"]["percent"]
            failed = ratio is None or ratio < min_sent
            result["gate"] = "failed" if failed else "passed"
        return result

    output("coverage.report", json_output, work)
    if failed:
        raise typer.Exit(1)


@app.command()
def diff(
    base: str = typer.Option(...),
    head: str = typer.Option(...),
    json_output: bool = typer.Option(False, "--json"),
):
    def work():
        left, right = load(base), load(head)
        return dict(
            same_scope=left["group"] == right["group"],
            base=reports(base, None),
            head=reports(head, None),
            changes={
                k: dict(
                    added=sorted(set(right["hit"].get(k, [])) - set(left["hit"].get(k, []))),
                    lost=sorted(set(left["hit"].get(k, [])) - set(right["hit"].get(k, []))),
                )
                for k in left["hit"].keys() | right["hit"].keys()
            },
        )

    output("coverage.diff", json_output, work)
