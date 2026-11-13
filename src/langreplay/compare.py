"""Compare an original with its candidate: what changed, kept apart from whether it is better.

Three things are reported and never merged:
  - behaviour: did the routing (how it ended), the answer text or the flow change;
  - reliability: did the candidate run to an end;
  - quality: decided only by approved criteria (verify.py), never here.

`tool_drift` counts calls that were made with the same arguments on both sides and answered differently without
failing. When it is not zero, a change may come from the data behind the tools and not from the build.
"""

from __future__ import annotations

from typing import Any

from .align import align, steps_of
from .jsonutil import text_of
from .model import Trace
from .outcomes import outcome_of


def _answer(trace: Trace) -> str:
    return " ".join(text_of(trace.output).split())


def compare(original: Trace, candidate: Trace, *, outcome_rules: list[dict[str, Any]] | None = None,
            substitutions: dict[str, str] | None = None, ignore_keys: set[str] | None = None) -> dict[str, Any]:
    o_out, c_out = outcome_of(original, outcome_rules), outcome_of(candidate, outcome_rules)
    has_steps = bool([s for s in candidate.steps if s.kind != "other"])
    alignment = align(steps_of(original, "original", o_out, substitutions=substitutions, ignore_keys=ignore_keys),
                      steps_of(candidate, "candidate", c_out, substitutions=substitutions, ignore_keys=ignore_keys)) \
        if has_steps else None
    routing = (o_out.kind, o_out.reason) != (c_out.kind, c_out.reason)
    answer = _answer(original) != _answer(candidate)
    summary = alignment["summary"] if alignment else None
    flow = bool(summary and (summary["changed"] or summary["added"] or summary["removed"] or summary["uncertain"]))
    if c_out.kind == "failed":
        verdict = "failed"            # the candidate did not run to an end: nothing about quality can be said
    elif routing or answer or flow:
        verdict = "changed"
    else:
        verdict = "same"
    return {
        "original": {"id": original.id, "outcome": o_out.to_dict()},
        "candidate": {"id": candidate.id, "outcome": c_out.to_dict(), "steps": candidate.metadata.get("steps", "recorded")},
        "verdict": verdict, "routing_changed": routing, "answer_changed": answer,
        "flow_changed": flow if alignment else None,          # None: the candidate's steps were not recorded
        "tool_drift": summary["tool_drift"] if summary else None,
        "alignment": alignment,
    }
