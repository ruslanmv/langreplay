"""LangGraph adapter: a WorkflowGraph from the calls that build a `StateGraph`, read from the syntax tree.

Read as stated in the source (provenance `source_verified`):
    StateGraph(State) / MessageGraph()             a workflow; its state schema and keys
    add_node("name", fn) · add_node(fn) · add_sequence([...])
    add_edge(a, b) · add_edge([a, b], c) · set_entry_point(a) · set_finish_point(a)
    add_conditional_edges(a, router, {"value": "node", ...}) · set_conditional_entry_point(router, {...})
    compile(checkpointer=..., interrupt_before=[...], interrupt_after=[...])
    ToolNode([...]) · create_react_agent(model, tools) · a compiled graph used as a node
    Command(goto="node") written in a node's body

Deduced (provenance `inferred`): the targets of a router that has no mapping, taken from the values it returns.
Not knowable from source (provenance `unresolved`): a target or a name computed at run time. It is drawn, and said.

Nothing is imported or executed. The graph a program builds dynamically (in loops, from configuration) is only
partly visible this way; LangGraph's own export from a running process is a later, opt-in method.
"""

from __future__ import annotations

import ast
import re
from typing import Any

from ..graph import END, START, Edge, Node, SourceRef, WorkflowGraph
from .pysource import FunctionNode, Module, Sources, dotted, facts, own_nodes, unparse

FRAMEWORK = "LangGraph"
UNREGISTERED = "named in a transition, but no add_node for it was found"
EXTRACTION = "static analysis of the source (syntax tree); no code was run"
CONSTRUCTORS = {"StateGraph", "MessageGraph"}
AGENT_CONSTRUCTORS = {"create_react_agent", "create_agent", "create_tool_calling_agent"}
METHODS = {"add_node", "add_edge", "add_conditional_edges", "set_entry_point", "set_finish_point",
           "set_conditional_entry_point", "add_sequence", "compile"}

_LLM = re.compile(r"(llm|model|chat|completion|openai|anthropic|gemini|mistral|ollama)", re.I)
_LLM_VERBS = {"invoke", "ainvoke", "stream", "astream", "create", "generate", "agenerate", "complete", "acomplete", "predict"}
_RETRIEVAL = re.compile(r"(retriev|similarity_search|vector|embedding|\bsearch_index\b|get_relevant_documents)", re.I)
_BY_NAME = (("validator", re.compile(r"(validat|guard|verif|check|moderat|ground|polic)", re.I)),
            ("router", re.compile(r"(rout|classif|intent|triage|dispatch)", re.I)),
            ("human", re.compile(r"(human|approv|escalat|hand_?off)", re.I)),
            ("retrieval", re.compile(r"(retriev|search|lookup_doc|fetch_doc)", re.I)))


def _endpoint(sources: Sources, mod: Module, node: ast.AST | None) -> tuple[str | None, bool]:
    """A node name used in a transition: (name, known). START and END are recognised as names and as strings."""
    if isinstance(node, (ast.Name, ast.Attribute)) and dotted(node).split(".")[-1] in ("START", "END"):
        return (START if dotted(node).endswith("START") else END), True
    value = sources.constant(mod, node)
    if isinstance(value, str):
        return value, True
    if isinstance(node, (ast.Name, ast.Attribute)):               # add_edge(retrieve, generate): functions as names
        found = sources.lookup(mod, dotted(node))
        if found and isinstance(found[2], FunctionNode):
            return dotted(node).split(".")[-1], True
    return (f"<{unparse(node, 40)}>" if node is not None else None), False


def _kwargs(call: ast.Call) -> dict[str, ast.AST]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg}


class _Builder:
    """One workflow under construction, filled from the calls on its builder variable."""

    def __init__(self, sources: Sources, mod: Module, var: str, scope: str | None, ctor: ast.Call) -> None:
        self.sources, self.mod, self.var = sources, mod, var
        self.graph = WorkflowGraph(id=f"{mod.rel}:{scope + '.' if scope else ''}{var}", name=var, framework=FRAMEWORK,
                                   extraction=EXTRACTION, built=mod.ref(ctor, f"{scope + '.' if scope else ''}{var}"))
        self.compiled_as: str | None = None
        self.routers: list[tuple[str, ast.AST | None, ast.AST | None, ast.Call]] = []
        schema = ctor.args[0] if ctor.args else _kwargs(ctor).get("state_schema")
        if schema is not None:
            found = sources.lookup(mod, dotted(schema))
            if found and isinstance(found[2], ast.ClassDef):
                self.graph.state = found[0].ref(found[2], found[1])
                self.graph.state_keys = [s.target.id for s in found[2].body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)]

    # -- nodes ------------------------------------------------------------------------------------------------------
    def _ensure(self, name: str, known: bool, call: ast.AST) -> str:
        if not self.graph.has(name):
            if name in (START, END):
                self.graph.nodes.append(Node(id=name, name="START" if name == START else "END", kind="start" if name == START else "end",
                                             kind_basis="structure", method="the framework's entry and exit"))
            elif known:
                self.graph.nodes.append(Node(id=name, name=name, kind="unknown", provenance="unresolved", registered=self.mod.ref(call),
                                             method=UNREGISTERED))    # replaced when its add_node is read later
            else:
                self.graph.nodes.append(Node(id=name, name=name, kind="unknown", provenance="unresolved", registered=self.mod.ref(call),
                                             method="its name is computed at run time"))
                self.graph.notes.append(f"A node name at {self.mod.ref(call).label()} is computed at run time: {name}.")
        return name

    def add_node(self, call: ast.Call, name_expr: ast.AST | None, action: ast.AST | None) -> None:
        if action is None and name_expr is not None and not isinstance(self.sources.constant(self.mod, name_expr), str):
            action, name_expr = name_expr, None                    # add_node(fn): the function's name is the node's
        if name_expr is not None:
            name, known = _endpoint(self.sources, self.mod, name_expr)
        else:
            name, known = (dotted(action).split(".")[-1].rstrip("()") or f"<{unparse(action, 40)}>"), bool(dotted(action))
        if not name:
            return
        node = Node(id=name, name=name, registered=self.mod.ref(call), method="add_node in the source",
                    provenance="source_verified" if known else "unresolved")
        if not known:
            self.graph.notes.append(f"A node name at {self.mod.ref(call).label()} is computed at run time: {name}.")
        kw = _kwargs(call)
        for key in ("retry", "retry_policy"):
            if key in kw:
                node.config["retry"] = unparse(kw[key])
        if "metadata" in kw:
            node.config["metadata"] = unparse(kw["metadata"])
        self._describe(node, action)
        self.graph.nodes = [n for n in self.graph.nodes if n.id != name] + [node]

    def _describe(self, node: Node, action: ast.AST | None, depth: int = 0) -> None:
        """Fill in where the node is implemented, what it calls, and what kind of step that makes it."""
        s, mod = self.sources, self.mod
        target_mod, fn, symbol = mod, None, None
        expr = action
        if isinstance(expr, (ast.Name, ast.Attribute)):
            found = s.lookup(mod, dotted(expr))
            if found:
                target_mod, symbol, value = found
                if isinstance(value, FunctionNode):
                    fn = value
                else:
                    expr = value                                   # a variable: look at what was assigned to it
                    mod = target_mod
        if isinstance(expr, ast.Lambda):
            fn, symbol = expr, "lambda"
        if fn is not None:
            node.source = target_mod.ref(fn, symbol)
            f = facts(s, target_mod, fn)
            node.description, node.calls, node.reads, node.writes = f.doc, f.calls, f.reads, f.writes
            node.handles_errors, node.tools = f.handles_errors, f.tools
            if f.settings:
                node.config["settings"] = f.settings
            self._kind_from_calls(node, f, target_mod)
            for target in f.gotos:
                self._edge(node.id, target, True, fn, kind="dynamic", method=f"Command(goto=...) in `{symbol}`", ref=target_mod.ref(fn, symbol))
            if f.goto_dynamic:
                self._unresolved(node.id, fn, f"`{symbol}` returns Command(goto=...) with a target computed at run time", target_mod)
            return
        if isinstance(expr, ast.Call):
            ctor = dotted(expr.func).split(".")[-1]
            node.source = mod.ref(expr, symbol or ctor)
            kw = _kwargs(expr)
            if ctor == "ToolNode":
                node.kind, node.kind_basis = "tool", "construct"
                node.tools = s.names_in_list(mod, expr.args[0] if expr.args else kw.get("tools"))
                node.kind_evidence = [f"built with ToolNode(...) at {node.source.label()}"]
            elif ctor in AGENT_CONSTRUCTORS:
                node.kind, node.kind_basis = "agent", "construct"
                node.tools = s.names_in_list(mod, kw.get("tools") or (expr.args[1] if len(expr.args) > 1 else None))
                node.kind_evidence = [f"built with {ctor}(...) at {node.source.label()}: a model that calls tools in a loop"]
                node.config["inner_workflow"] = "prebuilt by the framework; its steps are not in this repository"
            elif ctor == "compile":
                node.kind, node.kind_basis = "subgraph", "construct"
                node.kind_evidence = [f"a compiled graph ({unparse(expr.func, 60)}) used as a node"]
            elif ctor == "partial" and expr.args and depth < 3:
                self._describe(node, expr.args[0], depth + 1)
                return
            else:
                node.kind_evidence = [f"built by {ctor}(...) at {node.source.label()}; discovery does not know this constructor"]
                node.calls = [dotted(expr.func)]
        if node.kind == "step":
            self._kind_from_name(node)

    def _kind_from_calls(self, node: Node, f: Any, mod: Module) -> None:
        def at(call: str) -> str:
            return f"calls `{call}` at {mod.rel}:{f.call_lines.get(call, '?')}"
        known_tools = {t for m in (self.mod, mod) for t in m.tools}
        for call in f.calls:
            parts = call.replace("()", "").split(".")
            if parts[-1] == "interrupt":
                node.kind, node.kind_basis, node.kind_evidence = "human", "call", [at(call) + ": the run pauses for a person"]
                return
        for call in f.calls:
            if _RETRIEVAL.search(call):
                node.kind, node.kind_basis, node.kind_evidence = "retrieval", "call", [at(call)]
                return
        for call in f.calls:
            parts = call.replace("()", "").split(".")
            if parts[-1] in _LLM_VERBS and len(parts) > 1 and _LLM.search(".".join(parts[:-1])):
                node.kind, node.kind_basis, node.kind_evidence = "llm", "call", [at(call)]
                return
        for call in f.calls:                                       # a prebuilt agent kept in a variable and run here
            parts = call.replace("()", "").split(".")
            found = self.sources.lookup(mod, parts[0]) if len(parts) > 1 else None
            if found and isinstance(found[2], ast.Call) and dotted(found[2].func).split(".")[-1] in AGENT_CONSTRUCTORS:
                ctor, kw = found[2], _kwargs(found[2])
                node.kind, node.kind_basis = "agent", "call"
                node.kind_evidence = [at(call) + f": `{parts[0]}` is built with {dotted(ctor.func).split('.')[-1]}(...), a model that calls tools in a loop"]
                node.tools = self.sources.names_in_list(found[0], kw.get("tools") or (ctor.args[1] if len(ctor.args) > 1 else None))
                node.config["inner_workflow"] = "prebuilt by the framework; its steps are not in this repository"
                return
        used = []
        for call in f.calls:
            parts = call.replace("()", "").split(".")
            tool = next((p for p in parts if p in known_tools), None)
            found = self.sources.lookup(mod, parts[0])
            if tool or (found and found[1] in found[0].tools):
                used.append((tool or parts[0], call))
        if used:
            node.kind, node.kind_basis, node.kind_evidence = "tool", "call", [at(used[0][1]) + ": a function declared as a tool"]
            node.tools = list(dict.fromkeys([*node.tools, *[t for t, _ in used]]))
            return
        self._kind_from_name(node)

    def _kind_from_name(self, node: Node) -> None:
        symbol = node.source.symbol if node.source and node.source.symbol not in (None, "lambda") else ""
        for kind, pattern in _BY_NAME:
            if pattern.search(node.name) or pattern.search(symbol or ""):
                node.kind, node.kind_basis = kind, "name"
                node.kind_evidence = [f"its name suggests a {kind}; nothing it calls confirms that"]
                return

    # -- edges ------------------------------------------------------------------------------------------------------
    def _edge(self, source: str, target: str, known: bool, call: ast.AST, *, kind: str = "direct", label: str | None = None,
              router: str | None = None, provenance: str = "source_verified", method: str = "", ref: SourceRef | None = None) -> None:
        self._ensure(source, True, call)
        self._ensure(target, known, call)
        edge = Edge(source=source, target=target, kind=kind, label=label, router=router,
                    provenance=provenance if known else "unresolved", method=method, ref=ref or self.mod.ref(call))
        if edge.id not in {e.id for e in self.graph.edges}:
            self.graph.edges.append(edge)

    def _unresolved(self, source: str, call: ast.AST, why: str, mod: Module | None = None) -> None:
        placeholder = f"?{source}"
        if not self.graph.has(placeholder):
            self.graph.nodes.append(Node(id=placeholder, name="decided at run time", kind="unknown", provenance="unresolved",
                                         kind_basis="structure", method=why, registered=(mod or self.mod).ref(call)))
        self._ensure(source, True, call)
        self.graph.edges.append(Edge(source=source, target=placeholder, kind="conditional", provenance="unresolved", method=why,
                                     ref=(mod or self.mod).ref(call)))
        self.graph.notes.append(f"From `{source}`: {why}. Its possible targets are not all known.")

    def add_edge(self, call: ast.Call, start: ast.AST | None, end: ast.AST | None) -> None:
        starts = start.elts if isinstance(start, (ast.List, ast.Tuple)) else [start]
        target, known = _endpoint(self.sources, self.mod, end)
        for s in starts:
            source, s_known = _endpoint(self.sources, self.mod, s)
            if source and target:
                self._edge(source, target, known and s_known, call, method="add_edge in the source")

    def add_conditional(self, call: ast.Call, source: str, path: ast.AST | None, path_map: ast.AST | None) -> None:
        s, mod = self.sources, self.mod
        router = dotted(path).split(".")[-1] or (unparse(path, 40) if path is not None else None)
        mapped = path_map
        if isinstance(mapped, (ast.Name, ast.Attribute)):
            found = s.lookup(mod, dotted(mapped))
            mapped = found[2] if found else mapped
        if isinstance(mapped, ast.Dict):
            for key, value in zip(mapped.keys, mapped.values):
                target, known = _endpoint(s, mod, value)
                label = s.constant(mod, key) if key is not None else None
                if target:
                    self._edge(source, target, known, call, kind="conditional", label=None if label is None else str(label), router=router,
                               method=f"the mapping given to add_conditional_edges; `{router}` picks the value")
            return
        if isinstance(mapped, (ast.List, ast.Tuple)):
            for item in mapped.elts:
                target, known = _endpoint(s, mod, item)
                if target:
                    self._edge(source, target, known, call, kind="conditional", router=router,
                               method=f"the list of targets given to add_conditional_edges; `{router}` picks one")
            return
        fn, fn_mod = None, mod                                      # no mapping: the router's return value is the target
        if isinstance(path, ast.Lambda):
            fn = path
        elif path is not None:
            found = s.lookup(mod, dotted(path))
            if found and isinstance(found[2], FunctionNode):
                fn_mod, _, fn = found
        if fn is None:
            self._unresolved(source, call, f"the router `{router}` could not be read")
            return
        f = facts(s, fn_mod, fn)
        for target in dict.fromkeys([*f.returns, *f.gotos]):
            self._edge(source, target, True, call, kind="conditional", label=None, router=router, provenance="inferred",
                       method=f"a value `{router}` returns; no mapping was given, so the value is the target")
        if f.returns_dynamic or f.goto_dynamic or not (f.returns or f.gotos):
            self._unresolved(source, call, f"`{router}` returns a value computed at run time")

    # -- the calls ----------------------------------------------------------------------------------------------------
    def apply(self, method: str, call: ast.Call) -> None:
        a, kw = call.args, _kwargs(call)

        def arg(i: int, *names: str) -> ast.AST | None:
            return a[i] if len(a) > i else next((kw[n] for n in names if n in kw), None)
        if method == "add_node":
            self.add_node(call, arg(0, "node", "name"), arg(1, "action"))
        elif method == "add_sequence":
            names: list[str] = []
            for item in (a[0].elts if a and isinstance(a[0], (ast.List, ast.Tuple)) else []):
                if isinstance(item, ast.Tuple) and len(item.elts) == 2:
                    self.add_node(call, item.elts[0], item.elts[1])
                else:
                    self.add_node(call, None, item)
                names.append(self.graph.nodes[-1].id)
            for x, y in zip(names, names[1:]):
                self._edge(x, y, True, call, method="add_sequence in the source")
        elif method == "add_edge":
            self.add_edge(call, arg(0, "start_key"), arg(1, "end_key"))
        elif method == "set_entry_point":
            self.add_edge(call, ast.Name(id="START", ctx=ast.Load()), arg(0, "key"))
        elif method == "set_finish_point":
            self.add_edge(call, arg(0, "key"), ast.Name(id="END", ctx=ast.Load()))
        elif method == "add_conditional_edges":
            source, known = _endpoint(self.sources, self.mod, arg(0, "source"))
            if source:
                self._ensure(source, known, call)
                self.add_conditional(call, source, arg(1, "path"), arg(2, "path_map"))
        elif method == "set_conditional_entry_point":
            self._ensure(START, True, call)
            self.add_conditional(call, START, arg(0, "path"), arg(1, "path_map"))
        elif method == "compile":
            self.graph.features["compiled"] = True
            if "checkpointer" in kw:
                self.graph.features["checkpointer"] = unparse(kw["checkpointer"], 80)
            for key in ("interrupt_before", "interrupt_after"):
                names = self.sources.names_in_list(self.mod, kw.get(key)) or \
                    [v for v in ([self.sources.constant(self.mod, e) for e in getattr(kw.get(key), "elts", [])]) if isinstance(v, str)]
                if names:
                    self.graph.features[key] = names

    def finish(self) -> WorkflowGraph:
        g = self.graph
        for node in g.nodes:
            if node.method == UNREGISTERED:
                g.notes.append(f"`{node.name}` is named in a transition at {node.registered.label()}, but discovery found no add_node for it.")
        for key in ("interrupt_before", "interrupt_after"):
            for name in g.features.get(key, []):
                if g.has(name):
                    g.node(name).config[key] = True
        for node in g.nodes:                                       # a step whose only job is to choose the next step
            if node.kind == "step" and any(e.kind != "direct" for e in g.outgoing(node.id)) and not node.calls:
                node.kind, node.kind_basis = "router", "structure"
                node.kind_evidence = ["conditional transitions leave it, and it calls nothing"]
        g.name = self.compiled_as or g.name
        order = {START: -1, END: 10**6}
        g.nodes.sort(key=lambda n: order.get(n.id, 0))
        return g


def _root(node: ast.AST) -> ast.AST:
    """The start of a call chain: `builder` in builder.add_node(...).add_edge(...), or the StateGraph(...) call."""
    while True:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            node = node.func.value
        elif isinstance(node, ast.Attribute):
            node = node.value
        else:
            return node


def _is_ctor(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and dotted(node.func).split(".")[-1] in CONSTRUCTORS


def uses_langgraph(text: str) -> bool:
    return "langgraph" in text and any(c in text for c in CONSTRUCTORS)


def discover(sources: Sources) -> list[WorkflowGraph]:
    graphs: list[WorkflowGraph] = []
    for path in sources.files:
        try:
            if not uses_langgraph(path.read_text(encoding="utf-8", errors="replace")):
                continue
        except OSError:
            continue
        mod = sources.module(sources.repo.rel(path))
        if mod is None:
            continue
        module_level: dict[str, _Builder] = {}
        scopes: list[tuple[str | None, ast.AST]] = [(None, mod.tree)] + \
            [(n.name, n) for n in ast.walk(mod.tree) if isinstance(n, FunctionNode)]
        for scope_name, scope in scopes:
            nodes = own_nodes(scope)
            local: dict[str, _Builder] = {}
            by_ctor: dict[int, _Builder] = {}
            for stmt in sorted((n for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign))), key=lambda n: n.lineno):
                value = stmt.value
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                names = [t.id for t in targets if isinstance(t, ast.Name)]
                if value is None or not names:
                    continue
                root = _root(value)
                if _is_ctor(root) and id(root) not in by_ctor:
                    builder = _Builder(sources, mod, names[0], scope_name, root)   # type: ignore[arg-type]
                    by_ctor[id(root)] = local[names[0]] = builder
                    if value is not root and dotted(value.func).split(".")[-1] == "compile":   # type: ignore[union-attr]
                        builder.compiled_as = names[0]
                elif isinstance(root, ast.Name) and isinstance(value, ast.Call) and dotted(value.func).split(".")[-1] == "compile":
                    owner = local.get(root.id) or module_level.get(root.id)
                    if owner is not None:
                        owner.compiled_as = names[0]
            calls = [n for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in METHODS]
            for call in sorted(calls, key=lambda n: (n.end_lineno or n.lineno, n.end_col_offset or 0)):
                root = _root(call)
                builder = by_ctor.get(id(root)) if _is_ctor(root) else \
                    (local.get(root.id) or module_level.get(root.id)) if isinstance(root, ast.Name) else None
                if builder is not None:
                    builder.apply(call.func.attr, call)             # type: ignore[union-attr]
            if scope_name is None:
                module_level = local
            graphs.extend(b.finish() for b in local.values() if scope_name is not None)
        graphs.extend(b.finish() for b in module_level.values())
    graphs = [g for g in graphs if any(n.kind not in ("start", "end") for n in g.nodes)]
    return sorted(graphs, key=lambda g: g.id)
