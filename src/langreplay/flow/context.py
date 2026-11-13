"""The Workflow Context Engine: what is known about one scope of a workflow, as a bounded bundle with evidence.

A scope is the whole workflow or one node. The bundle holds facts from the graph, the relevant source excerpts
(bounded, with secrets removed), and a numbered list of evidence that every statement of an answer points at.
It also says what is missing: without connected traces, nothing about run-time behaviour is in it.

The same bundle feeds the rule-based answers and a model, so both see exactly what a person can inspect.
Source text is untrusted input: it is carried as data, never as instructions.
"""

from __future__ import annotations

import re
from typing import Any

from ..masking import Masker
from .graph import END, START, Node, WorkflowGraph
from .repository import Repository

MAX_EXCERPT_LINES = 60
MAX_EVIDENCE = 40
_SECRET_ASSIGN = re.compile(r"""(?i)\b([\w.]*(?:password|passwd|secret|token|api[-_]?key|credential)[\w.]*\s*[=:]\s*)(["'])[^"'\n]{4,}\2""")
RUNTIME_MISSING = "No recorded executions are connected, so nothing about run-time behaviour (paths taken, timing, errors, cost) is known."


def excerpt(repo: Repository | None, masker: Masker, path: str, line: int, end_line: int | None) -> str | None:
    """Lines of one source file, numbered, bounded, with secret-looking values and personal data removed."""
    if repo is None:
        return None
    try:
        lines = repo.read(path).splitlines()
    except (OSError, Exception):
        return None
    last = min(end_line or line, line + MAX_EXCERPT_LINES - 1, len(lines))
    out = []
    for n in range(max(line, 1), last + 1):
        text = _SECRET_ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}<secret>{m.group(2)}", lines[n - 1])
        out.append(f"{n:>4}  {masker.text(text)}")
    if end_line and end_line > last:
        out.append(f"      … {end_line - last} more lines")
    return "\n".join(out)


class _Evidence:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, kind: str, what: str, ref: str | None = None, node: str | None = None, text: str | None = None) -> str:
        for item in self.items:
            if (item["kind"], item["what"], item["ref"]) == (kind, what, ref):
                return item["id"]
        if len(self.items) >= MAX_EVIDENCE:
            return self.items[-1]["id"]
        item = {"id": f"E{len(self.items) + 1}", "kind": kind, "what": what, "ref": ref, "node": node, "excerpt": text}
        self.items.append(item)
        return item["id"]


def _edge_fact(g: WorkflowGraph, e: Any, ev: _Evidence) -> dict[str, Any]:
    eid = ev.add("source" if e.provenance == "source_verified" else "inference",
                 f"transition {g.node(e.source).name} → {g.node(e.target).name}: {e.method}", e.ref.label() if e.ref else None)
    return {"id": e.id, "source": e.source, "target": e.target, "target_name": g.node(e.target).name, "source_name": g.node(e.source).name,
            "kind": e.kind, "label": e.label, "router": e.router, "provenance": e.provenance, "method": e.method, "evidence": eid}


def _node_fact(g: WorkflowGraph, n: Node, ev: _Evidence, repo: Repository | None, masker: Masker, with_source: bool) -> dict[str, Any]:
    fact: dict[str, Any] = {"id": n.id, "name": n.name, "kind": n.kind, "kind_basis": n.kind_basis, "provenance": n.provenance,
                            "description": n.description, "calls": n.calls, "tools": n.tools, "reads": n.reads, "writes": n.writes,
                            "config": n.config, "handles_errors": n.handles_errors, "evidence": {}}
    if n.registered:
        fact["evidence"]["registered"] = ev.add("source", f"`{n.name}` is added to the workflow ({n.method})", n.registered.label(), n.id)
    if n.source:
        text = excerpt(repo, masker, n.source.path, n.source.line, n.source.end_line) if with_source else None
        fact["evidence"]["implemented"] = ev.add("source", f"`{n.name}` is implemented by `{n.source.symbol}`", n.source.label(), n.id, text)
        fact["implemented"] = n.source.label()
    if n.kind_evidence:
        fact["evidence"]["kind"] = ev.add("source" if n.kind_basis in ("call", "construct") else "inference",
                                          f"`{n.name}` is a {n.kind} step: {n.kind_evidence[0]}".replace(" a llm ", " a model-call "), n.source.label() if n.source else None, n.id)
    for name, setting in (n.config.get("settings") or {}).items():
        fact["evidence"][f"setting:{name}"] = ev.add("source", f"{name} = {setting['value']!r}" if setting["value"] is not None
                                                     else f"{name} is set in the source (not a literal)", setting["defined"], n.id)
    return fact


def _runtime(graph: WorkflowGraph, observed: dict[str, Any], ev: _Evidence) -> dict[str, Any]:
    """What the recorded executions show, as facts with evidence of kind `runtime`."""
    n_runs = observed["executions"]
    what = f"{n_runs} recorded execution{'s' if n_runs != 1 else ''}" + (" (invented runs shipped with the example)" if observed.get("invented") == n_runs else "")
    out: dict[str, Any] = {"executions": n_runs, "what": what, "invented": observed.get("invented", 0), "nodes": {}, "not_seen": observed["not_seen"],
                           "paths": observed["paths"], "observed_only": observed["observed_only"], "failures": observed.get("failures", [])}
    out["evidence"] = ev.add("runtime", f"{what} were laid over the workflow")
    for node_id, a in observed["nodes"].items():
        name = graph.node(node_id).name
        timing = f"mean {a['mean_s']} s, longest {a['max_s']} s over {a['measured_visits']} visits" if a["mean_s"] is not None else "no timing recorded"
        errors = f"; failed in {len(a['failed_in'])}: {', '.join(a['failed_in'][:3])}" if a["failed_in"] else ""
        out["nodes"][node_id] = {**a, "name": name, "evidence": ev.add(
            "runtime", f"`{name}` ran in {a['executions']} of {n_runs} executions ({a['visits']} visits): {timing}{errors}", None, node_id)}
    return out


def build(graph: WorkflowGraph, repo: Repository | None = None, masker: Masker | None = None, node_id: str | None = None,
          observed: dict[str, Any] | None = None) -> dict[str, Any]:
    """The context bundle for the workflow, or for one node of it. `observed` is runtime.aggregate(...) when recorded
    executions touch the workflow."""
    masker = masker or Masker()
    ev = _Evidence()
    scope = "node" if node_id else "workflow"
    if graph.built:
        ev.add("source", f"the workflow `{graph.name}` is built here ({graph.extraction})", graph.built.label())
    real = [n for n in graph.nodes if n.kind not in ("start", "end")]
    bundle: dict[str, Any] = {
        "scope": scope,
        "workflow": {"id": graph.id, "name": graph.name, "framework": graph.framework, "extraction": graph.extraction,
                     "repository": graph.repository, "digest": graph.digest, "state_keys": graph.state_keys, "features": graph.features,
                     "counts": graph.counts(), "problems": graph.problems(), "notes": graph.notes},
        "nodes": [_node_fact(graph, n, ev, repo, masker, with_source=(n.id == node_id)) for n in real],
        "edges": [_edge_fact(graph, e, ev) for e in graph.edges],
        "paths": [[graph.node(i).name for i in p] for p in graph.paths(START, END, limit=12)],
        "missing": ([] if observed else [RUNTIME_MISSING]) + ([f"Discovery could not determine: {note}" for note in graph.notes]),
    }
    if observed:
        bundle["runtime"] = _runtime(graph, observed, ev)
        bundle["missing"].append(f"Run-time facts come from {bundle['runtime']['what']} only. A step or path they do not show is not "
                                 "seen in them, which does not mean it never happens. Cost and token counts are not recorded here.")
    if node_id:
        n = graph.node(node_id)
        bundle["node"] = next((f for f in bundle["nodes"] if f["id"] == node_id), {"id": n.id, "name": n.name, "kind": n.kind,
                                                                                    "provenance": n.provenance, "evidence": {}})
        bundle["node"]["incoming"] = [f for f in bundle["edges"] if f["target"] == node_id]
        bundle["node"]["outgoing"] = [f for f in bundle["edges"] if f["source"] == node_id]
        bundle["node"]["on_paths"] = [p for p in bundle["paths"] if n.name in p]
        if observed:
            seen = bundle["runtime"]["nodes"].get(node_id)
            bundle["runtime_node"] = {"executions": bundle["runtime"]["executions"], "what": bundle["runtime"]["what"], "seen": seen,
                                      "failures": [f for f in bundle["runtime"]["failures"] if f["node"] == node_id]}
    bundle["evidence"] = ev.items
    return bundle


def as_text(bundle: dict[str, Any], limit: int = 12000) -> str:
    """The bundle as plain text for a model: facts first, then the evidence with its excerpts. Bounded."""
    w = bundle["workflow"]
    lines = [f"WORKFLOW {w['name']} ({w['framework']}; {w['extraction']})",
             f"revision: {w['repository'].get('revision', 'unknown')}",
             f"state keys: {', '.join(w['state_keys']) or 'not found'}", "", "NODES"]
    for n in bundle["nodes"]:
        lines.append(f"- {n['name']} [{n['kind']}, kind known by {n['kind_basis']}, {n['provenance']}] "
                     f"reads {n['reads'] or '—'} writes {n['writes'] or '—'} calls {n['calls'][:8] or '—'} "
                     f"tools {n['tools'] or '—'} config {n['config'] or '—'} handles_errors={n['handles_errors']} "
                     f"evidence {sorted(set(n['evidence'].values()))}")
    lines += ["", "TRANSITIONS"]
    for e in bundle["edges"]:
        lines.append(f"- {e['source_name']} -> {e['target_name']} [{e['kind']}{', when ' + e['label'] if e['label'] else ''}"
                     f"{', decided by ' + e['router'] if e['router'] else ''}; {e['provenance']}] evidence {e['evidence']}")
    if bundle.get("node"):
        lines += ["", f"SELECTED NODE: {bundle['node']['name']}"]
    if bundle.get("runtime"):
        r = bundle["runtime"]
        lines += ["", f"RUN-TIME EVIDENCE ({r['what']})"]
        lines += [f"- {n['name']}: {n['executions']} of {r['executions']} executions, {n['visits']} visits, mean {n['mean_s']} s, "
                  f"longest {n['max_s']} s, errors {n['errors']} evidence {n['evidence']}" for n in r["nodes"].values()]
        lines += [f"- not seen in these executions: {', '.join(r['not_seen']) or 'nothing'}"]
        lines += [f"- path taken {p['executions']}x: {' > '.join(p['path'])}" for p in r["paths"][:5]]
        lines += [f"- failure in {f['trace']} at {f['node']}: {f['error']}" for f in r["failures"][:8]]
    lines += ["", "NOT KNOWN", *[f"- {m}" for m in bundle["missing"]], "", "EVIDENCE"]
    for item in bundle["evidence"]:
        lines.append(f"[{item['id']}] ({item['kind']}) {item['what']}" + (f" — {item['ref']}" if item["ref"] else ""))
        if item.get("excerpt"):
            lines += ["<source-excerpt>", item["excerpt"], "</source-excerpt>"]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + "\n… (context cut at its size limit)"
