"""How a run ended: replied, handed off, or failed to run.

The three are never merged. A hand-off can be the right behaviour; a failure is the run breaking, not the agent
deciding. Which is which depends on the agent, so the rules are configuration:

    outcomes:
      - when: {path: output.outcome, equals: escalated}
        outcome: handed_off
        reason: {path: output.reason}
      - when: {step: escalate}
        outcome: handed_off
      - when: {path: output.error, exists: true}
        outcome: failed

Rules are tried in order; the first that matches decides. Without a match (or without rules): a run with an error
or with no output failed, anything else replied.

A condition takes one of: `path` with `equals` / `in` / `contains` / `matches` / `exists`; `step` (a step of that
name ran); `step_error` (a step of that name ended in error); `error: true` (the run itself errored).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .jsonutil import resolve_path, text_of
from .model import Trace

KINDS = ("replied", "handed_off", "failed")


@dataclass
class Outcome:
    kind: str                    # replied | handed_off | failed
    reason: str | None = None
    rule: str | None = None      # which rule decided, for the report

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "reason": self.reason, "rule": self.rule}

    def label(self) -> str:
        return self.kind.replace("_", " ") + (f" ({self.reason})" if self.reason else "")


def _matches(cond: dict[str, Any], trace: Trace, view: dict[str, Any]) -> bool:
    if "error" in cond:
        return bool(trace.error) == bool(cond["error"])
    if "step" in cond:
        return any(s.name == cond["step"] for s in trace.steps)
    if "step_error" in cond:
        return any(s.name == cond["step_error"] and s.status == "error" for s in trace.steps)
    if "path" in cond:
        found, value = resolve_path(view, str(cond["path"]))
        if "exists" in cond:
            return (found and value not in (None, "", [], {})) == bool(cond["exists"])
        if not found:
            return False
        if "equals" in cond:
            return value == cond["equals"] or str(value) == str(cond["equals"])
        if "in" in cond:
            return value in cond["in"] or str(value) in [str(x) for x in cond["in"]]
        if "contains" in cond:
            return str(cond["contains"]).lower() in text_of(value).lower()
        if "matches" in cond:
            return re.search(str(cond["matches"]), text_of(value)) is not None
        return value not in (None, "", [], {}, False)
    return False


def outcome_of(trace: Trace, rules: list[dict[str, Any]] | None = None) -> Outcome:
    view = {"input": trace.input, "output": trace.output, "metadata": trace.metadata, "error": trace.error}
    for n, rule in enumerate(rules or [], start=1):
        cond = rule.get("when") or {}
        conds = cond if isinstance(cond, list) else [cond]
        if all(_matches(c, trace, view) for c in conds):
            kind = str(rule.get("outcome"))
            if kind not in KINDS:
                raise ValueError(f"outcomes rule {n}: `outcome` must be one of {', '.join(KINDS)}")
            reason = rule.get("reason")
            if isinstance(reason, dict) and "path" in reason:
                found, value = resolve_path(view, str(reason["path"]))
                reason = str(value) if found and value is not None else None
            return Outcome(kind, str(reason) if reason else None, f"rule {n}")
    if trace.error:
        return Outcome("failed", trace.error, "default: the run errored")
    if trace.output in (None, "", [], {}):
        return Outcome("failed", "no output", "default: no output")
    return Outcome("replied", None, "default")
