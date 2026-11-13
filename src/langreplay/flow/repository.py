"""A read-only connection to an agent's repository on this machine.

Connecting reads files and asks git three questions (commit, branch, remote). It never imports, installs or runs
anything from the repository, and git is called with the settings that could start a program turned off.
A folder that is not a git checkout can still be connected; its revision then reads "not a git checkout".
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from ..config import ConfigError

SKIP_DIRS = {".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "__pycache__", ".tox", ".mypy_cache", ".ruff_cache",
             ".pytest_cache", "dist", "build", "site-packages", ".langreplay", ".run", ".idea", ".vscode"}
MAX_FILES = 5000
MAX_BYTES = 1_000_000
_CREDENTIALS = re.compile(r"(?<=://)[^/@\s]+@")
_PROVIDERS = (("github.com", "github"), ("gitlab", "gitlab"), ("bitbucket", "bitbucket"), ("dev.azure.com", "azure"))


def _git(root: Path, *args: str) -> str | None:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        proc = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=", "-C", str(root), *args],
                              capture_output=True, timeout=15, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.decode("utf-8", "replace").strip() if proc.returncode == 0 else None


@dataclass
class Repository:
    root: Path
    name: str
    url: str | None
    provider: str
    branch: str | None
    commit: str | None
    dirty: bool | None           # uncommitted changes to tracked files; None when not a git checkout

    def revision(self) -> str:
        if not self.commit:
            return "not a git checkout"
        return f"{self.branch or 'detached'} @ {self.commit[:12]}" + (" + uncommitted changes" if self.dirty else "")

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "path": str(self.root), "url": self.url, "provider": self.provider, "branch": self.branch,
                "commit": self.commit, "dirty": self.dirty, "revision": self.revision()}

    def python_files(self) -> Iterator[Path]:
        """Python files under the root: no dependency folders, no links leading outside, a bounded number."""
        count = 0
        for folder, dirs, files in os.walk(self.root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
            for name in sorted(files):
                path = Path(folder) / name
                if not name.endswith(".py") or path.is_symlink():
                    continue
                try:
                    if path.stat().st_size > MAX_BYTES:
                        continue
                except OSError:
                    continue
                count += 1
                if count > MAX_FILES:
                    return
                yield path

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def read(self, rel: str) -> str:
        """The text of one file inside the repository. A path that leaves the root is refused."""
        path = (self.root / rel).resolve()
        if self.root != path and self.root not in path.parents:
            raise ConfigError(f"{rel} is outside the repository")
        return path.read_text(encoding="utf-8", errors="replace")


def connect(path: str | Path) -> Repository:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise ConfigError(f"{root} is not a folder on this machine")
    top = _git(root, "rev-parse", "--show-toplevel")
    inside = top is not None and Path(top).resolve() in (root, *root.parents)
    commit = _git(root, "rev-parse", "HEAD") if inside else None
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD") if commit else None
    url = _git(root, "config", "--get", "remote.origin.url") if inside else None
    url = _CREDENTIALS.sub("", url) if url else None                      # never keep a token from a remote URL
    status = _git(root, "status", "--porcelain", "--untracked-files=no", "--", ".") if commit else None
    provider = next((p for host, p in _PROVIDERS if url and host in url), "git" if commit else "local folder")
    return Repository(root=root, name=root.name, url=url, provider=provider, branch=None if branch == "HEAD" else branch,
                      commit=commit, dirty=bool(status) if status is not None else None)
