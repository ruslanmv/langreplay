"""Small builders for traces in tests. All data is invented."""

from __future__ import annotations

import subprocess
from typing import Any

from langreplay.model import Trace, link_tool_calls


def llm(step_id: str, asks: list[tuple[str, Any, str | None]] | None = None, text: str | None = None, parent: str | None = None) -> dict[str, Any]:
    return {"id": step_id, "kind": "llm", "name": "model", "parent_id": parent, "text": text,
            "requests": [{"tool": t, "args": a, "id": i} for t, a, i in asks or []]}


def tool(step_id: str, name: str, args: Any, output: Any, call_id: str | None = None, *, parent: str | None = None,
         kind: str = "tool", status: str = "ok") -> dict[str, Any]:
    return {"id": step_id, "kind": kind, "name": name, "parent_id": parent, "input": args, "output": output,
            "tool_call_id": call_id, "status": status, "error": "boom" if status == "error" else None}


def stage(step_id: str, name: str, status: str = "ok") -> dict[str, Any]:
    return {"id": step_id, "kind": "stage", "name": name, "status": status}


def trace(trace_id: str, steps: list[dict[str, Any]], *, input: Any = None, output: Any = "ok", error: str | None = None) -> Trace:
    return link_tool_calls(Trace.from_dict({"id": trace_id, "steps": steps, "input": input or {"q": "hi"}, "output": output, "error": error}))


# The agent of the repair tests: version 1 has the bug, version 2 the fix (see conftest.world).
AGENT = """import json, sys
from langreplay.demo import agent

VERSION = {version}   # the bug: version 1 searches before reading the order

print(json.dumps(agent.run(json.load(sys.stdin), version=VERSION)))
"""


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, text=True).stdout.strip()
