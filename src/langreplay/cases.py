"""Case files: one production failure, or one behaviour to protect, as a small file next to the agent's code.

    cases/<id>/case.yaml     written by people (and proposed by `langreplay case new`): what failed, the criteria
    cases/<id>/proofs.yaml   written by `langreplay verify --record`: what was measured, on which build

    id: ebook-return-wrong-format
    role: fix                          # fix: failed in production, must pass now. guard: worked, must keep working
    title: Printed-book return steps for an e-book
    source: {trace: 7f3a9c..., store: langfuse}
    evidence_hash: sha256:...          # the evidence the criteria were written against
    cause:
      statement: The shop's policies were searched before the order was read.
      anchors: ["step:tool/get_order#absent", "step:tool/search_policies#1"]
    criteria:
      - {id: c1, check: tool_called, tool: get_order, before: search_policies, approved_by: jordan, on: 2026-01-15}
      - {id: c2, check: outcome_is, value: replied}          # proposed: counts for nothing until approved

The file holds a pointer to the evidence and a hash of it. The customer's words stay in the trace store.
A criterion counts only once a person approved it (`approved_by`). Nothing is approved automatically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .checks import CHECKS
from .config import ConfigError
from .model import Trace
from .outcomes import Outcome
from .store import safe_name

ROLES = ("fix", "guard")


@dataclass
class Case:
    id: str
    role: str = "fix"
    title: str = ""
    trace: str = ""
    store: str | None = None
    evidence_hash: str | None = None
    cause: dict[str, Any] = field(default_factory=dict)
    criteria: list[dict[str, Any]] = field(default_factory=list)
    path: Path | None = None

    @property
    def approved(self) -> list[dict[str, Any]]:
        return [c for c in self.criteria if c.get("approved_by")]

    @property
    def proposed(self) -> list[dict[str, Any]]:
        return [c for c in self.criteria if not c.get("approved_by")]

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id, "role": self.role}
        if self.title:
            d["title"] = self.title
        d["source"] = {"trace": self.trace, **({"store": self.store} if self.store else {})}
        if self.evidence_hash:
            d["evidence_hash"] = self.evidence_hash
        if self.cause:
            d["cause"] = self.cause
        d["criteria"] = self.criteria
        return d


def _validate(case: Case, where: str) -> None:
    if case.role not in ROLES:
        raise ConfigError(f"{where}: role must be fix or guard, not `{case.role}`")
    if not case.trace:
        raise ConfigError(f"{where}: `source.trace` is missing")
    seen: set[str] = set()
    for n, crit in enumerate(case.criteria, start=1):
        if not isinstance(crit, dict) or "check" not in crit:
            raise ConfigError(f"{where}: criterion {n} needs a `check`")
        if crit["check"] not in CHECKS:
            raise ConfigError(f"{where}: criterion {n} uses unknown check `{crit['check']}` (known: {', '.join(sorted(CHECKS))})")
        crit.setdefault("id", f"c{n}")
        if crit["id"] in seen:
            raise ConfigError(f"{where}: two criteria are called `{crit['id']}`")
        seen.add(crit["id"])


def load_case(path: Path) -> Case:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or "id" not in data:
        raise ConfigError(f"{path}: a case needs an `id`")
    source = data.get("source") or {}
    case = Case(
        id=str(data["id"]), role=str(data.get("role") or "fix"), title=str(data.get("title") or ""),
        trace=str(source.get("trace") or ""), store=source.get("store"), evidence_hash=data.get("evidence_hash"),
        cause=dict(data.get("cause") or {}), criteria=[dict(c) for c in data.get("criteria") or []], path=path,
    )
    _validate(case, str(path))
    return case


def load_cases(cases_dir: Path) -> list[Case]:
    if not cases_dir.is_dir():
        return []
    return [load_case(p) for p in sorted(cases_dir.glob("*/case.yaml"))]


def save_case(case: Case, cases_dir: Path) -> Path:
    _validate(case, case.id)
    folder = cases_dir / safe_name(case.id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "case.yaml"
    path.write_text(yaml.safe_dump(case.to_dict(), sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    case.path = path
    return path


def propose(trace: Trace, outcome: Outcome, *, case_id: str, role: str, title: str = "") -> Case:
    """A new case for a trace, with criteria proposed from what the trace shows. None of them is approved.

    A guard gets what the original did: how it ended, the tools it called, no errors. A fix gets no criteria:
    what "correct" means for a failure is a person's statement, and the original cannot supply it.
    """
    criteria: list[dict[str, Any]] = []
    if role == "guard":
        crit: dict[str, Any] = {"check": "outcome_is", "value": outcome.kind}
        if outcome.reason and outcome.kind != "failed":
            crit["reason"] = outcome.reason
        criteria.append(crit)
        seen: list[str] = []
        for step in trace.steps:
            if step.kind in ("tool", "retrieval") and step.name not in seen:
                seen.append(step.name)
        criteria += [{"check": "tool_called", "tool": name} for name in seen[:8]]
        if not any(s.status == "error" for s in trace.steps) and not trace.error:
            criteria.append({"check": "no_error"})
    for n, crit in enumerate(criteria, start=1):
        crit["id"] = f"c{n}"
    return Case(id=case_id, role=role, title=title, trace=trace.id, store=trace.source,
                evidence_hash=trace.evidence_hash(), criteria=[{"id": c.pop("id"), **c} for c in criteria])


def approve(case: Case, by: str, on: str, ids: list[str] | None = None) -> list[str]:
    """Mark criteria as approved by a person. Returns the ids approved now."""
    done: list[str] = []
    known = {c["id"] for c in case.criteria}
    for wanted in ids or []:
        if wanted not in known:
            raise ConfigError(f"case {case.id} has no criterion `{wanted}` (it has: {', '.join(sorted(known))})")
    for crit in case.criteria:
        if (ids is None or crit["id"] in ids) and not crit.get("approved_by"):
            crit["approved_by"], crit["on"] = by, on
            done.append(crit["id"])
    return done


def proofs_path(case: Case) -> Path:
    if case.path is None:
        raise ConfigError(f"case {case.id} was not loaded from a file")
    return case.path.parent / "proofs.yaml"


def load_proofs(case: Case) -> list[dict[str, Any]]:
    path = proofs_path(case)
    if not path.is_file():
        return []
    return list(yaml.safe_load(path.read_text(encoding="utf-8")) or [])


def record_proof(case: Case, proof: dict[str, Any]) -> Path:
    path = proofs_path(case)
    proofs = load_proofs(case) + [proof]
    path.write_text("# Written by `langreplay verify --record`. One entry per measurement; do not edit by hand.\n"
                    + yaml.safe_dump(proofs, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    return path
