"""WorkflowGraph: the canonical, framework-neutral description of an agent's designed workflow.

It holds semantics only: nodes, the transitions between them, where each is implemented, and how each fact is
known. It holds no layout: positions are computed by whoever draws it and never change what the graph means.

Every node and edge says how it is known (`provenance`) and by which method:

    source_verified          read from the source: a registration call, a literal mapping
    runtime_observed         seen in a recorded execution only                       (needs connected traces)
    source_runtime_matched   in the source and seen in a recorded execution          (needs connected traces)
    inferred                 deduced, not stated: a router's return values, a name
    unresolved               the source decides this at run time; discovery cannot know it

A transition that was never observed is not absent, and an inferred one is not guaranteed.

Identity. A node's id is its registered name inside its workflow, and a workflow's id is where it is built
(`<file>:<variable>`), so the same node keeps its id across commits and two revisions can be compared. `digest`
hashes the semantics (not the commit, not the time), so an unchanged workflow has the same digest in every commit.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

SCHEMA = "langreplay.workflow-graph/v1"
START, END = "__start__", "__end__"
PROVENANCE = ("source_verified", "runtime_observed", "source_runtime_matched", "inferred", "unresolved")
KINDS = ("start", "end", "llm", "tool", "retrieval", "router", "validator", "human", "agent", "subgraph", "step", "unknown")
EDGE_KINDS = ("direct", "conditional", "dynamic")


class GraphError(ValueError):
    """The graph is not well formed."""


@dataclass
class SourceRef:
    path: str                       # relative to the repository root, forward slashes
    line: int
    end_line: int | None = None
    symbol: str | None = None       # the function, class or variable

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "SourceRef | None":
        return cls(**d) if d else None

    def label(self) -> str:
        return f"{self.path}:{self.line}" + (f" ({self.symbol})" if self.symbol else "")


@dataclass
class Node:
    id: str
    name: str
    kind: str = "step"
    kind_basis: str = "default"            # call | construct | name | structure | default: why this kind
    kind_evidence: list[str] = field(default_factory=list)
    provenance: str = "source_verified"
    method: str = ""                       # how the node was found, in words
    registered: SourceRef | None = None    # where it is added to the workflow
    source: SourceRef | None = None        # where it is implemented
    description: str | None = None         # the implementation's own docstring, first paragraph
    calls: list[str] = field(default_factory=list)       # what the implementation calls, as written
    tools: list[str] = field(default_factory=list)       # tools it is given or runs
    reads: list[str] = field(default_factory=list)       # state keys it reads
    writes: list[str] = field(default_factory=list)      # state keys it returns
    config: dict[str, Any] = field(default_factory=dict) # retry, interrupts, settings it references
    handles_errors: bool | None = None                   # a try/except in the implementation; None when unknown

    def to_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["registered"] = self.registered.to_dict() if self.registered else None
        d["source"] = self.source.to_dict() if self.source else None
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Node":
        d = dict(d)
        d["registered"], d["source"] = SourceRef.from_dict(d.get("registered")), SourceRef.from_dict(d.get("source"))
        return cls(**d)


@dataclass
class Edge:
    source: str
    target: str
    kind: str = "direct"
    label: str | None = None               # the routing value that selects this transition
    router: str | None = None              # the function that decides
    provenance: str = "source_verified"
    method: str = ""
    ref: SourceRef | None = None

    @property
    def id(self) -> str:
        return f"{self.source}->{self.target}" + (f"[{self.label}]" if self.label else "")

    def to_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__, id=self.id)
        d["ref"] = self.ref.to_dict() if self.ref else None
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Edge":
        d = {k: v for k, v in d.items() if k != "id"}
        d["ref"] = SourceRef.from_dict(d.get("ref"))
        return cls(**d)


@dataclass
class WorkflowGraph:
    id: str                                 # `<file>:<variable>`: where the workflow is built
    name: str
    framework: str
    extraction: str                         # the method, in words: "static analysis (AST) of ..."
    repository: dict[str, Any] = field(default_factory=dict)   # name, url, provider, branch, commit, dirty
    built: SourceRef | None = None
    state: SourceRef | None = None          # the state schema, when it could be found
    state_keys: list[str] = field(default_factory=list)
    features: dict[str, Any] = field(default_factory=dict)     # checkpointer, compiled, interrupts
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)             # what discovery could not determine, in words
    discovered_at: str | None = None

    # -- access -----------------------------------------------------------------------------------------------------
    def node(self, node_id: str) -> Node:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise LookupError(f"no node `{node_id}` in workflow {self.id}")

    def has(self, node_id: str) -> bool:
        return any(n.id == node_id for n in self.nodes)

    def outgoing(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == node_id]

    def incoming(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.target == node_id]

    def reachable(self, start: str = START) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            todo.extend(e.target for e in self.outgoing(n))
        return seen

    def paths(self, start: str = START, end: str = END, *, avoid: set[str] | None = None, limit: int = 50) -> list[list[str]]:
        """Simple paths (no node twice) from start to end, leaving out any that pass through `avoid`. Bounded."""
        avoid, found = avoid or set(), []

        def walk(node: str, trail: list[str]) -> None:
            if len(found) >= limit:
                return
            if node == end:
                found.append(trail)
                return
            for target in dict.fromkeys(e.target for e in self.outgoing(node)):
                if target not in trail and target not in avoid:
                    walk(target, [*trail, target])

        if self.has(start) and start not in avoid:
            walk(start, [start])
        return found

    def counts(self) -> dict[str, dict[str, int]]:
        def tally(items: list[Any]) -> dict[str, int]:
            out = {p: 0 for p in PROVENANCE}
            for item in items:
                out[item.provenance] += 1
            return {k: v for k, v in out.items() if v}
        real = [n for n in self.nodes if n.kind not in ("start", "end")]
        return {"nodes": tally(real), "edges": tally(self.edges)}

    # -- validity and identity --------------------------------------------------------------------------------------
    def problems(self) -> list[str]:
        """Structural findings, in words. An empty list means: every edge joins known nodes, every node can be
        reached from the start, and the end can be reached."""
        out: list[str] = []
        ids = [n.id for n in self.nodes]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            out.append(f"two nodes are called `{dup}`")
        for n in self.nodes:
            if n.kind not in KINDS or n.provenance not in PROVENANCE:
                out.append(f"node `{n.id}` has an unknown kind or provenance")
        for e in self.edges:
            if e.kind not in EDGE_KINDS or e.provenance not in PROVENANCE:
                out.append(f"edge {e.id} has an unknown kind or provenance")
            for end in (e.source, e.target):
                if end not in ids:
                    out.append(f"edge {e.id} names `{end}`, which is not a node")
        if START in ids:
            reached = self.reachable(START)
            for n in self.nodes:
                if n.id not in reached and n.kind != "end":
                    out.append(f"`{n.id}` is registered but no transition leads to it")
            if END in ids and END not in reached:
                out.append("no path from the start reaches the end")
        else:
            out.append("the workflow has no entry point that discovery could read")
        return out

    def semantics(self) -> dict[str, Any]:
        """What the workflow is, without where and when it was read: the input of `digest`."""
        return {
            "id": self.id, "framework": self.framework,
            "nodes": sorted(({"id": n.id, "kind": n.kind, "provenance": n.provenance, "tools": sorted(n.tools),
                              "config": n.config, "source": n.source.symbol if n.source else None} for n in self.nodes),
                            key=lambda d: d["id"]),
            "edges": sorted(({"id": e.id, "kind": e.kind, "provenance": e.provenance, "router": e.router} for e in self.edges),
                            key=lambda d: d["id"]),
        }

    @property
    def digest(self) -> str:
        text = json.dumps(self.semantics(), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA, "id": self.id, "name": self.name, "digest": self.digest, "framework": self.framework,
            "extraction": self.extraction, "repository": self.repository,
            "built": self.built.to_dict() if self.built else None, "state": self.state.to_dict() if self.state else None,
            "state_keys": self.state_keys, "features": self.features,
            "nodes": [n.to_dict() for n in self.nodes], "edges": [e.to_dict() for e in self.edges],
            "notes": self.notes, "discovered_at": self.discovered_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "WorkflowGraph":
        if d.get("schema") != SCHEMA:
            raise GraphError(f"not a {SCHEMA} document (schema: {d.get('schema')})")
        return cls(id=d["id"], name=d["name"], framework=d["framework"], extraction=d.get("extraction", ""),
                   repository=d.get("repository") or {}, built=SourceRef.from_dict(d.get("built")),
                   state=SourceRef.from_dict(d.get("state")), state_keys=list(d.get("state_keys") or []),
                   features=d.get("features") or {}, nodes=[Node.from_dict(n) for n in d.get("nodes") or []],
                   edges=[Edge.from_dict(e) for e in d.get("edges") or []], notes=list(d.get("notes") or []),
                   discovered_at=d.get("discovered_at"))


def diff(a: WorkflowGraph, b: WorkflowGraph) -> dict[str, list[str]]:
    """Which nodes and edges were added, removed or changed between two graphs of the same workflow."""
    an, bn = {n.id: n for n in a.nodes}, {n.id: n for n in b.nodes}
    ae, be = {e.id: e for e in a.edges}, {e.id: e for e in b.edges}

    def changed(x: Node, y: Node) -> bool:
        return (x.kind, sorted(x.tools), x.config, x.source.symbol if x.source else None) != \
               (y.kind, sorted(y.tools), y.config, y.source.symbol if y.source else None)
    return {
        "nodes_added": sorted(bn.keys() - an.keys()), "nodes_removed": sorted(an.keys() - bn.keys()),
        "nodes_changed": sorted(i for i in an.keys() & bn.keys() if changed(an[i], bn[i])),
        "edges_added": sorted(be.keys() - ae.keys()), "edges_removed": sorted(ae.keys() - be.keys()),
    }
