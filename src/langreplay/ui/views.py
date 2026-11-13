"""What the local web app shows, shaped for display.

The browser renders these answers and computes nothing: every count, label, tone, level and sentence below is
made here from the kernel's measurements (queries.py, already masked). A tone is one of `pass`, `fail`, `warn`,
`neutral`, `none` (not measured, dashed) or `muted`; green and red are used only for what was judged.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .. import __version__
from ..cases import load_cases
from ..checks import summary as criterion_summary
from ..jsonutil import text_of
from ..queries import Project, cap
from ..report import conclusion

LEVEL_WORDS = {"none": "No claim", "suggested": "Suggested", "cited": "Cited", "reproduced": "Reproduced",
               "isolated": "Isolated", "fixed": "Fixed", "guarded": "Fixed · Guarded"}
GUARD_WORDS = {"pass": "Holds", "regressed": "Regressed", "not_evaluated": "Not evaluated"}
LADDER = ("suggested", "cited", "reproduced", "isolated", "fixed", "guarded")


# -- labels ---------------------------------------------------------------------------------------------------------

def claim(role: str, value: str | None) -> dict[str, str]:
    if role == "guard":
        if value is None:
            return {"text": "Not measured", "tone": "none"}
        return {"text": GUARD_WORDS.get(value, value), "tone": {"pass": "pass", "regressed": "fail"}.get(value, "none")}
    if value is None:
        return {"text": "Not measured", "tone": "none"}
    tone = "pass" if value in ("fixed", "guarded") else "none" if value == "none" else "neutral"
    return {"text": LEVEL_WORDS.get(value, value), "tone": tone}


def _measured_criteria(crits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in crits if c.get("approved") and not (c.get("candidate") or {}).get("judged")]


def criteria_label(crits: list[dict[str, Any]]) -> dict[str, str]:
    approved = _measured_criteria(crits)
    if not approved:
        return {"text": "no approved criteria", "tone": "none"}
    statuses = [(c["id"], (c.get("candidate") or {}).get("status", "not_evaluated")) for c in approved]
    fails = [i for i, s in statuses if s == "fail"]
    passes = sum(s == "pass" for _, s in statuses)
    unknown = [i for i, s in statuses if s == "not_evaluated"]
    if fails:
        return {"text": f"{', '.join(fails)} {'fails' if len(fails) == 1 else 'fail'} · {passes} of {len(statuses)} pass", "tone": "fail"}
    if unknown:
        return {"text": f"{len(unknown)} not evaluated · {passes} of {len(statuses)} pass", "tone": "none"}
    return {"text": f"{passes} of {len(statuses)} pass", "tone": "pass"}


def behaviour_label(comp: dict[str, Any] | None) -> dict[str, str]:
    if not comp:
        return {"text": "not in this run", "tone": "none"}
    if comp.get("verdict") == "failed":
        return {"text": "not comparable: the run failed", "tone": "none"}
    if comp.get("verdict") == "same":
        return {"text": "unchanged", "tone": "muted"}
    parts = [word for word, key in (("routing", "routing_changed"), ("answer", "answer_changed"), ("flow", "flow_changed")) if comp.get(key)]
    text = ", ".join(parts) or "changed"
    if comp.get("flow_changed") is None:
        text += " · steps not recorded"
    if comp.get("tool_drift"):
        text += " · tool data differed"
    return {"text": text, "tone": "neutral"}


def ended_label(outcome: dict[str, Any] | None) -> dict[str, str]:
    if not outcome:
        return {"text": "—", "tone": "muted"}
    text = outcome["kind"].replace("_", " ") + (f" · {outcome['reason']}" if outcome.get("reason") else "")
    return {"text": text, "tone": "fail" if outcome["kind"] == "failed" else "muted"}


def guards_label(guards: dict[str, Any]) -> dict[str, str]:
    total, passing = guards.get("total", 0), guards.get("passing", 0)
    if not total:
        return {"text": "no guard cases evaluated", "tone": "none"}
    if passing < total:
        return {"text": f"{total - passing} regressed · {passing} of {total}", "tone": "fail"}
    return {"text": f"{passing} of {total} pass", "tone": "pass"}


# -- the ladder -----------------------------------------------------------------------------------------------------

def ladder(row: dict[str, Any], guards: dict[str, Any], proofs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The six rungs of a fix case, each with whether it was reached and what proved it or what is missing.
    Each rung states its own fact: a case can be Reproduced without being Cited."""
    level = row.get("level") or "none"
    anchors = row.get("anchors") or []
    approved = _measured_criteria(row.get("criteria") or [])

    def statuses(side: str) -> dict[str, str]:
        return {c["id"]: c[side]["status"] for c in approved if c.get(side)}

    base, cand = statuses("baseline"), statuses("candidate")
    rungs: list[tuple[str, str, str]] = []
    rungs.append(("reached" if row.get("cause") else "missing", "a cause is written" if row.get("cause") else "no cause written", "suggested"))
    found = sum(1 for a in anchors if a["ok"])
    rungs.append(("reached" if anchors and found == len(anchors) else "missing",
                  f"{found} of {len(anchors)} anchors found in the evidence" if anchors else "the cause names no anchors", "cited"))
    base_fail = [k for k, v in base.items() if v == "fail"]
    if not approved:
        rep = ("missing", "no approved criteria")
    elif not base:
        rep = ("missing", "no baseline run: replay the unfixed build with --role baseline")
    elif base_fail:
        rep = ("reached", f"the baseline run failed {', '.join(base_fail)}")
    else:
        rep = ("missing", "the baseline run passed the criteria")
    rungs.append((*rep, "reproduced"))
    isolated = any(p.get("kind") == "isolation" and p.get("flipped") for p in proofs)
    rungs.append(("reached" if isolated else "unmeasured", "an experiment flipped the result" if isolated else "not measured: no probe ran", "isolated"))
    fixed = level in ("fixed", "guarded")
    if fixed:
        fx = f"{len(cand)} of {len(approved)} approved criteria pass"
    elif not approved:
        fx = "no approved criteria"
    elif not cand:
        fx = "not in this run"
    else:
        fails = [k for k, v in cand.items() if v == "fail"]
        unknown = [k for k, v in cand.items() if v == "not_evaluated"]
        fx = (f"{', '.join(fails)} failed on the candidate" if fails else
              f"{', '.join(unknown)} could not be evaluated" if unknown else "the criteria do not fail on the original")
    rungs.append(("reached" if fixed else "missing", fx, "fixed"))
    total, passing = guards.get("total", 0), guards.get("passing", 0)
    if level == "guarded":
        gd = f"{passing} of {total} guards still pass"
    elif not fixed:
        gd = "needs Fixed first"
    elif not total:
        gd = "there are no guard cases"
    else:
        gd = f"{total - passing} of {total} guards regressed"
    rungs.append(("reached" if level == "guarded" else "missing", gd, "guarded"))
    return [{"level": lv, "label": lv.capitalize(), "state": state, "caption": caption} for state, caption, lv in rungs]


# -- pages ----------------------------------------------------------------------------------------------------------

def _git_name(root: Path) -> str | None:
    """The person's name from git, or from LANGREPLAY_USER (set by `make start`: a container has no git identity)."""
    if os.environ.get("LANGREPLAY_USER", "").strip():
        return os.environ["LANGREPLAY_USER"].strip()
    try:
        proc = subprocess.run(["git", "-C", str(root), "config", "user.name"], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    name = proc.stdout.decode("utf-8", "replace").strip()
    return name or None


def actor(p: Project) -> str:
    """Who is acting in this app: the git user of the project, the name written on approvals."""
    return _git_name(p.config.root) or "local user"


def project_info(p: Project) -> dict[str, Any]:
    raw = p.config.data.get("targets") or {}
    targets = []
    for name, t in raw.items() if isinstance(raw, dict) else []:
        t = t if isinstance(t, dict) else {}
        address = t.get("url") or (" ".join(map(str, t["command"])) if isinstance(t.get("command"), list) else None) or t.get("call")
        targets.append({"name": name, "environment": t.get("environment") or "not declared", "kind": t.get("kind"),
                        "address": str(address or "—")})   # the raw value: ${env:...} is never expanded here
    name = _git_name(p.config.root)
    initials = "".join(w[0] for w in (name or "local user").split()[:2]).upper()
    return {
        # In the container the project is mounted at /work; `make start` passes the folder's own name and path.
        "name": os.environ.get("LANGREPLAY_PROJECT_NAME") or p.config.root.name,
        "root": os.environ.get("LANGREPLAY_PROJECT_PATH") or str(p.config.root), "version": __version__,
        "user": {"name": name or "local user", "initials": initials, "source": "git config" if name else "not set in git config"},
        "targets": targets, "source": (p.config.data.get("source") or {}).get("kind"),
        "counts": {"cases": len(load_cases(p.config.cases_dir)), "runs": len(p.store.run_ids()), "traces": len(p.store.trace_ids())},
        "read_only": True,
    }


def cases_view(p: Project) -> dict[str, Any]:
    data = p.cases()
    rows = [{**c, "claim_label": claim(c["role"], c["claim"])} for c in data["cases"]]
    return {"cases": rows, "measured_on": data["measured_on"], "note": data["note"]}


def runs_view(p: Project) -> dict[str, Any]:
    data = p.runs(500)
    return {"runs": data["runs"], "total": data["total"]}


def _runs_with_trace(p: Project, trace_id: str) -> list[dict[str, Any]]:
    out = []
    for run_id in reversed(p.store.run_ids()):
        run = p.store.run(run_id)
        if trace_id in (run.get("traces") or []):
            out.append({"id": run_id, "role": run.get("role"), "target": run.get("target"), "environment": run.get("environment")})
    return out


def run_view(p: Project, run_id: str) -> dict[str, Any]:
    manifest = p.store.run(run_id)
    report = p.run_report(run_id)
    rows, groups = [], {"all": [], "fixed": [], "failing": [], "regressed": [], "no_criteria": [], "failed_to_run": []}
    for r in report["cases"]:
        value = r.get("level") if r["role"] == "fix" else r.get("state")
        comp = r.get("comparison")
        rows.append({"id": r["id"], "role": r["role"], "title": r.get("title") or "", "in_run": r["in_run"],
                     "claim": claim(r["role"], value if r["in_run"] else None), "behaviour": behaviour_label(comp),
                     "criteria": criteria_label(r["criteria"]), "ended": ended_label((comp or {}).get("candidate_ended"))})
        groups["all"].append(r["id"])
        if r["id"] in report["fixed"]:
            groups["fixed"].append(r["id"])
        if r["id"] in report["failed_fixes"]:
            groups["failing"].append(r["id"])
        if r["id"] in report["regressions"]:
            groups["regressed"].append(r["id"])
        if not r["approved"]:
            groups["no_criteria"].append(r["id"])
        if comp and comp.get("verdict") == "failed":
            groups["failed_to_run"].append(r["id"])
    failures = p.failures(run_id)
    return {
        "run": {**report["run"], "role": manifest.get("role"), "finished": manifest.get("finished")},
        "baseline_run": report["baseline_run"], "conclusion": conclusion(report),
        "ran": report["ran"], "behaviour": report["behaviour"], "criteria": report["criteria"],
        "guards": {**report["guards"], "label": guards_label(report["guards"])},
        "cases": rows, "groups": groups, "failed_to_run": failures["failed_to_run"],
        "tool_errors": failures["tool_errors_the_agent_got_past"],
        "commands": [f"langreplay verify --run {run_id}", f"langreplay verify --run {run_id} --format md"],
    }


def case_view(p: Project, case_id: str, run: str | None = None) -> dict[str, Any]:
    case = next((c for c in load_cases(p.config.cases_dir) if c.id == case_id), None)
    if case is None:
        raise LookupError(f"no case `{case_id}`")
    runs = _runs_with_trace(p, case.trace)
    if run is None:   # the latest candidate; with none yet, the latest run of any role (a baseline shows Reproduced)
        run = next((r["id"] for r in runs if r["role"] == "candidate"), runs[0]["id"] if runs else None)
    detail = p.case(case_id, run) if run else {"case": case.to_dict(), "proofs": [], "measured": None,
                                                "note": "not measured: no run has replayed this case's trace yet"}
    measured = detail["measured"]
    report_guards = p.run_report(run)["guards"] if (run and measured and case.role == "fix") else {"total": 0, "passing": 0}
    summaries = {c["id"]: p.masker.text(criterion_summary(c)) for c in case.criteria}
    crit_rows = []
    by_id = {c["id"]: c for c in (measured or {}).get("criteria", [])}
    for c in case.criteria:
        m = by_id.get(c["id"], {})
        crit_rows.append({"id": c["id"], "check": c["check"], "summary": summaries[c["id"]], "approved": bool(c.get("approved_by")),
                          "approved_by": c.get("approved_by"), "on": c.get("on"),
                          "original": m.get("original"), "baseline": m.get("baseline"), "candidate": m.get("candidate"),
                          "judged": bool((m.get("candidate") or {}).get("judged"))})
    comparison, reliability, duration = None, None, None
    if run:
        try:
            comparison = p.comparison(case_id, run, all_rows=True)
        except LookupError:
            comparison = None
        cand = p.store.load_candidate(run, case.trace)
        duration = (cand.metadata.get("target_duration_s") if cand else None)
    if comparison:
        ended = comparison["candidate"]["outcome"]
        if ended["kind"] == "failed":
            reliability = {"text": "Failed to run" + (f": {ended['reason']}" if ended.get("reason") else ""), "tone": "fail"}
        else:
            took = "" if not isinstance(duration, (int, float)) else " · under 0.1 s" if duration < 0.1 else f" · {duration:.1f} s"
            reliability = {"text": "Ran to the end" + took, "tone": "muted"}
    proofs = [{**pr, "label": claim(case.role, pr.get("level") if case.role == "fix" else pr.get("state"))}
              for pr in reversed(detail["proofs"])]
    sides: dict[str, Any] = {}
    try:
        original = p.store.load_trace(case.trace)
    except LookupError:
        original = None
    candidate = p.store.load_candidate(run, case.trace) if (run and original) else None
    for side, t in (("original", original), ("candidate", candidate)):
        if t is not None:
            sides[side] = cap({"id": t.id, "answer": p.masker.text(text_of(t.output)), "input": p.masker.value(t.input),
                               "output": p.masker.value(t.output), "error": p.masker.text(t.error) if t.error else None})
    value = (measured or {}).get("level") if case.role == "fix" else (measured or {}).get("state")
    return {
        "id": case.id, "role": case.role, "title": p.masker.text(case.title), "trace": case.trace, "run": run, "runs": runs,
        "measured": measured is not None, "note": detail["note"], "claim": claim(case.role, value if measured else None),
        "ladder": ladder(measured, report_guards, detail["proofs"]) if (measured and case.role == "fix") else None,
        "notes": (measured or {}).get("notes") or [],
        "statements": {
            "behaviour": behaviour_label(comparison) if comparison else {"text": "not compared", "tone": "none"},
            "reliability": reliability or {"text": "not in a run", "tone": "none"},
            "quality": criteria_label(list(by_id.values()) if measured else []) if measured else {"text": "not measured", "tone": "none"},
        },
        "criteria": crit_rows,
        "cause": {"statement": p.masker.text(case.cause.get("statement") or "") or None,
                  "anchors": (measured or {}).get("anchors") or [{"anchor": p.masker.text(a), "ok": None, "reason": "not checked"} for a in case.cause.get("anchors") or []]},
        "proofs": proofs, "comparison": comparison, "sides": sides,
        "evidence": (measured or {}).get("evidence"),
        "commands": [f"langreplay diff {case.id}" + (f" --run {run}" if run else ""), f"langreplay verify --case {case.id}" + (f" --run {run}" if run else "")],
    }


def trace_view(p: Project, trace_id: str) -> dict[str, Any]:
    return p.trace(trace_id)


def builds_view(p: Project) -> dict[str, Any]:
    data = p.builds()
    rows = []
    for b in data["builds"]:
        m = b.get("measured")
        rows.append({
            "build": b["build"], "branch": b.get("branch"), "uncommitted": b.get("uncommitted"), "labels": b.get("labels"),
            "last_measured": b["runs"][0]["started"] if b["runs"] else None, "runs": len(b["runs"]),
            "run": m["run"] if m else None,
            "fixes_verified": len(m["fixes_verified"]) if m else None,
            "fix_cases_failing": len(m["fix_cases_failing"]) if m else None,
            "guards": guards_label(m["guards"]) if m else {"text": "not run", "tone": "none"},
            "failed_to_run": m["failed_to_run"] if m else None, "note": b.get("note"),
        })
    return {"targets": project_info(p)["targets"], "builds": rows, "order": data["order"]}


# -- documentation --------------------------------------------------------------------------------------------------

PAGES = [("overview", "README.md"), ("concepts", "concepts.md"), ("case-file", "case-file.md"), ("adapters", "adapters.md"),
         ("mcp", "mcp.md"), ("repair", "repair.md"), ("flow-studio", "flow-studio.md"), ("roadmap", "roadmap.md")]


def _doc_files() -> dict[str, Path]:
    """The docs of the installed version: shipped in the package (`_docs/`), or read from the source checkout."""
    here = Path(__file__).resolve().parent.parent
    shipped = here / "_docs"
    if shipped.is_dir():
        base, readme = shipped, shipped / "README.md"
    else:
        repo = here.parent.parent
        base, readme = repo / "docs", repo / "README.md"
    files: dict[str, Path] = {}
    for page, name in PAGES:
        path = readme if name == "README.md" else base / name
        if path.is_file():
            files[page] = path
    if base.is_dir():
        for extra in sorted(base.glob("*.md")):
            stem = extra.stem.lower()
            if stem not in files and extra.name != "README.md":
                files[stem] = extra
    return files


def _title(text: str, fallback: str) -> str:
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return m.group(1).strip() if m else fallback


def docs_index() -> dict[str, Any]:
    files = _doc_files()
    return {"pages": [{"id": page, "title": _title(path.read_text(encoding="utf-8"), page)} for page, path in files.items()],
            "version": __version__}


def docs_page(page: str) -> dict[str, Any]:
    files = _doc_files()
    if page not in files:
        raise LookupError(f"no documentation page `{page}`")
    text = files[page].read_text(encoding="utf-8")
    return {"id": page, "title": _title(text, page), "markdown": text, "pages": [k for k in files]}


def docs_search(query: str) -> dict[str, Any]:
    terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1]
    if not terms:
        return {"query": query, "results": []}
    results = []
    for page, path in _doc_files().items():
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        score = sum(low.count(t) for t in terms)
        if not score or not all(t in low for t in terms):
            continue
        line = next((ln.strip() for ln in text.splitlines() if terms[0] in ln.lower() and not ln.startswith("#")), "")
        results.append({"id": page, "title": _title(text, page), "score": score, "snippet": line[:220]})
    results.sort(key=lambda r: -r["score"])
    return {"query": query, "results": results[:10]}
