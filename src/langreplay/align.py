"""Align two executions of the same input, step by step.

Steps are matched by structure, never by position alone: a stage by its name, a tool call by its tool and its
arguments, a model turn by the calls it asked for. Every pair carries how sure the match is, and what cannot be
matched with confidence says so instead of being guessed.

    exact              same tool, same arguments, k-th with k-th
    arguments-changed  same tool, one call left on each side
    uncertain          same tool, as many calls left on each side, paired in order
    by-position        the last model turns that asked for nothing
    unmatched          only one side has it

Differences are marked, not judged: "changed" is not "worse".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .jsonutil import as_value, drop_keys, json_diff, stable_dumps, text_of
from .model import Step, Trace
from .outcomes import Outcome

_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", re.I)
CONFIDENT = ("exact", "arguments-changed")


@dataclass
class DStep:
    """One comparable step of one side."""

    side: str                         # original | candidate
    id: str
    kind: str                         # stage | turn | call | task | outcome
    name: str
    scope: str = "agent"              # agent, or task:<id> for the steps of a delegated sub-agent
    tool_call_id: str | None = None
    args: Any = None
    args_norm: str = ""
    status: str = "ok"
    text: str = ""
    json: Any = None
    missing: bool = False
    requests: list[tuple[str, str, str | None]] = field(default_factory=list)   # (tool, normalised args, id)
    inside: bool = False              # happened inside a tool call: recorded, never compared
    order: int = 0
    duration_s: float | None = None

    def brief(self) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "status": self.status}
        if self.kind in ("call", "task", "outcome"):
            d["args"] = self.args
        if self.kind == "turn":
            d["asks"] = [r[0] for r in self.requests]
        if self.kind in ("turn", "stage") and self.text:
            d["text"] = self.text[:400]
        if self.duration_s is not None:
            d["duration_s"] = self.duration_s
        return d


def normalize_args(args: Any, substitutions: dict[str, str] | None = None) -> str:
    """Arguments for matching only (the shown ones stay as recorded): keys sorted, strings trimmed, host names
    lower-cased, and the replay's own substitutions undone (a replay may swap a production id for a test one)."""
    subs = substitutions or {}

    def norm(v: Any) -> Any:
        if isinstance(v, str):
            s = v.strip()
            for old, new in subs.items():
                if old and old in s:
                    s = s.replace(old, new)
            return s.lower() if _HOST.match(s) else s
        if isinstance(v, list):
            return [norm(x) for x in v]
        if isinstance(v, dict):
            return {k: norm(v[k]) for k in sorted(v, key=str)}
        return v

    return stable_dumps(norm(as_value(args)))


def _result(step: Step, ignore_keys: set[str]) -> tuple[str, Any, bool]:
    """A call's result as text and, when it holds one, as a value with the volatile keys dropped."""
    raw = as_value(step.output)
    text = text_of(raw)
    value = as_value(text) if isinstance(text, str) else None
    if not isinstance(value, (dict, list)):
        value = raw if isinstance(raw, (dict, list)) and not (isinstance(raw, dict) and "content" in raw) else None
    missing = step.output in (None, "", [], {}) or not str(text).strip()
    return ("" if missing else text), (drop_keys(value, ignore_keys) if value is not None else None), missing


def steps_of(trace: Trace, side: str, outcome: Outcome | None = None, *, substitutions: dict[str, str] | None = None,
             ignore_keys: set[str] | None = None) -> list[DStep]:
    """One trace as comparable steps: its stages, its model turns, its calls, and how it ended.

    A tool call that contains model turns is a delegation to a sub-agent: its steps form their own scope and are
    matched against the counterpart delegation's. Anything else under a tool call happened inside the tool and is
    left out of the comparison, because one side often records it and the other does not.
    """
    ignore_keys = ignore_keys or set()
    by_id = {s.id: s for s in trace.steps}
    children: dict[str | None, list[Step]] = {}
    for s in trace.steps:
        children.setdefault(s.parent_id if s.parent_id in by_id else None, []).append(s)

    def has_turn_below(step: Step) -> bool:
        stack = list(children.get(step.id, []))
        while stack:
            cur = stack.pop()
            if cur.kind == "llm":
                return True
            stack.extend(children.get(cur.id, []))
        return False

    delegations = {s.id for s in trace.steps if s.kind == "tool" and has_turn_below(s)}

    def placing(step: Step) -> tuple[str, bool]:
        scope, inside, seen = "agent", False, 0
        parent = by_id.get(step.parent_id) if step.parent_id else None
        while parent is not None and seen < 1000:
            if parent.kind in ("tool", "retrieval"):
                if parent.id in delegations:
                    if scope == "agent":
                        scope = f"task:{parent.id}"
                else:
                    inside = True
            parent = by_id.get(parent.parent_id) if parent.parent_id else None
            seen += 1
        return scope, inside

    out: list[DStep] = []
    for order, s in enumerate(trace.steps):
        scope, inside = placing(s)
        base = dict(side=side, id=s.id, name=s.name, scope=scope, status=s.status, inside=inside, order=order, duration_s=s.duration_s)
        if s.kind in ("stage", "route"):
            out.append(DStep(kind="stage", text=text_of(s.output) if s.kind == "route" else "", **base))
        elif s.kind == "llm":
            reqs = [(r.tool, normalize_args(r.args, substitutions), r.id) for r in s.requests]
            out.append(DStep(kind="turn", text=(s.text or "").strip(), requests=reqs, **{**base, "name": "turn"}))
        elif s.kind in ("tool", "retrieval"):
            text, value, missing = _result(s, ignore_keys)
            out.append(DStep(kind="task" if s.id in delegations else "call", tool_call_id=s.tool_call_id, args=as_value(s.input),
                             args_norm=normalize_args(s.input, substitutions), text=text, json=value, missing=missing, **base))
    if outcome is not None:
        args = {"outcome": outcome.kind, "reason": outcome.reason}
        out.append(DStep(side=side, id="outcome", kind="outcome", name="outcome", args=args, args_norm=stable_dumps(args),
                         text=outcome.label(), status="error" if outcome.kind == "failed" else "ok", order=len(trace.steps)))
    return out


@dataclass
class Match:
    o: DStep | None
    c: DStep | None
    confidence: str


def _group(items: list[DStep], key: Any) -> dict[str, list[DStep]]:
    out: dict[str, list[DStep]] = {}
    for item in items:
        out.setdefault(key(item), []).append(item)
    return out


def match_calls(os_: list[DStep], cs: list[DStep]) -> list[Match]:
    """Calls of one scope against calls of the other: the same tool and arguments, k-th with k-th (`exact`); then
    the same tool with one call left on each side (`arguments-changed`); then the same tool with as many left on
    each side, paired in execution order (`uncertain`); the rest unmatched."""
    out: list[Match] = []
    used: set[str] = set()
    c_by_key = _group(cs, lambda s: f"{s.name}|{s.args_norm}")
    left_o: list[DStep] = []
    for o in os_:
        c = next((x for x in c_by_key.get(f"{o.name}|{o.args_norm}", []) if x.id not in used), None)
        if c:
            used.add(c.id)
            out.append(Match(o, c, "exact"))
        else:
            left_o.append(o)
    c_by_name = _group([c for c in cs if c.id not in used], lambda s: s.name)
    for name, olist in _group(left_o, lambda s: s.name).items():
        clist = [c for c in c_by_name.get(name, []) if c.id not in used]
        if len(olist) == 1 and len(clist) == 1:
            used.add(clist[0].id)
            out.append(Match(olist[0], clist[0], "arguments-changed"))
        elif clist and len(clist) == len(olist):
            for o, c in zip(olist, clist):
                used.add(c.id)
                out.append(Match(o, c, "uncertain"))
        else:
            out.extend(Match(o, None, "unmatched") for o in olist)
    out.extend(Match(None, c, "unmatched") for c in cs if c.id not in used)
    return out


def _asked(turn: DStep) -> str:
    return "\n".join(sorted(f"{tool}|{args}" for tool, args, _ in turn.requests))


def match_turns(os_: list[DStep], cs: list[DStep], calls: list[Match]) -> list[Match]:
    """Model turns of one scope against the other: the turn that asked for a matched call with the turn that asked
    for its counterpart (through the tool-call ids); then turns that asked for the very same tools with the same
    arguments, k-th with k-th; then the last turns that asked for nothing, last against last (`by-position`); the
    rest unmatched. A turn that would pair with two is `uncertain`."""
    def asked_by(turns: list[DStep], call_id: str | None) -> DStep | None:
        if not call_id:
            return None
        return next((t for t in turns if any(rid == call_id for _, _, rid in t.requests)), None)

    votes: dict[str, dict[str, int]] = {}
    for m in calls:
        if not m.o or not m.c or m.confidence == "unmatched":
            continue
        ot, ct = asked_by(os_, m.o.tool_call_id), asked_by(cs, m.c.tool_call_id)
        if ot and ct:
            votes.setdefault(ot.id, {})
            votes[ot.id][ct.id] = votes[ot.id].get(ct.id, 0) + 1
    out: list[Match] = []
    used_o: set[str] = set()
    used_c: set[str] = set()
    for o in os_:
        v = votes.get(o.id)
        if not v:
            continue
        best = sorted(v.items(), key=lambda kv: -kv[1])
        c = next((x for x in cs if x.id == best[0][0]), None)
        if c is None or c.id in used_c:
            continue
        used_o.add(o.id)
        used_c.add(c.id)
        out.append(Match(o, c, "uncertain" if len(best) > 1 else "exact"))
    c_by_asked = _group([t for t in cs if t.id not in used_c and t.requests], _asked)
    for o in os_:
        if o.id in used_o or not o.requests:
            continue
        c = next((x for x in c_by_asked.get(_asked(o), []) if x.id not in used_c), None)
        if c:
            used_o.add(o.id)
            used_c.add(c.id)
            out.append(Match(o, c, "exact"))
    lo = [t for t in os_ if t.id not in used_o and not t.requests]
    lc = [t for t in cs if t.id not in used_c and not t.requests]
    if lo and lc:
        used_o.add(lo[-1].id)
        used_c.add(lc[-1].id)
        out.append(Match(lo[-1], lc[-1], "by-position"))
    out.extend(Match(o, None, "unmatched") for o in os_ if o.id not in used_o)
    out.extend(Match(None, c, "unmatched") for c in cs if c.id not in used_c)
    return out


def _call_changes(o: DStep, c: DStep) -> list[str]:
    changes: list[str] = []
    if o.args_norm != c.args_norm:
        changes.append("arguments")
    if o.status != c.status:
        changes.append("status")
    if o.json is not None and c.json is not None:
        same = o.json == c.json
    else:
        same = o.text == c.text and o.missing == c.missing
    if not same:
        changes.append("response")
    return changes


def _turn_changes(o: DStep, c: DStep) -> list[str]:
    return ["decision"] if _asked(o) != _asked(c) or " ".join(o.text.split()) != " ".join(c.text.split()) else []


def _row(o: DStep | None, c: DStep | None, confidence: str, changes: list[str]) -> dict[str, Any]:
    both = o is not None and c is not None
    if o is None:
        verdict = "added"
    elif c is None:
        verdict = "removed"
    elif confidence == "uncertain":
        verdict = "uncertain"
    else:
        verdict = "changed" if changes else "same"
    step = o or c
    assert step is not None
    row: dict[str, Any] = {
        "key": f"{o.id if o else '-'}:{c.id if c else '-'}", "kind": step.kind, "name": step.name, "scope": step.scope,
        "verdict": verdict, "confidence": confidence if both else "unmatched", "changes": changes,
        "original": o.brief() if o else None, "candidate": c.brief() if c else None, "diff": [],
        "_o": o, "_c": c,
    }
    if both and step.kind in ("call", "task") and "response" in changes:
        assert o is not None and c is not None
        row["diff"] = json_diff(o.json if o.json is not None else o.text, c.json if c.json is not None else c.text, limit=40)
    # the same call with the same arguments answered differently, and neither failed: the data behind the tool moved
    row["drift"] = bool(both and step.kind == "call" and confidence == "exact" and "response" in changes
                        and o.status == "ok" and c.status == "ok")  # type: ignore[union-attr]
    return row


def _ordered(rows: list[dict[str, Any]], candidate: list[DStep]) -> list[dict[str, Any]]:
    """Rows in the order the two columns read together: the original's order where a row has an original; a
    candidate-only row right after the last candidate step before it that has one."""
    pos: dict[str, float] = {}
    c_order = {s.id: s.order for s in candidate}
    c_rows = sorted((r for r in rows if r["_c"] is not None), key=lambda r: c_order[r["_c"].id])
    last, k = -1.0, 0
    for r in c_rows:
        if r["_o"] is not None:
            last, k = float(r["_o"].order), 0
            pos[r["key"]] = last
        else:
            k += 1
            pos[r["key"]] = last + k / 1000
    for r in rows:
        if r["key"] not in pos:
            pos[r["key"]] = float(r["_o"].order)
    return sorted(rows, key=lambda r: pos[r["key"]])


def _confident(row: dict[str, Any]) -> bool:
    return row["kind"] in ("stage", "outcome") or row["confidence"] in CONFIDENT


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    s: dict[str, Any] = {"same": 0, "changed": 0, "added": 0, "removed": 0, "uncertain": 0, "decisions": 0,
                         "tool_drift": 0, "errors": 0, "kinds": {}}
    for r in rows:
        v = r["verdict"]
        if v in ("added", "removed", "same"):
            s[v] += 1
        elif v == "uncertain" or (v == "changed" and not _confident(r)):
            s["uncertain"] += 1
        else:
            s["changed"] += 1
            for kind in r["changes"]:
                s["kinds"][kind] = s["kinds"].get(kind, 0) + 1
            if "decision" in r["changes"] or "outcome" in r["changes"]:
                s["decisions"] += 1
        if r["drift"]:
            s["tool_drift"] += 1
        if any(x is not None and x.kind != "stage" and x.status in ("error", "open") for x in (r["_o"], r["_c"])):
            s["errors"] += 1
    return s


def first_divergence(rows: list[dict[str, Any]]) -> int | None:
    """The earliest row a developer should look at: added, removed, or changed with a confident match."""
    for i, r in enumerate(rows):
        if r["verdict"] in ("added", "removed") or (r["verdict"] == "changed" and _confident(r)):
            return i
    return None


def align(original: list[DStep], candidate: list[DStep]) -> dict[str, Any]:
    """The original's steps against the candidate's: rows, a summary and the first divergence."""
    orig = [s for s in original if not s.inside]
    cand = [s for s in candidate if not s.inside]
    rows: list[dict[str, Any]] = []
    # stages by name, k-th with k-th; how each side ended
    c_stages = _group([s for s in cand if s.kind == "stage"], lambda s: s.name)
    taken: set[str] = set()
    for o in (s for s in orig if s.kind == "stage"):
        c = next((x for x in c_stages.get(o.name, []) if x.id not in taken), None)
        if c:
            taken.add(c.id)
        changes = (["status"] if c and c.status != o.status else []) + (["decision"] if c and o.text != c.text else [])
        rows.append(_row(o, c, "exact", changes))
    rows.extend(_row(None, c, "unmatched", []) for c in cand if c.kind == "stage" and c.id not in taken)
    o_out = next((s for s in orig if s.kind == "outcome"), None)
    c_out = next((s for s in cand if s.kind == "outcome"), None)
    if o_out or c_out:
        rows.append(_row(o_out, c_out, "exact", ["outcome"] if o_out and c_out and o_out.args_norm != c_out.args_norm else []))
    # delegations to sub-agents, then each matched scope's calls and turns; an unmatched delegation takes its steps along
    scopes: list[tuple[str | None, str | None]] = [("agent", "agent")]
    for m in match_calls([s for s in orig if s.kind == "task"], [s for s in cand if s.kind == "task"]):
        rows.append(_row(m.o, m.c, m.confidence, _call_changes(m.o, m.c) if m.o and m.c else []))
        scopes.append((f"task:{m.o.id}" if m.o else None, f"task:{m.c.id}" if m.c else None))
    for o_scope, c_scope in scopes:
        os_ = [s for s in orig if o_scope and s.scope == o_scope and s.kind in ("call", "turn")]
        cs = [s for s in cand if c_scope and s.scope == c_scope and s.kind in ("call", "turn")]
        calls = match_calls([s for s in os_ if s.kind == "call"], [s for s in cs if s.kind == "call"])
        for m in calls:
            rows.append(_row(m.o, m.c, m.confidence, _call_changes(m.o, m.c) if m.o and m.c else []))
        for m in match_turns([s for s in os_ if s.kind == "turn"], [s for s in cs if s.kind == "turn"], calls):
            rows.append(_row(m.o, m.c, m.confidence, _turn_changes(m.o, m.c) if m.o and m.c else []))
    ordered = _ordered(rows, candidate)
    summary = summarize(ordered)
    first = first_divergence(ordered)
    for r in ordered:
        del r["_o"], r["_c"]
    return {"rows": ordered, "summary": summary, "first_divergence": first,
            "inside": {"original": sum(s.inside for s in original), "candidate": sum(s.inside for s in candidate)}}
