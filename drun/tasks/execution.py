from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import copy
from functools import lru_cache
from pathlib import Path
import sys
import threading
import time

from drun.loader.hooks import get_functions_for, find_hooks
from drun.planning.planner import ExecutionPlan, bind
from drun.tasks.history import Journal, identity, independent
from drun.templating.engine import TemplateEngine
from drun.utils.errors import LoadError


class RateLimit:
    def __init__(self, rate):
        self.period = 1 / rate
        self.lock = threading.Lock()
        self.next = 0.

    def __call__(self):
        with self.lock:
            time.sleep(max(0., self.next - time.monotonic()))
            self.next = time.monotonic() + self.period


def execute(plan: ExecutionPlan, runner, *, failfast: bool, path: str, hooks=get_functions_for,
            record=False, resume=None, rerun=None, instance=None, workers=1, rate=0., actor_rate=0., progress=False):
    rows = list(plan.instances())
    if resume and rerun:
        raise LoadError("Choose --resume or --rerun")
    if workers > 1 and (failfast or not independent(rows)):
        raise LoadError("Workers require independent read-only cases without failfast")
    if resume or rerun or workers > 1:
        if any(find_hooks(Path(m.get("file", path)).resolve().parent) for _, m, _ in plan.groups):
            raise LoadError("Review custom hooks before parallel execution or replay")
    journal = Journal(plan, rows, resume=resume, rerun=rerun, instance=instance) if record or resume or rerun else None
    if journal:
        rows = journal.rows
        runner = copy(runner)
        runner.recorded = True
        runner.replaying = bool(resume or rerun)
        if runner.replaying:
            runner.failfast = True
        print(f"run_id={journal.run_id}", file=sys.stderr)
    if rate or actor_rate:
        import math
        if not all(math.isfinite(x) and x >= 0 for x in (rate, actor_rate)):
            raise LoadError("Rates must be finite non-negative numbers")
        global_limit = RateLimit(rate) if rate else None
        actors = {name: RateLimit(actor_rate) for name in [None, *getattr(plan, "actors", {})]} if actor_rate else {}

        def gate(actor=None):
            local = actors.get(actor)
            if local and global_limit:
                with local.lock:
                    time.sleep(max(0., local.next - time.monotonic()))
                    global_limit()
                    local.next = time.monotonic() + local.period
            elif local or global_limit:
                (local or global_limit)()

        runner.before_request = gate

    @lru_cache(maxsize=None)
    def functions(source):
        return hooks(Path(source).resolve())

    def run(row):
        case, meta, index, params = row
        source = meta.get("file", path)
        funcs = {} if resume or rerun else functions(source)
        # Pure cases need no copy when their base URL is already resolved.
        current = case.model_copy(deep=True) if funcs else case
        base = current.config.base_url or plan.base
        if base and ("$" in base or "{{" in base):
            engine = TemplateEngine()
            values = bind(case, params, plan.overrides,
                          lambda v, ctx: engine.render_value(v, ctx, funcs, envmap=plan.env))
            base = engine.render_value(base, values, funcs, envmap=plan.env, strict=True)
        if base != current.config.base_url:
            config = current.config.model_copy(update={"base_url": base})
            current = current.model_copy(update={"config": config})
        if journal:
            journal.mark(row)
        worker = copy(runner) if workers > 1 or journal else runner
        if journal:
            def checkpoint(owner, steps):
                if owner is current:
                    journal.checkpoint(row, steps)
            worker.on_steps = checkpoint
        result = worker.run_case(current, global_vars=plan.overrides, params=params,
                                 funcs=funcs, envmap=dict(plan.env) if workers > 1 or journal else plan.env, source=source)
        result.case_id = case.config.id or f"{source}:{result.name}"
        result.instance_id = identity(row)
        if journal:
            journal.mark(row, result)
        return result

    results = []
    from contextvars import copy_context

    ctx = copy_context()
    pool = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for result in pool.map(lambda row: ctx.copy().run(run, row), rows) if pool else map(run, rows):
            results.append(result)
            if progress:
                print(f"{len(results)}/{len(rows)} {result.status}", file=sys.stderr)
            if failfast and result.status == "failed":
                break
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    return results, journal
