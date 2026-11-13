"""Checks: the deterministic criteria a person can approve.

Each check reads one trace and answers pass, fail or not evaluated. "Not evaluated" is a result: a check that needs
the steps cannot say anything about a candidate whose steps were not recorded, and says so.

    outcome_is          {value: replied | handed_off | failed, reason?: text}
    tool_called         {tool, before?: tool, after?: tool, args?: {name: value}}     tool names accept * and ?
    tool_not_called     {tool}
    max_tool_calls      {max, tool?}
    no_error            {}                         no step ended in error and the run did not fail
    contains            {value, ignore_case?: true}      on the answer text
    not_contains        {value}
    regex               {pattern}                        on the answer text
    retrieved_contains  {value, tool?: name}             in what a retrieval step (or the named tool) returned
    judge               {command: [...]}                 an external judge; counted apart, never proves a fix

`judge` exists because some criteria cannot be written as a rule. Its result is marked `judged`, shown separately,
and can never raise a claim to Fixed.
"""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
from dataclasses import dataclass
from typing import Any, Callable

from .jsonutil import as_value, stable_dumps, text_of
from .model import Step, Trace
from .outcomes import Outcome

PASS, FAIL, NOT_EVALUATED = "pass", "fail", "not_evaluated"


@dataclass
class CheckResult:
    status: str
    detail: str = ""
    judged: bool = False

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"status": self.status, "detail": self.detail}
        if self.judged:
            d["judged"] = True
        return d


@dataclass
class View:
    """What a check may read: the trace, how it ended, and its calls in execution order."""

    trace: Trace
    outcome: Outcome

    @property
    def calls(self) -> list[Step]:
        return [s for s in self.trace.steps if s.kind in ("tool", "retrieval")]

    @property
    def has_steps(self) -> bool:
        return any(s.kind != "other" for s in self.trace.steps)

    @property
    def answer(self) -> str:
        return text_of(self.trace.output)


def _named(calls: list[Step], pattern: str) -> list[Step]:
    return [s for s in calls if fnmatch.fnmatchcase(s.name, pattern)]


def _args_match(step: Step, wanted: dict[str, Any]) -> bool:
    args = as_value(step.input)
    if not isinstance(args, dict):
        return False
    for key, value in wanted.items():
        if key not in args:
            return False
        got = args[key]
        if isinstance(value, str) and isinstance(got, str):
            if not fnmatch.fnmatchcase(got.lower(), value.lower()):
                return False
        elif stable_dumps(got) != stable_dumps(value):
            return False
    return True


def _needs_steps(fn: Callable[[View, dict[str, Any]], CheckResult]) -> Callable[[View, dict[str, Any]], CheckResult]:
    def wrapped(view: View, p: dict[str, Any]) -> CheckResult:
        if not view.has_steps:
            return CheckResult(NOT_EVALUATED, "the steps of this run were not recorded")
        return fn(view, p)
    return wrapped


def outcome_is(view: View, p: dict[str, Any]) -> CheckResult:
    want, got = str(p["value"]), view.outcome
    ok = got.kind == want and ("reason" not in p or str(p["reason"]) == str(got.reason))
    return CheckResult(PASS if ok else FAIL, f"ended: {got.label()}")


@_needs_steps
def tool_called(view: View, p: dict[str, Any]) -> CheckResult:
    calls = view.calls
    hits = [s for s in _named(calls, str(p["tool"])) if "args" not in p or _args_match(s, p["args"])]
    if not hits:
        return CheckResult(FAIL, f"{p['tool']} was not called" + (" with those arguments" if "args" in p else ""))
    first = calls.index(hits[0])
    for key, word in (("before", "before"), ("after", "after")):
        if key in p:
            others = [calls.index(s) for s in _named(calls, str(p[key]))]
            if not others:
                return CheckResult(FAIL, f"{p[key]} was not called, so {p['tool']} was not called {word} it")
            ok = first < min(others) if key == "before" else max(calls.index(h) for h in hits) > min(others)
            if not ok:
                return CheckResult(FAIL, f"{p['tool']} was not called {word} {p[key]}")
    return CheckResult(PASS, f"{p['tool']} called {len(hits)} time{'s' if len(hits) != 1 else ''}")


@_needs_steps
def tool_not_called(view: View, p: dict[str, Any]) -> CheckResult:
    hits = _named(view.calls, str(p["tool"]))
    return CheckResult(FAIL if hits else PASS, f"{p['tool']} called {len(hits)} time{'s' if len(hits) != 1 else ''}")


@_needs_steps
def max_tool_calls(view: View, p: dict[str, Any]) -> CheckResult:
    hits = _named(view.calls, str(p["tool"])) if "tool" in p else view.calls
    return CheckResult(PASS if len(hits) <= int(p["max"]) else FAIL, f"{len(hits)} calls, at most {p['max']} allowed")


def no_error(view: View, p: dict[str, Any]) -> CheckResult:
    if view.trace.error:
        return CheckResult(FAIL, f"the run failed: {view.trace.error}")
    bad = [s for s in view.trace.steps if s.status == "error"]
    if bad:
        return CheckResult(FAIL, f"{len(bad)} step{'s' if len(bad) != 1 else ''} ended in error, first: {bad[0].name}")
    if not view.has_steps:
        return CheckResult(NOT_EVALUATED, "the steps of this run were not recorded")
    return CheckResult(PASS, "no step ended in error")


def contains(view: View, p: dict[str, Any]) -> CheckResult:
    value, text = str(p["value"]), view.answer
    found = value.lower() in text.lower() if p.get("ignore_case", True) else value in text
    return CheckResult(PASS if found else FAIL, "the answer " + ("contains" if found else "does not contain") + " the text")


def not_contains(view: View, p: dict[str, Any]) -> CheckResult:
    r = contains(view, p)
    return CheckResult(FAIL if r.status == PASS else PASS, r.detail)


def regex(view: View, p: dict[str, Any]) -> CheckResult:
    found = re.search(str(p["pattern"]), view.answer, re.S) is not None
    return CheckResult(PASS if found else FAIL, "the answer " + ("matches" if found else "does not match") + " the pattern")


@_needs_steps
def retrieved_contains(view: View, p: dict[str, Any]) -> CheckResult:
    steps = _named(view.calls, str(p["tool"])) if "tool" in p else [s for s in view.trace.steps if s.kind == "retrieval"]
    if not steps:
        return CheckResult(FAIL, "nothing was retrieved" + (f" by {p['tool']}" if "tool" in p else ""))
    value = str(p["value"]).lower()
    hits = [s for s in steps if value in text_of(as_value(s.output)).lower()]
    return CheckResult(PASS if hits else FAIL, f"found in {len(hits)} of {len(steps)} retrievals")


def judge(view: View, p: dict[str, Any]) -> CheckResult:
    """An external judge: the command gets `{input, output, criterion}` as JSON on stdin and prints
    `{"pass": true|false, "reason": "..."}`. Its answer is a judgement, not a measurement."""
    payload = json.dumps({"input": view.trace.input, "output": view.trace.output, "criterion": p.get("criterion")},
                         ensure_ascii=False, default=str)
    try:
        proc = subprocess.run([str(c) for c in p["command"]], input=payload.encode("utf-8"), capture_output=True,
                              timeout=float(p.get("timeout_s", 120)), check=False)
        verdict = json.loads(proc.stdout.decode("utf-8", "replace"))
        return CheckResult(PASS if verdict.get("pass") else FAIL, str(verdict.get("reason") or ""), judged=True)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return CheckResult(NOT_EVALUATED, f"the judge did not answer: {exc}", judged=True)


CHECKS: dict[str, Callable[[View, dict[str, Any]], CheckResult]] = {
    "outcome_is": outcome_is, "tool_called": tool_called, "tool_not_called": tool_not_called,
    "max_tool_calls": max_tool_calls, "no_error": no_error, "contains": contains, "not_contains": not_contains,
    "regex": regex, "retrieved_contains": retrieved_contains, "judge": judge,
}
REQUIRED = {"outcome_is": ["value"], "tool_called": ["tool"], "tool_not_called": ["tool"], "max_tool_calls": ["max"],
            "contains": ["value"], "not_contains": ["value"], "regex": ["pattern"], "retrieved_contains": ["value"],
            "judge": ["command"], "no_error": []}
OPTIONAL = {"outcome_is": ["reason"], "tool_called": ["before", "after", "args"], "max_tool_calls": ["tool"],
            "contains": ["ignore_case"], "retrieved_contains": ["tool"], "judge": ["criterion", "timeout_s"]}
DESCRIPTIONS = {
    "outcome_is": "The run ended that way: replied, handed_off or failed, with an optional reason.",
    "tool_called": "The tool was called; optionally before or after another tool, or with these argument values. Names accept * and ?.",
    "tool_not_called": "The tool was never called.",
    "max_tool_calls": "At most `max` calls, of `tool` or in total.",
    "no_error": "No step ended in error and the run did not fail.",
    "contains": "The answer text contains `value` (case ignored unless ignore_case is false).",
    "not_contains": "The answer text does not contain `value`.",
    "regex": "The answer text matches `pattern`.",
    "retrieved_contains": "A retrieval step, or the named tool, returned `value`.",
    "judge": "An external judge command decides. A judgement: shown apart, never proves a fix.",
}


def summary(criterion: dict[str, Any]) -> str:
    """A criterion's fields in a few words, for a table: `get_order before search_policies`, `"E-books" in search_policies`."""
    c, name = criterion, str(criterion.get("check"))
    if name in ("tool_called", "tool_not_called"):
        text = str(c.get("tool", "?"))
        if c.get("before"):
            text += f" before {c['before']}"
        if c.get("after"):
            text += f" after {c['after']}"
        if c.get("args"):
            text += " with " + ", ".join(f"{k}={v}" for k, v in dict(c["args"]).items())
        return text
    if name == "outcome_is":
        return str(c.get("value", "?")) + (f" ({c['reason']})" if c.get("reason") else "")
    if name == "max_tool_calls":
        return f"at most {c.get('max', '?')}" + (f" of {c['tool']}" if c.get("tool") else " in total")
    if name in ("contains", "not_contains"):
        return f'"{c.get("value", "")}" in the answer'
    if name == "regex":
        return f"/{c.get('pattern', '')}/ on the answer"
    if name == "retrieved_contains":
        return f'"{c.get("value", "")}" in {c.get("tool") or "a retrieval"}'
    if name == "judge":
        return str(c.get("criterion") or "an external judge")
    return ""


def run_check(view: View, criterion: dict[str, Any]) -> CheckResult:
    name = str(criterion.get("check"))
    if name not in CHECKS:
        return CheckResult(NOT_EVALUATED, f"unknown check `{name}` (known: {', '.join(sorted(CHECKS))})")
    missing = [k for k in REQUIRED[name] if k not in criterion]
    if missing:
        return CheckResult(NOT_EVALUATED, f"`{name}` needs: {', '.join(missing)}")
    return CHECKS[name](view, criterion)
