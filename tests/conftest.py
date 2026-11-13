"""Fixtures shared by several test modules."""

import os
import sys
from pathlib import Path

import pytest
import yaml
from helpers import AGENT, git

from langreplay import demo
from langreplay.fingerprint import build_of
from langreplay.replay import replay
from langreplay.store import Store
from langreplay.targets import Target

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The demo project, its baseline run, and an agent repository whose fix is a one-line patch."""
    monkeypatch.setenv("PYTHONPATH", SRC + os.pathsep + os.environ.get("PYTHONPATH", ""))
    root = tmp_path / "project"
    config = demo.build(root)
    store = Store(config.store_dir)
    replay([store.load_trace(i) for i in store.trace_ids()], Target(config.target("v1")), store, role="baseline",
           build=build_of(None, {"agent": "v1"}))
    repo = root / "agent-repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "config", "user.name", "test")
    (repo / "agent.py").write_text(AGENT.format(version=1), encoding="utf-8")
    (repo / "README.md").write_text("agent\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "agent v1")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "agent.py").write_text(AGENT.format(version=2), encoding="utf-8")
    patch = git(repo, "diff") + "\n"
    git(repo, "checkout", "-q", "--", "agent.py")
    data = yaml.safe_load((root / "langreplay.yaml").read_text(encoding="utf-8"))
    data["targets"]["candidate"] = {"kind": "command", "environment": "local", "command": [sys.executable, "agent.py"], "cwd": "${workspace}"}
    data["repair"] = {"verify_target": "candidate", "repository": {"path": "agent-repo"}}
    data["masking"]["keys"] = ["order_id", "account"]
    (root / "langreplay.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return {"root": root, "repo": repo, "base": base, "patch": patch}
