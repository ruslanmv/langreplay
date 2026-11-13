"""What every source adapter needs: reading a model turn's tool requests, timing, and reclassifying steps by name."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from ..jsonutil import as_value, text_of
from ..model import Step, ToolRequest, Trace, link_tool_calls


def duration_s(start: Any, end: Any) -> float | None:
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        a = datetime.fromisoformat(start.replace("Z", "+00:00"))
        b = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        return None
    return round((b - a).total_seconds(), 3)


def _request(raw: Any) -> ToolRequest | None:
    if not isinstance(raw, dict):
        return None
    fn = raw.get("function") if isinstance(raw.get("function"), dict) else None
    name = (fn or raw).get("name")
    if not isinstance(name, str) or not name:
        return None
    args = (fn or {}).get("arguments") if fn else raw.get("args", raw.get("input", raw.get("arguments")))
    rid = raw.get("id") or raw.get("tool_call_id")
    return ToolRequest(tool=name, args=as_value(args), id=str(rid) if rid else None)


def requests_of(output: Any) -> list[ToolRequest]:
    """The tools a model turn asked for, whichever way the provider or framework wrote them: an OpenAI message
    (`tool_calls[].function`), a LangChain message (`tool_calls[].name/args`), Anthropic content blocks
    (`type: tool_use`), or a whole chat completion (`choices[0].message`)."""
    value = as_value(output)
    if isinstance(value, list):
        blocks = [b for b in value if isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call")]
        if blocks:
            return [r for r in map(_request, blocks) if r]
        for item in value:  # a list of messages: the last assistant message decides
            if isinstance(item, dict) and (item.get("tool_calls") or isinstance(item.get("content"), list)):
                found = requests_of(item)
                if found:
                    return found
        return []
    if not isinstance(value, dict):
        return []
    choices = value.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return requests_of(choices[0].get("message"))
    for holder in (value, value.get("additional_kwargs"), value.get("message")):
        if isinstance(holder, dict) and isinstance(holder.get("tool_calls"), list):
            return [r for r in map(_request, holder["tool_calls"]) if r]
    if isinstance(value.get("content"), list):
        return requests_of(value["content"])
    return []


def said(output: Any) -> str | None:
    text = text_of(as_value(output)).strip()
    return text or None


class StepRules:
    """`steps:` in langreplay.yaml: move steps to another kind, or drop them, by name.

        steps:
          tool: ["^lookup_"]            # spans a framework recorded as plain spans but that are tool calls
          retrieval: ["^search_policies$"]
          route: ["^router$"]
          stage: ["^(receive|send)$"]
          ignore: ["^Runnable", "^ChannelWrite"]   # framework plumbing; children are re-parented
    """

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        cfg = config or {}
        self.rules = {kind: [re.compile(str(p)) for p in cfg.get(kind) or []]
                      for kind in ("tool", "retrieval", "route", "stage", "llm", "other", "ignore")}

    def kind(self, name: str, default: str) -> str:
        for kind, patterns in self.rules.items():
            if any(p.search(name) for p in patterns):
                return kind
        return default

    def apply(self, trace: Trace) -> Trace:
        parents = {s.id: s.parent_id for s in trace.steps}
        kept: list[Step] = []
        dropped: set[str] = set()
        for step in trace.steps:
            kind = self.kind(step.name, step.kind)
            if kind == "ignore":
                dropped.add(step.id)
                continue
            step.kind = kind
            kept.append(step)
        for step in kept:  # a child of a dropped step hangs under the nearest kept ancestor
            seen = 0
            while step.parent_id in dropped and seen < 1000:
                step.parent_id = parents.get(step.parent_id)
                seen += 1
        trace.steps = kept
        return link_tool_calls(trace)
