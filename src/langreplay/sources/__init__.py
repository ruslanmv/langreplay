"""Trace sources: where original evidence comes from.

A source answers one question: `fetch(trace_id) -> Trace`. Files need no source object: `read_file` recognises the
native format, a Langfuse trace body and an OTLP JSON export.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

from ..config import ConfigError
from ..model import SCHEMA, Trace
from . import langfuse, otlp
from .common import StepRules


class TraceSource(Protocol):
    kind: str

    def fetch(self, trace_id: str) -> Trace: ...


def parse_any(body: Any) -> list[Trace]:
    """The traces in one decoded JSON document, whichever of the known shapes it has."""
    if isinstance(body, list):
        return [t for item in body for t in parse_any(item)]
    if not isinstance(body, dict):
        raise ConfigError("expected a JSON object or a list of them")
    if body.get("schema") == SCHEMA or ("steps" in body and "id" in body):
        return [Trace.from_dict(body)]
    if "resourceSpans" in body:
        return otlp.parse(body)
    if "observations" in body and "id" in body:
        return [langfuse.parse(body)]
    if isinstance(body.get("data"), list):  # a page of an API listing
        return parse_any(body["data"])
    if isinstance(body.get("trace"), dict):
        return parse_any(body["trace"])
    raise ConfigError("not a LangReplay trace, a Langfuse trace (with `observations`) or an OTLP export (`resourceSpans`)")


def read_file(path: Path) -> list[Trace]:
    """`.json` (one document) or `.jsonl` (one document per line)."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        if path.suffix.lower() == ".jsonl":
            return [t for line in text.splitlines() if line.strip() for t in parse_any(json.loads(line))]
        return parse_any(json.loads(text))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path}: not JSON ({exc})") from exc


def make_source(config: dict[str, Any] | None) -> TraceSource:
    cfg = config or {}
    kind = str(cfg.get("kind") or "langfuse")
    if kind == "langfuse":
        return langfuse.LangfuseSource(cfg)
    raise ConfigError(f"unknown source kind `{kind}` (known: langfuse; files are read with `import file`)")


__all__ = ["StepRules", "TraceSource", "make_source", "parse_any", "read_file"]
