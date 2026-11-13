"""The offline demo: three invented customer messages to a bookshop, a buggy assistant (v1) and a fixed one (v2).

`build(folder)` writes a complete small project: the configuration, the three "production" runs of v1 as the
original evidence, one fix case and two guard cases. `langreplay demo` then replays v1 as the baseline and v2 as
the candidate, and verifies. Nothing leaves the machine and no key is needed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..cases import Case, approve, propose, save_case
from ..config import Config
from ..model import Trace
from ..outcomes import outcome_of
from ..store import Store
from . import agent

MESSAGES = {
    "demo-ebook-return": {"order_id": "B-1001", "message": "How do I return the book I bought?"},
    "demo-delivery-time": {"order_id": "B-1002", "message": "How long does delivery take?"},
    "demo-damaged": {"order_id": "B-1003", "message": "My book arrived damaged, the cover is torn."},
}

CONFIG: dict[str, Any] = {
    "targets": {
        "v1": {"kind": "python", "environment": "local", "call": "langreplay.demo.agent:run", "kwargs": {"version": 1}},
        "v2": {"kind": "python", "environment": "local", "call": "langreplay.demo.agent:run", "kwargs": {"version": 2}},
    },
    "outcomes": [
        {"when": {"path": "output.outcome", "equals": "handed_off"}, "outcome": "handed_off", "reason": {"path": "output.reason"}},
    ],
    "masking": {"keys": ["order_id"]},
}


def build(folder: Path) -> Config:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "langreplay.yaml").write_text(
        "# Written by `langreplay demo`. Two targets: the same scripted assistant before (v1) and after (v2) a fix.\n"
        + yaml.safe_dump(CONFIG, sort_keys=False), encoding="utf-8")
    config = Config.load(folder / "langreplay.yaml")
    store = Store(config.store_dir)
    rules = config.data["outcomes"]
    originals: dict[str, Trace] = {}
    for trace_id, payload in MESSAGES.items():   # what "production" (v1) did
        trace = Trace.from_dict({**agent.run(payload, version=1)["trace"], "id": trace_id, "source": "demo"})
        trace.scores = [{"name": "review", "value": 1, "comment": "Wrong format: the customer bought an e-book."}] \
            if trace_id == "demo-ebook-return" else []
        store.save_trace(trace)
        originals[trace_id] = trace

    fix = Case(
        id="ebook-return-wrong-format", role="fix", title="Printed-book return steps for an e-book",
        trace="demo-ebook-return", store="demo", evidence_hash=originals["demo-ebook-return"].evidence_hash(),
        cause={"statement": "The shop's policies were searched before the order was read.",
               "anchors": ["step:tool/get_order#absent", "step:retrieval/search_policies#1"]},
        criteria=[
            {"id": "c1", "check": "tool_called", "tool": "get_order", "before": "search_policies"},
            {"id": "c2", "check": "retrieved_contains", "tool": "search_policies", "value": "E-books"},
            {"id": "c3", "check": "contains", "value": "E-books"},
            {"id": "c4", "check": "outcome_is", "value": "replied"},
        ])
    approve(fix, by="demo-reviewer", on="2026-01-15")
    save_case(fix, config.cases_dir)
    for trace_id, case_id, title in (("demo-delivery-time", "delivery-time-answer", "A delivery question is answered from the policy"),
                                     ("demo-damaged", "damaged-book-goes-to-claims", "A damaged book is handed to the claims team")):
        guard = propose(originals[trace_id], outcome_of(originals[trace_id], rules), case_id=case_id, role="guard", title=title)
        approve(guard, by="demo-reviewer", on="2026-01-15")
        save_case(guard, config.cases_dir)
    return config
