import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from langreplay import demo
from langreplay.fingerprint import build_of
from langreplay.mcp_server import PROTOCOL_VERSIONS, Server
from langreplay.replay import replay
from langreplay.store import Store
from langreplay.targets import Target

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def project(tmp_path):
    """The demo project, with a baseline run of the buggy agent and a candidate run of the fixed one."""
    config = demo.build(tmp_path)
    store = Store(config.store_dir)
    originals = [store.load_trace(i) for i in store.trace_ids()]
    replay(originals, Target(config.target("v1")), store, role="baseline", build=build_of(None, {"agent": "v1"}))
    replay(originals, Target(config.target("v2")), store, role="candidate", build=build_of(None, {"agent": "v2"}))
    return tmp_path


def configure(root: Path, **sections):
    path = root / "langreplay.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key, value in sections.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key].update(value)
        else:
            data[key] = value
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


class Client:
    def __init__(self, root: Path, version: str = "2025-11-25"):
        self.server = Server(root, log=io.StringIO())
        self.n = 0
        self.init = self.request("initialize", {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})

    def request(self, method, params=None):
        self.n += 1
        return self.server.handle({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})

    def call(self, name, **arguments):
        answer = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "result" in answer, answer
        result = answer["result"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        return result


def test_initialize_negotiates_the_protocol_and_describes_the_server(project):
    c = Client(project, "2025-06-18")
    result = c.init["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "langreplay"
    assert set(result["capabilities"]) == {"tools", "resources"}
    assert "never asserted" in result["instructions"]
    assert Client(project, "1999-01-01").init["result"]["protocolVersion"] == PROTOCOL_VERSIONS[0]


def test_only_read_tools_are_listed_by_default_and_each_says_it_only_reads(project):
    tools = Client(project).request("tools/list")["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == ["list_traces", "get_trace", "list_cases", "get_case", "list_runs", "get_run_report",
                     "get_comparison", "get_builds", "list_failures", "get_check_reference",
                     "get_repair_evidence", "get_repair_attempt", "list_repair_attempts"]
    for t in tools:
        assert t["inputSchema"]["type"] == "object" and t["inputSchema"]["additionalProperties"] is False
        assert t["annotations"]["readOnlyHint"] is True and t["description"]


def test_a_case_comes_with_what_was_measured(project):
    result = Client(project).call("get_case", case="ebook-return-wrong-format")["structuredContent"]
    measured = result["measured"]
    assert measured["level"] == "guarded" and measured["build"] == "agent=v2"
    assert [c["candidate"]["status"] for c in measured["criteria"]] == ["pass"] * 4
    assert [c["original"]["status"] for c in measured["criteria"]] == ["fail", "fail", "fail", "pass"]
    assert result["case"]["criteria"][0]["approved_by"] == "demo-reviewer"
    cases = Client(project).call("list_cases")["structuredContent"]["cases"]
    assert {c["id"]: c["claim"] for c in cases} == {"delivery-time-answer": "pass", "ebook-return-wrong-format": "guarded",
                                                    "damaged-book-goes-to-claims": "pass"}


def test_answers_are_masked(project):
    c = Client(project)
    for answer in (c.call("get_trace", trace="demo-ebook-return"), c.call("list_traces"),
                   c.call("get_comparison", ref="ebook-return-wrong-format", all_rows=True)):
        text = answer["content"][0]["text"]
        assert "B-1001" not in text and "B-1003" not in text
    trace = c.call("get_trace", trace="demo-ebook")["structuredContent"]
    assert trace["input"]["order_id"] == "<order_id>" and trace["masked"] is True
    assert [s["kind"] for s in trace["steps"]][:3] == ["stage", "llm", "retrieval"]


def test_the_comparison_shows_the_first_divergence_and_only_changed_rows(project):
    comp = Client(project).call("get_comparison", ref="ebook-return-wrong-format")["structuredContent"]
    al = comp["alignment"]
    first = next(r for r in al["rows"] if r["index"] == al["first_divergence"])
    assert first["verdict"] == "added" and first["kind"] == "turn"
    assert all(r["verdict"] != "same" for r in al["rows"])
    assert comp["verdict"] == "changed" and comp["case"] == "ebook-return-wrong-format"


def test_the_run_report_builds_and_failures(project):
    c = Client(project)
    report = c.call("get_run_report")["structuredContent"]
    assert report["fixed"] == ["ebook-return-wrong-format"] and report["regressions"] == []
    assert "alignment" not in json.dumps(report)
    builds = {b["build"]: b for b in c.call("get_builds")["structuredContent"]["builds"]}
    assert builds["agent=v2"]["measured"]["fixes_verified"] == ["ebook-return-wrong-format"]
    assert builds["agent=v1"]["measured"] is None and builds["agent=v1"]["note"] == "no candidate run of this build"
    assert c.call("list_failures")["structuredContent"]["failed_to_run"] == []
    runs = c.call("list_runs")["structuredContent"]["runs"]
    assert [r["role"] for r in runs] == ["candidate", "baseline"]


def test_a_failed_run_is_listed_with_its_error(project, monkeypatch):
    (project / "broken_agent.py").write_text("def run(payload):\n    raise TimeoutError('the model did not answer in 20 s')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(project))
    configure(project, targets={"broken": {"kind": "python", "environment": "local", "call": "broken_agent:run"}})
    configure(project, mcp={"write_tools": ["start_replay"]})
    c = Client(project)
    c.call("start_replay", target="broken", cases=["delivery-time-answer"])
    failures = c.call("list_failures")["structuredContent"]
    (row,) = failures["failed_to_run"]
    assert row["trace"] == "demo-delivery-time" and row["cases"] == ["delivery-time-answer"]
    assert "TimeoutError: the model did not answer in 20 s" in row["error"]
    assert row["failing_step"]["name"] == "target"


def test_write_tools_are_off_until_the_project_enables_them(project):
    c = Client(project)
    answer = c.request("tools/call", {"name": "propose_case", "arguments": {"trace": "demo-delivery-time"}})
    assert answer["error"]["code"] == -32602 and "mcp.write_tools" in answer["error"]["message"]
    configure(project, mcp={"write_tools": ["propose_case", "start_replay", "record_proofs", "approve_everything"]})
    tools = {t["name"]: t for t in Client(project).request("tools/list")["result"]["tools"]}
    assert {"propose_case", "start_replay", "record_proofs"} <= set(tools) and "approve_everything" not in tools
    assert tools["start_replay"]["annotations"] == {"title": "Replay on a target", "readOnlyHint": False, "openWorldHint": True,
                                                    "destructiveHint": True, "idempotentHint": False}


def test_a_proposed_case_is_written_unapproved_and_checked_on_the_original(project):
    configure(project, mcp={"write_tools": ["propose_case"]})
    c = Client(project)
    result = c.call("propose_case", trace="demo-damaged", id="damage-never-answered", role="fix", title="A damaged book gets an answer",
                    criteria=[{"check": "outcome_is", "value": "replied", "approved_by": "someone-else"},
                              {"check": "tool_not_called", "tool": "escalate"},
                              {"check": "no_error"}],
                    cause={"statement": "Damage reports always go to a person.", "anchors": ["step:tool/escalate", "step:tool/cancel_order#1"]})
    body = result["structuredContent"]
    assert body["written"] == "cases/damage-never-answered/case.yaml"
    written = yaml.safe_load((project / body["written"]).read_text(encoding="utf-8"))
    assert all("approved_by" not in crit for crit in written["criteria"])
    assert {k: v["status"] for k, v in body["on_original"].items()} == {"c1": "fail", "c2": "fail", "c3": "pass"}
    assert body["warnings"] == ["c3 passes on the original: it does not describe the failure, so passing it later proves no fix"]
    assert [a["ok"] for a in body["anchors"]] == [True, False]
    again = c.call("propose_case", trace="demo-damaged", id="damage-never-answered")
    assert again["isError"] is True and "already exists" in again["content"][0]["text"]
    judge = c.call("propose_case", trace="demo-damaged", id="x", criteria=[{"check": "judge", "command": ["rm", "-rf", "/"]}])
    assert judge["isError"] is True and "runs a command" in judge["content"][0]["text"]
    assert not (project / "cases" / "x").exists()
    unknown = c.call("propose_case", trace="demo-damaged", id="y", criteria=[{"check": "nonsense"}])
    assert unknown["isError"] is True and "unknown check" in unknown["content"][0]["text"]


def test_a_replay_refuses_production_and_records_proofs(project):
    configure(project, targets={"prod": {"kind": "http", "environment": "production", "url": "http://x"}},
              mcp={"write_tools": ["start_replay", "record_proofs"]})
    c = Client(project)
    refused = c.call("start_replay", target="prod")
    assert refused["isError"] is True and "refused" in refused["content"][0]["text"]
    missing = c.call("start_replay", target="nowhere")
    assert missing["isError"] is True and "no target `nowhere`" in missing["content"][0]["text"]
    run = c.call("start_replay", target="v2", cases=["ebook-return-wrong-format"], labels={"model": "scripted"})["structuredContent"]
    assert run["environment"] == "local" and run["build"] == "model=scripted"
    assert run["traces"][0]["candidate_ended"]["kind"] == "replied"
    proofs = c.call("record_proofs", run=run["run"])["structuredContent"]
    assert proofs["written"] == ["cases/ebook-return-wrong-format/proofs.yaml"]


def test_protocol_errors_and_bad_arguments(project):
    c = Client(project)
    assert c.request("tools/call", {"name": "nope", "arguments": {}})["error"]["code"] == -32602
    assert c.request("does/not/exist")["error"]["code"] == -32601
    assert c.request("ping") == {"jsonrpc": "2.0", "id": c.n, "result": {}}
    assert c.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    bad = c.call("get_case")
    assert bad["isError"] is True and bad["structuredContent"]["problems"] == ["`case` is required"]
    bad = c.call("list_traces", limit="ten", colour="blue")
    assert set(bad["structuredContent"]["problems"]) == {"`limit` must be of type integer",
                                                         "`colour` is not an argument of list_traces (arguments: limit)"}
    missing = c.call("get_case", case="no-such-case")
    assert missing["isError"] is True and "no case `no-such-case`" in missing["content"][0]["text"]


def test_resources_list_and_read(project):
    c = Client(project)
    uris = [r["uri"] for r in c.request("resources/list")["result"]["resources"]]
    assert "langreplay://case/ebook-return-wrong-format" in uris
    assert any(u.startswith("langreplay://run/") and u.endswith("/report") for u in uris)
    read = c.request("resources/read", {"uri": "langreplay://case/delivery-time-answer"})["result"]["contents"][0]
    assert read["mimeType"] == "application/json" and json.loads(read["text"])["case"]["role"] == "guard"
    trace = json.loads(c.request("resources/read", {"uri": "langreplay://trace/demo-damaged"})["result"]["contents"][0]["text"])
    assert trace["input"]["order_id"] == "<order_id>"
    assert c.request("resources/read", {"uri": "langreplay://case/nope"})["error"]["code"] == -32002
    templates = c.request("resources/templates/list")["result"]["resourceTemplates"]
    assert [t["uriTemplate"] for t in templates][0] == "langreplay://case/{id}"


def test_older_clients_get_text_only_results(project):
    result = Client(project, "2025-03-26").request("tools/call", {"name": "list_cases", "arguments": {}})["result"]
    assert "structuredContent" not in result and json.loads(result["content"][0]["text"])["cases"]


def test_the_stdio_loop_keeps_stdout_for_protocol_messages_only(project, monkeypatch):
    (project / "chatty.py").write_text("def run(payload):\n    print('hello from the agent')\n    return 'ok'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(project))
    configure(project, targets={"chatty": {"kind": "python", "environment": "local", "call": "chatty:run"}},
              mcp={"write_tools": ["start_replay"]})
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "start_replay", "arguments": {"target": "chatty", "cases": ["delivery-time-answer"]}}},
    ]
    stdin = io.BytesIO(("\n".join(json.dumps(x) for x in lines) + "\nnot json\n").encode("utf-8"))
    stdout, log = io.BytesIO(), io.StringIO()
    Server(project, log=log).serve(stdin, stdout)
    answers = [json.loads(line) for line in stdout.getvalue().decode("utf-8").splitlines()]
    assert [a.get("id") for a in answers] == [1, 2, None]
    assert answers[1]["result"]["isError"] is False
    assert answers[2]["error"]["code"] == -32700
    assert "hello from the agent" in log.getvalue()


def test_the_command_runs_over_real_stdio_with_the_official_mcp_client(project):
    mcp = pytest.importorskip("mcp")
    import anyio
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def session():
        params = StdioServerParameters(command=sys.executable, args=["-m", "langreplay", "-C", str(project), "mcp"],
                                       env={**os.environ, "PYTHONPATH": SRC})
        async with stdio_client(params) as (read, write):
            async with mcp.ClientSession(read, write) as s:
                init = await s.initialize()
                tools = await s.list_tools()
                result = await s.call_tool("get_case", {"case": "ebook-return-wrong-format"})
                resources = await s.list_resources()
                return init, tools, result, resources

    init, tools, result, resources = anyio.run(session)
    assert init.serverInfo.name == "langreplay"
    assert len(tools.tools) == 13 and all(t.annotations.readOnlyHint for t in tools.tools)
    assert result.isError is False and result.structuredContent["measured"]["level"] == "guarded"
    assert any(str(r.uri) == "langreplay://case/ebook-return-wrong-format" for r in resources.resources)


def test_the_command_starts_and_stops_with_stdin(project):
    proc = subprocess.run([sys.executable, "-m", "langreplay", "-C", str(project), "mcp"], input=b"", capture_output=True,
                          env={**os.environ, "PYTHONPATH": SRC}, timeout=60)
    assert proc.returncode == 0 and proc.stdout == b""
    assert b"serving" in proc.stderr and b"write tools: none" in proc.stderr
