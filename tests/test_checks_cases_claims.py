import pytest
import yaml
from helpers import llm, tool, trace

from langreplay.cases import approve, load_case, load_cases, load_proofs, propose, record_proof, save_case
from langreplay.checks import View, run_check
from langreplay.claims import check_anchor, level_of
from langreplay.config import ConfigError
from langreplay.masking import Masker
from langreplay.outcomes import Outcome, outcome_of

RUN = trace("t", [
    llm("m1", [("get_order", {"order_id": "B-1"}, "a")]),
    tool("c1", "get_order", {"order_id": "B-1"}, {"items": ["The Quiet Orbit (e-book)"], "format": "ebook"}, "a"),
    llm("m2", [("search_policies", {"query": "return"}, "b")]),
    tool("c2", "search_policies", {"query": "return"}, {"policies": [{"title": "Return an e-book"}]}, "b", kind="retrieval"),
    llm("m3", text="Use your library."),
], input={"customer": {"format": "ebook"}}, output={"reply": "Open your Library and press Return."})


def check(criterion, t=RUN, outcome=None):
    return run_check(View(t, outcome or outcome_of(t)), criterion).status


@pytest.mark.parametrize("criterion, expected", [
    ({"check": "outcome_is", "value": "replied"}, "pass"),
    ({"check": "outcome_is", "value": "handed_off"}, "fail"),
    ({"check": "tool_called", "tool": "get_order"}, "pass"),
    ({"check": "tool_called", "tool": "get_*", "before": "search_policies"}, "pass"),
    ({"check": "tool_called", "tool": "search_policies", "before": "get_order"}, "fail"),
    ({"check": "tool_called", "tool": "search_policies", "after": "get_order"}, "pass"),
    ({"check": "tool_called", "tool": "get_order", "args": {"order_id": "b-*"}}, "pass"),
    ({"check": "tool_called", "tool": "get_order", "args": {"order_id": "X"}}, "fail"),
    ({"check": "tool_called", "tool": "cancel_order"}, "fail"),
    ({"check": "tool_not_called", "tool": "cancel_order"}, "pass"),
    ({"check": "tool_not_called", "tool": "search_policies"}, "fail"),
    ({"check": "max_tool_calls", "max": 2}, "pass"),
    ({"check": "max_tool_calls", "max": 0, "tool": "search_policies"}, "fail"),
    ({"check": "no_error"}, "pass"),
    ({"check": "contains", "value": "library"}, "pass"),
    ({"check": "contains", "value": "library", "ignore_case": False}, "fail"),
    ({"check": "not_contains", "value": "post office"}, "pass"),
    ({"check": "regex", "pattern": r"Lib\w+ and press"}, "pass"),
    ({"check": "retrieved_contains", "value": "e-book"}, "pass"),
    ({"check": "retrieved_contains", "value": "e-book", "tool": "get_order"}, "pass"),
    ({"check": "retrieved_contains", "value": "printed"}, "fail"),
    ({"check": "nonsense"}, "not_evaluated"),
    ({"check": "tool_called"}, "not_evaluated"),
])
def test_checks(criterion, expected):
    assert check(criterion) == expected


def test_a_check_that_needs_steps_is_not_evaluated_when_none_were_recorded():
    answer_only = trace("t", [], output="Open your Library and press Return.")
    assert check({"check": "tool_called", "tool": "get_order"}, answer_only) == "not_evaluated"
    assert check({"check": "no_error"}, answer_only) == "not_evaluated"
    assert check({"check": "contains", "value": "library"}, answer_only) == "pass"      # the answer is there
    assert check({"check": "no_error"}, trace("t", [], output=None, error="timeout")) == "fail"


def test_outcome_rules_decide_in_order_and_fall_back_to_the_defaults():
    rules = [
        {"when": {"path": "output.outcome", "equals": "escalated"}, "outcome": "handed_off", "reason": {"path": "output.reason"}},
        {"when": {"step": "handoff"}, "outcome": "handed_off", "reason": "tool"},
        {"when": [{"path": "output.reply", "contains": "sorry"}, {"step_error": "search"}], "outcome": "failed"},
    ]
    assert outcome_of(trace("t", [], output={"outcome": "escalated", "reason": "no_answer"}), rules) == Outcome("handed_off", "no_answer", "rule 1")
    assert outcome_of(trace("t", [tool("c", "handoff", {}, "ok")]), rules).reason == "tool"
    assert outcome_of(trace("t", [tool("c", "search", {}, None, status="error")], output={"reply": "Sorry, try later"}), rules).kind == "failed"
    assert outcome_of(trace("t", [], output={"reply": "Sorry, try later"}), rules).kind == "replied"       # only one of the two conditions
    assert outcome_of(trace("t", [], output=None), rules) == Outcome("failed", "no output", "default: no output")
    assert outcome_of(trace("t", [], output="x", error="boom")).kind == "failed"
    with pytest.raises(ValueError):
        outcome_of(trace("t", []), [{"when": {"error": False}, "outcome": "great"}])


@pytest.mark.parametrize("anchor, ok", [
    ("step:c1", True), ("step:nope", False),
    ("step:tool/get_order", True), ("step:tool/get_order#2", False),
    ("step:retrieval/search_policies#1", True), ("step:tool/cancel_order#absent", True), ("step:tool/get_order#absent", False),
    ("step:widget/x", False),
    ("trace:input.customer.format", True), ("trace:input.customer.format~ebook", True), ("trace:input.customer.format~printed", False),
    ("trace:output.missing", False), ("file:somewhere", False),
])
def test_anchors_are_looked_up_in_the_evidence(anchor, ok):
    assert check_anchor(anchor, RUN).ok is ok


def ladder(**kw):
    base = dict(role="fix", cause={"statement": "x"}, anchors=[], approved=2, original={"c1": "fail", "c2": "pass"},
                baseline=None, candidate={"c1": "pass", "c2": "pass"}, isolated=False, guards_total=2, guards_passing=2)
    return level_of(**{**base, **kw})


def test_the_ladder_claims_only_what_was_measured():
    assert ladder()[0] == "guarded"
    assert ladder(guards_passing=1)[0] == "fixed"
    assert ladder(guards_total=0, guards_passing=0)[0] == "fixed"
    level, notes = ladder(candidate={"c1": "fail", "c2": "pass"})
    assert level == "suggested" and any("c1 failed on the candidate" in n for n in notes)
    assert ladder(candidate={"c1": "not_evaluated", "c2": "pass"})[0] == "suggested"
    assert ladder(candidate=None, baseline={"c1": "fail", "c2": "pass"})[0] == "reproduced"
    assert ladder(candidate=None, isolated=True)[0] == "isolated"
    assert ladder(approved=0, original={}, candidate={})[0] == "suggested"
    assert ladder(cause={}, approved=0, original={}, candidate={})[0] == "none"


def test_criteria_that_already_pass_on_the_original_prove_no_fix():
    level, notes = ladder(original={"c1": "pass", "c2": "pass"})
    assert level == "suggested"
    assert any("do not describe the failure" in n for n in notes)


def test_a_cause_is_cited_only_when_every_anchor_holds():
    good = [check_anchor("step:tool/get_order", RUN)]
    bad = good + [check_anchor("step:nope", RUN)]
    assert ladder(anchors=good, candidate=None)[0] == "cited"
    level, notes = ladder(anchors=bad, candidate=None)
    assert level == "suggested" and any("step:nope" in n for n in notes)


def test_a_guard_is_proposed_from_what_the_original_did_and_nothing_is_approved(tmp_path):
    case = propose(RUN, outcome_of(RUN), case_id="keeps-working", role="guard")
    assert [c["check"] for c in case.criteria] == ["outcome_is", "tool_called", "tool_called", "no_error"]
    assert case.approved == [] and len(case.proposed) == 4
    assert case.evidence_hash == RUN.evidence_hash()
    assert propose(RUN, outcome_of(RUN), case_id="x", role="fix").criteria == []      # a person says what correct means

    assert approve(case, by="jordan", on="2026-01-15", ids=["c1"]) == ["c1"]
    assert approve(case, by="kim", on="2026-01-16") == ["c2", "c3", "c4"]             # the rest; c1 keeps its approver
    path = save_case(case, tmp_path)
    loaded = load_case(path)
    assert [c.get("approved_by") for c in loaded.criteria] == ["jordan", "kim", "kim", "kim"]
    assert [c.id for c in load_cases(tmp_path)] == ["keeps-working"]
    with pytest.raises(ConfigError):
        approve(case, by="x", on="2026-01-15", ids=["c9"])


def test_a_case_file_holds_a_pointer_and_a_hash_never_the_evidence(tmp_path):
    secret = trace("t-secret", [], input={"question": "my email is jane@example.org"}, output="ok")
    path = save_case(propose(secret, outcome_of(secret), case_id="c", role="guard"), tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "jane@example.org" not in text and "t-secret" in text and "sha256:" in text


def test_bad_case_files_are_refused_with_the_reason(tmp_path):
    for body, word in (({"role": "fix"}, "id"), ({"id": "a", "role": "maybe", "source": {"trace": "t"}}, "role"),
                       ({"id": "a", "source": {}}, "source.trace"),
                       ({"id": "a", "source": {"trace": "t"}, "criteria": [{"check": "nonsense"}]}, "unknown check")):
        folder = tmp_path / "x"
        folder.mkdir(exist_ok=True)
        (folder / "case.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
        with pytest.raises(ConfigError, match=word):
            load_case(folder / "case.yaml")


def test_proofs_are_appended_beside_the_case(tmp_path):
    case = load_case(save_case(propose(RUN, outcome_of(RUN), case_id="c", role="guard"), tmp_path))
    record_proof(case, {"kind": "verification", "run": "r1", "state": "pass"})
    record_proof(case, {"kind": "verification", "run": "r2", "state": "regressed"})
    assert [p["run"] for p in load_proofs(case)] == ["r1", "r2"]


def test_masking_hides_what_identifies_a_person_and_keeps_the_shape():
    m = Masker({"keys": ["order_id"], "domains": True, "patterns": [{"name": "order", "regex": r"ORD-\d+"}]})
    text = m.text("jane@example.org called from 10.0.0.7 about ORD-123 on shop.example.net, card 4111111111111111, key sk-abcdefghijklmnop")
    assert text == "<email> called from <ip> about <order> on <domain>.net, card <digits:16>, key <secret>"
    assert m.value({"order_id": "B-9", "password": "hunter2", "n": 3, "items": [{"email": "a@b.co"}]}) == \
        {"order_id": "<order_id>", "password": "<secret>", "n": 3, "items": [{"email": "<email>"}]}
    assert Masker(enabled=False).text("jane@example.org") == "jane@example.org"
