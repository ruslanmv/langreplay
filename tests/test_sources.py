import json

import pytest
from helpers import llm, tool, trace

from langreplay.config import ConfigError
from langreplay.model import Trace, link_tool_calls
from langreplay.sources import StepRules, langfuse, otlp, parse_any, read_file
from langreplay.sources.common import requests_of

LANGFUSE = {
    "id": "t-1", "name": "message", "timestamp": "2026-01-10T10:00:00Z", "input": {"question": "hi"},
    "output": {"reply": "hello"}, "release": "1.4.2",
    "scores": [{"name": "review", "value": 2, "comment": "wrong product", "source": "ANNOTATION"}],
    "observations": [
        {"id": "o3", "type": "TOOL", "name": "get_order", "parentObservationId": "o1", "startTime": "2026-01-10T10:00:02Z",
         "endTime": "2026-01-10T10:00:03.500Z", "input": "{\"order_id\": \"B-1\"}", "output": {"content": "[]", "tool_call_id": "call_a"}},
        {"id": "o1", "type": "SPAN", "name": "agent", "startTime": "2026-01-10T10:00:00Z", "endTime": "2026-01-10T10:00:05Z"},
        {"id": "o2", "type": "GENERATION", "name": "model", "parentObservationId": "o1", "startTime": "2026-01-10T10:00:01Z",
         "endTime": "2026-01-10T10:00:02Z", "model": "some-model",
         "output": {"role": "assistant", "content": "", "tool_calls": [{"id": "call_a", "type": "function",
                    "function": {"name": "get_order", "arguments": "{\"order_id\": \"B-1\"}"}}]}},
        {"id": "o4", "type": "TOOL", "name": "search_policies", "parentObservationId": "o1", "startTime": "2026-01-10T10:00:04Z",
         "endTime": "2026-01-10T10:00:04.200Z", "level": "ERROR", "statusMessage": "HTTP 429", "input": {"query": "x"}},
    ],
}


def test_a_langfuse_trace_becomes_steps_in_time_order_with_kinds_status_and_duration():
    t = langfuse.parse(LANGFUSE)
    assert [s.id for s in t.steps] == ["o1", "o2", "o3", "o4"]
    assert [s.kind for s in t.steps] == ["stage", "llm", "tool", "tool"]
    assert t.steps[2].duration_s == 1.5
    assert t.steps[2].input == {"order_id": "B-1"}          # JSON text is read as a value
    assert (t.steps[3].status, t.steps[3].error) == ("error", "HTTP 429")
    assert t.scores[0]["comment"] == "wrong product"
    assert t.metadata["release"] == "1.4.2"


def test_the_model_turn_and_the_tool_call_are_joined_by_the_call_id():
    t = langfuse.parse(LANGFUSE)
    turn, call = t.steps[1], t.steps[2]
    assert [(r.tool, r.args, r.id) for r in turn.requests] == [("get_order", {"order_id": "B-1"}, "call_a")]
    assert call.tool_call_id == "call_a"


@pytest.mark.parametrize("output, expected", [
    ({"tool_calls": [{"name": "a", "args": {"x": 1}, "id": "1"}]}, [("a", {"x": 1}, "1")]),                       # LangChain
    ({"choices": [{"message": {"tool_calls": [{"id": "2", "function": {"name": "b", "arguments": "{}"}}]}}]}, [("b", {}, "2")]),  # OpenAI
    ([{"type": "text", "text": "ok"}, {"type": "tool_use", "id": "3", "name": "c", "input": {"y": 2}}], [("c", {"y": 2}, "3")]),   # Anthropic
    ({"content": [{"type": "tool_use", "id": "4", "name": "d", "input": {}}]}, [("d", {}, "4")]),
    ("plain text", []),
    (None, []),
])
def test_tool_requests_are_read_from_every_common_shape(output, expected):
    assert [(r.tool, r.args, r.id) for r in requests_of(output)] == expected


def test_a_tool_step_without_a_call_id_takes_the_earliest_unclaimed_request_for_its_tool():
    t = trace("t", [llm("m1", [("search", {"q": "a"}, None), ("search", {"q": "b"}, None)]),
                    tool("c1", "search", {"q": "a"}, "A"), tool("c2", "search", {"q": "b"}, "B")])
    assert [s.tool_call_id for s in t.steps[1:]] == ["req:m1:0", "req:m1:1"]


def test_step_rules_reclassify_by_name_and_drop_plumbing_keeping_the_tree():
    t = Trace.from_dict({"id": "t", "steps": [
        {"id": "a", "kind": "stage", "name": "agent"},
        {"id": "b", "kind": "stage", "name": "RunnableSequence", "parent_id": "a"},
        {"id": "c", "kind": "stage", "name": "search_policies", "parent_id": "b"},
    ]})
    StepRules({"retrieval": ["^search_policies$"], "ignore": ["^Runnable"]}).apply(t)
    assert [(s.id, s.kind, s.parent_id) for s in t.steps] == [("a", "stage", None), ("c", "retrieval", "a")]


def test_the_evidence_hash_ignores_ids_and_times_and_moves_with_what_the_run_did():
    a = langfuse.parse(LANGFUSE)
    moved = json.loads(json.dumps(LANGFUSE))
    for o in moved["observations"]:
        o["id"] = "x" + o["id"]
        if o.get("parentObservationId"):
            o["parentObservationId"] = "x" + o["parentObservationId"]
    assert langfuse.parse(moved).evidence_hash() == a.evidence_hash()
    moved["output"] = {"reply": "different"}
    assert langfuse.parse(moved).evidence_hash() != a.evidence_hash()


OTLP = {"resourceSpans": [{"scopeSpans": [{"spans": [
    {"traceId": "tr1", "spanId": "s1", "name": "agent", "startTimeUnixNano": "1000000000", "endTimeUnixNano": "4000000000",
     "attributes": [{"key": "openinference.span.kind", "value": {"stringValue": "AGENT"}},
                    {"key": "input.value", "value": {"stringValue": "{\"q\": \"hi\"}"}},
                    {"key": "output.value", "value": {"stringValue": "done"}}]},
    {"traceId": "tr1", "spanId": "s2", "parentSpanId": "s1", "name": "execute_tool lookup", "startTimeUnixNano": "2000000000",
     "endTimeUnixNano": "2500000000", "status": {"code": 2, "message": "timeout"},
     "attributes": [{"key": "gen_ai.operation.name", "value": {"stringValue": "execute_tool"}},
                    {"key": "gen_ai.tool.name", "value": {"stringValue": "lookup"}},
                    {"key": "gen_ai.tool.call.id", "value": {"stringValue": "call_9"}},
                    {"key": "gen_ai.tool.call.arguments", "value": {"stringValue": "{\"id\": 7}"}}]},
]}]}]}


def test_an_otlp_export_is_read_with_both_attribute_conventions():
    (t,) = otlp.parse(OTLP)
    assert (t.id, t.input, t.output) == ("tr1", {"q": "hi"}, "done")
    call = t.steps[1]
    assert (call.kind, call.name, call.input, call.tool_call_id) == ("tool", "lookup", {"id": 7}, "call_9")
    assert (call.status, call.error, call.duration_s) == ("error", "timeout", 0.5)


def test_a_file_is_recognised_by_its_shape(tmp_path):
    native = trace("n-1", [tool("c", "x", {}, "y")]).to_dict()
    (tmp_path / "all.json").write_text(json.dumps([native, LANGFUSE, OTLP]), encoding="utf-8")
    assert [t.id for t in read_file(tmp_path / "all.json")] == ["n-1", "t-1", "tr1"]
    (tmp_path / "lines.jsonl").write_text(json.dumps(native) + "\n\n" + json.dumps(LANGFUSE) + "\n", encoding="utf-8")
    assert [t.id for t in read_file(tmp_path / "lines.jsonl")] == ["n-1", "t-1"]
    with pytest.raises(ConfigError):
        parse_any({"something": "else"})


def test_a_native_trace_survives_a_round_trip():
    t = link_tool_calls(langfuse.parse(LANGFUSE))
    again = Trace.from_dict(json.loads(json.dumps(t.to_dict())))
    assert again.to_dict() == t.to_dict()
    assert again.evidence_hash() == t.evidence_hash()
