import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from helpers import tool, trace

from langreplay.config import Config, ConfigError, expand
from langreplay.replay import candidate_of, replay
from langreplay.sources import StepRules
from langreplay.store import Store
from langreplay.targets import Target, TargetResult, fill


def test_a_body_template_takes_values_from_the_original_input():
    values = {"input": {"question": "hi", "customer": {"id": "C-1"}}, "trace_id": "t-1"}
    assert fill("$input", values) == values["input"]
    assert fill({"message": "$input.question", "user": "$input.customer.id", "n": 3}, values) == {"message": "hi", "user": "C-1", "n": 3}
    assert fill("replay of ${trace_id}: ${input.question}", values) == "replay of t-1: hi"
    assert fill("$input.missing", values) is None
    assert fill("${env:HOME}", values) == "${env:HOME}"            # environment references are not template values


def test_environment_references_are_read_when_used_and_a_missing_one_is_an_error():
    assert expand({"a": "${env:X}", "b": ["${env:Y:-fallback}"]}, {"X": "1"}) == {"a": "1", "b": ["fallback"]}
    with pytest.raises(ConfigError, match="X is not set"):
        expand("${env:X}", {})


@pytest.mark.parametrize("environment", ["production", "prod", "PROD-eu", "live", "prd"])
def test_a_production_target_is_refused(environment):
    with pytest.raises(ConfigError, match="refused"):
        Target({"name": "t", "kind": "http", "url": "http://x", "environment": environment})


def test_a_target_must_say_which_environment_it_is_and_similar_words_are_fine():
    with pytest.raises(ConfigError, match="environment"):
        Target({"name": "t", "kind": "http", "url": "http://x"})
    for environment in ("local", "develop", "delivery-test", "reproduction"):
        Target({"name": "t", "kind": "http", "url": "http://x", "environment": environment})


@pytest.fixture
def agent_server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"body": body, "auth": self.headers.get("Authorization")})
            if body.get("message") == "explode":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"kaboom")
                return
            answer = {"reply": f"echo {body.get('message')}", "trace_id": "cand-1"}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/chat", seen
    server.shutdown()


def test_an_http_target_sends_the_templated_input_and_reads_the_answer(agent_server, monkeypatch):
    url, seen = agent_server
    monkeypatch.setenv("AGENT_TOKEN", "t0ken")
    target = Target({"name": "local", "kind": "http", "environment": "local", "url": url,
                     "headers": {"Authorization": "Bearer ${env:AGENT_TOKEN}"}, "body": {"message": "$input.question"},
                     "response": {"output": "reply", "trace_id": "trace_id"}})
    result = target.run({"question": "hello"})
    assert (result.output, result.trace_id, result.error) == ("echo hello", "cand-1", None)
    assert seen[0] == {"body": {"message": "hello"}, "auth": "Bearer t0ken"}
    assert "HTTP 500" in target.run({"question": "explode"}).error


def test_an_unreachable_target_is_a_result_not_a_crash():
    result = Target({"name": "t", "kind": "http", "environment": "local", "url": "http://127.0.0.1:9/x", "timeout_s": 2}).run({})
    assert result.error and result.output is None


def test_a_command_target_gets_the_input_on_stdin(tmp_path):
    script = tmp_path / "agent.py"
    script.write_text("import json, sys\nq = json.load(sys.stdin)\nprint(json.dumps({'output': {'reply': q['question'].upper()}}))\n", encoding="utf-8")
    target = Target({"name": "cmd", "kind": "command", "environment": "local", "command": [sys.executable, str(script)]})
    assert target.run({"question": "hi"}).output == {"reply": "HI"}
    script.write_text("import sys\nsys.stderr.write('no model configured')\nsys.exit(3)\n", encoding="utf-8")
    assert "exited 3: no model configured" in target.run({"question": "hi"}).error


ORIGINAL = trace("orig-1", [tool("c", "search", {"q": "x"}, "r")], input={"question": "hi"}, output="A")


class FakeSource:
    kind = "fake"

    def __init__(self, ready_after=0):
        self.calls, self.ready_after = 0, ready_after

    def fetch(self, trace_id):
        self.calls += 1
        if self.calls <= self.ready_after:
            raise LookupError(f"no trace {trace_id}")
        return trace(trace_id, [tool("c", "search", {"q": "x"}, "r")], output="B")


def cand(result, **kw):
    return candidate_of(ORIGINAL, result, run_id="r1", rules=StepRules(), sleep=lambda s: None, **kw)


def test_the_candidate_says_where_its_steps_came_from():
    own = cand(TargetResult(output="B", trace=trace("x", [tool("c", "search", {"q": "x"}, "r")], output="B").to_dict()))
    assert (own.replay_of, own.source, own.metadata["steps"], len(own.steps)) == ("orig-1", "replay", "recorded", 1)

    fetched = cand(TargetResult(output="B", trace_id="cand-1"), source=FakeSource(ready_after=2), trace_config={"wait_s": 5})
    assert (fetched.id, len(fetched.steps), fetched.metadata["steps"]) == ("cand-1", 1, "recorded")

    never = cand(TargetResult(output="B", trace_id="cand-1"), source=FakeSource(ready_after=10**6), trace_config={"wait_s": 0})
    assert never.steps == [] and never.output == "B" and "was not in the source" in never.metadata["steps"]

    answer_only = cand(TargetResult(output="B"))
    assert answer_only.steps == [] and answer_only.metadata["steps"].startswith("not recorded")
    assert answer_only.input == ORIGINAL.input

    broken = cand(TargetResult(error="HTTP 500"))
    assert broken.error == "HTTP 500" and broken.output is None


def test_replay_writes_a_run_with_its_build_and_one_candidate_per_original(tmp_path, monkeypatch):
    (tmp_path / "my_agent.py").write_text("def run(payload, suffix=''):\n    return {'output': payload['question'] + suffix}\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    store = Store(tmp_path / ".langreplay")
    originals = [trace(f"o-{n}", [], input={"question": f"q{n}"}, output=f"q{n}") for n in range(3)]
    target = Target({"name": "inproc", "kind": "python", "environment": "local", "call": "my_agent:run", "kwargs": {"suffix": "!"}})
    run_id = replay(originals, target, store, role="baseline", build={"labels": {"model": "m1"}}, parallel=2)
    run = store.run(run_id)
    assert (run["target"], run["environment"], run["role"], run["build"]) == ("inproc", "local", "baseline", {"labels": {"model": "m1"}})
    assert run["traces"] == ["o-0", "o-1", "o-2"] and run["finished"]
    assert store.load_candidate(run_id, "o-1").output == "q1!"
    assert store.latest_run("baseline") == run_id and store.latest_run("candidate") is None
    assert (tmp_path / ".langreplay" / ".gitignore").read_text(encoding="utf-8").strip().endswith("*")


def test_the_project_file_is_found_from_a_subfolder(tmp_path):
    (tmp_path / "langreplay.yaml").write_text("targets:\n  a: {kind: http, environment: local, url: 'http://x'}\n", encoding="utf-8")
    (tmp_path / "deep" / "er").mkdir(parents=True)
    config = Config.find(tmp_path / "deep" / "er")
    assert config.root == tmp_path.resolve() and config.target("a")["name"] == "a"
    with pytest.raises(ConfigError, match="no target `b`"):
        config.target("b")
