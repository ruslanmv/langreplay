"""Flow Studio's operations, shared by the web app and the command line.

    connect     remember which repository this project looks at, and discover its workflows
    state       the connection, the last discovery, and whether the repository moved on since
    node_view   one node with its source excerpt and evidence
    ask         a question about a workflow or a node, answered from the context bundle

Stored under `.langreplay/flow/`: `connection.json`, the last `discovery.json`, and one immutable snapshot per
distinct workflow version (`graphs/<digest>.json`), so a graph that was shown can be compared later.
Nothing is ever written into the connected repository.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import ConfigError
from ..queries import Project
from ..sources import StepRules, make_source, read_file
from . import architect, context, runtime
from .discovery import Discovery, discover
from .graph import WorkflowGraph
from .repository import Repository
from .repository import connect as open_repository

EXAMPLES_DIR = Path(__file__).resolve().parent / "example_agents"
# The gallery: five invented agents, one per common architecture. Their source ships with LangReplay and is only read.
EXAMPLES = [
    {"id": "research_assistant", "title": "Research assistant", "pattern": "Plan and reflect",
     "summary": "Plans searches, gathers sources, drafts a report; a critic sends the draft around again."},
    {"id": "code_reviewer", "title": "Code reviewer", "pattern": "Fan-out, fan-in, human approval",
     "summary": "Three checks run side by side on a diff, are merged into one review, and a person approves it."},
    {"id": "sql_analyst", "title": "SQL analyst", "pattern": "Tool loop",
     "summary": "A model calls database tools in a loop until it can answer; a check refuses queries that change data."},
    {"id": "trip_planner", "title": "Trip planner", "pattern": "Supervisor and specialists",
     "summary": "A supervisor hands work to flight, hotel and itinerary specialists, who report back to it."},
    {"id": "document_extractor", "title": "Document extractor", "pattern": "Map and reduce with validation",
     "summary": "Splits a document, extracts fields per section, merges them, and retries when the schema check fails."},
]
EXAMPLE_NOTE = "A built-in example: an invented agent. Its source ships with LangReplay and is read, never run."


def example_path(example_id: str) -> Path:
    if example_id not in {e["id"] for e in EXAMPLES}:
        raise ConfigError(f"no example `{example_id}` (examples: {', '.join(e['id'] for e in EXAMPLES)})")
    return EXAMPLES_DIR / example_id


def _target(conn: dict[str, Any]) -> Path:
    return example_path(conn["example"]) if conn.get("example") else Path(conn["path"])


def _dir(p: Project) -> Path:
    return p.config.store_dir / "flow"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def _repository(p: Project) -> tuple[Repository, dict[str, Any]]:
    conn = _read(_dir(p) / "connection.json")
    if not conn:
        raise LookupError("no repository is connected yet")
    return open_repository(_target(conn)), conn


def connect(p: Project, path: str | None = None, example: str | None = None) -> dict[str, Any]:
    """Connect a local repository (or one of the built-in examples) and discover its workflows."""
    if not example and not (path or "").strip():
        raise ConfigError("give the path of a repository on this machine, or choose an example")
    target = example_path(example) if example else (p.config.root / Path(str(path).strip()).expanduser()).resolve()
    repo = open_repository(target)
    _write(_dir(p) / "connection.json", {"path": str(repo.root), "example": example or None,
                                         "connected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return rediscover(p)


def rediscover(p: Project) -> dict[str, Any]:
    repo, _ = _repository(p)
    result: Discovery = discover(repo)
    _write(_dir(p) / "discovery.json", result.to_dict())
    for graph in result.graphs:
        snapshot = _dir(p) / "graphs" / f"{graph.digest.split(':')[1][:16]}.json"
        if not snapshot.exists():                                  # a snapshot is written once and never changed
            _write(snapshot, graph.to_dict())
    return state(p)


def disconnect(p: Project) -> dict[str, Any]:
    for name in ("connection.json", "discovery.json"):
        (_dir(p) / name).unlink(missing_ok=True)
    return state(p)


def _summary(graph: dict[str, Any]) -> dict[str, Any]:
    g = WorkflowGraph.from_dict(graph)
    counts = g.counts()
    return {"id": g.id, "name": g.name, "framework": g.framework, "digest": g.digest, "built": g.built.label() if g.built else None,
            "nodes": sum(counts["nodes"].values()), "edges": sum(counts["edges"].values()), "counts": counts,
            "problems": g.problems(), "notes": g.notes}


def state(p: Project) -> dict[str, Any]:
    conn = _read(_dir(p) / "connection.json")
    if not conn:
        return {"connected": False, "examples": EXAMPLES if EXAMPLES_DIR.is_dir() else [], "ai": ai_status(p)}
    found = _read(_dir(p) / "discovery.json") or {}
    moved = None
    try:
        repo = open_repository(_target(conn))
        was = (found.get("repository") or {}).get("commit")
        moved = bool(was and repo.commit and was != repo.commit)
        current = repo.to_dict()
    except ConfigError as exc:
        current = {"name": Path(conn["path"]).name, "path": conn["path"], "revision": f"not readable: {exc}"}
    graphs = found.get("graphs") or []
    return {
        "connected": True, "example": next((e for e in EXAMPLES if e["id"] == conn.get("example")), None),
        "note": EXAMPLE_NOTE if conn.get("example") else None, "examples": EXAMPLES,
        "repository": current, "discovered_revision": (found.get("repository") or {}).get("revision"),
        "discovered_at": found.get("discovered_at"), "stale": moved,
        "frameworks": found.get("frameworks") or [], "files_read": found.get("files_read"), "notes": found.get("notes") or [],
        "workflows": [_summary(g) for g in graphs], "graphs": graphs, "ai": ai_status(p),
    }


def ai_status(p: Project) -> dict[str, Any]:
    try:
        settings = architect.model_settings(p.config.data)
    except ConfigError as exc:
        return {"mode": "rules", "note": str(exc)}
    if settings:
        return {"mode": "model", "model": settings["model"], "provider": settings["provider"],
                "note": f"Answers are written by {settings['model']} from the same evidence, with citations checked."}
    return {"mode": "rules", "note": "Answers are assembled from the source by rules, without a model. Add `models:` to langreplay.yaml to use one."}


def load_graph(p: Project, graph_id: str | None = None) -> WorkflowGraph:
    found = _read(_dir(p) / "discovery.json") or {}
    graphs = found.get("graphs") or []
    if not graphs:
        raise LookupError("no workflow has been discovered yet")
    for g in graphs:
        if graph_id in (None, "", g["id"]):
            return WorkflowGraph.from_dict(g)
    raise LookupError(f"no workflow `{graph_id}` in the last discovery")


# -- recorded executions ----------------------------------------------------------------------------------------------
def source_status(p: Project) -> dict[str, Any]:
    """Whether a trace source is usable, without ever showing a key."""
    try:
        source = make_source({**p.config.section("source"), "kind": "langfuse"})
    except ConfigError:
        return {"kind": "langfuse", "configured": False,
                "note": "Not configured. Set LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY where LangReplay runs "
                        "(or `source:` in langreplay.yaml), then import traces. Trace files work without it: langreplay import file <path>."}
    return {"kind": "langfuse", "configured": True, "host": source.host, "note": f"Langfuse at {source.host}, read-only."}


def import_recent(p: Project, limit: int = 20, name: str | None = None) -> dict[str, Any]:
    """Bring the newest traces of the configured Langfuse project into the local store. Reads Langfuse; writes locally."""
    source = make_source({**p.config.section("source"), "kind": "langfuse"})
    rules = StepRules(p.config.section("steps"))
    known, imported, failed = set(p.store.trace_ids()), [], []
    for item in source.recent(limit, name or None):                # type: ignore[attr-defined]
        if item["id"] in known:
            continue
        try:
            p.store.save_trace(rules.apply(source.fetch(item["id"])))
            imported.append(item["id"])
        except (LookupError, ConfigError) as exc:
            failed.append(f"{item['id']}: {exc}")
    return {"imported": imported, "already_stored": len(known), "failed": failed}


def _executions(p: Project) -> list[tuple[Any, str]]:
    """The recorded executions Flow Studio can lay over a workflow: the project's stored traces, and, for a built-in
    example, the invented runs shipped with it (read in place, never copied into the store)."""
    out: list[tuple[Any, str]] = []
    conn = _read(_dir(p) / "connection.json") or {}
    if conn.get("example"):
        for path in sorted((example_path(conn["example"]) / "recorded_runs").glob("*.json")):
            for trace in read_file(path):
                trace.source = "example"
                out.append((trace, "example"))
    for trace_id in p.store.trace_ids():
        try:
            trace = p.store.load_trace(trace_id)
        except (LookupError, ValueError, OSError):
            continue
        out.append((trace, trace.source or "stored"))
    return out


def _mappings(p: Project, graph: WorkflowGraph) -> list[dict[str, Any]]:
    out = []
    for trace, origin in _executions(p):
        m = runtime.map_trace(graph, trace)
        m["trace"]["origin"] = origin
        out.append(m)
    return out


def runtime_view(p: Project, graph_id: str | None = None) -> dict[str, Any]:
    """Every recorded execution that touches this workflow, and what they show together."""
    graph = load_graph(p, graph_id)
    mappings = _mappings(p, graph)
    belonging = [m for m in mappings if m["belongs"]]
    rows = [{"id": m["trace"]["id"], "name": m["trace"]["name"], "started": m["trace"]["started"], "origin": m["trace"]["origin"],
             "error": p.masker.text(m["trace"]["error"]) if m["trace"]["error"] else None, "finished": m["trace"]["finished"],
             "path": m["path"], "coverage": m["coverage"], "errors": sum(n["errors"] for n in m["nodes"].values()),
             "duration_s": round(sum(v["duration_s"] or 0 for v in m["visits"]), 3)} for m in belonging]
    rows.sort(key=lambda r: str(r["started"] or ""), reverse=True)
    examples = sum(1 for r in rows if r["origin"] == "example")
    return {"source": source_status(p), "stored": len(mappings) - sum(1 for m in mappings if m["trace"]["origin"] == "example"),
            "executions": rows, "aggregate": runtime.aggregate(graph, mappings),
            "note": (f"{examples} of these are invented runs shipped with the example; no agent produced them." if examples else None)}


def trace_view(p: Project, graph_id: str | None, trace_id: str) -> dict[str, Any]:
    """One recorded execution over the workflow, masked."""
    graph = load_graph(p, graph_id)
    for trace, origin in _executions(p):
        if trace.id == trace_id:
            m = runtime.map_trace(graph, trace)
            m["trace"]["origin"] = origin
            m["trace"]["error"] = p.masker.text(m["trace"]["error"]) if m["trace"]["error"] else None
            for v in m["visits"]:
                v["error"] = p.masker.text(v["error"]) if v["error"] else None
                v["inner_errors"] = [p.masker.text(e) for e in v["inner_errors"]]
            for u in m["unmatched"]:
                u["error"] = p.masker.text(u["error"]) if u["error"] else None
            return m
    raise LookupError(f"no recorded execution `{trace_id}`")


def _bundle(p: Project, graph_id: str | None, node_id: str | None) -> dict[str, Any]:
    graph = load_graph(p, graph_id)
    try:
        repo, _ = _repository(p)
    except (LookupError, ConfigError):
        repo = None
    mappings = _mappings(p, graph)
    observed = runtime.aggregate(graph, mappings) if any(m["belongs"] for m in mappings) else None
    if observed:
        observed["invented"] = sum(1 for m in mappings if m["belongs"] and m["trace"]["origin"] == "example")
        observed["failures"] = [{"trace": m["trace"]["id"], "node": v["node"], "error": p.masker.text((v["inner_errors"] or [v["error"] or "error"])[0])}
                                for m in mappings if m["belongs"] for v in m["visits"] if v["status"] != "ok"]
    return context.build(graph, repo, p.masker, node_id or None, observed)


def node_view(p: Project, graph_id: str | None, node_id: str) -> dict[str, Any]:
    bundle = _bundle(p, graph_id, node_id)
    node = bundle["node"]
    source = next((e for e in bundle["evidence"] if e["id"] == node["evidence"].get("implemented")), None)
    return {"node": node, "source": source, "evidence": [e for e in bundle["evidence"] if e.get("node") == node_id or
                                                         e["id"] in {x["evidence"] for x in node["incoming"] + node["outgoing"]}],
            "runtime": bundle.get("runtime_node"), "suggestions": architect.suggestions(bundle)}


def ask(p: Project, question: str, graph_id: str | None = None, node_id: str | None = None, use_model: bool = True) -> dict[str, Any]:
    question = (question or "").strip()
    if not question:
        raise ConfigError("ask a question")
    if len(question) > 2000:
        raise ConfigError("the question is too long (2000 characters at most)")
    bundle = _bundle(p, graph_id, node_id)
    settings = architect.model_settings(p.config.data) if use_model else None
    if settings:
        try:
            return architect.answer_with_model(question, bundle, context.as_text(bundle), settings)
        except ConfigError as exc:
            answer = architect.answer_by_rules(question, bundle)
            answer["note"] = f"{exc}. This answer was assembled by rules instead."
            return answer
    return architect.answer_by_rules(question, bundle)
