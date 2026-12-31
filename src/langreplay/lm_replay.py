"""Redacted repair evidence from a trusted offline store. No targets or judges."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from . import __version__
from .cases import Case, load_cases
from .checks import FAIL, NOT_EVALUATED, PASS
from .config import Config, ConfigError
from .jsonutil import stable_dumps
from .masking import Masker
from .store import Store
from .verify import _evaluate

# An extension must opt in explicitly. Even proposed judge checks can run commands.
OFFLINE = {
    "outcome_is",
    "tool_called",
    "tool_not_called",
    "max_tool_calls",
    "no_error",
    "contains",
    "not_contains",
    "regex",
    "retrieved_contains",
}
SCHEMA = "langreplay.repair-verdict/v1"


def _require(ok):
    if not ok:
        raise ValueError("unavailable offline evidence")


def _digest(value):
    return "sha256:" + hashlib.sha256(stable_dumps(value).encode("utf-8")).hexdigest()


def _cases(config: Config, case_id: str) -> list[Case]:
    available = load_cases(config.cases_dir)
    selected = [c for c in available if c.id == case_id]
    guards = sorted((c for c in available if c.role == "guard"), key=lambda c: c.id)
    _require(len(selected) == 1 and selected[0].role == "fix" and guards)
    cases = selected + guards
    _require(len({c.id for c in cases}) == len(cases) == len({c.trace for c in cases}))
    for case in cases:
        _require(case.approved and case.evidence_hash)
        _require(all(c["check"] in OFFLINE for c in case.criteria))
        _require(all(isinstance(c["id"], str) and c["id"].strip() for c in case.approved))
    return cases


def _revision(config, cases):
    return _digest({"cases": [c.to_dict() for c in cases], "outcomes": config.data.get("outcomes")})


def fixture_revision(config: Config, case_id: str) -> str:
    """Freeze in the independent review checkout before either build runs."""
    return _revision(config, _cases(config, case_id))


def _manifest(store, run_id, role, base_commit, pin, patch_ref=None):
    _require(re.fullmatch(r"[0-9]{8}-[0-9]{6}(?:-[0-9]+)?", run_id))
    run = store.run(run_id)
    _require(run["id"] == run_id and run["role"] == role and run["finished"])
    _require(run["environment"] in ("local", "test"))
    labels = run["build"]["labels"]
    _require(labels["base_commit"] == base_commit and labels["fixture_revision"] == pin)
    _require(labels.get("patch_ref") == patch_ref)
    _require(isinstance(run["traces"], list))
    return run


def _measure(config, store, case, before, after):
    source = store.load_trace(case.trace)
    _require(source.id == case.trace and source.evidence_hash() == case.evidence_hash)
    traces = [source]
    for run in (before, after):
        _require(run["traces"].count(case.trace) == 1)
        replay = store.load_candidate(run["id"], case.trace)
        _require(replay is not None and replay.replay_of == case.trace)
        _require(replay.metadata["run"] == run["id"] and replay.input == source.input)
        _require(replay.source == "replay" and not replay.error)
        traces.append(replay)
    measured = []
    for trace in traces:
        results = _evaluate(case, trace, config.data.get("outcomes") or None)
        approved = [results[c["id"]] for c in case.approved]
        _require(all(not r.get("judged") and r["status"] in (PASS, FAIL) for r in approved))
        measured.append([r["status"] for r in approved])
    original, baseline, candidate = measured
    row = {
        "case_id": _digest(["case", case.id]),
        "criterion_ids": [_digest([case.id, c["id"]]) for c in case.approved],
        "original": FAIL if FAIL in original else PASS,
        "baseline": FAIL if FAIL in baseline else PASS,
        "candidate": FAIL if FAIL in candidate else PASS,
        "reproduced": original == baseline,
    }
    if case.role == "guard":
        row["unchanged"] = len({trace.evidence_hash() for trace in traces}) == 1
    return row


def export_verdict(
    config: Config,
    store: Store,
    *,
    case_id: str,
    fixture_revision: str,
    base_commit: str,
    patch_ref: str,
    baseline_id: str,
    candidate_id: str,
) -> dict[str, Any]:
    """Reuse verify's evaluator on explicitly paired recordings. Never trust a CLI exit code."""
    common = {"schema": SCHEMA, "tool_version": __version__}
    unknown = {**common, "evaluated": False, "status": NOT_EVALUATED, "os_verdict": "uncertain"}
    try:
        cases = _cases(config, case_id)
        _require(_revision(config, cases) == fixture_revision)
        _require(re.fullmatch("[a-f0-9]{40}", base_commit))
        _require(re.fullmatch("sha256:[a-f0-9]{64}", patch_ref))
        _require(baseline_id != candidate_id)
        baseline = _manifest(store, baseline_id, "baseline", base_commit, fixture_revision)
        candidate = _manifest(store, candidate_id, "candidate", base_commit, fixture_revision, patch_ref)
        fix, *guards = [_measure(config, store, case, baseline, candidate) for case in cases]
        passed = (
            fix["reproduced"]
            and fix["baseline"] == FAIL
            and fix["candidate"] == PASS
            and all(g["unchanged"] and g["original"] == g["baseline"] == g["candidate"] == PASS for g in guards)
        )
        status = PASS if passed else FAIL
        verdict = {
            **common,
            **fix,
            "evaluated": True,
            "status": status,
            "os_verdict": status,
            "fixture_revision": fixture_revision,
            "base_commit": base_commit,
            "patch_ref": patch_ref,
            "baseline_id": _digest(["run", baseline_id]),
            "candidate_id": _digest(["run", candidate_id]),
            "guards": guards,
        }
        # A masked identifier would no longer identify the reviewed experiment.
        masked = Masker(config.section("masking")).value(verdict)
        return masked if masked == verdict else unknown
    except (ConfigError, LookupError, OSError, TypeError, ValueError, AttributeError, re.error):
        # Never forward an exception containing a raw trace, check or file path.
        return unknown
