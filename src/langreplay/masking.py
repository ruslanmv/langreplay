"""Masking: what a report may show.

Reports are masked by default; the evidence on disk is never changed. The built-in patterns cover the values that
identify a person or open a door in almost any system (e-mail addresses, long digit runs, IP addresses, key-like
secrets). A project adds its own (customer codes, order numbers) in `langreplay.yaml`:

    masking:
      keys: [order_id, account]            # argument names whose values are always masked
      domains: true                           # also mask host names, keeping the top-level domain
      patterns:
        - {name: order, regex: "ORD-\\d{6}"}
"""

from __future__ import annotations

import json
import re
from typing import Any

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_SECRET = re.compile(r"\b(?:sk|pk|rk|ghp|gho|glpat|xox[abp])[-_][A-Za-z0-9_-]{12,}\b|\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I)
_DIGITS = re.compile(r"(?<![\w#<:])\d{6,}(?![\w>])")
_DOMAIN = re.compile(r"(?<![\w@.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+)([a-z]{2,24})(?![\w-])", re.I)
_SECRET_KEYS = re.compile(r"(password|passwd|secret|token|api[-_]?key|authorization)", re.I)


class Masker:
    def __init__(self, config: dict[str, Any] | None = None, *, enabled: bool = True) -> None:
        cfg = config or {}
        self.enabled = enabled
        self.keys = {str(k).lower() for k in cfg.get("keys") or []}
        self.domains = bool(cfg.get("domains"))
        self.keep_hosts = {str(h).lower() for h in cfg.get("keep_hosts") or ["localhost"]}
        self.patterns = [(str(p["name"]), re.compile(str(p["regex"]))) for p in cfg.get("patterns") or []]

    def text(self, value: Any) -> str:
        s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        if not self.enabled:
            return s
        for name, rx in self.patterns:
            s = rx.sub(f"<{name}>", s)
        s = _SECRET.sub("<secret>", s)
        s = _EMAIL.sub("<email>", s)
        s = _IPV4.sub("<ip>", s)
        if self.domains:
            s = _DOMAIN.sub(self._domain, s)
        return _DIGITS.sub(lambda m: f"<digits:{len(m.group(0))}>", s)

    def _domain(self, m: re.Match[str]) -> str:
        host = m.group(0).lower()
        if host in self.keep_hosts or any(host.endswith("." + k) for k in self.keep_hosts):
            return m.group(0)
        return f"<domain>.{m.group(2).lower()}"

    def value(self, value: Any, key: str = "") -> Any:
        """A masked copy of arguments or results, structure kept."""
        if not self.enabled:
            return value
        if isinstance(value, dict):
            return {k: self.value(v, str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [self.value(v, key) for v in value]
        if isinstance(value, str):
            low = key.lower()
            if low in self.keys:
                return f"<{low}>"
            if _SECRET_KEYS.search(low):
                return "<secret>"
            return self.text(value)
        if isinstance(value, int) and not isinstance(value, bool) and key.lower() in self.keys:
            return f"<{key.lower()}>"
        return value


def clip(text: str, limit: int = 160) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= limit else one[: limit - 1] + "…"
