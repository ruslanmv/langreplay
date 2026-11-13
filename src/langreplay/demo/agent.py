"""A small scripted shop assistant for the demo and the tests. No model, no network: every "model turn" is a fixed
rule, so the same input always gives the same run. The bookshop, its orders and its policies are invented.

Version 1 has a bug: it searches the shop's policies without reading the order, so a customer who bought an e-book
gets the return steps for a printed book. Version 2 reads the order first.

    run({"order_id": "B-1001", "message": "..."}, version=1)
      -> {"output": {...}, "trace": {...}}        the trace is in LangReplay's own format
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..model import SCHEMA

ORDERS = {
    "B-1001": {"item": "The Quiet Orbit (e-book)", "format": "ebook"},
    "B-1002": {"item": "The Quiet Orbit (paperback)", "format": "printed"},
    "B-1003": {"item": "Atlas of Small Rivers (hardcover)", "format": "printed"},
}
POLICIES = [
    {"id": "pol-11", "format": "printed", "topic": "return", "title": "Return a printed book",
     "text": "Printed books: pack the book, print the return label from your order page and post it within 30 days."},
    {"id": "pol-12", "format": "ebook", "topic": "return", "title": "Return an e-book",
     "text": "E-books: open your library, choose the e-book and press Return within 14 days; the money comes back to your card."},
    {"id": "pol-20", "format": "any", "topic": "delivery", "title": "Delivery times",
     "text": "Orders leave the warehouse within one working day; delivery takes two to four working days."},
]


class _Recorder:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.n = 0

    def add(self, kind: str, name: str, **fields: Any) -> str:
        self.n += 1
        step = {"id": f"s{self.n}", "kind": kind, "name": name, **{k: v for k, v in fields.items() if v is not None}}
        self.steps.append(step)
        return step["id"]

    def turn(self, text: str | None, asks: list[tuple[str, dict[str, Any]]]) -> list[str]:
        ids = [f"call-{self.n + 1}-{i}" for i in range(len(asks))]
        self.add("llm", "shop_assistant.model", text=text,
                 requests=[{"tool": tool, "args": args, "id": cid} for (tool, args), cid in zip(asks, ids)])
        return ids

    def tool(self, kind: str, name: str, args: dict[str, Any], output: Any, call_id: str) -> None:
        self.add(kind, name, input=args, output=output, tool_call_id=call_id)


def _search(query: str, fmt: str | None) -> list[dict[str, Any]]:
    q = query.lower()
    topic = "return" if "return" in q else "delivery" if "deliver" in q else None
    hits = [p for p in POLICIES if p["topic"] == topic]
    if fmt:
        hits = [p for p in hits if p["format"] in (fmt, "any")]
    else:
        hits = hits[:1]   # v1's bug: with no format, the first policy on the topic wins
    return [{"id": p["id"], "title": p["title"], "text": p["text"]} for p in hits]


def run(payload: dict[str, Any], version: int = 1) -> dict[str, Any]:
    message = str(payload.get("message") or "")
    order_id = str(payload.get("order_id") or "")
    rec = _Recorder()
    rec.add("stage", "receive", output={"accepted": True})

    if "damaged" in message.lower():
        (cid,) = rec.turn(None, [("escalate", {"queue": "claims"})])
        rec.tool("tool", "escalate", {"queue": "claims"}, {"accepted": True}, cid)
        output: dict[str, Any] = {"outcome": "handed_off", "reason": "damaged_item", "queue": "claims"}
    else:
        fmt = None
        if version >= 2:   # the fix: read the order before searching
            (cid,) = rec.turn(None, [("get_order", {"order_id": order_id})])
            order = ORDERS.get(order_id, {"item": "unknown", "format": "unknown"})
            rec.tool("tool", "get_order", {"order_id": order_id}, {"items": [order["item"]], "format": order["format"]}, cid)
            fmt = order["format"]
        args = {"query": message, **({"format": fmt} if fmt else {})}
        (cid,) = rec.turn(None, [("search_policies", args)])
        policies = _search(message, fmt)
        rec.tool("retrieval", "search_policies", args, {"policies": policies}, cid)
        if policies:
            reply = f"Here is how. {policies[0]['text']}"
            rec.turn(reply, [])
            output = {"outcome": "replied", "reply": reply, "sources": [policies[0]["id"]]}
        else:
            (cid,) = rec.turn(None, [("escalate", {"queue": "service"})])
            rec.tool("tool", "escalate", {"queue": "service"}, {"accepted": True}, cid)
            output = {"outcome": "handed_off", "reason": "no_policy", "queue": "service"}

    rec.add("stage", "send", output={"sent": output["outcome"] == "replied"})
    # The id carries no order value: ids are never masked, so they must not hold one.
    run_key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    trace = {"schema": SCHEMA, "id": f"assistant-v{version}-{run_key}", "name": "customer_message", "input": payload,
             "output": output, "steps": rec.steps, "metadata": {"agent_version": version}}
    return {"output": output, "trace": trace}
