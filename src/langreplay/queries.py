"""What LangReplay knows, as plain JSON answers: the read side the MCP server uses, and the UI's API will.

Every answer is masked with the project's masking rules, and long values are cut with a note saying so. Nothing
here reveals a value, approves a criterion or changes a setting. The few writes (`propose_case`, `start_replay`,
`record_proofs`) are separate methods so a caller can offer them only when the project allows it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .cases import load_cases, load_proofs, propose, save_case
from .checks import CHECKS, DESCRIPTIONS, OPTIONAL, REQUIRED, View, run_check
from .claims import LEVELS, check_anchor
from .compare import compare
from .config import Config, ConfigError
from .fingerprint import build_of, describe
from .masking import Masker, clip
from .model import Trace
from .outcomes import outcome_of
from .replay import replay
from .sources import StepRules, make_source
from .store import Store, safe_name
from .targets import Target
from .verify import _settings, record, strip_private, verify

MAX_TEXT = 4000            # characters of one string value in an answer
MAX_REPLAY = 100           # traces one start_replay may run
ANCHORS = {
    "step:<id>": "a step with that id exists",
    "step:<kind>/<name>": "at least one step of that kind and name ran (kind: llm, tool, retrieval, route, stage)",
    "step:<kind>/<name>#<n>": "the n-th such step exists",
    "step:<kind>/<name>#absent": "no such step ran",
    "trace:<path>": "the field exists, e.g. trace:input.customer.plan",
    "trace:<path>~<text>": "the field exists and contains the text",
}


def cap(value: Any, limit: int = MAX_TEXT) -> Any:
    """Long strings cut, saying how long they were; structure kept."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"… [cut: {len(value)} characters]"
    if isinstance(value, dict):
        return {k: cap(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [cap(v, limit) for v in value]
    return value


class Project:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.store = Store(config.store_dir)
        self.masker = Masker(config.section("masking"))
        self.rules = config.data.get("outcomes") or None

    @classmethod
    def find(cls, root: Path | None = None) -> "Project":
        return cls(Config.find(root))

    def _rel(self, path: Path | str) -> str:
        p = Path(path)
        try:
            return p.resolve().relative_to(self.config.root).as_posix()
        except ValueError:
            return p.as_posix()

    def _outcome(self, trace: Trace) -> dict[str, Any]:
        d = outcome_of(trace, self.rules).to_dict()
        d["reason"] = self.masker.text(d["reason"]) if d["reason"] else None
        return d

    def _cases_by_trace(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for c in load_cases(self.config.cases_dir):
            out.setdefault(c.trace, []).append(c.id)
        return out

    def _latest_verify(self) -> tuple[dict[str, Any] | None, str | None]:
        run_id = self.store.latest_run("candidate")
        if run_id is None:
            return None, "not measured: there is no candidate run yet"
        return verify(self.config, self.store, run_id=run_id), None

    # -- traces --------------------------------------------------------------------------------------------------
    def traces(self, limit: int = 100) -> dict[str, Any]:
        cases = self._cases_by_trace()
        ids = self.store.trace_ids()
        rows = []
        for trace_id in ids[:limit]:
            t = self.store.load_trace(trace_id)
            rows.append({"id": t.id, "source": t.source, "ended": self._outcome(t), "steps": len(t.steps),
                         "reviews": len(t.scores), "cases": cases.get(t.id, []),
                         "input": clip(self.masker.text(self.masker.value(t.input)), 160)})
        return {"traces": rows, "total": len(ids), "shown": len(rows)}

    def trace(self, ref: str) -> dict[str, Any]:
        t = self.store.load_trace(ref)
        m = self.masker
        steps = []
        for s in t.steps:
            step: dict[str, Any] = {"id": s.id, "kind": s.kind, "name": s.name, "parent_id": s.parent_id, "status": s.status}
            if s.error:
                step["error"] = m.text(s.error)
            if s.duration_s is not None:
                step["duration_s"] = s.duration_s
            if s.kind == "llm":
                step["asks"] = [{"tool": r.tool, "args": m.value(r.args), "id": r.id} for r in s.requests]
                if s.text:
                    step["text"] = m.text(s.text)
            else:
                if s.input is not None:
                    step["input"] = m.value(s.input)
                if s.output is not None:
                    step["output"] = m.value(s.output)
                if s.tool_call_id:
                    step["tool_call_id"] = s.tool_call_id
            steps.append(step)
        return cap({
            "id": t.id, "name": t.name, "source": t.source, "started": t.started, "replay_of": t.replay_of,
            "ended": self._outcome(t), "error": m.text(t.error) if t.error else None,
            "input": m.value(t.input), "output": m.value(t.output),
            "reviews": [{"name": r.get("name"), "value": r.get("value"), "comment": m.text(r.get("comment") or "")} for r in t.scores],
            "cases": self._cases_by_trace().get(t.id, []), "steps": steps, "masked": True,
        })

    # -- cases ---------------------------------------------------------------------------------------------------
    def cases(self) -> dict[str, Any]:
        result, why = self._latest_verify()
        measured = {r["id"]: r for r in (result or {}).get("cases", [])}
        rows = []
        for c in load_cases(self.config.cases_dir):
            row = measured.get(c.id) or {}
            rows.append({
                "id": c.id, "role": c.role, "title": self.masker.text(c.title), "trace": c.trace,
                "approved": len(c.approved), "proposed": len(c.proposed),
                "claim": (row.get("level") if c.role == "fix" else row.get("state")) if row.get("in_run") else None,
            })
        return {"cases": rows, "measured_on": result["run"]["id"] if result else None, "note": why}

    def case(self, case_id: str, run: str | None = None) -> dict[str, Any]:
        case = next((c for c in load_cases(self.config.cases_dir) if c.id == case_id), None)
        if case is None:
            raise LookupError(f"no case `{case_id}` (list them with list_cases)")
        if run:
            result, why = verify(self.config, self.store, run_id=run), None
        else:
            result, why = self._latest_verify()
        row = next((r for r in (result or {}).get("cases", []) if r["id"] == case_id), None)
        measured: dict[str, Any] | None = None
        if row and row["in_run"]:
            measured = self._mask_case_row(strip_private({"cases": [row]})["cases"][0])
            measured["run"] = result["run"]["id"]  # type: ignore[index]
            measured["build"] = result["run"]["build_label"]  # type: ignore[index]
            measured.pop("comparison", None)
        elif result is not None:
            why = f"not measured: run {result['run']['id']} did not replay this case's trace"
        definition = case.to_dict()
        definition["title"] = self.masker.text(case.title)
        return cap({"case": definition, "proofs": load_proofs(case), "measured": measured, "note": None if measured else why,
                    "ladder": list(LEVELS[1:])})

    # -- runs ----------------------------------------------------------------------------------------------------
    def runs(self, limit: int = 30) -> dict[str, Any]:
        ids = list(reversed(self.store.run_ids()))
        rows = []
        for run_id in ids[:limit]:
            run = self.store.run(run_id)
            rows.append({"id": run_id, "role": run.get("role"), "target": run.get("target"), "environment": run.get("environment"),
                         "build": describe(run.get("build")), "started": run.get("started"), "finished": run.get("finished"),
                         "traces": len(run.get("traces") or [])})
        return {"runs": rows, "total": len(ids), "shown": len(rows)}

    def run_report(self, run: str | None = None, baseline: str | None = None) -> dict[str, Any]:
        result = strip_private(verify(self.config, self.store, run_id=run, baseline_run=baseline))
        result["cases"] = [self._mask_case_row(r) for r in result["cases"]]
        return cap(result)

    def _mask_case_row(self, row: dict[str, Any]) -> dict[str, Any]:
        m = self.masker
        out = dict(row)
        out["title"] = m.text(row.get("title") or "")
        out["notes"] = [m.text(n) for n in row.get("notes") or []]
        if row.get("cause"):
            out["cause"] = m.text(row["cause"])
        if row.get("anchors"):
            out["anchors"] = [{**a, "anchor": m.text(a["anchor"]), "reason": m.text(a["reason"])} for a in row["anchors"]]
        crits = []
        for c in row.get("criteria") or []:
            c = dict(c)
            for side in ("original", "baseline", "candidate"):
                if c.get(side):
                    c[side] = {**c[side], "detail": m.text(c[side].get("detail") or "")}
            crits.append(c)
        out["criteria"] = crits
        comp = row.get("comparison")
        if comp:
            out["comparison"] = {k: comp.get(k) for k in ("verdict", "routing_changed", "answer_changed", "flow_changed", "tool_drift")}
            out["comparison"]["candidate_ended"] = self._mask_outcome(comp["candidate"]["outcome"])
        return out

    def _mask_outcome(self, outcome: dict[str, Any]) -> dict[str, Any]:
        return {**outcome, "reason": self.masker.text(outcome["reason"]) if outcome.get("reason") else None}

    # -- comparison ----------------------------------------------------------------------------------------------
    def comparison(self, ref: str, run: str | None = None, all_rows: bool = False) -> dict[str, Any]:
        case = next((c for c in load_cases(self.config.cases_dir) if c.id == ref), None)
        trace_id = case.trace if case else self.store.resolve(ref)
        run_id = run or self.store.latest_run("candidate") or self.store.latest_run()
        if run_id is None:
            raise ConfigError("there is no run yet: replay first")
        candidate = self.store.load_candidate(run_id, trace_id)
        if candidate is None:
            raise LookupError(f"run {run_id} did not replay trace {trace_id}")
        comp = compare(self.store.load_trace(trace_id), candidate, **_settings(self.config))
        m = self.masker
        comp["original"]["outcome"] = self._mask_outcome(comp["original"]["outcome"])
        comp["candidate"]["outcome"] = self._mask_outcome(comp["candidate"]["outcome"])
        al = comp["alignment"]
        if al is not None:
            rows = []
            for i, r in enumerate(al["rows"]):
                if not all_rows and r["verdict"] == "same" and i != al["first_divergence"]:
                    continue
                r = dict(r)
                for side in ("original", "candidate"):
                    if r.get(side) and "args" in r[side]:
                        r[side] = {**r[side], "args": m.value(r[side]["args"])}
                    if r.get(side) and "text" in r[side]:
                        r[side] = {**r[side], "text": m.text(r[side]["text"])}
                r["diff"] = [{**d, **({"a": m.value(d["a"])} if "a" in d else {}), **({"b": m.value(d["b"])} if "b" in d else {})}
                             for d in r["diff"]]
                r["index"] = i
                rows.append(r)
            al = {**al, "rows": rows, "rows_shown": "all" if all_rows else "changed only (all_rows=true shows every step)"}
            comp["alignment"] = al
        comp["run"] = run_id
        comp["case"] = case.id if case else None
        return cap(comp)

    # -- builds and failures -------------------------------------------------------------------------------------
    def builds(self, limit: int = 50) -> dict[str, Any]:
        groups: dict[str, dict[str, Any]] = {}
        for run_id in list(reversed(self.store.run_ids()))[:limit]:
            run = self.store.run(run_id)
            build = run.get("build") or {}
            label = describe(build)
            g = groups.setdefault(label, {"build": label, "commit": build.get("commit"), "branch": build.get("branch"),
                                          "uncommitted": build.get("dirty"), "labels": build.get("labels") or {}, "runs": []})
            g["runs"].append({"id": run_id, "role": run.get("role"), "target": run.get("target"),
                              "environment": run.get("environment"), "started": run.get("started")})
        out = []
        for g in groups.values():
            latest = next((r["id"] for r in g["runs"] if r["role"] == "candidate"), None)
            if latest is None:
                g["measured"] = None
                g["note"] = "no candidate run of this build"
            else:
                res = verify(self.config, self.store, run_id=latest)
                g["measured"] = {"run": latest, "fixes_verified": res["fixed"], "fix_cases_failing": res["failed_fixes"],
                                 "guards": res["guards"], "regressions": res["regressions"], "failed_to_run": res["ran"]["failed"]}
            out.append(g)
        return {"builds": out, "order": "last measured first; no build is labelled best"}

    def failures(self, run: str | None = None) -> dict[str, Any]:
        run_id = run or self.store.latest_run("candidate") or self.store.latest_run()
        if run_id is None:
            raise ConfigError("there is no run yet: replay first")
        manifest = self.store.run(run_id)
        cases = self._cases_by_trace()
        m = self.masker
        failed, tool_errors = [], []
        for trace_id in manifest.get("traces") or []:
            cand = self.store.load_candidate(run_id, trace_id)
            if cand is None:
                continue
            ended = outcome_of(cand, self.rules)
            bad = [s for s in cand.steps if s.status in ("error", "open")]
            if ended.kind == "failed":
                first = bad[0] if bad else None
                failed.append({
                    "trace": trace_id, "cases": cases.get(trace_id, []), "ended": self._mask_outcome(ended.to_dict()),
                    "error": m.text(cand.error) if cand.error else None, "steps_recorded": cand.metadata.get("steps"),
                    "failing_step": {"kind": first.kind, "name": first.name, "status": first.status,
                                     "error": m.text(first.error or ""), "duration_s": first.duration_s} if first else None,
                })
            else:
                tool_errors += [{"trace": trace_id, "tool": s.name, "kind": s.kind, "status": s.status, "error": m.text(s.error or "")}
                                for s in bad if s.kind in ("tool", "retrieval")]
        return cap({"run": run_id, "target": manifest.get("target"), "environment": manifest.get("environment"),
                    "failed_to_run": failed, "tool_errors_the_agent_got_past": tool_errors,
                    "note": "Recorded facts only. A failed run is not a decision of the agent and never counts as a wrong answer. "
                            "Rules that name where a run broke and what it was not are not built yet."})

    @staticmethod
    def check_reference() -> dict[str, Any]:
        return {"checks": [{"check": name, "required": REQUIRED[name], "optional": OPTIONAL.get(name, []), "means": DESCRIPTIONS[name]}
                           for name in CHECKS],
                "anchors": ANCHORS, "roles": {"fix": "fails on the original, must pass on the candidate",
                                              "guard": "passes on the original, must keep passing"}}

    # -- writes --------------------------------------------------------------------------------------------------
    def propose_case(self, trace: str, role: str = "fix", case_id: str | None = None, title: str = "",
                     criteria: list[dict[str, Any]] | None = None, cause: dict[str, Any] | None = None) -> dict[str, Any]:
        if role not in ("fix", "guard"):
            raise ConfigError("role must be fix or guard")
        t = self.store.load_trace(trace)
        case_id = case_id or safe_name(t.id)
        if any(c.id == case_id for c in load_cases(self.config.cases_dir)):
            raise ConfigError(f"case {case_id} already exists")
        case = propose(t, outcome_of(t, self.rules), case_id=case_id, role=role, title=title)
        if criteria is not None:
            clean = []
            for n, crit in enumerate(criteria, start=1):
                if not isinstance(crit, dict):
                    raise ConfigError(f"criterion {n} must be an object")
                if crit.get("check") == "judge":
                    raise ConfigError("a judge criterion runs a command, so it cannot be proposed here: add it to the case file by hand")
                c = {k: v for k, v in crit.items() if k not in ("approved_by", "on")}   # a proposal is never approved
                c.setdefault("id", f"c{n}")
                clean.append(c)
            case.criteria = clean
        if cause:
            case.cause = {"statement": str(cause.get("statement") or ""), "anchors": [str(a) for a in cause.get("anchors") or []]}
        path = save_case(case, self.config.cases_dir)
        view = View(t, outcome_of(t, self.rules))
        on_original = {c["id"]: run_check(view, c).to_dict() for c in case.criteria}
        warnings = []
        for c in case.criteria:
            status = on_original[c["id"]]["status"]
            if role == "fix" and status == "pass":
                warnings.append(f"{c['id']} passes on the original: it does not describe the failure, so passing it later proves no fix")
            if role == "guard" and status == "fail":
                warnings.append(f"{c['id']} fails on the original: a guard should describe behaviour that worked")
        if role == "fix" and not case.criteria:
            warnings.append("no criteria yet: write what a correct run must do")
        return cap({
            "written": self._rel(path), "case": case.to_dict(),
            "on_original": {k: {**v, "detail": self.masker.text(v["detail"])} for k, v in on_original.items()},
            "anchors": [check_anchor(a, t).to_dict() for a in case.cause.get("anchors") or []],
            "warnings": warnings,
            "approval": "none of these criteria is approved; a person approves them with `langreplay case approve`",
        })

    def start_replay(self, target: str, cases: list[str] | None = None, traces: list[str] | None = None,
                     role: str = "candidate", labels: dict[str, str] | None = None) -> dict[str, Any]:
        if role not in ("candidate", "baseline"):
            raise ConfigError("role must be candidate or baseline")
        tgt = Target(self.config.target(target))           # refuses production and unknown targets
        known = load_cases(self.config.cases_dir)
        if traces:
            ids = [self.store.resolve(t) for t in traces]
        elif cases:
            by_id = {c.id: c.trace for c in known}
            missing = [c for c in cases if c not in by_id]
            if missing:
                raise LookupError(f"no case {', '.join(missing)}")
            ids = [by_id[c] for c in cases]
        else:
            stored = set(self.store.trace_ids())
            ids = [c.trace for c in known if c.trace in stored]
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise ConfigError("nothing to replay: no cases or traces given, and no case points at an imported trace")
        if len(ids) > MAX_REPLAY:
            raise ConfigError(f"{len(ids)} traces: one call replays at most {MAX_REPLAY}; use the command line for more")
        repo = tgt.config.get("repo")
        build = build_of((self.config.root / str(repo)) if repo else None, {str(k): str(v) for k, v in (labels or {}).items()})
        source = make_source(self.config.section("source")) if self.config.data.get("source") else None
        originals = [self.store.load_trace(i) for i in ids]
        run_id = replay(originals, tgt, self.store, role=role, build=build, rules=StepRules(self.config.section("steps")), source=source)
        rows = []
        for o in originals:
            cand = self.store.load_candidate(run_id, o.id)
            rows.append({"trace": o.id, "original_ended": self._outcome(o), "candidate_ended": self._outcome(cand) if cand else None})
        return {"run": run_id, "target": tgt.name, "environment": tgt.environment, "role": role, "build": describe(build),
                "traces": rows, "next": "get_run_report measures this run against the cases"}

    def record_proofs(self, run: str | None = None) -> dict[str, Any]:
        result = verify(self.config, self.store, run_id=run)
        written = [self._rel(p) for p in record(result)]
        return {"run": result["run"]["id"], "build": result["run"]["build_label"], "written": written,
                "fixed": result["fixed"], "fix_cases_failing": result["failed_fixes"], "regressions": result["regressions"]}
