"""Workflow discovery: which agent frameworks a repository uses, and the workflows an adapter can read from it.

An adapter is a function `discover(sources) -> list[WorkflowGraph]` that reads source and runs none of it. LangGraph
is the one adapter in this release. Other frameworks are detected and named, so the result says "CrewAI is used here
and LangReplay cannot read it yet" instead of showing nothing, or a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..graph import WorkflowGraph
from ..repository import Repository
from . import langgraph
from .pysource import Sources

# package name as imported -> (framework, has an adapter)
FRAMEWORKS = {"langgraph": ("LangGraph", True), "langchain": ("LangChain", False), "crewai": ("CrewAI", False),
              "autogen": ("AutoGen", False), "autogen_agentchat": ("AutoGen", False), "agents": ("OpenAI Agents SDK", False),
              "llama_index": ("LlamaIndex", False), "pydantic_ai": ("Pydantic AI", False), "smolagents": ("smolagents", False)}
ADAPTERS = {"LangGraph": langgraph.discover}
_IMPORT = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)


@dataclass
class Discovery:
    repository: Repository
    frameworks: list[dict[str, Any]] = field(default_factory=list)   # name, supported, files
    graphs: list[WorkflowGraph] = field(default_factory=list)
    files_read: int = 0
    notes: list[str] = field(default_factory=list)
    discovered_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"repository": self.repository.to_dict(), "frameworks": self.frameworks, "files_read": self.files_read,
                "notes": self.notes, "discovered_at": self.discovered_at, "graphs": [g.to_dict() for g in self.graphs]}


def discover(repo: Repository) -> Discovery:
    sources = Sources(repo)
    found: dict[str, int] = {}
    for path in sources.files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for package in set(_IMPORT.findall(text)):
            if package in FRAMEWORKS and (package != "agents" or "from agents import" in text):
                name = FRAMEWORKS[package][0]
                found[name] = found.get(name, 0) + 1
    result = Discovery(repository=repo, files_read=len(sources.files),
                       discovered_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    for name, files in sorted(found.items(), key=lambda kv: (kv[0] not in ADAPTERS, kv[0])):
        result.frameworks.append({"name": name, "supported": name in ADAPTERS, "files": files})
    for name, adapter in ADAPTERS.items():
        if name in found:
            result.graphs.extend(adapter(sources))
    info = {k: v for k, v in repo.to_dict().items() if k != "path"}
    for graph in result.graphs:
        graph.repository, graph.discovered_at = info, result.discovered_at
    if not sources.files:
        result.notes.append("No Python file was found in this folder.")
    elif not found:
        result.notes.append("No supported agent framework is imported in this repository's Python files.")
    elif not result.graphs:
        unsupported = [f["name"] for f in result.frameworks if not f["supported"]]
        if any(f["supported"] for f in result.frameworks):
            result.notes.append("LangGraph is imported, but no StateGraph built with add_node was found in the source.")
        if unsupported:
            result.notes.append(f"{', '.join(unsupported)} {'is' if len(unsupported) == 1 else 'are'} used here; "
                                "LangReplay has no adapter for it yet, so no workflow is shown.")
    for rel in sources.unparsed:
        result.notes.append(f"{rel} could not be parsed and was skipped.")
    return result
