"""Replay: send an original's input to a target and keep what the target did as the candidate.

This is a system replay. The whole agent runs again, with its real model and its real tools on the target's
environment. It is not a recording played back, so the candidate can differ for reasons other than the build:
the data behind a tool may have changed since the original ran. `compare` reports that separately.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .model import Step, Trace
from .sources import StepRules, TraceSource, parse_any
from .store import Store, now_iso
from .targets import Target, TargetResult


def _from_source(source: TraceSource, trace_id: str, wait_s: float, sleep: Callable[[float], None]) -> tuple[Trace | None, str | None]:
    """A trace store receives a run's steps a little after the run ends: ask until it has them or the wait is over."""
    deadline = time.monotonic() + wait_s
    last = "not found"
    while True:
        try:
            trace = source.fetch(trace_id)
            if trace.steps or time.monotonic() >= deadline:
                return trace, None
            last = "the trace has no steps yet"
        except LookupError as exc:
            last = str(exc)
        if time.monotonic() >= deadline:
            return None, last
        sleep(min(2.0, max(0.1, wait_s / 10)))


def candidate_of(original: Trace, result: TargetResult, *, run_id: str, rules: StepRules, source: TraceSource | None = None,
                 trace_config: dict[str, Any] | None = None, sleep: Callable[[float], None] = time.sleep) -> Trace:
    """The candidate trace from a target's answer. What could not be read is said in `metadata.steps`."""
    cfg = trace_config or {}
    candidate: Trace | None = None
    note = "recorded"
    if result.error:
        candidate = Trace(id=f"{run_id}:{original.id}", input=original.input, error=result.error,
                          steps=[Step(id="target", kind="other", name="target", status="error", error=result.error)])
        note = "the target failed before returning a trace"
    elif result.trace is not None:
        parsed = parse_any(result.trace)
        candidate = parsed[0] if parsed else None
    elif result.trace_id and source is not None and cfg.get("from", "source") == "source":
        candidate, why = _from_source(source, result.trace_id, float(cfg.get("wait_s", 30)), sleep)
        if candidate is None:
            note = f"not read: trace {result.trace_id} was not in the source ({why})"
    elif result.trace_id:
        note = f"not read: the target named trace {result.trace_id} but no trace source is configured"
    else:
        note = "not recorded: the target returned an answer only"
    if candidate is None:
        candidate = Trace(id=result.trace_id or f"{run_id}:{original.id}", input=original.input, output=result.output)
    if candidate.output is None and result.output is not None:
        candidate.output = result.output
    if candidate.input is None:
        candidate.input = original.input
    candidate.replay_of = original.id
    candidate.source = "replay"
    candidate.started = candidate.started or now_iso()
    candidate.metadata = {**candidate.metadata, "steps": note, "run": run_id, "target_duration_s": result.duration_s}
    return rules.apply(candidate)


def replay(originals: list[Trace], target: Target, store: Store, *, role: str = "candidate", build: dict[str, Any] | None = None,
           rules: StepRules | None = None, source: TraceSource | None = None, parallel: int = 1,
           on_done: Callable[[Trace, Trace], None] | None = None) -> str:
    """Replay each original against the target. Returns the run id; the candidates are in the store."""
    rules = rules or StepRules()
    run_id = store.new_run(target=target.name, role=role, build=build or {}, environment=target.environment)

    def one(original: Trace) -> tuple[Trace, Trace]:
        result = target.run(original.input, {"trace_id": original.id, "run_id": run_id})
        candidate = candidate_of(original, result, run_id=run_id, rules=rules, source=source,
                                 trace_config=target.config.get("trace"))
        store.save_candidate(run_id, original.id, candidate)
        if on_done:
            on_done(original, candidate)
        return original, candidate

    if parallel > 1:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            done = list(pool.map(one, originals))
    else:
        done = [one(o) for o in originals]
    manifest = store.run(run_id)
    manifest["finished"] = now_iso()
    manifest["traces"] = [o.id for o, _ in done]
    store.write_run(run_id, manifest)
    return run_id
