"""Probes: the port for experiments that isolate a cause.

A probe reruns one thing alone and reports whether the result flipped. The first planned probe retests a failed
tool call by itself, read-only, with the original arguments: if the tool answers, the tool was not the cause; if
it fails the same way, it was. No probe ships yet. The port and the proof it writes are here so that one can be
added without touching the ladder: `verify` raises a case to `isolated` when its proofs hold an isolation entry
whose result flipped.

A probe must be safe by construction: it runs only against a target that is declared non-production, only tools
on an explicit allow-list of read-only tools, and only after a person approved the plan.
"""

from __future__ import annotations

from typing import Any, Protocol

from .store import now_iso


class Probe(Protocol):
    name: str

    def plan(self, case_id: str, evidence: dict[str, Any]) -> list[dict[str, Any]]:
        """The experiments this probe proposes for a case. Nothing runs here."""
        ...

    def run(self, experiment: dict[str, Any]) -> dict[str, Any]:
        """Run one approved experiment. Returns at least `{"flipped": bool, "detail": str}`."""
        ...


def isolation_proof(*, probe: str, changed: str, flipped: bool, detail: str, approved_by: str) -> dict[str, Any]:
    """The proofs.yaml entry of one experiment: what was changed, whether the result flipped, who approved it."""
    return {"kind": "isolation", "ran": now_iso(), "probe": probe, "changed": changed, "flipped": bool(flipped),
            "detail": detail, "approved_by": approved_by}
