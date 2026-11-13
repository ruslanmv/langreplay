from helpers import llm, stage, tool, trace

from langreplay.align import align, normalize_args, steps_of
from langreplay.compare import compare
from langreplay.outcomes import Outcome


def rows(o, c, **kw):
    return align(steps_of(o, "original", **kw), steps_of(c, "candidate", **kw))


def by_name(result, name):
    return [r for r in result["rows"] if r["name"] == name]


def test_the_same_run_twice_is_all_same_whatever_the_ids():
    o = trace("o", [stage("a", "receive"), llm("m", [("search", {"q": "x"}, "1")]), tool("c", "search", {"q": "x"}, {"hits": 2}, "1"), llm("e", text="done")])
    c = trace("c", [stage("A", "receive"), llm("M", [("search", {"q": "x"}, "9")]), tool("C", "search", {"q": "x"}, {"hits": 2}, "9"), llm("E", text="done")])
    r = rows(o, c)
    assert r["summary"]["same"] == 4 and r["first_divergence"] is None
    assert {x["verdict"] for x in r["rows"]} == {"same"}


def test_calls_match_by_tool_and_arguments_not_by_position():
    o = trace("o", [tool("1", "a", {"k": 1}, "x"), tool("2", "b", {"k": 2}, "y")])
    c = trace("c", [tool("1", "b", {"k": 2}, "y"), tool("2", "a", {"k": 1}, "x")])
    assert rows(o, c)["summary"]["same"] == 2


def test_one_call_left_on_each_side_of_the_same_tool_is_arguments_changed():
    o = trace("o", [tool("1", "search", {"q": "return"}, "printed-book policy")])
    c = trace("c", [tool("1", "search", {"q": "return", "format": "ebook"}, "e-book policy")])
    (row,) = rows(o, c)["rows"]
    assert (row["verdict"], row["confidence"]) == ("changed", "arguments-changed")
    assert row["changes"] == ["arguments", "response"]
    assert row["drift"] is False        # the arguments differ, so a different answer is expected


def test_as_many_calls_left_on_each_side_pair_in_order_and_say_they_are_uncertain():
    o = trace("o", [tool("1", "get", {"id": 1}, "a"), tool("2", "get", {"id": 2}, "b")])
    c = trace("c", [tool("1", "get", {"id": 3}, "a"), tool("2", "get", {"id": 4}, "b")])
    r = rows(o, c)
    assert [x["confidence"] for x in r["rows"]] == ["uncertain", "uncertain"]
    assert r["summary"]["uncertain"] == 2 and r["summary"]["changed"] == 0
    assert r["first_divergence"] is None     # nothing a developer can trust to look at first


def test_added_and_removed_calls_and_the_first_divergence():
    o = trace("o", [tool("1", "search", {"q": "x"}, "r"), tool("2", "old", {}, "r")])
    c = trace("c", [tool("1", "lookup", {"id": 1}, "r"), tool("2", "search", {"q": "x"}, "r")])
    r = rows(o, c)
    assert [(x["name"], x["verdict"]) for x in r["rows"]] == [("lookup", "added"), ("search", "same"), ("old", "removed")]
    assert r["first_divergence"] == 0


def test_the_same_call_answering_differently_is_tool_drift_and_volatile_keys_can_be_ignored():
    o = trace("o", [tool("1", "price", {"sku": "a"}, {"price": 10, "request_id": "r1"})])
    c = trace("c", [tool("1", "price", {"sku": "a"}, {"price": 12, "request_id": "r2"})])
    r = rows(o, c)
    assert r["rows"][0]["drift"] is True and r["summary"]["tool_drift"] == 1
    assert [d["path"] for d in r["rows"][0]["diff"]] == ["price", "request_id"]
    same = trace("c", [tool("1", "price", {"sku": "a"}, {"price": 10, "request_id": "r2"})])
    assert rows(o, same, ignore_keys={"request_id"})["summary"]["same"] == 1


def test_a_failed_call_is_a_status_change_not_drift():
    o = trace("o", [tool("1", "price", {"sku": "a"}, {"price": 10})])
    c = trace("c", [tool("1", "price", {"sku": "a"}, None, status="error")])
    (row,) = rows(o, c)["rows"]
    assert "status" in row["changes"] and row["drift"] is False
    assert rows(o, c)["summary"]["errors"] == 1


def test_turns_pair_through_the_calls_they_asked_for():
    o = trace("o", [llm("m1", [("a", {"k": 1}, "x1")]), tool("c1", "a", {"k": 1}, "r", "x1"), llm("m2", text="answer one")])
    c = trace("c", [llm("n0", [("extra", {}, "y0")]), tool("d0", "extra", {}, "r", "y0"),
                    llm("n1", [("a", {"k": 1}, "y1")]), tool("d1", "a", {"k": 1}, "r", "y1"), llm("n2", text="answer two")])
    r = rows(o, c)
    turns = [(x["verdict"], x["confidence"], (x["original"] or {}).get("id"), (x["candidate"] or {}).get("id")) for x in r["rows"] if x["kind"] == "turn"]
    assert ("same", "exact", "m1", "n1") in turns
    assert ("added", "unmatched", None, "n0") in turns
    assert ("changed", "by-position", "m2", "n2") in turns


def test_arguments_are_normalised_for_matching_only():
    assert normalize_args({"b": " Example.COM ", "a": 1}) == normalize_args('{"a": 1, "b": "example.com"}')
    assert normalize_args({"id": "TEST-7"}, {"TEST-7": "REAL-7"}) == normalize_args({"id": "REAL-7"})
    o = trace("o", [tool("1", "get", {"id": "REAL-7"}, "r")])
    c = trace("c", [tool("1", "get", {"id": "TEST-7"}, "r")])
    r = rows(o, c, substitutions={"TEST-7": "REAL-7"})
    assert r["summary"]["same"] == 1
    assert r["rows"][0]["candidate"]["args"] == {"id": "TEST-7"}      # shown as recorded


def test_a_delegation_is_its_own_scope_and_what_happens_inside_a_tool_is_not_compared():
    def run(prefix, inner_args, with_inside):
        steps = [llm(prefix + "m", [("task", {"do": "research"}, "t1")]), tool(prefix + "t", "task", {"do": "research"}, "report", "t1"),
                 llm(prefix + "sm", [("search", inner_args, "s1")], parent=prefix + "t"),
                 tool(prefix + "sc", "search", inner_args, "hits", "s1", parent=prefix + "t")]
        if with_inside:
            steps.append(tool(prefix + "http", "http_get", {"url": "u"}, "200", parent=prefix + "sc"))
        return trace(prefix, steps)

    r = rows(run("o", {"q": "a"}, True), run("c", {"q": "b"}, False))
    assert r["inside"] == {"original": 1, "candidate": 0}
    assert not by_name(r, "http_get")
    (task,) = by_name(r, "task")
    assert (task["kind"], task["verdict"]) == ("task", "same")
    (inner,) = by_name(r, "search")
    assert (inner["scope"], inner["confidence"]) == ("task:ot", "arguments-changed")


def test_compare_keeps_routing_answer_and_flow_apart():
    o = trace("o", [tool("1", "search", {"q": "x"}, "r")], output={"reply": "A"})
    same = compare(o, trace("c", [tool("9", "search", {"q": "x"}, "r")], output={"reply": "A"}))
    assert (same["verdict"], same["routing_changed"], same["answer_changed"], same["flow_changed"]) == ("same", False, False, False)
    answer = compare(o, trace("c", [tool("9", "search", {"q": "x"}, "r")], output={"reply": "B"}))
    assert (answer["verdict"], answer["answer_changed"], answer["flow_changed"]) == ("changed", True, False)
    rules = [{"when": {"path": "output.handoff", "exists": True}, "outcome": "handed_off", "reason": {"path": "output.handoff"}}]
    routed = compare(o, trace("c", [tool("9", "search", {"q": "x"}, "r")], output={"handoff": "claims"}), outcome_rules=rules)
    assert routed["routing_changed"] and routed["candidate"]["outcome"] == {"kind": "handed_off", "reason": "claims", "rule": "rule 1"}


def test_a_candidate_that_failed_or_has_no_steps_says_so_instead_of_guessing():
    o = trace("o", [tool("1", "search", {"q": "x"}, "r")], output="A")
    failed = compare(o, trace("c", [], output=None, error="timeout"))
    assert failed["verdict"] == "failed" and failed["flow_changed"] is None and failed["alignment"] is None
    answer_only = compare(o, trace("c", [], output="A"))
    assert answer_only["verdict"] == "same" and answer_only["flow_changed"] is None


def test_how_a_run_ended_is_a_row_of_its_own():
    o = trace("o", [])
    r = align(steps_of(o, "original", Outcome("replied")), steps_of(o, "candidate", Outcome("handed_off", "no_article")))
    (row,) = r["rows"]
    assert (row["kind"], row["verdict"], row["changes"]) == ("outcome", "changed", ["outcome"])
    assert r["summary"]["decisions"] == 1
