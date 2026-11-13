"""The canonical model every other module reads: Trace -> Step.

A source adapter turns whatever a trace store holds into this shape; nothing above the adapters knows where a
trace came from. The model is deliberately small: a step is something the agent did (asked a model, called a
tool, searched, routed, ran a stage), with what went in, what came out and how it ended.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any

from .jsonutil import stable_dumps

SCHEMA = "langreplay.trace/v1"

# llm: a model call. tool: a tool call. retrieval: a search that returned documents. route: a decision that sends
# the run somewhere. stage: a named part of the agent's pipeline. other: recorded, never compared.
KINDS = ("llm", "tool", "retrieval", "route", "stage", "other")
STATUSES = ("ok", "error", "open")  # open: the step never finished


@dataclass
class ToolRequest:
    """A tool the model asked for in one turn."""

    tool: str
    args: Any = None
    id: str | None = None


@dataclass
class Step:
    id: str
    kind: str
    name: str
    parent_id: str | None = None
    input: Any = None
    output: Any = None
    status: str = "ok"
    error: str | None = None
    started: str | None = None
    duration_s: float | None = None
    tool_call_id: str | None = None          # tool steps: the id of the request that caused this call
    requests: list[ToolRequest] = field(default_factory=list)   # llm steps: the tools this turn asked for
    text: str | None = None                  # llm steps: what the turn said
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return {k: v for k, v in d.items() if v not in (None, [], {}) or k in ("id", "kind", "name")}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Step":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d and k != "requests"}
        reqs = [ToolRequest(**{k: r.get(k) for k in ("tool", "args", "id")}) for r in d.get("requests") or []]
        return cls(**known, requests=reqs)


@dataclass
class Trace:
    id: str
    input: Any = None
    output: Any = None
    name: str | None = None
    source: str | None = None                # where it was imported from: "langfuse", "file", "replay"
    started: str | None = None
    steps: list[Step] = field(default_factory=list)
    scores: list[dict[str, Any]] = field(default_factory=list)   # human or automatic reviews attached to it
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None                 # the run itself failed (not one of its steps)
    replay_of: str | None = None             # a candidate: the id of the original it replays

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA, "id": self.id, "name": self.name, "source": self.source, "started": self.started,
            "replay_of": self.replay_of, "input": self.input, "output": self.output, "error": self.error,
            "metadata": self.metadata, "scores": self.scores, "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Trace":
        return cls(
            id=str(d["id"]), input=d.get("input"), output=d.get("output"), name=d.get("name"), source=d.get("source"),
            started=d.get("started"), steps=[Step.from_dict(s) for s in d.get("steps") or []],
            scores=list(d.get("scores") or []), metadata=dict(d.get("metadata") or {}), error=d.get("error"),
            replay_of=d.get("replay_of"),
        )

    def step(self, step_id: str) -> Step | None:
        return next((s for s in self.steps if s.id == step_id), None)

    def evidence_hash(self) -> str:
        """A hash of what the run did: its input, output and each step's kind, name, input, output and status.
        Ids, times and metadata are left out, so the same evidence imported twice hashes the same."""
        body = {
            "input": self.input, "output": self.output, "error": self.error,
            "steps": [[s.kind, s.name, s.input, s.output, s.status, s.error] for s in self.steps],
        }
        return "sha256:" + hashlib.sha256(stable_dumps(body).encode("utf-8")).hexdigest()


def link_tool_calls(trace: Trace) -> Trace:
    """Give every model request and every tool step an id that joins them.

    Stores record the join in different places, or not at all. Requests without an id get one; a tool step without
    a `tool_call_id` takes the earliest unclaimed request for the same tool that an earlier turn made.
    """
    claimed: set[str] = {s.tool_call_id for s in trace.steps if s.kind in ("tool", "retrieval") and s.tool_call_id}
    open_requests: list[ToolRequest] = []
    for step in trace.steps:
        if step.kind == "llm":
            for n, req in enumerate(step.requests):
                if not req.id:
                    req.id = f"req:{step.id}:{n}"
                if req.id not in claimed:
                    open_requests.append(req)
        elif step.kind in ("tool", "retrieval") and not step.tool_call_id:
            match = next((r for r in open_requests if r.tool == step.name), None)
            if match:
                step.tool_call_id = match.id
                open_requests.remove(match)
    return trace
