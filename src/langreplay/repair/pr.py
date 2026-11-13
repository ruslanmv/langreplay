"""The body of a draft pull request for a repair attempt: what was measured, linked to the evidence, and what was not.

A merged pull request is not proof that the agent's problem is solved: the body says so, and the case's claim in
LangReplay stays separate from the pull request's status.
"""

from __future__ import annotations

from typing import Any

OUTCOME_WORDS = {
    "verified": "Verified by LangReplay: the fix case reached its claim on the patched build and no guard regressed.",
    "not_fixed": "Not fixed: LangReplay measured failing criteria or regressions on the patched build.",
    "not_verified": "Not verified: LangReplay could not evaluate the approved criteria on the patched build.",
    "replay_failed": "Replay failed: the fix case did not run to an end on the patched build.",
}


def title(attempt: dict[str, Any], case_title: str) -> str:
    return f"[LangReplay {attempt['case']}] {case_title or 'Repair'}"[:120]


def body(attempt: dict[str, Any], case_title: str) -> str:
    v = attempt.get("verification") or {}
    plan = attempt.get("plan") or {}
    lines = [
        f"Repair attempt `{attempt['id']}` for LangReplay case `{attempt['case']}`" + (f": {case_title}" if case_title else "") + ".",
        "",
        "**" + OUTCOME_WORDS.get(v.get("outcome"), "Not verified: LangReplay has not measured this patch.") + "**",
        "",
        "## Summary",
        plan.get("summary") or "(no summary in the plan)",
        "",
        "## Changed files",
        *([f"- `{f}`" for f in attempt.get("changed_files") or []] or ["- none recorded"]),
        "",
        "## Static checks",
    ]
    checks = attempt.get("static_checks") or {}
    lines += [f"- {checks.get('status', 'not run')}" + (f": {checks.get('detail')}" if checks.get("detail") else "")]
    if v:
        ran = (v.get("execution") or {}).get("ran") or {}
        lines += [
            "", "## Replay on the patched build",
            f"- Run `{v.get('run')}` on target `{v.get('target')}` ({v.get('environment')}).",
            f"- Ran {ran.get('total', 0)}: replied {ran.get('replied', 0)}, handed off {ran.get('handed_off', 0)}, failed to run {ran.get('failed', 0)}.",
            f"- Fix case: {v.get('level') or 'no claim'}; criteria: " + (", ".join(f"{k} {s}" for k, s in (v.get("criteria") or {}).items()) or "none"),
            f"- Guards: {v['guards']['passing']} of {v['guards']['total']} pass" + (f"; regressed: {', '.join(v['guards']['regressed'])}" if v["guards"]["regressed"] else "") if v.get("guards") else "- Guards: not evaluated",
        ]
    limits = list(v.get("limitations") or [])
    limits += ["Running without errors is not answer quality: only the approved criteria above decide it.",
               "Merging this pull request does not resolve the case; LangReplay decides that on the deployed build."]
    lines += ["", "## Limitations", *[f"- {x}" for x in limits], "",
              "## Evidence", f"- Evidence package `{attempt['evidence_id']}` (sanitized, immutable).",
              f"- Original trace evidence hash `{attempt['case_evidence_hash']}`.",
              f"- Base commit `{attempt['repository'].get('base_commit')}`.",
              "", "_Opened as a draft. Do not merge without human review._"]
    return "\n".join(lines) + "\n"
