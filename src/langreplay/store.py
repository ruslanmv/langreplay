"""The local store: plain files under `.langreplay/` (git-ignored).

    .langreplay/
      traces/<trace id>.json          the original evidence, as imported
      runs/<run id>/run.json          what was replayed, against what, built from what
      runs/<run id>/<trace id>.json   the candidate of each original

Evidence stays here. A case file in git holds a pointer to a trace and a hash of it, never the trace's text.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .model import Trace

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def safe_name(value: str) -> str:
    return _UNSAFE.sub("_", value)[:150] or "_"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.traces = root / "traces"
        self.runs = root / "runs"

    def ensure(self) -> None:
        """Create the store. It ignores itself in git, so evidence cannot be committed by accident."""
        self.root.mkdir(parents=True, exist_ok=True)
        ignore = self.root / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# Evidence stays local: traces can hold customer text.\n*\n", encoding="utf-8")

    # -- originals ---------------------------------------------------------------------------------------------
    def save_trace(self, trace: Trace) -> Path:
        self.ensure()
        self.traces.mkdir(parents=True, exist_ok=True)
        path = self.traces / f"{safe_name(trace.id)}.json"
        path.write_text(json.dumps(trace.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    def trace_ids(self) -> list[str]:
        if not self.traces.is_dir():
            return []
        return sorted(json.loads(p.read_text(encoding="utf-8"))["id"] for p in self.traces.glob("*.json"))

    def resolve(self, ref: str) -> str:
        """A full trace id from an id or a unique prefix of one."""
        ids = self.trace_ids()
        if ref in ids:
            return ref
        hits = [i for i in ids if i.startswith(ref)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise LookupError(f"no imported trace `{ref}` (run `langreplay list`)")
        raise LookupError(f"`{ref}` matches {len(hits)} traces: {', '.join(hits[:5])}")

    def load_trace(self, ref: str) -> Trace:
        path = self.traces / f"{safe_name(self.resolve(ref))}.json"
        return Trace.from_dict(json.loads(path.read_text(encoding="utf-8")))

    # -- runs --------------------------------------------------------------------------------------------------
    def new_run(self, *, target: str, role: str, build: dict[str, Any], environment: str | None = None) -> str:
        self.ensure()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        run_id, n = stamp, 1
        while (self.runs / run_id).exists():
            n += 1
            run_id = f"{stamp}-{n}"
        (self.runs / run_id).mkdir(parents=True)
        self.write_run(run_id, {"id": run_id, "target": target, "environment": environment, "role": role,
                                "build": build, "started": now_iso(), "finished": None, "traces": []})
        return run_id

    def write_run(self, run_id: str, manifest: dict[str, Any]) -> None:
        (self.runs / run_id / "run.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    def run(self, run_id: str) -> dict[str, Any]:
        path = self.runs / run_id / "run.json"
        if not path.is_file():
            raise LookupError(f"no run `{run_id}` (runs: {', '.join(self.run_ids()[-5:]) or 'none'})")
        return json.loads(path.read_text(encoding="utf-8"))

    def run_ids(self) -> list[str]:
        if not self.runs.is_dir():
            return []
        return sorted(p.name for p in self.runs.iterdir() if (p / "run.json").is_file())

    def latest_run(self, role: str | None = None) -> str | None:
        for run_id in reversed(self.run_ids()):
            if role is None or self.run(run_id).get("role") == role:
                return run_id
        return None

    def save_candidate(self, run_id: str, original_id: str, candidate: Trace) -> None:
        path = self.runs / run_id / f"{safe_name(original_id)}.json"
        path.write_text(json.dumps(candidate.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def load_candidate(self, run_id: str, original_id: str) -> Trace | None:
        path = self.runs / run_id / f"{safe_name(original_id)}.json"
        if not path.is_file():
            return None
        return Trace.from_dict(json.loads(path.read_text(encoding="utf-8")))
