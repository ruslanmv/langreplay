"""Flow Studio: the WorkflowGraph model, LangGraph discovery from source, the node-aware context, and the answers."""

import http.client
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from langreplay import demo
from langreplay.cli import main
from langreplay.config import ConfigError
from langreplay.flow import architect, context, runtime, service
from langreplay.flow.discovery import discover
from langreplay.flow.graph import END, START, Edge, Node, WorkflowGraph, diff
from langreplay.flow.repository import connect
from langreplay.model import Step, Trace
from langreplay.queries import Project
from langreplay.sources import read_file
from langreplay.ui.server import make_server

IMPORTS = "from langgraph.graph import END, START, StateGraph\n"
# A sixth example kept out of the product: a fixture for these tests only.
BACKLOG = Path(__file__).resolve().parents[1] / "examples" / "backlog" / "shop_assistant"


def repo_of(tmp_path, files):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return connect(tmp_path)


def one_graph(tmp_path, source, **more):
    found = discover(repo_of(tmp_path, {"agent.py": IMPORTS + source, **more}))
    assert len(found.graphs) == 1, [g.id for g in found.graphs]
    return found.graphs[0]


def edges(graph):
    return {(e.source, e.target, e.label, e.provenance) for e in graph.edges}


@pytest.fixture
def example():
    return discover(connect(BACKLOG)).graphs[0]


# -- the graph model ----------------------------------------------------------------------------------------------------
def small_graph(**over):
    g = WorkflowGraph(id="agent.py:builder", name="agent", framework="LangGraph", extraction="test",
                      nodes=[Node(START, "START", "start"), Node("a", "a", "llm"), Node("b", "b", "validator"), Node(END, "END", "end")],
                      edges=[Edge(START, "a"), Edge("a", "b", kind="conditional", label="ok"), Edge("a", END, kind="conditional", label="skip"), Edge("b", END)])
    for key, value in over.items():
        setattr(g, key, value)
    return g


def test_a_graph_keeps_its_identity_across_commits_and_changes_it_when_its_meaning_changes():
    g = small_graph(repository={"commit": "1" * 40}, discovered_at="2026-01-15T10:00:00+00:00")
    later = small_graph(repository={"commit": "2" * 40}, discovered_at="2026-02-01T09:00:00+00:00")
    assert g.digest == later.digest and g.digest.startswith("sha256:")           # where and when it was read is not its meaning
    changed = small_graph()
    changed.edges.append(Edge("b", "a", kind="conditional", label="retry"))
    assert changed.digest != g.digest
    assert diff(g, changed) == {"nodes_added": [], "nodes_removed": [], "nodes_changed": [], "edges_added": ["b->a[retry]"], "edges_removed": []}
    assert WorkflowGraph.from_dict(json.loads(json.dumps(g.to_dict()))).to_dict() == g.to_dict()
    assert [n.id for n in g.nodes] == [n.id for n in later.nodes]                # a node's id is its name: stable


def test_paths_and_structural_problems_are_read_from_the_graph():
    g = small_graph()
    assert g.paths() == [[START, "a", "b", END], [START, "a", END]]
    assert g.paths(avoid={"b"}) == [[START, "a", END]]
    assert g.problems() == []
    g.nodes.append(Node("orphan", "orphan"))
    g.edges.append(Edge("b", "ghost"))
    assert g.problems() == ["edge b->ghost names `ghost`, which is not a node", "`orphan` is registered but no transition leads to it"]


# -- discovery from source: the example agent -----------------------------------------------------------------------------
def test_the_example_agent_is_discovered_from_its_source(example):
    g = example
    assert (g.id, g.name, g.framework) == ("shop_assistant/graph.py:builder", "shop_assistant", "LangGraph")
    assert "no code was run" in g.extraction and g.problems() == [] and g.notes == []
    assert g.state_keys == ["message", "intent", "documents", "order", "answer", "check", "attempts"]
    assert g.features == {"compiled": True, "checkpointer": "MemorySaver()"}
    kinds = {n.id: (n.kind, n.kind_basis) for n in g.nodes if n.kind not in ("start", "end")}
    assert kinds == {"classify_intent": ("llm", "call"), "retrieve_policies": ("retrieval", "call"), "look_up_order": ("tool", "call"),
                     "write_answer": ("llm", "call"), "check_answer": ("validator", "name"), "escalate": ("human", "call")}
    assert edges(g) == {
        (START, "classify_intent", None, "source_verified"),
        ("classify_intent", "retrieve_policies", "policy", "source_verified"), ("classify_intent", "look_up_order", "order", "source_verified"),
        ("classify_intent", "escalate", "other", "source_verified"),
        ("retrieve_policies", "write_answer", None, "source_verified"), ("look_up_order", "write_answer", None, "source_verified"),
        ("write_answer", "check_answer", None, "source_verified"),
        ("check_answer", END, None, "inferred"), ("check_answer", "write_answer", None, "inferred"), ("check_answer", "escalate", None, "inferred"),
        ("escalate", END, None, "source_verified")}
    assert g.counts() == {"nodes": {"source_verified": 6}, "edges": {"source_verified": 8, "inferred": 3}}


def test_a_node_carries_where_it_is_implemented_and_what_its_source_shows(example):
    n = example.node("retrieve_policies")
    assert (n.source.path, n.source.symbol, n.registered.path) == ("shop_assistant/nodes.py", "retrieve_policies", "shop_assistant/graph.py")
    assert n.description == "Find the shop's policy documents that match the question."
    assert (n.reads, n.writes) == (["message"], ["documents"])
    assert n.config["settings"]["MIN_RELEVANCE"] == {"value": 0.2, "defined": "shop_assistant/config.py:4"}
    assert "similarity_search_with_score" in n.kind_evidence[0]
    order = example.node("look_up_order")
    assert order.tools == ["get_order"] and order.handles_errors is True
    assert example.node("write_answer").handles_errors is False
    assert "nothing it calls confirms that" in example.node("check_answer").kind_evidence[0]     # a kind known by name says so


# -- the gallery: five architectures ------------------------------------------------------------------------------------
def gallery(example_id):
    return discover(connect(service.example_path(example_id))).graphs[0]


@pytest.mark.parametrize("example_id", [e["id"] for e in service.EXAMPLES])
def test_every_gallery_example_is_read_completely_from_its_source(example_id):
    g = gallery(example_id)
    assert g.name == example_id and g.problems() == [] and g.notes == []
    assert all(n.source is not None for n in g.nodes if n.kind not in ("start", "end"))
    assert "unresolved" not in g.counts()["nodes"] and "unresolved" not in g.counts()["edges"]


def test_the_gallery_shows_five_different_architectures():
    assert len(service.EXAMPLES) == 5
    reflect = gallery("research_assistant")                                   # a critic sends the draft around again
    assert {(e.target, e.provenance) for e in reflect.outgoing("critique_draft")} == {("plan_queries", "inferred"), ("publish_report", "inferred")}
    assert reflect.node("gather_sources").tools == ["web_search", "fetch_page"]

    fan = gallery("code_reviewer")                                            # three checks side by side, then a person
    assert [e.target for e in fan.outgoing("load_diff")] == ["check_style", "check_security", "check_tests"]
    assert [e.source for e in fan.incoming("merge_findings")] == ["check_style", "check_security", "check_tests"]
    assert fan.node("approve_review").kind == "human" and fan.features["checkpointer"] == "MemorySaver()"

    loop = gallery("sql_analyst")                                             # the model and its tools in a loop
    assert ("call_model", "tools", "tools", "source_verified") in edges(loop) and ("tools", "call_model", None, "source_verified") in edges(loop)
    assert loop.node("tools").tools == ["list_tables", "describe_table", "run_query"] and loop.node("call_model").config["retry"]

    team = gallery("trip_planner")                                            # a supervisor and its specialists
    assert sorted(e.target for e in team.outgoing("supervisor")) == [END, "flights", "hotels", "writer"]
    assert all(e.kind == "dynamic" for e in team.outgoing("supervisor")) and [e.target for e in team.outgoing("hotels")] == ["supervisor"]
    assert (team.node("flights").kind, team.node("flights").tools) == ("agent", ["search_flights"])

    reduce = gallery("document_extractor")                                    # one extraction per section, merged and checked
    assert ("split_document", "extract_fields", None, "source_verified") in edges(reduce)
    assert ("validate_record", "split_document", "retry", "source_verified") in edges(reduce)


def test_a_node_may_be_named_in_a_transition_before_it_is_added(tmp_path):
    g = one_graph(tmp_path, '''
def a(state): return {}
g = StateGraph(dict)
g.add_edge(START, "a")
g.add_edge("a", END)
g.add_node("a", a)
''')
    assert g.node("a").provenance == "source_verified" and g.notes == [] and g.problems() == []


# -- discovery from source: the forms LangGraph code takes ----------------------------------------------------------------
def test_entry_and_finish_points_function_names_and_sequences(tmp_path):
    g = one_graph(tmp_path, '''
def load(state): return {"x": 1}
def answer(state): return {"y": 2}
def finish(state): return {}

def build():
    workflow = StateGraph(dict)
    workflow.add_node(load)
    workflow.add_sequence([answer, ("done", finish)])
    workflow.set_entry_point("load")
    workflow.add_edge("load", "answer")
    workflow.set_finish_point("done")
    return workflow.compile()
''')
    assert g.id == "agent.py:build.workflow"
    assert edges(g) == {(START, "load", None, "source_verified"), ("load", "answer", None, "source_verified"),
                        ("answer", "done", None, "source_verified"), ("done", END, None, "source_verified")}
    assert g.node("done").source.symbol == "finish" and g.problems() == []


def test_a_chained_builder_and_a_list_of_sources(tmp_path):
    g = one_graph(tmp_path, '''
def a(state): return {}
def b(state): return {}
def c(state): return {}
app = (StateGraph(dict).add_node("a", a).add_node("b", b).add_node("c", c)
       .add_edge(START, "a").add_edge(START, "b").add_edge(["a", "b"], "c").add_edge("c", END).compile())
''')
    assert g.name == "app" and g.features["compiled"] is True
    assert {(s, t) for s, t, _, _ in edges(g)} == {(START, "a"), (START, "b"), ("a", "c"), ("b", "c"), ("c", END)}


def test_a_router_without_a_mapping_gives_inferred_targets_and_says_what_it_cannot_know(tmp_path):
    g = one_graph(tmp_path, '''
def work(state): return {}
def a(state): return {}
def pick(state):
    if state["n"] > 3:
        return "a"
    return state["next"]
b = StateGraph(dict)
b.add_node("work", work)
b.add_node("a", a)
b.add_edge(START, "work")
b.add_conditional_edges("work", pick)
b.add_edge("a", END)
''')
    assert ("work", "a", None, "inferred") in edges(g)
    assert ("work", "?work", None, "unresolved") in edges(g)
    assert g.node("?work").provenance == "unresolved" and "computed at run time" in g.notes[0]
    assert g.counts()["edges"] == {"source_verified": 2, "inferred": 1, "unresolved": 1}


def test_command_goto_prebuilt_nodes_retry_and_interrupts(tmp_path):
    g = one_graph(tmp_path, '''
from langgraph.prebuilt import ToolNode, create_react_agent
from langgraph.types import Command, RetryPolicy
from langchain_core.tools import tool

@tool
def search_catalogue(q: str) -> str:
    """Search."""
    return q

def plan(state):
    if state.get("done"):
        return Command(goto=END)
    return Command(goto="act", update={"step": 1})

researcher = create_react_agent(model, tools=[search_catalogue])
g = StateGraph(dict)
g.add_node("plan", plan, retry=RetryPolicy(max_attempts=3))
g.add_node("act", ToolNode([search_catalogue]))
g.add_node("research", researcher)
g.add_edge(START, "plan")
g.add_edge("act", "research")
g.add_edge("research", "plan")
graph = g.compile(interrupt_before=["act"])
''')
    assert ("plan", "act", None, "source_verified") in edges(g) and ("plan", END, None, "source_verified") in edges(g)
    assert [e.kind for e in g.outgoing("plan")] == ["dynamic", "dynamic"]
    assert g.node("plan").config["retry"] == "RetryPolicy(max_attempts=3)" and g.node("plan").writes == ["step"]
    assert (g.node("act").kind, g.node("act").tools, g.node("act").config["interrupt_before"]) == ("tool", ["search_catalogue"], True)
    assert (g.node("research").kind, g.node("research").kind_basis, g.node("research").tools) == ("agent", "construct", ["search_catalogue"])
    assert g.features["interrupt_before"] == ["act"]


def test_what_the_source_does_not_state_is_marked_never_guessed(tmp_path):
    g = one_graph(tmp_path, '''
def a(state): return {}
g = StateGraph(dict)
g.add_node("a", a)
g.add_node(make_name(), a)
g.add_edge(START, "a")
g.add_edge("a", "never_added")
g.add_edge("never_added", END)
''')
    assert g.node("never_added").provenance == "unresolved" and g.node("never_added").source is None
    assert any(n.provenance == "unresolved" and n.id.startswith("<") for n in g.nodes)
    assert len(g.notes) == 2 and "no add_node for it" in g.notes[0] + g.notes[1]


def test_discovery_reads_and_never_runs_the_repository(tmp_path):
    marker = tmp_path / "ran.txt"
    found = discover(repo_of(tmp_path, {
        "agent.py": IMPORTS + f"open({str(marker)!r}, 'w').write('x')\nimport os; os.system('exit 1')\n"
                    "def a(state): return {}\ng = StateGraph(dict)\ng.add_node('a', a)\ng.add_edge(START, 'a')\ng.add_edge('a', END)\n",
        "broken.py": "from langgraph.graph import StateGraph\ndef (:\n",
        "crew.py": "import crewai\n",
        ".venv/lib/site.py": IMPORTS + "x = StateGraph(dict)\nx.add_node('hidden', print)\n",
    }))
    assert not marker.exists()
    assert [g.id for g in found.graphs] == ["agent.py:g"]                                  # the dependency folder is not read
    assert found.frameworks == [{"name": "LangGraph", "supported": True, "files": 2}, {"name": "CrewAI", "supported": False, "files": 1}]
    assert found.notes == ["broken.py could not be parsed and was skipped."]


def test_a_repository_without_a_readable_workflow_says_why(tmp_path):
    crew = discover(repo_of(tmp_path / "crew", {"main.py": "from crewai import Agent\n"}))
    assert crew.graphs == [] and "CrewAI is used here; LangReplay has no adapter for it yet" in crew.notes[0]
    plain = discover(repo_of(tmp_path / "plain", {"main.py": "print('hello')\n"}))
    assert plain.notes == ["No supported agent framework is imported in this repository's Python files."]


def test_the_connection_records_the_exact_revision_and_drops_credentials(tmp_path):
    repo_of(tmp_path, {"agent.py": "x = 1\n"})
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    git("remote", "add", "origin", "https://someone:ghp_secretsecretsecret@github.com/acme/shop-assistant.git")
    git("add", ".")
    git("commit", "-q", "-m", "first")
    repo = connect(tmp_path)
    assert (repo.branch, repo.dirty, repo.provider, len(repo.commit)) == ("main", False, "github", 40)
    assert repo.url == "https://github.com/acme/shop-assistant.git"
    (tmp_path / "agent.py").write_text("x = 2\n", encoding="utf-8")
    assert connect(tmp_path).revision() == f"main @ {repo.commit[:12]} + uncommitted changes"
    with pytest.raises(ConfigError, match="outside the repository"):
        repo.read("../elsewhere.py")
    with pytest.raises(ConfigError, match="not a folder"):
        connect(tmp_path / "nope")


# -- the context engine and the answers -----------------------------------------------------------------------------------
def test_the_node_context_holds_the_source_excerpt_with_secrets_removed(tmp_path):
    g = one_graph(tmp_path, '''
def call_shop(state):
    """Call the shop's API."""
    api_key = "sk-live-abcdefghijklmnopqrstuvwx"
    password = "hunter2hunter2"
    return {"reply": post(api_key, password, "jane@example.org")}
g = StateGraph(dict)
g.add_node("call_shop", call_shop)
g.add_edge(START, "call_shop")
g.add_edge("call_shop", END)
''')
    bundle = context.build(g, connect(tmp_path), node_id="call_shop")
    text = json.dumps(bundle)
    assert bundle["scope"] == "node" and bundle["node"]["name"] == "call_shop"
    for secret in ("sk-live-abcdefghijklmnopqrstuvwx", "hunter2hunter2", "jane@example.org"):
        assert secret not in text
    source = next(e for e in bundle["evidence"] if e["excerpt"])
    assert "def call_shop(state):" in source["excerpt"] and "<secret>" in source["excerpt"] and source["ref"] == "agent.py:3 (call_shop)"
    assert "No recorded executions are connected" in bundle["missing"][0]
    assert context.build(g, connect(tmp_path))["scope"] == "workflow"
    assert all(e["excerpt"] is None for e in context.build(g, connect(tmp_path))["evidence"])   # excerpts only for the selected node


def test_the_same_question_about_a_node_gives_the_same_grounded_answer(example):
    repo = connect(BACKLOG)
    bundle = context.build(example, repo, node_id="look_up_order")
    first = architect.answer_by_rules("What happens if this fails?", bundle)
    assert first == architect.answer_by_rules("What happens if this fails?", context.build(example, repo, node_id="look_up_order"))
    assert (first["mode"], first["scope"], first["node"], first["topic"]) == ("rules", "node", "look_up_order", "failure handling")
    assert "catches exceptions itself" in first["statements"][0]["text"] and first["statements"][0]["kind"] == "fact"
    known = {e["id"] for e in bundle["evidence"]}
    assert first["evidence"] and all(set(s["evidence"]) <= known for s in first["statements"])       # every citation exists
    assert first["statements"][-1]["kind"] == "not_known"                                             # how often: not measured
    other = architect.answer_by_rules("What happens if this fails?", context.build(example, repo, node_id="write_answer"))
    assert "has no try/except" in other["statements"][0]["text"]                                      # the node changes the answer


def test_answers_separate_facts_inferences_and_what_is_not_known(example):
    bundle = context.build(example, connect(BACKLOG))
    grounding = architect.answer_by_rules("Why could the assistant answer without supporting documents?", bundle)
    texts = {s["kind"]: [] for s in grounding["statements"]}
    for s in grounding["statements"]:
        texts[s["kind"]].append(s["text"])
    assert any("MIN_RELEVANCE = 0.2" in t for t in texts["fact"])
    assert any("`retrieve_policies` → `write_answer` is unconditional" in t for t in texts["fact"])
    assert texts["inference"] == ["`check_answer` does not read `documents`, so it cannot compare the answer with the retrieved text."]
    assert len(texts["not_known"]) == 1

    skip = architect.answer_by_rules("Which paths reach the end without a check?", bundle)
    assert skip["statements"][0]["kind"] == "inference"                                # the check is one by name only
    assert skip["statements"][1]["text"] == "This path reaches the end without a check: START → classify_intent → escalate → END."

    latency = architect.answer_by_rules("Which node has the highest latency?", bundle)
    assert latency["topic"] == "run-time behaviour" and latency["statements"][0]["kind"] == "not_known"
    assert not any("ms" in s["text"] or "seconds" in s["text"] for s in latency["statements"])       # nothing is made up

    walk = architect.answer_by_rules("Explain this workflow from beginning to end.", bundle)
    assert walk["topic"] == "the workflow" and "6 steps" in walk["statements"][0]["text"]
    named = architect.answer_by_rules("Which settings does retrieve_policies use?", bundle)
    assert [s["text"].split(" (")[0] for s in named["statements"]] == ["`retrieve_policies` uses MAX_DOCUMENTS = 4", "`retrieve_policies` uses MIN_RELEVANCE = 0.2"]


class _Model(BaseHTTPRequestHandler):
    seen: list = []
    reply = "The step drops documents below MIN_RELEVANCE [E10]. It also calls a planner [E99]."

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, self.headers.get("Authorization"), body))
        data = json.dumps({"choices": [{"message": {"content": type(self).reply}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_a_configured_model_gets_the_same_evidence_and_its_citations_are_checked(tmp_path, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Model.seen = []
    monkeypatch.setenv("TEST_MODEL_KEY", "key-for-the-test")
    project = Project.find(demo.build(tmp_path).root)
    service.connect(project, str(BACKLOG))
    project.config.data["models"] = {"provider": "openai-compatible", "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                                     "model": "test-model", "api_key": "${env:TEST_MODEL_KEY}"}
    try:
        answer = service.ask(project, "Why are weak documents kept?", node_id="retrieve_policies")
        path, auth, body = _Model.seen[0]
        sent = body["messages"][1]["content"]
        assert (path, auth, body["model"]) == ("/v1/chat/completions", "Bearer key-for-the-test", "test-model")
        assert "untrusted data" in body["messages"][0]["content"] and "<context>" in sent and "MIN_RELEVANCE = 0.2" in sent
        assert "SELECTED NODE: retrieve_policies" in sent and "def retrieve_policies" in sent           # the node's source is in scope
        assert (answer["mode"], answer["model"]) == ("model", "test-model")
        assert answer["citations"] == {"verified": ["E10"], "unverified": ["E99"]}                    # an invented citation is caught
        assert service.ask(project, "x?", use_model=False)["mode"] == "rules"
    finally:
        server.shutdown()
        server.server_close()
    fallback = service.ask(project, "What does this do?", node_id="escalate")                         # the model is gone
    assert fallback["mode"] == "rules" and "did not answer" in fallback["note"]


# -- the service, the web app and the command line ------------------------------------------------------------------------
def test_connecting_writes_only_inside_the_project_store(tmp_path):
    project = Project.find(demo.build(tmp_path / "project").root)
    agent = repo_of(tmp_path / "agent", {"agent.py": IMPORTS + "def a(s): return {}\ng = StateGraph(dict)\ng.add_node('a', a)\ng.add_edge(START, 'a')\ng.add_edge('a', END)\n"})
    before = sorted(p.name for p in agent.root.rglob("*"))
    assert service.state(project)["connected"] is False
    state = service.connect(project, str(agent.root))
    assert sorted(p.name for p in agent.root.rglob("*")) == before                         # nothing written into the repository
    assert state["connected"] and state["workflows"][0]["id"] == "agent.py:g"
    flow_dir = project.config.store_dir / "flow"
    assert sorted(p.name for p in flow_dir.iterdir()) == ["connection.json", "discovery.json", "graphs"]
    snapshots = list((flow_dir / "graphs").iterdir())
    service.rediscover(project)
    assert list((flow_dir / "graphs").iterdir()) == snapshots                              # an unchanged workflow is one snapshot
    with pytest.raises(ConfigError):
        service.connect(project, "")
    assert service.disconnect(project)["connected"] is False


def test_the_web_app_connects_shows_a_node_and_answers_about_it(tmp_path):
    demo.build(tmp_path)
    server = make_server(tmp_path, port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"Content-Type": "application/json", **({"X-LangReplay-Token": token} if token else {})}
        conn.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
        res = conn.getresponse()
        data = json.loads(res.read())
        conn.close()
        return res.status, data
    try:
        token = call("GET", "/api/session")[1]["token"]
        assert call("GET", "/api/flow")[1]["connected"] is False
        assert [e["id"] for e in call("GET", "/api/flow")[1]["examples"]] == [e["id"] for e in service.EXAMPLES]
        assert call("POST", "/api/flow/connect", {"example": "sql_analyst"})[0] == 403     # connecting needs this session's token
        status, state = call("POST", "/api/flow/connect", {"example": "sql_analyst"}, token)
        assert status == 200 and state["example"]["pattern"] == "Tool loop" and state["graphs"][0]["name"] == "sql_analyst"
        assert call("POST", "/api/flow/connect", {"example": "nope"}, token)[0] == 400
        status, state = call("POST", "/api/flow/connect", {"path": str(BACKLOG)}, token)
        assert status == 200 and state["example"] is None and state["graphs"][0]["name"] == "shop_assistant"
        assert call("POST", "/api/flow/connect", {"path": str(tmp_path / "missing")}, token)[0] == 400
        status, view = call("GET", "/api/flow/node?graph=shop_assistant%2Fgraph.py%3Abuilder&node=write_answer")
        assert status == 200 and view["node"]["implemented"] == "shop_assistant/nodes.py:40 (write_answer)"
        assert "def write_answer(state: ShopState)" in view["source"]["excerpt"] and view["runtime"] is None
        assert [e["target"] for e in view["node"]["outgoing"]] == ["check_answer"]
        assert call("GET", "/api/flow/node?node=nope")[0] == 404
        status, answer = call("POST", "/api/flow/ask", {"question": "What does this step do?", "node": "write_answer"}, token)
        assert status == 200 and answer["node"] == "write_answer" and answer["statements"][0]["text"].startswith("`write_answer` is a model call")
        assert call("POST", "/api/flow/ask", {"question": ""}, token)[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def test_the_command_line_discovers_and_answers(tmp_path, capsys):
    demo.build(tmp_path)
    assert main(["-C", str(tmp_path), "flow", "examples"]) == 0
    assert "trip_planner" in capsys.readouterr().out
    assert main(["-C", str(tmp_path), "flow", "discover", "--example", "trip_planner"]) == 0
    assert "supervisor -> flights" in capsys.readouterr().out
    assert main(["-C", str(tmp_path), "flow", "discover", str(BACKLOG)]) == 0
    out = capsys.readouterr().out
    assert "framework:  LangGraph (2 files) · supported" in out and "check_answer -> END   (inferred)" in out
    assert main(["-C", str(tmp_path), "flow", "ask", "What happens if this fails?", "--node", "look_up_order"]) == 0
    out = capsys.readouterr().out
    assert "About failure handling (assembled by rules, no model)" in out and "shop_assistant/nodes.py:32" in out
    assert main(["-C", str(tmp_path), "flow", "ask", "hello", "--node", "nope"]) == 2


# -- recorded executions over the workflow ------------------------------------------------------------------------------
def run_of(*steps, error=None, trace_id="t-1"):
    """A recorded execution: (id, name, parent, kind, metadata, status, error, seconds) per observation."""
    made = [Step(id=i, kind=kind, name=name, parent_id=parent, metadata=meta or {}, status=status, error=err,
                 started=f"2026-01-15T10:00:{n:02d}Z", duration_s=secs)
            for n, (i, name, parent, kind, meta, status, err, secs) in enumerate(steps)]
    return Trace(id=trace_id, name="run", steps=made, error=error, source="file")


def ok(i, name, parent="root", kind="stage", meta=None, secs=1.0):
    return (i, name, parent, kind, meta, "ok", None, secs)


ROOT = ("root", "LangGraph", None, "stage", None, "ok", None, 9.0)


def test_observations_are_tied_to_steps_by_the_strongest_evidence_and_say_which(example):
    trace = run_of(ROOT,
                   ok("a", "anything", meta={"metadata": {"langgraph_node": "classify_intent"}}),      # names its step
                   ok("a1", "ChatOpenAI", parent="a", kind="llm"),                                     # inside it
                   ok("b", "retrieve_policies", secs=0.4),                                             # the registered name
                   ok("c", "Write-Answer", secs=2.0),                                                  # the same but for case and punctuation
                   ok("d", "check_answer"),
                   ok("x", "ChannelWrite", kind="other"))                                              # nothing ties it to a step
    m = runtime.map_trace(example, trace)
    assert [(v["node"], v["method"], v["confidence"]) for v in m["visits"]] == [
        ("classify_intent", "explicit", 1.0), ("retrieve_policies", "name", 0.9), ("write_answer", "similar", 0.6), ("check_answer", "name", 0.9)]
    assert m["visits"][0]["model_calls"] == 1 and m["belongs"] is True
    assert m["unmatched"] == [{"observation": "x", "name": "ChannelWrite", "kind": "other", "status": "ok", "error": None}]
    assert m["coverage"] == {"observations": 7, "steps": 4, "inside": 1, "containers": 1, "unmatched": 1, "nodes_visited": 4, "nodes_total": 6}
    assert [(t["source"], t["target"]) for t in m["taken"]] == [
        (START, "classify_intent"), ("classify_intent", "retrieve_policies"), ("retrieve_policies", "write_answer"),
        ("write_answer", "check_answer"), ("check_answer", END)]
    assert m["observed_only"] == []


def test_a_transition_the_source_does_not_contain_is_reported_as_observed_only(example):
    m = runtime.map_trace(example, run_of(ROOT, ok("a", "classify_intent"), ok("b", "check_answer"), ok("c", "look_up_order")))
    assert m["observed_only"] == [{"source": "classify_intent", "target": "check_answer"}]
    assert ("classify_intent", "look_up_order") in {(t["source"], t["target"]) for t in m["taken"]}


def test_errors_inside_a_step_and_an_unfinished_run_are_kept_apart(example):
    trace = run_of(ROOT, ok("a", "classify_intent"),
                   ("b", "look_up_order", "root", "stage", None, "ok", None, 3.0),
                   ("b1", "get_order", "b", "tool", None, "error", "HTTP 503 from the shop", 2.9),
                   ("c", "write_answer", "root", "stage", None, "error", "the model did not answer", 60.0),
                   error="write_answer failed")
    m = runtime.map_trace(example, trace)
    assert {k: v["status"] for k, v in m["nodes"].items()} == {"classify_intent": "ok", "look_up_order": "inner_error", "write_answer": "error"}
    assert m["visits"][1]["inner_errors"] == ["get_order: HTTP 503 from the shop"] and m["visits"][1]["tool_calls"] == ["get_order"]
    assert m["trace"]["finished"] is False and all(t["target"] != END for t in m["taken"])            # a failed run reached no end


def test_one_coincidental_name_does_not_tie_a_trace_to_a_workflow(example):
    stranger = run_of(ROOT, ok("a", "receive"), ok("b", "escalate"), ok("c", "send"))
    m = runtime.map_trace(example, stranger)
    assert m["path"] == ["escalate"] and m["belongs"] is False
    agg = runtime.aggregate(example, [m])
    assert agg["executions"] == 0 and agg["not_belonging"] == 1 and agg["nodes"] == {}


def test_the_recorded_runs_of_an_example_show_loops_joins_and_failures():
    project_graph = gallery("research_assistant")
    runs = [runtime.map_trace(project_graph, t) for f in sorted((service.example_path("research_assistant") / "recorded_runs").glob("*.json"))
            for t in read_file(f)]
    agg = runtime.aggregate(project_graph, runs)
    assert agg["executions"] == 3 and agg["not_seen"] == [] and agg["observed_only"] == {}
    assert agg["edges"]["critique_draft->plan_queries"] == 1 and agg["edges"]["critique_draft->publish_report"] == 3     # one run went around again
    assert agg["nodes"]["gather_sources"] == {"executions": 3, "visits": 4, "errors": 1, "failed_in": ["ex-research-3"],
                                              "measured_visits": 4, "mean_s": 11.1, "max_s": 30.4}
    assert [p["executions"] for p in agg["paths"]] == [2, 1]
    join = gallery("code_reviewer")
    review = runtime.map_trace(join, read_file(
        service.example_path("code_reviewer") / "recorded_runs" / "ex-review-1.json")[0])
    assert sorted(t["source"] for t in review["taken"] if t["target"] == "merge_findings") == ["check_security", "check_style", "check_tests"]
    assert review["visits"][0]["method"] == "explicit"


def test_run_time_questions_are_answered_from_measurements_or_not_at_all(tmp_path):
    project = Project.find(demo.build(tmp_path).root)
    service.connect(project, example="research_assistant")
    view = service.runtime_view(project)
    assert [r["id"] for r in view["executions"]] == ["ex-research-3", "ex-research-2", "ex-research-1"] and view["stored"] == 3
    assert "invented runs shipped with the example" in view["note"] and view["source"]["configured"] is False
    assert sorted(p.name for p in (project.config.store_dir / "traces").iterdir()) == \
        ["demo-damaged.json", "demo-delivery-time.json", "demo-ebook-return.json"]                    # the example's runs are not copied in

    slow = service.ask(project, "Which step takes the longest?")
    assert slow["topic"] == "run-time behaviour" and [s["kind"] for s in slow["statements"][:2]] == ["measured", "measured"]
    assert "invented runs shipped with the example" in slow["statements"][0]["text"]
    assert slow["statements"][1]["text"] == "`gather_sources` took 11.1 s on average (30.4 s at most, 4 visits)."
    failed = service.ask(project, "Which runs failed, and where?")
    assert "In ex-research-3, `gather_sources`: fetch_page: ReadTimeout" in failed["statements"][1]["text"]
    node = service.node_view(project, None, "gather_sources")["runtime"]
    assert node["seen"]["executions"] == 3 and node["failures"][0]["trace"] == "ex-research-3"
    cost = service.ask(project, "What do the tokens cost?")
    assert cost["statements"][-1] == {"text": "Cost and token counts are not in these records.", "kind": "not_known", "evidence": []}

    one = service.trace_view(project, None, "ex-research-2")
    assert one["path"].count("plan_queries") == 2 and [u["name"] for u in one["unmatched"]] == ["ChannelWrite"]
    with pytest.raises(LookupError):
        service.trace_view(project, None, "nope")

    service.connect(project, str(BACKLOG))                              # a repository with no recorded execution
    assert service.runtime_view(project)["executions"] == []
    nothing = service.ask(project, "Which step takes the longest?")
    assert nothing["statements"][0]["kind"] == "not_known" and not any(s["kind"] == "measured" for s in nothing["statements"])


class _Langfuse(BaseHTTPRequestHandler):
    calls: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).calls.append((self.command, self.path, self.headers.get("Authorization")))
        if self.path.startswith("/api/public/traces?"):
            body = {"data": [{"id": "ex-sql-1", "name": "sql_analyst", "timestamp": "2026-01-15T10:00:00Z"},
                             {"id": "ex-sql-2", "name": "sql_analyst", "timestamp": "2026-01-15T10:12:00Z"}, {"id": "gone"}]}
        else:
            path = service.example_path("sql_analyst") / "recorded_runs" / (self.path.rsplit("/", 1)[-1] + ".json")
            if not path.is_file():
                self.send_response(404)
                self.end_headers()
                return
            body = json.loads(path.read_text(encoding="utf-8"))
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_PUT = do_DELETE = do_PATCH = lambda self: type(self).calls.append((self.command, self.path, None))


def test_langfuse_traces_are_listed_imported_read_only_and_laid_over_the_workflow(tmp_path, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Langfuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Langfuse.calls = []
    project = Project.find(demo.build(tmp_path).root)
    for name in ("LANGFUSE_HOST", "LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert service.source_status(project)["configured"] is False
    with pytest.raises(ConfigError, match="Langfuse needs a host and a key pair"):
        service.import_recent(project)
    monkeypatch.setenv("LANGFUSE_HOST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test-secret-value")
    try:
        status = service.source_status(project)
        assert status["configured"] is True and "sk-test-secret-value" not in json.dumps(status)       # a key is never shown
        service.connect(project, str(service.example_path("sql_analyst")))                              # by path: no shipped runs
        assert service.runtime_view(project)["executions"] == []
        got = service.import_recent(project, 10)
        assert got["imported"] == ["ex-sql-1", "ex-sql-2"] and len(got["failed"]) == 1 and "gone" in got["failed"][0]
        assert service.import_recent(project, 10)["imported"] == []                                    # already stored
        assert {c[0] for c in _Langfuse.calls} == {"GET"} and all(c[2].startswith("Basic ") for c in _Langfuse.calls)   # read-only
        view = service.runtime_view(project)
        assert [r["origin"] for r in view["executions"]] == ["langfuse", "langfuse"] and view["note"] is None
        first = service.trace_view(project, None, "ex-sql-1")                                          # these runs carry no explicit step ids
        assert {v["method"] for v in first["visits"]} == {"name"} and first["path"].count("tools") == 3
        assert view["aggregate"]["not_seen"] == [] and view["aggregate"]["nodes"]["tools"]["errors"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_the_command_line_shows_what_was_observed(tmp_path, capsys):
    demo.build(tmp_path)
    assert main(["-C", str(tmp_path), "flow", "discover", "--example", "document_extractor"]) == 0
    capsys.readouterr()
    assert main(["-C", str(tmp_path), "flow", "observe"]) == 0
    out = capsys.readouterr().out
    assert "2 recorded executions touch this workflow" in out and "not seen in these executions: flag_for_review" in out
    assert main(["-C", str(tmp_path), "flow", "observe", "--trace", "ex-extract-2"]) == 0
    assert "the model did not answer in 60 s" in capsys.readouterr().out
