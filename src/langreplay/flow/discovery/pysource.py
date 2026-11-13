"""Reading Python source without running it: a parsed module, its definitions and imports, and what a function does.

Everything here works on the syntax tree (`ast`). Nothing is imported or executed, so a repository can do no harm
by being read, and a file that does not parse is skipped with a note.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..graph import SourceRef
from ..repository import Repository

FunctionNode = (ast.FunctionDef, ast.AsyncFunctionDef)
_SETTING = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")


def dotted(node: ast.AST | None) -> str:
    """`a.b.c` for a name or attribute chain, `f()` for a call; empty for anything else."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        base = dotted(node.func)
        return f"{base}()" if base else ""
    return ""


def unparse(node: ast.AST | None, limit: int = 160) -> str:
    if node is None:
        return ""
    try:
        text = ast.unparse(node)
    except Exception:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def own_nodes(scope: ast.AST) -> list[ast.AST]:
    """Every syntax node of a module or function body, without the bodies of functions and classes nested in it."""
    out: list[ast.AST] = []
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        out.append(node)
        if isinstance(node, (*FunctionNode, ast.ClassDef)):
            continue
        todo.extend(ast.iter_child_nodes(node))
    return out


@dataclass
class Module:
    rel: str
    path: Path
    tree: ast.Module
    functions: dict[str, ast.AST] = field(default_factory=dict)      # name, and Class.method
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)
    assigns: dict[str, ast.AST] = field(default_factory=dict)        # module-level name -> value
    imports: dict[str, tuple[str, str | None, int]] = field(default_factory=dict)   # local -> (module, attr, level)
    tools: set[str] = field(default_factory=set)                     # functions decorated as tools

    def ref(self, node: ast.AST, symbol: str | None = None) -> SourceRef:
        return SourceRef(self.rel, getattr(node, "lineno", 1), getattr(node, "end_lineno", None), symbol)


def _is_tool_decorator(dec: ast.AST) -> bool:
    name = dotted(dec.func if isinstance(dec, ast.Call) else dec)
    return name.split(".")[-1] in ("tool", "function_tool")


def parse(repo: Repository, path: Path) -> Module | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return None
    mod = Module(rel=repo.rel(path), path=path, tree=tree)
    for node in ast.walk(tree):                                   # imports anywhere, so a lazy import still resolves
        if isinstance(node, ast.Import):
            for a in node.names:
                mod.imports.setdefault(a.asname or a.name.split(".")[0], (a.name if a.asname else a.name.split(".")[0], None, 0))
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                mod.imports.setdefault(a.asname or a.name, (node.module or "", a.name, node.level))
    for node in tree.body:
        if isinstance(node, FunctionNode):
            mod.functions[node.name] = node
            if any(_is_tool_decorator(d) for d in node.decorator_list):
                mod.tools.add(node.name)
        elif isinstance(node, ast.ClassDef):
            mod.classes[node.name] = node
            for item in node.body:
                if isinstance(item, FunctionNode):
                    mod.functions[f"{node.name}.{item.name}"] = item
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    mod.assigns[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            mod.assigns[node.target.id] = node.value
    return mod


class Sources:
    """The repository's Python modules, parsed on demand and kept."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self.files = list(repo.python_files())
        self._by_rel = {repo.rel(p): p for p in self.files}
        self._cache: dict[str, Module | None] = {}
        self.unparsed: list[str] = []

    def module(self, rel: str) -> Module | None:
        if rel not in self._cache:
            path = self._by_rel.get(rel)
            self._cache[rel] = parse(self.repo, path) if path else None
            if path and self._cache[rel] is None:
                self.unparsed.append(rel)
        return self._cache[rel]

    def find_module(self, origin: Module, name: str, level: int) -> Module | None:
        """The file an import names: relative to the importing file, else by its dotted path anywhere in the repo."""
        parts = [p for p in name.split(".") if p]
        candidates: list[str] = []
        if level:
            base = Path(origin.rel).parent
            for _ in range(level - 1):
                base = base.parent
            stem = (base / Path(*parts)).as_posix() if parts else base.as_posix()
            candidates += [f"{stem}.py", f"{stem}/__init__.py"]
        elif parts:
            tail = "/".join(parts)
            candidates += [f"{tail}.py", f"{tail}/__init__.py", f"src/{tail}.py", f"src/{tail}/__init__.py"]
            sibling = (Path(origin.rel).parent / Path(*parts)).as_posix()
            candidates += [f"{sibling}.py", f"{sibling}/__init__.py"]
            candidates += sorted(r for r in self._by_rel if r.endswith(f"/{tail}.py") or r.endswith(f"/{tail}/__init__.py"))
        for rel in candidates:
            rel = rel.lstrip("./")
            if rel in self._by_rel:
                return self.module(rel)
        return None

    def lookup(self, mod: Module, name: str, depth: int = 0) -> tuple[Module, str, ast.AST] | None:
        """Where a name used in `mod` is defined: (module, name there, the definition or assigned value)."""
        if depth > 6:
            return None
        head, _, rest = name.partition(".")
        if not rest:
            if name in mod.functions:
                return mod, name, mod.functions[name]
            if name in mod.classes:
                return mod, name, mod.classes[name]
            if name in mod.assigns:
                return mod, name, mod.assigns[name]
        elif name in mod.functions:                                # Class.method
            return mod, name, mod.functions[name]
        if head in mod.imports:
            module, attr, level = mod.imports[head]
            if attr is not None:                                   # from module import attr [as head]
                target = self.find_module(mod, f"{module}.{attr}" if module else attr, level)
                if target is not None and rest:                    # attr is a module: look inside it
                    return self.lookup(target, rest, depth + 1)
                target = self.find_module(mod, module, level)
                if target is not None:
                    return self.lookup(target, f"{attr}.{rest}" if rest else attr, depth + 1)
            elif rest:                                             # import module [as head]; head.rest
                target = self.find_module(mod, module, level)
                if target is not None:
                    return self.lookup(target, rest, depth + 1)
        return None

    def constant(self, mod: Module, node: ast.AST | None, depth: int = 0) -> Any:
        """The literal value of an expression when the source states it; None otherwise."""
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Name, ast.Attribute)) and depth < 4:
            found = self.lookup(mod, dotted(node))
            if found and not isinstance(found[2], (*FunctionNode, ast.ClassDef)):
                return self.constant(found[0], found[2], depth + 1)
        return None

    def names_in_list(self, mod: Module, node: ast.AST | None, depth: int = 0) -> list[str]:
        """The names in a list or tuple literal, following one variable: `[search, lookup]` or `TOOLS`."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [dotted(e).split(".")[-1] for e in node.elts if dotted(e)]
        if isinstance(node, (ast.Name, ast.Attribute)) and depth < 3:
            found = self.lookup(mod, dotted(node))
            if found:
                return self.names_in_list(found[0], found[2], depth + 1)
        return []


@dataclass
class FunctionFacts:
    doc: str | None = None
    calls: list[str] = field(default_factory=list)
    call_lines: dict[str, int] = field(default_factory=dict)
    handles_errors: bool = False
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    returns: list[str] = field(default_factory=list)          # literal return values (a router's choices)
    returns_dynamic: bool = False                             # a return value the source does not state
    gotos: list[str] = field(default_factory=list)            # Command(goto=...) and Send(...) targets
    goto_dynamic: bool = False
    tools: list[str] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)    # NAME -> literal value, or None when not a literal


def _strings(sources: Sources, mod: Module, node: ast.AST | None) -> tuple[list[str], bool]:
    """Literal strings an expression can be, and whether it can also be something the source does not state."""
    if node is None:
        return [], False
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        return _strings(sources, mod, node.elt)
    if isinstance(node, ast.IfExp):
        a, da = _strings(sources, mod, node.body)
        b, db = _strings(sources, mod, node.orelse)
        return a + b, da or db
    if isinstance(node, (ast.List, ast.Tuple)):
        out, dyn = [], False
        for e in node.elts:
            s, d = _strings(sources, mod, e)
            out, dyn = out + s, dyn or d
        return out, dyn
    if isinstance(node, ast.Call) and dotted(node.func).split(".")[-1] == "Send" and node.args:
        return _strings(sources, mod, node.args[0])
    if isinstance(node, ast.Name) and node.id in ("END", "START"):
        return ["__end__" if node.id == "END" else "__start__"], False
    value = sources.constant(mod, node)
    if isinstance(value, str):
        return [value], False
    return [], True


def facts(sources: Sources, mod: Module, fn: ast.AST) -> FunctionFacts:
    """What a function's body shows: its calls, the state it reads and returns, where it can route, its settings."""
    out = FunctionFacts()
    if isinstance(fn, ast.Lambda):
        nodes, state = [fn.body, *ast.walk(fn.body)], (fn.args.args[0].arg if fn.args.args else None)
        out.returns, out.returns_dynamic = _strings(sources, mod, fn.body)
    elif isinstance(fn, FunctionNode):
        doc = ast.get_docstring(fn)
        annotated = False
        out.doc = doc.strip().split("\n\n")[0].replace("\n", " ") if doc else None
        nodes = own_nodes(fn)
        args = [a.arg for a in fn.args.args if a.arg not in ("self", "cls")]
        state = args[0] if args else None
        if fn.returns is not None:                                # -> Literal["a", "b"] or Command[Literal[...]]
            for sub in ast.walk(fn.returns):
                if isinstance(sub, ast.Subscript) and dotted(sub.value).split(".")[-1] == "Literal":
                    lits, _ = _strings(sources, mod, sub.slice)
                    target = out.gotos if "Command" in unparse(fn.returns) else out.returns
                    target.extend(lits)
                    annotated = annotated or target is out.gotos
    else:
        return out
    for node in sorted(nodes, key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))):
        if isinstance(node, ast.Try):
            out.handles_errors = True
        elif isinstance(node, ast.Call):
            name = dotted(node.func)
            if name and name not in out.calls and len(out.calls) < 40:
                out.calls.append(name)
                out.call_lines[name] = node.lineno
            last = name.split(".")[-1]
            if last == "Command":
                for kw in node.keywords:
                    if kw.arg == "goto":
                        lits, dyn = _strings(sources, mod, kw.value)
                        out.gotos.extend(lits)
                        out.goto_dynamic = out.goto_dynamic or dyn
                    elif kw.arg == "update" and isinstance(kw.value, ast.Dict):
                        out.writes.extend(k.value for k in kw.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
            elif last == "bind_tools" and node.args:
                out.tools.extend(sources.names_in_list(mod, node.args[0]))
            elif last == "get" and state and dotted(node.func) == f"{state}.get" and node.args:
                key = sources.constant(mod, node.args[0])
                if isinstance(key, str):
                    out.reads.append(key)
        elif isinstance(node, ast.Subscript) and state and dotted(node.value) == state and isinstance(node.ctx, ast.Load):
            key = sources.constant(mod, node.slice)
            if isinstance(key, str):
                out.reads.append(key)
        elif isinstance(node, ast.Return) and node.value is not None:
            if isinstance(node.value, ast.Dict):
                out.writes.extend(k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str))
            elif not (isinstance(node.value, ast.Call) and dotted(node.value.func).split(".")[-1] == "Command"):
                lits, dyn = _strings(sources, mod, node.value)
                out.returns.extend(lits)
                out.returns_dynamic = out.returns_dynamic or dyn
        elif isinstance(node, (ast.Name, ast.Attribute)) and isinstance(getattr(node, "ctx", None), ast.Load):
            name = dotted(node)
            if _SETTING.match(name.split(".")[-1]) and name not in out.settings and name not in ("END", "START") and len(out.settings) < 12:
                found = sources.lookup(mod, name)
                if found and not isinstance(found[2], (*FunctionNode, ast.ClassDef)):
                    value = sources.constant(found[0], found[2])
                    if isinstance(value, str) and len(value) > 120:
                        value = value[:117] + "…"
                    out.settings[name.split(".")[-1]] = {"value": value, "defined": found[0].ref(found[2]).label()}
    if isinstance(fn, FunctionNode) and annotated:            # the annotation lists every target: nothing is left open
        out.goto_dynamic = False
    for attr in ("reads", "writes", "returns", "gotos", "tools"):
        setattr(out, attr, list(dict.fromkeys(getattr(out, attr))))
    return out
