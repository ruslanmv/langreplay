"""Repair attempts: one durable record per attempt to fix a case, with an append-only, hash-chained audit trail.

    .langreplay/repairs/<attempt id>/
      attempt.json        the current state (rewritten on every change, from the events)
      events.jsonl        every event, in order; each line carries the hash of the line before it
      evidence.json       the sanitized evidence package, written once (its id is its hash)
      plan.json           the plan as the repair service returned it, written once
      patch-<n>.diff      each candidate patch, written once and never changed (a retry adds the next one)
      verification.json   what LangReplay measured on the patched build

The state only moves through the transitions below, and only an event can move it. Nothing here calls a model:
an attempt is "verified" only when LangReplay's own replay says so, never because a coding agent said it worked.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..store import now_iso, safe_name

# state -> the states it may move to
TRANSITIONS: dict[str, set[str]] = {
    "created": {"planning", "cancelled", "failed"},
    "planning": {"plan_ready", "failed", "cancelled"},
    "plan_ready": {"approved", "rejected", "cancelled"},
    "approved": {"implementing", "cancelled", "failed"},
    "implementing": {"patch_ready", "failed", "cancelled"},
    "patch_ready": {"verifying", "cancelled", "failed"},
    "verifying": {"verified", "not_fixed", "not_verified", "replay_failed", "failed", "cancelled"},
    "verified": {"pr_draft"},
    "not_fixed": {"approved"},          # another attempt at the code needs a new approval
    "not_verified": {"pr_draft", "approved"},
    "replay_failed": {"approved", "verifying"},
    "failed": {"approved", "planning"},
    "rejected": set(), "cancelled": set(), "pr_draft": set(),
}
TERMINAL = {"rejected", "cancelled", "pr_draft"}
NEEDS_APPROVAL = {"approved"}          # entering these states requires a person


class AttemptError(Exception):
    """An attempt cannot do what was asked: a refused transition, a missing approval, an unknown attempt."""


def _new_id() -> str:
    return "rep-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


class Attempts:
    def __init__(self, store_root: Path) -> None:
        self.root = store_root / "repairs"

    def _dir(self, attempt_id: str) -> Path:
        path = self.root / safe_name(attempt_id)
        if not (path / "attempt.json").is_file():
            raise AttemptError(f"no repair attempt `{attempt_id}`")
        return path

    # -- reading ---------------------------------------------------------------------------------------------------
    def get(self, attempt_id: str) -> dict[str, Any]:
        return json.loads((self._dir(attempt_id) / "attempt.json").read_text(encoding="utf-8"))

    def events(self, attempt_id: str) -> list[dict[str, Any]]:
        path = self._dir(attempt_id) / "events.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def for_case(self, case_id: str) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        out = []
        for folder in sorted(self.root.iterdir(), reverse=True):
            f = folder / "attempt.json"
            if f.is_file():
                a = json.loads(f.read_text(encoding="utf-8"))
                if a["case"] == case_id:
                    out.append(a)
        return out

    def read_file(self, attempt_id: str, name: str) -> Any:
        if name not in ("evidence.json", "plan.json", "verification.json") and not re.fullmatch(r"patch-\d+\.diff", name):
            raise AttemptError(f"no file {name} in an attempt")
        path = self._dir(attempt_id) / name
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
        return text if name.endswith(".diff") else json.loads(text)

    def read_patch(self, attempt_id: str) -> str | None:
        """The attempt's current patch: the one its record names."""
        patch = self.get(attempt_id).get("patch") or {}
        return self.read_file(attempt_id, patch["file"]) if patch.get("file") else None

    def verify_chain(self, attempt_id: str) -> bool:
        """Every event's `prev` is the hash of the line before it: the trail was not edited."""
        path = self._dir(attempt_id) / "events.jsonl"
        prev = "genesis"
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            if json.loads(line).get("prev") != prev:
                return False
            prev = hashlib.sha256(line.encode("utf-8")).hexdigest()
        return True

    # -- writing ---------------------------------------------------------------------------------------------------
    def create(self, *, case_id: str, evidence: dict[str, Any], repo: dict[str, Any], actor: str, adapter: str) -> dict[str, Any]:
        attempt_id = _new_id()
        folder = self.root / attempt_id
        folder.mkdir(parents=True)
        self._write_once(folder / "evidence.json", json.dumps(evidence, ensure_ascii=False, indent=1))
        record = {
            "id": attempt_id, "case": case_id, "state": "created", "created": now_iso(), "updated": now_iso(), "created_by": actor,
            "evidence_id": evidence["evidence_id"], "case_evidence_hash": evidence["case"]["evidence_hash"],
            "repository": repo, "adapter": adapter,
            "selfrepair_job_id": None, "gitpilot_run_id": None, "coder": None,
            "plan": None, "approvals": [], "changed_files": [], "patch": None,
            "static_checks": None, "replay_run": None, "verification": None,
            "pr": None, "errors": [], "retries": 0,
        }
        (folder / "attempt.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "events.jsonl").write_text("", encoding="utf-8")
        self.event(attempt_id, "created", actor, {"evidence_id": evidence["evidence_id"], "repository": repo})
        return self.get(attempt_id)

    @staticmethod
    def _write_once(path: Path, text: str) -> None:
        if path.exists():
            if path.read_text(encoding="utf-8") != text:
                raise AttemptError(f"{path.name} is written once and never changed")
            return
        path.write_text(text, encoding="utf-8")

    def save_patch(self, attempt_id: str, text: str) -> dict[str, str]:
        """Each patch the service produces is kept in its own file (patch-1.diff, patch-2.diff after a retry, ...),
        written once. Returns its file name and sha256."""
        folder = self._dir(attempt_id)
        name = f"patch-{len(list(folder.glob('patch-*.diff'))) + 1}.diff"
        self._write_once(folder / name, text)
        return {"file": name, "sha256": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()}

    def save_file(self, attempt_id: str, name: str, content: Any) -> str:
        """plan.json (written once) and verification.json. Returns the content's sha256."""
        if name not in ("plan.json", "verification.json"):
            raise AttemptError(f"no file {name} in an attempt")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=1)
        path = self._dir(attempt_id) / name
        if name == "verification.json":
            path.write_text(text, encoding="utf-8")       # a later verification of the same patch may replace it
        else:
            self._write_once(path, text)
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def event(self, attempt_id: str, kind: str, actor: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        folder = self._dir(attempt_id)
        path = folder / "events.jsonl"
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        prev = hashlib.sha256(lines[-1].encode("utf-8")).hexdigest() if lines else "genesis"
        entry = {"seq": len(lines) + 1, "at": now_iso(), "kind": kind, "actor": actor, "data": data or {}, "prev": prev}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        return entry

    def update(self, attempt_id: str, actor: str, *, to: str | None = None, note: str | None = None, **fields: Any) -> dict[str, Any]:
        """Change fields and, optionally, move the state. A move that is not allowed raises AttemptError."""
        record = self.get(attempt_id)
        if to is not None and to != record["state"]:
            if to not in TRANSITIONS.get(record["state"], set()):
                raise AttemptError(f"attempt {attempt_id} cannot go from {record['state']} to {to}")
            if to in NEEDS_APPROVAL and not fields.get("_approval"):
                raise AttemptError(f"{to} needs a person's approval")
        approval = fields.pop("_approval", None)
        if approval:
            record["approvals"].append(approval)
        error = fields.pop("_error", None)
        if error:
            record["errors"].append({"at": now_iso(), **error})
        record.update(fields)
        previous = record["state"]
        if to is not None:
            record["state"] = to
        record["updated"] = now_iso()
        tmp = self._dir(attempt_id) / "attempt.json.tmp"
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._dir(attempt_id) / "attempt.json")
        data: dict[str, Any] = {"from": previous, "to": record["state"]} if to else {}
        data.update({k: v for k, v in fields.items() if k in ("selfrepair_job_id", "gitpilot_run_id", "replay_run", "pr", "changed_files")})
        if approval:
            data["approval"] = approval
        if error:
            data["error"] = error
        if note:
            data["note"] = note
        self.event(attempt_id, "state" if to else "update", actor, data)
        return record
