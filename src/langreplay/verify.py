"""Verify: measure a replay run against the case files and say only what was measured.

For every case the approved criteria are evaluated three times: on the original evidence, on the baseline run
(the unfixed build, when one was replayed) and on the candidate run. From those:

  - a fix case reaches a level on the claim ladder (claims.py);
  - a guard case passes, regressed, or could not be evaluated.

Proposed criteria are evaluated and shown, and count for nothing. Judged criteria are shown apart.
"""

from __future__ import annotations

from typing import Any

from .cases import Case, load_cases, load_proofs, record_proof
from .checks import FAIL, NOT_EVALUATED, PASS, View, run_check
from .claims import check_anchor, level_of
from .compare import compare
from .config import Config, ConfigError
from .fingerprint import describe
from .model import Trace
from .outcomes import outcome_of
from .store import Store, now_iso


def _settings(config: Config) -> dict[str, Any]:
    return {
        "outcome_rules": config.data.get("outcomes") or None,
        "substitutions": {str(k): str(v) for k, v in (config.section("replay").get("substitutions") or {}).items()},
        "ignore_keys": {str(k) for k in config.section("diff").get("ignore_keys") or []},
    }


def _evaluate(case: Case, trace: Trace | None, rules: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]] | None:
    if trace is None:
        return None
    view = View(trace, outcome_of(trace, rules))
    return {c["id"]: run_check(view, c).to_dict() for c in case.criteria}


def _measured(case: Case, results: dict[str, dict[str, Any]] | None) -> dict[str, str] | None:
    """The statuses that may prove something: approved criteria, judged ones left out."""
    if results is None:
        return None
    return {c["id"]: results[c["id"]]["status"] for c in case.approved if not results[c["id"]].get("judged")}


def verify(config: Config, store: Store, *, run_id: str | None = None, baseline_run: str | None = None,
           case_ids: list[str] | None = None) -> dict[str, Any]:
    cfg = _settings(config)
    rules = cfg["outcome_rules"]
    cases = load_cases(config.cases_dir)
    if case_ids:
        unknown = set(case_ids) - {c.id for c in cases}
        if unknown:
            raise ConfigError(f"no case {', '.join(sorted(unknown))} in {config.cases_dir}")
        cases = [c for c in cases if c.id in case_ids]
    run_id = run_id or store.latest_run("candidate")
    if run_id is None:
        raise ConfigError("there is no candidate run yet: run `langreplay replay --target <name>` first")
    run = store.run(run_id)
    if baseline_run is None:
        baseline_run = store.latest_run("baseline")
    known = set(store.trace_ids())

    # the whole run: how each replayed trace ended and whether its behaviour changed
    comparisons: dict[str, dict[str, Any]] = {}
    ran = {"total": 0, "replied": 0, "handed_off": 0, "failed": 0}
    behaviour = {"changed": 0, "same": 0, "failed": 0, "routing": 0, "answer": 0, "flow": 0, "flow_unknown": 0, "tool_drift": 0}
    for trace_id in run.get("traces") or []:
        candidate = store.load_candidate(run_id, trace_id)
        if candidate is None or trace_id not in known:
            continue
        comp = compare(store.load_trace(trace_id), candidate, **cfg)
        comparisons[trace_id] = comp
        ran["total"] += 1
        ran[comp["candidate"]["outcome"]["kind"]] += 1
        behaviour[comp["verdict"]] += 1
        if comp["verdict"] == "changed":
            behaviour["routing"] += comp["routing_changed"]
            behaviour["answer"] += comp["answer_changed"]
            behaviour["flow"] += bool(comp["flow_changed"])
            behaviour["tool_drift"] += bool(comp["tool_drift"])
        if comp["flow_changed"] is None and comp["verdict"] != "failed":
            behaviour["flow_unknown"] += 1

    rows: list[dict[str, Any]] = []
    for case in cases:
        original = store.load_trace(case.trace) if case.trace in known else None
        candidate = store.load_candidate(run_id, case.trace) if original else None
        baseline = store.load_candidate(baseline_run, case.trace) if original and baseline_run else None
        on = {"original": _evaluate(case, original, rules), "baseline": _evaluate(case, baseline, rules),
              "candidate": _evaluate(case, candidate, rules)}
        criteria = [{
            "id": c["id"], "check": c["check"], "approved": bool(c.get("approved_by")), "approved_by": c.get("approved_by"),
            **{side: (res[c["id"]] if res else None) for side, res in on.items()},
        } for c in case.criteria]
        row: dict[str, Any] = {
            "id": case.id, "role": case.role, "title": case.title, "trace": case.trace, "criteria": criteria,
            "approved": len(case.approved), "proposed": len(case.proposed),
            "in_run": candidate is not None, "comparison": comparisons.get(case.trace),
            "evidence": "missing" if original is None else
                        "changed" if case.evidence_hash and case.evidence_hash != original.evidence_hash() else "ok",
            "_case": case, "_on": on, "_original": original,
        }
        rows.append(row)

    # guards first: a fix is guarded only if every guard still passes
    guards_total = guards_passing = 0
    for row in rows:
        if row["role"] != "guard":
            continue
        case, on = row["_case"], row["_on"]
        cand, orig = _measured(case, on["candidate"]), _measured(case, on["original"])
        if not cand:
            row["state"], row["notes"] = "not_evaluated", ["no approved criteria" if not case.approved else "not in this run"]
            continue
        notes: list[str] = []
        if orig and FAIL in orig.values():
            notes.append("the approved criteria fail on the original: this guard does not describe behaviour that worked")
        if FAIL in cand.values():
            state = "regressed"
            notes.append(", ".join(k for k, v in cand.items() if v == FAIL) + " failed on the candidate")
        elif NOT_EVALUATED in cand.values():
            state = "not_evaluated"
            notes.append(", ".join(k for k, v in cand.items() if v == NOT_EVALUATED) + " could not be evaluated")
        else:
            state = "pass"
        row["state"], row["notes"] = state, notes
        if state in ("pass", "regressed"):
            guards_total += 1
            guards_passing += state == "pass"

    for row in rows:
        if row["role"] != "fix":
            continue
        case, on, original = row["_case"], row["_on"], row["_original"]
        anchors = [check_anchor(a, original) for a in case.cause.get("anchors") or []] if original else []
        isolated = any(p.get("kind") == "isolation" and p.get("flipped") for p in load_proofs(case))
        level, notes = level_of(
            role="fix", cause=case.cause, anchors=anchors, approved=len(case.approved),
            original=_measured(case, on["original"]), baseline=_measured(case, on["baseline"]),
            candidate=_measured(case, on["candidate"]), isolated=isolated,
            guards_total=guards_total, guards_passing=guards_passing)
        row["level"], row["notes"] = level, notes
        row["anchors"] = [a.to_dict() for a in anchors]
        row["cause"] = case.cause.get("statement")
        if row["evidence"] == "changed":
            row["notes"].append("the evidence changed since the case was written (evidence_hash differs)")

    totals = {"passed": 0, "failed": 0, "not_evaluated": 0, "judged": 0, "proposed": 0, "cases_without_criteria": 0}
    for row in rows:
        totals["proposed"] += row["proposed"]
        totals["cases_without_criteria"] += row["approved"] == 0
        for c in row["criteria"]:
            res = c["candidate"]
            if not c["approved"]:
                continue
            if res is None:
                totals["not_evaluated"] += 1
            elif res.get("judged"):
                totals["judged"] += 1
            else:
                totals[{PASS: "passed", FAIL: "failed"}.get(res["status"], "not_evaluated")] += 1

    fixes = [r for r in rows if r["role"] == "fix"]
    guards = [r for r in rows if r["role"] == "guard"]
    failed_fixes = [r["id"] for r in fixes if r["in_run"] and any(
        c["approved"] and c["candidate"] and not c["candidate"].get("judged") and c["candidate"]["status"] == FAIL for c in r["criteria"])]
    regressions = [r["id"] for r in guards if r.get("state") == "regressed"]
    result = {
        "schema": "langreplay.report/v1", "generated": now_iso(),
        "run": {"id": run_id, "target": run.get("target"), "environment": run.get("environment"),
                "build": run.get("build") or {}, "build_label": describe(run.get("build")), "started": run.get("started")},
        "baseline_run": baseline_run, "ran": ran, "behaviour": behaviour, "criteria": totals,
        "guards": {"total": guards_total, "passing": guards_passing,
                   "not_evaluated": sum(r.get("state") == "not_evaluated" for r in guards)},
        "cases": rows, "failed_fixes": failed_fixes, "regressions": regressions,
        "fixed": [r["id"] for r in fixes if r.get("level") in ("fixed", "guarded")],
    }
    return result


def strip_private(result: dict[str, Any]) -> dict[str, Any]:
    """The result without the working objects, ready to be written as JSON."""
    out = dict(result)
    out["cases"] = [{k: v for k, v in row.items() if not k.startswith("_")} for row in result["cases"]]
    return out


def record(result: dict[str, Any]) -> list[str]:
    """Append one proof per measured case to its proofs.yaml. Returns the files written."""
    written: list[str] = []
    for row in result["cases"]:
        if not row["in_run"]:
            continue
        proof = {
            "kind": "verification", "ran": result["generated"], "run": result["run"]["id"],
            "build": result["run"]["build_label"], "environment": result["run"]["environment"],
            "criteria": {c["id"]: (c["candidate"]["status"] if c["candidate"] else NOT_EVALUATED) for c in row["criteria"] if c["approved"]},
        }
        proof["level" if row["role"] == "fix" else "state"] = row.get("level") if row["role"] == "fix" else row.get("state")
        if row["role"] == "fix":
            proof["guards"] = f"{result['guards']['passing']}/{result['guards']['total']}"
        written.append(str(record_proof(row["_case"], proof)))
    return written


def exit_code(result: dict[str, Any], fail_on: str = "any") -> int:
    """0 when nothing the caller asked about failed; 1 otherwise. `fail_on`: any | criteria | regression | none."""
    if fail_on in ("any", "criteria") and result["failed_fixes"]:
        return 1
    if fail_on in ("any", "regression") and result["regressions"]:
        return 1
    return 0
