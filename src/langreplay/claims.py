"""The claim ladder: how far a statement about a case has been established.

    suggested    someone wrote a cause. Nothing checked it.
    cited        every anchor of the cause exists in the original evidence (checked by code, not by a model)
    reproduced   a replay of the unfixed build (a `baseline` run) failed the same approved criteria
    isolated     a rerun that changed one thing flipped the result (recorded by a probe; see docs/concepts.md)
    fixed        the approved criteria fail on the original and all pass on the candidate
    guarded      fixed, and every guard case in the same verification still passes

A case carries the highest level it reached and, in plain words, what is missing for the next one. The tool never
claims a level it did not measure: a fix whose criteria already passed on the original proves nothing, and says so.

Anchors point into the original evidence:

    step:<id>                      a step with that id exists
    step:<kind>/<name>             at least one step of that kind and name ran        (kind: llm tool retrieval stage route)
    step:<kind>/<name>#<n>         the n-th such step exists
    step:<kind>/<name>#absent      no such step ran
    trace:<path>                   the field exists (input.customer.plan, output.reply, ...)
    trace:<path>~<text>            the field exists and contains the text
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .jsonutil import resolve_path, text_of
from .model import KINDS, Trace

LEVELS = ("none", "suggested", "cited", "reproduced", "isolated", "fixed", "guarded")
_STEP = re.compile(r"step:([a-z]+)/([^#]+?)(?:#(\d+|absent))?$")


def rank(level: str) -> int:
    return LEVELS.index(level)


@dataclass
class AnchorCheck:
    anchor: str
    ok: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"anchor": self.anchor, "ok": self.ok, "reason": self.reason}


def check_anchor(anchor: str, trace: Trace) -> AnchorCheck:
    """Does the evidence hold what the anchor points at? Pure lookup: no model, no judgement."""
    a = anchor.strip()
    m = _STEP.fullmatch(a)
    if m:
        kind, name, nth = m.group(1), m.group(2), m.group(3)
        if kind not in KINDS:
            return AnchorCheck(anchor, False, f"`{kind}` is not a step kind ({', '.join(KINDS)})")
        hits = [s for s in trace.steps if s.kind == kind and s.name == name]
        if nth == "absent":
            return AnchorCheck(anchor, not hits, "" if not hits else f"{name} ran {len(hits)} time(s)")
        want = int(nth) if nth else 1
        return AnchorCheck(anchor, len(hits) >= want, "" if len(hits) >= want else f"{name} ran {len(hits)} time(s), not {want}")
    if a.startswith("step:"):
        ok = trace.step(a[5:]) is not None
        return AnchorCheck(anchor, ok, "" if ok else "no step with that id")
    if a.startswith("trace:"):
        path, _, quote = a[6:].partition("~")
        found, value = resolve_path({"input": trace.input, "output": trace.output, "metadata": trace.metadata, "error": trace.error}, path)
        if not found:
            return AnchorCheck(anchor, False, f"no field {path}")
        if quote and quote.lower() not in text_of(value).lower():
            return AnchorCheck(anchor, False, f"{path} does not contain the quoted text")
        return AnchorCheck(anchor, True)
    return AnchorCheck(anchor, False, "not a step: or trace: anchor")


def level_of(*, role: str, cause: dict[str, Any], anchors: list[AnchorCheck], approved: int,
             original: dict[str, str] | None, baseline: dict[str, str] | None, candidate: dict[str, str] | None,
             isolated: bool, guards_total: int, guards_passing: int) -> tuple[str, list[str]]:
    """The level a fix case reached and what is missing for more.

    `original`, `baseline`, `candidate`: the status of each approved, measured criterion (`pass` / `fail` /
    `not_evaluated`) on that evidence, or None when that evidence was not measured. Judged criteria are left out by
    the caller: a judgement can describe a fix, it cannot prove one.
    """
    notes: list[str] = []
    level = "none"
    if role != "fix":
        return level, notes
    if cause.get("statement"):
        level = "suggested"
        if anchors and all(a.ok for a in anchors):
            level = "cited"
        elif anchors:
            notes.append("cause not cited: " + "; ".join(f"{a.anchor} ({a.reason})" for a in anchors if not a.ok))
        else:
            notes.append("cause not cited: it names no anchors")
    else:
        notes.append("no cause written")

    if not approved:
        notes.append("no approved criteria: nothing can be shown fixed")
        return level, notes

    def failed(results: dict[str, str] | None) -> list[str]:
        return [k for k, v in (results or {}).items() if v == "fail"]

    describes_failure = bool(failed(original))
    if original is None:
        notes.append("the original evidence is not in the store")
    elif not describes_failure:
        notes.append("the approved criteria all pass on the original: they do not describe the failure, so passing them proves no fix")

    if baseline is not None and failed(baseline):
        level = max(level, "reproduced", key=rank)
    elif baseline is None:
        notes.append("not reproduced: no baseline run (replay the unfixed build with --role baseline)")
    else:
        notes.append("not reproduced: the baseline run passed the criteria")
    if isolated:
        level = max(level, "isolated", key=rank)

    if candidate is None:
        notes.append("no candidate run to verify")
        return level, notes
    bad = failed(candidate)
    unknown = [k for k, v in candidate.items() if v == "not_evaluated"]
    if bad:
        notes.append("not fixed: " + ", ".join(bad) + " failed on the candidate")
    elif unknown:
        notes.append("not fixed: " + ", ".join(unknown) + " could not be evaluated on the candidate")
    elif describes_failure:
        level = "fixed"
        if guards_total and guards_passing == guards_total:
            level = "guarded"
        elif guards_total:
            notes.append(f"not guarded: {guards_total - guards_passing} of {guards_total} guard cases regressed")
        else:
            notes.append("not guarded: there are no guard cases")
    return level, notes
