"""Reports: the same measured result as text for a terminal, Markdown for a pull request, or JSON for CI.

Every line says what was measured. Where nothing was measured, the line says that instead of leaving it out.
"""

from __future__ import annotations

import json
from typing import Any

from .masking import Masker, clip
from .verify import strip_private

_LEVEL_WORDS = {"none": "No claim", "suggested": "Suggested", "cited": "Cited", "reproduced": "Reproduced",
                "isolated": "Isolated", "fixed": "Fixed", "guarded": "Fixed · Guarded"}
_MARK = {"pass": "pass", "fail": "FAIL", "not_evaluated": "not evaluated", None: "not run"}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def conclusion(result: dict[str, Any]) -> str:
    """One sentence, built from the counts. Never more than was measured."""
    parts: list[str] = []
    fixed, failed, regress = len(result["fixed"]), len(result["failed_fixes"]), len(result["regressions"])
    parts.append(f"{_plural(fixed, 'fix')} verified" if fixed else "No fix verified")
    if failed:
        parts.append(f"{_plural(failed, 'fix case')} still failing")
    if regress:
        parts.append(f"{_plural(regress, 'guard')} regressed")
    line = ", ".join(parts) + "."
    without = result["criteria"]["cases_without_criteria"]
    if without:
        line += f" {_plural(without, 'case')} {'has' if without == 1 else 'have'} no approved criteria, so quality is not established for {'it' if without == 1 else 'them'}."
    not_cased = result["ran"]["total"] - sum(1 for r in result["cases"] if r["in_run"])
    if not_cased > 0:
        line += f" {_plural(not_cased, 'replayed trace')} {'has' if not_cased == 1 else 'have'} no case: only {'its' if not_cased == 1 else 'their'} behaviour was compared."
    return line


def _counts(result: dict[str, Any]) -> list[tuple[str, str, str]]:
    ran, b, c, g = result["ran"], result["behaviour"], result["criteria"], result["guards"]
    behaviour = f"routing {b['routing']} · answer {b['answer']} · flow {b['flow']} · unchanged {b['same']}"
    if b["failed"]:
        behaviour += f" · not comparable (run failed) {b['failed']}"
    if b["flow_unknown"]:
        behaviour += f" · steps not recorded {b['flow_unknown']}"
    if b["tool_drift"]:
        behaviour += f" · with tool data that differed {b['tool_drift']}"
    criteria = f"passed {c['passed']} · failed {c['failed']} · not evaluated {c['not_evaluated']}"
    if c["judged"]:
        criteria += f" · judged (not counted) {c['judged']}"
    if c["proposed"]:
        criteria += f" · proposed, not approved {c['proposed']}"
    guards = f"{g['passing']} of {g['total']} still pass" if g["total"] else "none defined"
    if g["not_evaluated"]:
        guards += f" · {g['not_evaluated']} not evaluated"
    return [
        ("Ran", _plural(ran["total"], "trace"), f"replied {ran['replied']} · handed off {ran['handed_off']} · failed to run {ran['failed']}"),
        ("Behaviour", f"{b['changed']} changed", behaviour),
        ("Approved criteria", "", criteria),
        ("Guards", "", guards),
    ]


def _case_line(row: dict[str, Any]) -> str:
    if row["role"] == "fix":
        head = _LEVEL_WORDS[row.get("level", "none")]
    else:
        head = {"pass": "Guard holds", "regressed": "REGRESSED", "not_evaluated": "Guard not evaluated"}[row.get("state", "not_evaluated")]
    return head


def render_text(result: dict[str, Any], masker: Masker | None = None) -> str:
    m = masker or Masker()
    run = result["run"]
    lines = [f"LangReplay — run {run['id']} on {run['target']} ({run['environment']}) · {run['build_label']}", ""]
    for label, lead, rest in _counts(result):
        lines.append(f"{label:<18} {lead:<11} {rest}".rstrip())
    lines += ["", "Cases"]
    if not result["cases"]:
        lines.append("  none (write one with `langreplay case new <trace>`)")
    for row in result["cases"]:
        lines.append(f"  {_case_line(row):<20} {row['id']}" + (f" — {clip(m.text(row['title']), 70)}" if row["title"] else ""))
        for c in row["criteria"]:
            cand = c["candidate"]
            status = _MARK[cand["status"] if cand else None]
            tags = "" if c["approved"] else " [proposed]"
            if cand and cand.get("judged"):
                tags += " [judged]"
            orig = c["original"]["status"] if c["original"] else "n/a"
            detail = f" — {clip(m.text(cand['detail']), 80)}" if cand and cand["detail"] else ""
            lines.append(f"      {c['id']:<4} {c['check']:<19} {status:<14} (original: {orig}){tags}{detail}")
        for note in row.get("notes") or []:
            lines.append(f"      · {clip(m.text(note), 150)}")
    lines += ["", "Result: " + conclusion(result)]
    return "\n".join(lines) + "\n"


def render_markdown(result: dict[str, Any], masker: Masker | None = None) -> str:
    m = masker or Masker()
    run = result["run"]
    out = [f"## LangReplay — run `{run['id']}`", "",
           f"Target `{run['target']}` ({run['environment']}) · build `{run['build_label']}`", "",
           f"**{conclusion(result)}**", "", "| | | |", "|---|---|---|"]
    out += [f"| {label} | {lead} | {rest} |" for label, lead, rest in _counts(result)]
    if result["cases"]:
        out += ["", "| Case | Role | Claim | Criteria (candidate) | Notes |", "|---|---|---|---|---|"]
        for row in result["cases"]:
            crit = ", ".join(f"{c['id']} {_MARK[c['candidate']['status'] if c['candidate'] else None]}"
                             + ("" if c["approved"] else " (proposed)") for c in row["criteria"]) or "none"
            notes = "; ".join(clip(m.text(n), 120) for n in row.get("notes") or []) or ""
            out.append(f"| `{row['id']}` | {row['role']} | {_case_line(row)} | {crit} | {notes} |".replace("\n", " "))
    out += ["", "<sub>A claim is the highest level measured: Suggested, Cited, Reproduced, Isolated, Fixed, Guarded. "
            "Proposed and judged criteria never count towards Fixed.</sub>", ""]
    return "\n".join(out)


def render_json(result: dict[str, Any]) -> str:
    return json.dumps(strip_private(result), ensure_ascii=False, indent=1, default=str) + "\n"


def render_diff(comp: dict[str, Any], masker: Masker | None = None, *, all_rows: bool = False) -> str:
    """One comparison for a terminal: how each side ended, then the aligned steps (changed ones unless `all_rows`)."""
    m = masker or Masker()
    o, c = comp["original"], comp["candidate"]
    lines = [f"original  {o['id']}: {o['outcome']['kind']}" + (f" ({m.text(o['outcome']['reason'])})" if o["outcome"]["reason"] else ""),
             f"candidate {c['id']}: {c['outcome']['kind']}" + (f" ({m.text(c['outcome']['reason'])})" if c["outcome"]["reason"] else ""),
             f"verdict: {comp['verdict']} · routing {'changed' if comp['routing_changed'] else 'same'} · "
             f"answer {'changed' if comp['answer_changed'] else 'same'}"]
    al = comp["alignment"]
    if al is None:
        return "\n".join(lines + [f"steps: {c['steps']}", ""])
    s = al["summary"]
    lines.append(f"steps: {s['same']} same · {s['changed']} changed · {s['added']} added · {s['removed']} removed · "
                 f"{s['uncertain']} uncertain" + (f" · {s['tool_drift']} with tool data that differed" if s["tool_drift"] else ""))
    lines.append("")
    marks = {"same": "=", "changed": "~", "added": "+", "removed": "-", "uncertain": "?"}
    for i, row in enumerate(al["rows"]):
        if row["verdict"] == "same" and not all_rows:
            continue
        side = row["candidate"] or row["original"]
        what = row["name"]
        if row["kind"] in ("call", "task", "outcome"):
            what += " " + clip(m.text(m.value(side.get("args"))), 90)
        elif row["kind"] == "turn":
            what += " asks " + (", ".join(side.get("asks") or []) or "nothing")
        tail = f"  [{', '.join(row['changes'])}]" if row["changes"] else ""
        if row["confidence"] not in ("exact", "unmatched"):
            tail += f"  ({row['confidence']})"
        first = "  <- first divergence" if al["first_divergence"] == i else ""
        unsure = row["verdict"] == "changed" and row["kind"] not in ("stage", "outcome") and row["confidence"] not in ("exact", "arguments-changed")
        lines.append(f" {'?' if unsure else marks[row['verdict']]} {row['kind']:<7} {what}{tail}{first}")
        for d in row["diff"][:6]:
            a = clip(m.text(m.value(d.get("a"))), 60) if "a" in d else "—"
            b = clip(m.text(m.value(d.get("b"))), 60) if "b" in d else "—"
            lines.append(f"       {d['path']}: {a} -> {b}")
    return "\n".join(lines) + "\n"
