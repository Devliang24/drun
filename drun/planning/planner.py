"""Pure preflight. No hooks, transport, or credentials are acquired here."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit
import re

from drun.models.case import Case
from drun.templating.engine import TemplateEngine
from drun.utils.errors import LoadError

Group = tuple[Case, dict[str, str], list[dict[str, Any]]]


def bind(case: Case, params: dict, overrides: dict, render: Callable) -> dict:
    values = dict(overrides)
    for key, value in {**case.config.variables, **params}.items():
        if key not in overrides:
            values[key] = render(value, values)
    return values


def static_render(value: Any, variables: dict, env: dict | None = None) -> Any:
    if isinstance(value, dict):
        return {k: static_render(v, variables, env) for k, v in value.items()}
    if isinstance(value, list):
        return [static_render(v, variables, env) for v in value]
    if not isinstance(value, str) or "$" not in value:
        return value
    if any(name != "ENV" for name in re.findall(r"(\w+)\s*\(", value)):
        return value
    try:
        return TemplateEngine().render_value(value, variables, envmap=env, strict=True)
    except (ValueError, TypeError, LookupError, RuntimeError):
        return value
    except Exception:
        # Template errors from runtime-only values remain visible in the plan.
        return value


def preview_variables(case: Case, params: dict, overrides: dict, env: dict) -> dict:
    return bind(case, params, overrides, lambda v, ctx: static_render(v, ctx, env))


@dataclass
class ExecutionPlan:
    groups: list[Group]
    base: str | None
    overrides: dict
    env: dict
    environment_id: str | None = None

    @property
    def count(self) -> int:
        return sum(len(rows) for _, _, rows in self.groups)

    def instances(self):
        for case, meta, rows in self.groups:
            for index, params in enumerate(rows, 1):
                yield case, meta, index, params

    def validate(self, *, preview: bool = False) -> None:
        from drun.engine.session import Actor
        from drun.planning.dependency import validate_calls
        from pathlib import Path
        try:
            self.actors = {name: Actor.model_validate(data) for name, data in self.env.get("actors", {}).items()}
        except (ValueError, AttributeError) as exc:
            raise LoadError("Invalid actor configuration") from exc
        for case, meta, _ in self.groups:
            for step in case.steps:
                if step.request and step.request.files is not None and step.request.body is not None:
                    raise LoadError(f"Cannot combine request.files and body for {step.name}")
                if step.actor and step.actor not in self.actors and (self.actors or not preview):
                    raise LoadError(f"Unknown actor: {step.actor}")
            if meta.get("file") and Path(meta["file"]).is_file():
                validate_calls(case, Path(meta["file"]))
        self.contract_previews = []
        for case, meta, rows in self.groups:
            for step in case.steps:
                if not step.binding:
                    continue
                from drun.api.binding import preview_path
                from drun.contracts.validation import blocked, inspect_request

                for params in rows:
                    values = preview_variables(case, params, self.overrides, self.env)
                    actor = self.actors.get(step.actor)
                    values.update(actor.variables if actor else {})
                    values.update(static_render(step.variables, values, self.env))
                    values.update(self.overrides)
                    request = static_render(step.request.model_dump(exclude_none=True), values, self.env)
                    request["path"] = preview_path(step, values, self.env)
                    observation = inspect_request(
                        step, request, actor.headers if actor else case.config.headers, True
                    )
                    self.contract_previews.append(
                        dict(
                            file=meta.get("file"),
                            line=step.source_line,
                            api=step.binding.op.id,
                            **observation,
                        )
                    )
                    if preview and blocked(observation):
                        raise LoadError(
                            f"{step.binding.op.id} line {step.source_line} contract violation: {observation['violations']}"
                        )
        ids = [case.config.id for case, _, _ in self.groups if case.config.id]
        if len(ids) != len(set(ids)):
            raise LoadError("Duplicate config.id in selected cases")
        if all(not s.request or (not s.actor and s.request.path.startswith(("http://", "https://")))
               for c, _, _ in self.groups for s in c.steps):
            return
        for case, meta, _, params in self.instances():
            values = preview_variables(case, params, self.overrides, self.env)
            base = static_render(case.config.base_url or self.base, values, self.env)
            for step in case.steps:
                if not step.request:
                    continue
                if not step.actor and step.request.path.startswith(("http://", "https://")):
                    continue
                actor = self.actors.get(step.actor)
                local = {**values, **(actor.variables if actor else {}), **self.overrides}
                local.update(static_render(step.variables, local, self.env))
                local.update(self.overrides)
                path = static_render(step.request.path, local, self.env)
                if step.actor:
                    if not str(path).startswith(("/", "$", "{{")) or str(path).startswith("//") or "\\" in str(path):
                        raise LoadError(f"Actor requires a relative /path for {step.name}")
                    continue
                if str(path).startswith(("http://", "https://", "$", "{{")):
                    continue
                if not base and not preview:
                    raise LoadError(f"base_url is required for relative URLs in {meta.get('file')}: {step.name}")
                if base and "$" not in str(base) and "{{" not in str(base):
                    url = urlsplit(str(base))
                    if url.scheme not in ("http", "https") or not url.hostname:
                        raise LoadError(f"Invalid base_url for {step.name}")
