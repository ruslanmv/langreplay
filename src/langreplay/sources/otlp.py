"""OpenTelemetry traces exported as OTLP JSON (`resourceSpans`), read with the two attribute conventions agents
use today: OpenTelemetry's GenAI semantic conventions (`gen_ai.*`) and OpenInference (`openinference.span.kind`,
`input.value`, `output.value`).

Experimental: both conventions are still moving, and exporters differ in what they record. A span this module
cannot classify becomes a `stage`; correct it by name with `steps:` in langreplay.yaml.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..jsonutil import as_value
from ..model import Step, Trace
from .common import requests_of, said

_OPENINFERENCE = {"LLM": "llm", "TOOL": "tool", "RETRIEVER": "retrieval", "RERANKER": "retrieval",
                  "CHAIN": "stage", "AGENT": "stage", "GUARDRAIL": "stage", "EMBEDDING": "other", "EVALUATOR": "other"}
_GENAI = {"chat": "llm", "text_completion": "llm", "generate_content": "llm", "execute_tool": "tool",
          "invoke_agent": "stage", "create_agent": "stage", "embeddings": "other"}


def _attr_value(v: dict[str, Any]) -> Any:
    for key in ("stringValue", "boolValue", "doubleValue"):
        if key in v:
            return v[key]
    if "intValue" in v:
        try:
            return int(v["intValue"])
        except (TypeError, ValueError):
            return v["intValue"]
    if "arrayValue" in v:
        return [_attr_value(x) for x in (v["arrayValue"] or {}).get("values") or []]
    if "kvlistValue" in v:
        return {x.get("key"): _attr_value(x.get("value") or {}) for x in (v["kvlistValue"] or {}).get("values") or []}
    return None


def _attrs(span: dict[str, Any]) -> dict[str, Any]:
    return {a.get("key"): _attr_value(a.get("value") or {}) for a in span.get("attributes") or [] if isinstance(a, dict)}


def _iso(nanos: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(nanos) / 1e9, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OSError):
        return None


def _first(attrs: dict[str, Any], *keys: str) -> Any:
    return next((attrs[k] for k in keys if attrs.get(k) not in (None, "")), None)


def _step(span: dict[str, Any]) -> Step:
    a = _attrs(span)
    kind = _OPENINFERENCE.get(str(a.get("openinference.span.kind") or "").upper()) \
        or _GENAI.get(str(a.get("gen_ai.operation.name") or "").lower()) or "stage"
    name = str(span.get("name") or kind)
    if kind == "tool":
        name = str(_first(a, "gen_ai.tool.name", "tool.name") or name)
    status = span.get("status") or {}
    failed = status.get("code") in (2, "STATUS_CODE_ERROR", "ERROR")
    start, end = span.get("startTimeUnixNano"), span.get("endTimeUnixNano")
    try:
        dur = round((int(end) - int(start)) / 1e9, 3) if start and end else None
    except (TypeError, ValueError):
        dur = None
    step = Step(
        id=str(span.get("spanId")), kind=kind, name=name, parent_id=span.get("parentSpanId") or None,
        input=as_value(_first(a, "input.value", "gen_ai.tool.call.arguments", "gen_ai.input.messages")),
        output=as_value(_first(a, "output.value", "gen_ai.tool.call.result", "gen_ai.output.messages")),
        status="error" if failed else "ok", error=str(status.get("message") or "error") if failed else None,
        started=_iso(start), duration_s=dur,
        tool_call_id=_first(a, "gen_ai.tool.call.id", "tool_call.id") if kind in ("tool", "retrieval") else None,
    )
    model = _first(a, "gen_ai.request.model", "gen_ai.response.model", "llm.model_name")
    if model:
        step.metadata["model"] = model
    if kind == "llm":
        step.requests = requests_of(step.output)
        step.text = said(step.output)
    return step


def parse(body: dict[str, Any]) -> list[Trace]:
    """Every trace in an OTLP JSON export, one Trace per `traceId`."""
    by_trace: dict[str, list[dict[str, Any]]] = {}
    for rs in body.get("resourceSpans") or []:
        for ss in (rs or {}).get("scopeSpans") or []:
            for span in (ss or {}).get("spans") or []:
                if isinstance(span, dict) and span.get("traceId"):
                    by_trace.setdefault(str(span["traceId"]), []).append(span)
    traces: list[Trace] = []
    for trace_id, spans in by_trace.items():
        spans.sort(key=lambda s: (int(s.get("startTimeUnixNano") or 0), str(s.get("spanId"))))
        steps = [_step(s) for s in spans]
        ids = {s.id for s in steps}
        roots = [s for s in steps if not s.parent_id or s.parent_id not in ids]
        root = roots[0] if roots else None
        traces.append(Trace(
            id=trace_id, input=root.input if root else None, output=root.output if root else None,
            name=root.name if root else None, source="otlp", started=root.started if root else None, steps=steps,
            error=root.error if root and root.status == "error" else None,
        ))
    return traces
