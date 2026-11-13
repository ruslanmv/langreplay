"""The build a result was measured on. A verdict without it says nothing about what to ship.

A fingerprint is what could be read, never a guess: the commit of the agent's checkout (when `--repo` points at
one), whether that checkout had uncommitted changes, and the labels the caller gave (`--label model=...`).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def _git(repo: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.decode("utf-8", "replace").strip() if proc.returncode == 0 else None


def build_of(repo: Path | None = None, labels: dict[str, str] | None = None) -> dict[str, Any]:
    build: dict[str, Any] = {}
    if repo is not None:
        commit = _git(repo, "rev-parse", "--short=12", "HEAD")
        if commit:
            build["commit"] = commit
            build["branch"] = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
            build["dirty"] = bool(_git(repo, "status", "--porcelain"))
        else:
            build["commit"] = None
            build["note"] = f"{repo} is not a git checkout with a commit"
    if labels:
        build["labels"] = dict(sorted(labels.items()))
    return build


def describe(build: dict[str, Any] | None) -> str:
    """One line for a report: `git:4c1e9a2+dirty model=x`, or `build not recorded`."""
    if not build:
        return "build not recorded"
    parts = []
    if build.get("commit"):
        parts.append(f"git:{build['commit']}" + ("+dirty" if build.get("dirty") else ""))
    parts += [f"{k}={v}" for k, v in (build.get("labels") or {}).items()]
    return " ".join(parts) or "build not recorded"
