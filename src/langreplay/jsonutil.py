"""Small JSON helpers shared by the kernel. Standard library only."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

_INDEX = re.compile(r"\[(-?\d+)\]")


def stable_dumps(value: Any) -> str:
    """One text for one value: keys sorted, no spaces. Used for hashing and for matching arguments."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def try_json(text: Any) -> Any | None:
    """The value a JSON text holds, or None when it is not JSON (or holds a bare null)."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s or s[0] not in "{[\"-0123456789tfn":
        return None
    try:
        return json.loads(s)
    except ValueError:
        return None


def try_pyrepr(text: Any) -> Any | None:
    """The value a Python repr holds (some frameworks record a dict as `{'a': 1}`), or None."""
    if not isinstance(text, str):
        return None
    s = text.strip()
    if not s or s[0] not in "{[(":
        return None
    try:
        return ast.literal_eval(s)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None


def as_value(raw: Any) -> Any:
    """Recorded arguments or results as a value: parsed when they are JSON text or a Python repr, else as recorded."""
    if isinstance(raw, str):
        parsed = try_json(raw)
        if parsed is None:
            parsed = try_pyrepr(raw)
        return raw if parsed is None else parsed
    return raw


def text_of(value: Any) -> str:
    """The readable text of a message-like value: a string, a `content` field, a list of `{type, text}` blocks, or
    the first choice of a chat completion. Anything else is dumped as JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for block in value:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        if parts or all(isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call") for b in value):
            return "\n".join(parts)
        return stable_dumps(value)
    if isinstance(value, dict):
        choices = value.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            return text_of(choices[0].get("message") or choices[0].get("text"))
        for key in ("content", "text", "output", "answer", "reply", "response"):
            if key in value and value[key] is not None:
                return text_of(value[key])
        return stable_dumps(value)
    return str(value)


def resolve_path(obj: Any, path: str) -> tuple[bool, Any]:
    """`a.b[0].c` inside nested dicts and lists. Returns (found, value)."""
    if path in ("", "."):
        return True, obj
    cur = obj
    for part in path.split("."):
        name = _INDEX.sub("", part)
        if name:
            if isinstance(cur, str):
                cur = as_value(cur)
            if not isinstance(cur, dict) or name not in cur:
                return False, None
            cur = cur[name]
        for idx in _INDEX.findall(part):
            if not isinstance(cur, list):
                return False, None
            try:
                cur = cur[int(idx)]
            except IndexError:
                return False, None
    return True, cur


def json_diff(a: Any, b: Any, path: str = "", limit: int = 200) -> list[dict[str, Any]]:
    """The structural differences between two values: one entry per added, removed or changed leaf."""
    out: list[dict[str, Any]] = []

    def walk(x: Any, y: Any, p: str) -> None:
        if len(out) >= limit:
            return
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y), key=str):
                sub = f"{p}.{k}" if p else str(k)
                if k not in y:
                    out.append({"path": sub, "kind": "removed", "a": x[k]})
                elif k not in x:
                    out.append({"path": sub, "kind": "added", "b": y[k]})
                else:
                    walk(x[k], y[k], sub)
        elif isinstance(x, list) and isinstance(y, list):
            for i in range(max(len(x), len(y))):
                sub = f"{p}[{i}]"
                if i >= len(y):
                    out.append({"path": sub, "kind": "removed", "a": x[i]})
                elif i >= len(x):
                    out.append({"path": sub, "kind": "added", "b": y[i]})
                else:
                    walk(x[i], y[i], sub)
        elif x != y:
            out.append({"path": p or ".", "kind": "changed", "a": x, "b": y})

    walk(a, b, path)
    return out


def drop_keys(value: Any, keys: set[str]) -> Any:
    """A copy without the named keys at any depth (volatile fields such as timestamps and request ids)."""
    if not keys:
        return value
    if isinstance(value, dict):
        return {k: drop_keys(v, keys) for k, v in value.items() if k not in keys}
    if isinstance(value, list):
        return [drop_keys(v, keys) for v in value]
    return value
