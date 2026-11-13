"""Langfuse as a trace source: its public REST API, read-only.

Configuration (langreplay.yaml), every value optional because the usual Langfuse variables are read by default:

    source:
      kind: langfuse
      host: ${env:LANGFUSE_HOST}
      public_key: ${env:LANGFUSE_PUBLIC_KEY}
      secret_key: ${env:LANGFUSE_SECRET_KEY}
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..config import ConfigError, expand
from ..jsonutil import as_value
from ..model import Step, Trace
from .common import duration_s, requests_of, said

# Langfuse observation types -> step kinds. A project corrects the rest by name with `steps:` (sources/common.py).
TYPE_KIND = {
    "GENERATION": "llm", "TOOL": "tool", "RETRIEVER": "retrieval", "SPAN": "stage", "CHAIN": "stage",
    "AGENT": "stage", "GUARDRAIL": "stage", "EVENT": "other", "EVALUATOR": "other", "EMBEDDING": "other",
}


def _tool_call_id(obs: dict[str, Any]) -> str | None:
    for part in (obs.get("output"), obs.get("metadata"), obs.get("input")):
        if isinstance(part, dict) and isinstance(part.get("tool_call_id"), str):
            return part["tool_call_id"]
    return None


def _status(obs: dict[str, Any]) -> tuple[str, str | None]:
    if obs.get("level") == "ERROR":
        return "error", str(obs.get("statusMessage") or "error")
    if obs.get("startTime") and not obs.get("endTime") and obs.get("type") != "EVENT":
        return "open", "the step never finished"
    return "ok", None


def step_of(obs: dict[str, Any]) -> Step:
    kind = TYPE_KIND.get(str(obs.get("type") or "SPAN").upper(), "other")
    status, error = _status(obs)
    step = Step(
        id=str(obs.get("id")), kind=kind, name=str(obs.get("name") or kind), parent_id=obs.get("parentObservationId"),
        input=obs.get("input"), output=obs.get("output"), status=status, error=error, started=obs.get("startTime"),
        duration_s=duration_s(obs.get("startTime"), obs.get("endTime")),
    )
    meta = {k: obs[k] for k in ("model", "level", "version", "promptName", "promptVersion") if obs.get(k) is not None}
    if isinstance(obs.get("metadata"), dict):
        meta["metadata"] = obs["metadata"]
    step.metadata = meta
    if kind == "llm":
        step.requests = requests_of(obs.get("output"))
        step.text = said(obs.get("output"))
    elif kind in ("tool", "retrieval"):
        step.tool_call_id = _tool_call_id(obs)
        if isinstance(step.input, str):
            step.input = as_value(step.input)
    return step


def parse(body: dict[str, Any]) -> Trace:
    """One trace as `GET /api/public/traces/{id}` returns it (the trace with its `observations` and `scores`)."""
    observations = sorted((o for o in body.get("observations") or [] if isinstance(o, dict)),
                          key=lambda o: (str(o.get("startTime") or ""), str(o.get("id"))))
    meta: dict[str, Any] = {k: body[k] for k in ("release", "version", "environment", "sessionId", "tags")
                            if body.get(k) not in (None, [], "")}
    if isinstance(body.get("metadata"), dict):
        meta["metadata"] = body["metadata"]
    scores = [{"name": s.get("name"), "value": s.get("value", s.get("stringValue")), "comment": s.get("comment"),
               "source": s.get("source")} for s in body.get("scores") or [] if isinstance(s, dict)]
    root_error = next((str(o.get("statusMessage") or "error") for o in observations
                       if not o.get("parentObservationId") and o.get("level") == "ERROR"), None)
    return Trace(
        id=str(body["id"]), input=body.get("input"), output=body.get("output"), name=body.get("name"),
        source="langfuse", started=body.get("timestamp"), steps=[step_of(o) for o in observations], scores=scores,
        metadata=meta, error=root_error,
    )


class LangfuseSource:
    kind = "langfuse"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        cfg = expand(config or {})
        env = os.environ
        self.host = str(cfg.get("host") or env.get("LANGFUSE_HOST") or env.get("LANGFUSE_BASE_URL") or "").rstrip("/")
        self.public_key = str(cfg.get("public_key") or env.get("LANGFUSE_PUBLIC_KEY") or "")
        self.secret_key = str(cfg.get("secret_key") or env.get("LANGFUSE_SECRET_KEY") or "")
        self.timeout_s = float(cfg.get("timeout_s") or 30)
        if not (self.host and self.public_key and self.secret_key):
            raise ConfigError("Langfuse needs a host and a key pair: set LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and "
                              "LANGFUSE_SECRET_KEY, or `source:` in langreplay.yaml")

    def _get(self, path: str) -> dict[str, Any]:
        token = base64.b64encode(f"{self.public_key}:{self.secret_key}".encode()).decode()
        req = urllib.request.Request(self.host + path, headers={"Authorization": f"Basic {token}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310 (the host is the user's own)
            return json.loads(resp.read().decode("utf-8"))

    def recent(self, limit: int = 20, name: str | None = None) -> list[dict[str, Any]]:
        """The newest traces of the project: id, name and time. Read-only (`GET /api/public/traces`)."""
        query = {"limit": str(max(1, min(int(limit), 100))), "page": "1", **({"name": name} if name else {})}
        try:
            body = self._get("/api/public/traces?" + urllib.parse.urlencode(query))
        except urllib.error.HTTPError as exc:
            raise ConfigError(f"Langfuse answered HTTP {exc.code} when listing traces") from exc
        except urllib.error.URLError as exc:
            raise ConfigError(f"Langfuse at {self.host} cannot be reached: {exc.reason}") from exc
        return [{"id": str(t["id"]), "name": t.get("name"), "started": t.get("timestamp")} for t in body.get("data") or [] if isinstance(t, dict) and t.get("id")]

    def fetch(self, trace_id: str) -> Trace:
        try:
            return parse(self._get("/api/public/traces/" + urllib.parse.quote(trace_id, safe="")))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LookupError(f"Langfuse has no trace {trace_id}") from exc
            raise ConfigError(f"Langfuse answered HTTP {exc.code} for trace {trace_id}") from exc
        except urllib.error.URLError as exc:
            raise ConfigError(f"Langfuse at {self.host} cannot be reached: {exc.reason}") from exc
