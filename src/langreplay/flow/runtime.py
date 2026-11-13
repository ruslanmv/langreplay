"""The Trace-to-Workflow Mapper: recorded executions laid over the designed workflow.

A recorded execution is a `Trace` (model.py), from any source: Langfuse, a file, an OTLP export. Each of its
observations is tied to a step of the workflow by the strongest evidence available, and says which:

    explicit   the observation names its step (metadata `langgraph_node`, `node_id` or `langreplay.node`)     1.0
    name       its name is the step's registered name                                                         0.9
    function   its name is the function that implements the step                                              0.8
    similar    its name equals a step's name once case and punctuation are ignored                            0.6
    inside     it ran inside an observation that is tied to a step (a model call inside `write_draft`)        (inherits)
    container  it wraps the tied observations (the run's root span); it is not a step                         n/a
    unmatched  nothing ties it to a step. It stays visible: it is never dropped and never guessed

An execution counts as one of this workflow when a step names itself explicitly, or when at least two different
steps are matched. A single coincidental name does not tie a trace to a workflow.

What comes out is evidence about runs that were recorded, nothing more. A step that no recorded run visited is
"not seen in these executions", which is not "never runs". A transition between two visited steps that the source
does not contain is reported as observed only.
"""

from __future__ import annotations

import re
from typing import Any

from ..model import Step, Trace
from .graph import END, START, WorkflowGraph

CONFIDENCE = {"explicit": 1.0, "name": 0.9, "function": 0.8, "similar": 0.6}
EXPLICIT_KEYS = ("langgraph_node", "node_id", "langreplay.node", "langreplay_node")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _explicit(step: Step) -> str | None:
    for holder in (step.metadata, step.metadata.get("metadata") if isinstance(step.metadata.get("metadata"), dict) else {}):
        for key in EXPLICIT_KEYS:
            if isinstance(holder.get(key), str) and holder[key]:
                return holder[key]
    return None


def _match(graph: WorkflowGraph, step: Step, by_symbol: dict[str, str], by_norm: dict[str, list[str]]) -> tuple[str, str] | None:
    named = _explicit(step)
    if named and graph.has(named) and named not in (START, END):
        return named, "explicit"
    if graph.has(step.name) and step.name not in (START, END):
        return step.name, "name"
    if step.name in by_symbol:
        return by_symbol[step.name], "function"
    close = by_norm.get(_norm(step.name)) or []
    if len(close) == 1:
        return close[0], "similar"
    return None


def map_trace(graph: WorkflowGraph, trace: Trace) -> dict[str, Any]:
    """One recorded execution over the workflow: the visits in order, the transitions taken, and what did not fit."""
    real = [n for n in graph.nodes if n.kind not in ("start", "end")]
    by_symbol: dict[str, str] = {}
    for n in real:
        if n.source and n.source.symbol and n.source.symbol != n.id and n.source.symbol != "lambda":
            by_symbol.setdefault(n.source.symbol.split(".")[-1], n.id)
    by_norm: dict[str, list[str]] = {}
    for n in real:
        by_norm.setdefault(_norm(n.name), []).append(n.id)

    steps = {s.id: s for s in trace.steps}
    tied: dict[str, tuple[str, str]] = {}                       # step id -> (node id, method)
    for s in trace.steps:
        m = _match(graph, s, by_symbol, by_norm)
        if m:
            tied[s.id] = m

    def owner(step: Step) -> str | None:                        # the nearest ancestor that is tied to a step
        seen, parent = set(), step.parent_id
        while parent and parent in steps and parent not in seen:
            if parent in tied:
                return parent
            seen.add(parent)
            parent = steps[parent].parent_id
        return None

    visits: list[dict[str, Any]] = []
    inside: dict[str, list[Step]] = {}
    unmatched: list[dict[str, Any]] = []
    containers = 0
    has_tied_below = {sid for s in trace.steps if s.id in tied for sid in _ancestors(s, steps)}
    for s in trace.steps:
        if s.id in tied and (owner(s) is None or tied[owner(s)][0] != tied[s.id][0]):     # type: ignore[index]
            node, method = tied[s.id]
            visits.append({"node": node, "observation": s.id, "name": s.name, "started": s.started, "duration_s": s.duration_s,
                           "status": s.status, "error": s.error, "method": method, "confidence": CONFIDENCE[method]})
        elif owner(s) is not None:
            inside.setdefault(owner(s), []).append(s)           # type: ignore[arg-type]
        elif s.id in has_tied_below:
            containers += 1
        else:
            unmatched.append({"observation": s.id, "name": s.name, "kind": s.kind, "status": s.status, "error": s.error})
    for v in visits:
        inner = inside.get(v["observation"], [])
        v["model_calls"] = sum(1 for s in inner if s.kind == "llm")
        v["tool_calls"] = [s.name for s in inner if s.kind in ("tool", "retrieval")]
        errors = [f"{s.name}: {s.error or 'error'}" for s in inner if s.status == "error"]
        v["inner_errors"] = errors
        if errors and v["status"] == "ok":
            v["status"] = "inner_error"                         # the step finished, something inside it failed

    # transitions: a visit follows, for each step the source connects to it, that step's latest visit since its own
    # previous visit. So a loop is followed once per round, and a step that joins branches follows each of them.
    taken: list[dict[str, Any]] = []
    observed_only: list[dict[str, Any]] = []
    has_edge = {(e.source, e.target) for e in graph.edges}
    for i, v in enumerate(visits):
        since = max((k for k, u in enumerate(visits[:i]) if u["node"] == v["node"]), default=-1)
        before = list(dict.fromkeys(u["node"] for u in visits[since + 1:i] if (u["node"], v["node"]) in has_edge))
        if not before and since >= 0 and (v["node"], v["node"]) in has_edge:
            before = [v["node"]]
        if before:
            taken.extend({"source": b, "target": v["node"]} for b in before)
        elif (START, v["node"]) in has_edge and all(u["node"] != v["node"] for u in visits[:i]):
            taken.append({"source": START, "target": v["node"]})        # an entry step, seen for the first time
        elif i > 0:
            observed_only.append({"source": visits[i - 1]["node"], "target": v["node"]})
    finished = bool(visits) and not trace.error and visits[-1]["status"] != "error"
    if finished and (visits[-1]["node"], END) in has_edge:
        taken.append({"source": visits[-1]["node"], "target": END})

    nodes: dict[str, dict[str, Any]] = {}
    for v in visits:
        n = nodes.setdefault(v["node"], {"visits": 0, "duration_s": None, "errors": 0, "status": "ok", "confidence": 1.0, "methods": []})
        n["visits"] += 1
        if v["duration_s"] is not None:
            n["duration_s"] = round((n["duration_s"] or 0) + v["duration_s"], 3)
        if v["status"] != "ok":
            n["errors"] += 1
            n["status"] = "error" if v["status"] in ("error", "open") or n["status"] == "error" else "inner_error"
        n["confidence"] = min(n["confidence"], v["confidence"])
        if v["method"] not in n["methods"]:
            n["methods"].append(v["method"])
    total = len(trace.steps)
    return {
        "trace": {"id": trace.id, "name": trace.name, "started": trace.started, "source": trace.source, "error": trace.error,
                  "finished": finished},
        # One coincidental name is not enough to say an execution is of this workflow: it needs a step that names
        # itself, or two different steps.
        "belongs": any(v["method"] == "explicit" for v in visits) or len(nodes) >= min(2, len(real)),
        "visits": visits, "path": [v["node"] for v in visits], "nodes": nodes, "taken": taken, "observed_only": observed_only,
        "unmatched": unmatched,
        "coverage": {"observations": total, "steps": len(visits), "inside": sum(len(x) for x in inside.values()), "containers": containers,
                     "unmatched": len(unmatched), "nodes_visited": len(nodes), "nodes_total": len(real)},
    }


def _ancestors(step: Step, steps: dict[str, Step]) -> list[str]:
    out, parent = [], step.parent_id
    while parent and parent in steps and parent not in out:
        out.append(parent)
        parent = steps[parent].parent_id
    return out


def aggregate(graph: WorkflowGraph, mappings: list[dict[str, Any]]) -> dict[str, Any]:
    """What a set of recorded executions shows about each step and transition. Only executions that belong count."""
    runs = [m for m in mappings if m["belongs"]]
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, int] = {}
    observed_only: dict[str, int] = {}
    for m in runs:
        for node_id, n in m["nodes"].items():
            a = nodes.setdefault(node_id, {"executions": 0, "visits": 0, "errors": 0, "durations": [], "failed_in": []})
            a["executions"] += 1
            a["visits"] += n["visits"]
            a["errors"] += n["errors"]
            if n["errors"]:
                a["failed_in"].append(m["trace"]["id"])
        for v in m["visits"]:
            if v["duration_s"] is not None:
                nodes[v["node"]]["durations"].append(v["duration_s"])
        for t in m["taken"]:
            key = f"{t['source']}->{t['target']}"
            edges[key] = edges.get(key, 0) + 1
        for t in m["observed_only"]:
            key = f"{t['source']}->{t['target']}"
            observed_only[key] = observed_only.get(key, 0) + 1
    for a in nodes.values():
        d = sorted(a.pop("durations"))
        a["measured_visits"] = len(d)
        a["mean_s"] = round(sum(d) / len(d), 3) if d else None
        a["max_s"] = d[-1] if d else None
    real = [n.id for n in graph.nodes if n.kind not in ("start", "end")]
    return {"executions": len(runs), "not_belonging": len(mappings) - len(runs), "nodes": nodes, "edges": edges,
            "observed_only": observed_only, "not_seen": [n for n in real if n not in nodes],
            "paths": _path_counts(runs)}


def _path_counts(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[tuple[str, ...], int] = {}
    for m in runs:
        key = tuple(m["path"])
        counts[key] = counts.get(key, 0) + 1
    return [{"path": list(k), "executions": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]
