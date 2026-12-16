import http.client
import json
import socket
import threading

import pytest
import yaml

from langreplay import __version__, demo
from langreplay.cli import main
from langreplay.fingerprint import build_of
from langreplay.replay import replay
from langreplay.store import Store
from langreplay.targets import Target
from langreplay.ui.server import make_server


def _demo(tmp_path, runs=True):
    config = demo.build(tmp_path)
    if runs:
        store = Store(config.store_dir)
        originals = [store.load_trace(i) for i in store.trace_ids()]
        replay(originals, Target(config.target("v1")), store, role="baseline", build=build_of(None, {"agent": "v1"}))
        replay(originals, Target(config.target("v2")), store, role="candidate", build=build_of(None, {"agent": "v2"}))
    return tmp_path


class UI:
    def __init__(self, root):
        self.server = make_server(root, port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def request(self, path, method="GET", host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        conn.endheaders()
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res, body

    def get(self, path):
        res, body = self.request(path)
        assert res.status == 200, (path, res.status, body[:300])
        return json.loads(body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ui(tmp_path):
    server = UI(_demo(tmp_path))
    yield server
    server.close()


def test_the_page_and_its_files_are_served_with_a_strict_policy(ui):
    res, body = ui.request("/")
    assert res.status == 200 and b'<nav id="nav"' in body
    assert "script-src 'self'" in res.getheader("Content-Security-Policy")
    assert res.getheader("X-Frame-Options") == "DENY" and res.getheader("X-Content-Type-Options") == "nosniff"
    assert res.getheader("Access-Control-Allow-Origin") is None
    for name, kind in (("app.js", "text/javascript"), ("dom.js", "text/javascript"), ("markdown.js", "text/javascript"), ("app.css", "text/css"), ("responsive.css", "text/css")):
        res, _ = ui.request(f"/static/{name}")
        assert res.status == 200 and res.getheader("Content-Type").startswith(kind)
    for path in ("/static/../pyproject.toml", "/static/..%2F..%2Fviews.py", "/static/nope.js", "/pyproject.toml"):
        assert ui.request(path)[0].status == 404, path


def test_requests_for_another_host_and_writes_are_refused(ui):
    res, body = ui.request("/api/project", host="evil.example")
    assert res.status == 403 and b"127.0.0.1" in body
    assert ui.request("/api/project", host=f"localhost:{ui.port}")[0].status == 200
    res, body = ui.request("/api/cases", method="POST")
    assert res.status == 403 and b"application/json" in body          # a write without this session's token
    res, _ = ui.request("/api/cases", method="PUT")
    assert res.status == 405 and res.getheader("Allow") == "GET, HEAD, POST"
    res, body = ui.request("/api/cases", method="HEAD")
    assert res.status == 200 and body == b""


def test_the_project_never_expands_a_secret(ui, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_TOKEN", "s3cret-value-123")
    path = tmp_path / "langreplay.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["targets"]["develop"] = {"kind": "http", "environment": "develop", "url": "https://agent.example.org/chat",
                                  "headers": {"Authorization": "Bearer ${env:AGENT_TOKEN}"}}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    p = ui.get("/api/project")
    assert "s3cret" not in json.dumps(p) and "Authorization" not in json.dumps(p)
    assert {t["name"]: t["environment"] for t in p["targets"]} == {"v1": "local", "v2": "local", "develop": "develop"}
    assert p["counts"] == {"cases": 3, "runs": 2, "traces": 3} and p["read_only"] is True
    assert p["user"]["initials"]


def test_the_case_page_has_the_ladder_the_statements_and_the_steps(ui):
    c = ui.get("/api/cases/ebook-return-wrong-format")
    assert c["claim"] == {"text": "Fixed · Guarded", "tone": "pass"}
    assert [(r["level"], r["state"]) for r in c["ladder"]] == [
        ("suggested", "reached"), ("cited", "reached"), ("reproduced", "reached"),
        ("isolated", "unmeasured"), ("fixed", "reached"), ("guarded", "reached")]
    assert c["ladder"][2]["caption"] == "the baseline run failed c1, c2, c3"
    assert c["ladder"][5]["caption"] == "2 of 2 guards still pass"
    assert c["statements"]["quality"] == {"text": "4 of 4 pass", "tone": "pass"}
    assert c["statements"]["behaviour"]["text"] == "answer, flow"
    assert c["statements"]["reliability"]["text"].startswith("Ran to the end")
    assert [x["summary"] for x in c["criteria"]] == ["get_order before search_policies", '"E-books" in search_policies',
                                                     '"E-books" in the answer', "replied"]
    assert [x["original"]["status"] for x in c["criteria"]] == ["fail", "fail", "fail", "pass"]
    al = c["comparison"]["alignment"]
    assert al["rows"][al["first_divergence"]]["verdict"] == "added"
    assert any(r["verdict"] == "same" for r in al["rows"])        # the page folds them; it gets them all
    assert "E-books" in c["sides"]["candidate"]["answer"]
    assert c["sides"]["original"]["input"]["order_id"] == "<order_id>"
    assert [a["ok"] for a in c["cause"]["anchors"]] == [True, True]
    assert c["commands"][0].startswith("langreplay diff ebook-return-wrong-format --run ")


def test_the_case_page_on_the_baseline_run_says_why_it_is_not_fixed(ui):
    baseline = next(r["id"] for r in ui.get("/api/runs")["runs"] if r["role"] == "baseline")
    c = ui.get(f"/api/cases/ebook-return-wrong-format?run={baseline}")
    assert c["run"] == baseline and c["claim"]["text"] == "Reproduced"
    fixed = next(r for r in c["ladder"] if r["level"] == "fixed")
    assert fixed == {"level": "fixed", "label": "Fixed", "state": "missing", "caption": "c1, c2, c3 failed on the candidate"}
    assert c["statements"]["quality"]["tone"] == "fail"


def test_a_guard_and_an_unmeasured_case(ui, tmp_path):
    g = ui.get("/api/cases/delivery-time-answer")
    assert g["ladder"] is None and g["claim"] == {"text": "Holds", "tone": "pass"}
    other = UI(_demo(tmp_path / "fresh", runs=False))
    try:
        c = other.get("/api/cases/ebook-return-wrong-format")
        assert c["measured"] is False and c["comparison"] is None and c["claim"]["tone"] == "none"
        assert c["note"].startswith("not measured")
        assert other.get("/api/runs")["runs"] == []
    finally:
        other.close()


def test_the_run_page_has_the_conclusion_the_counts_and_the_groups(ui):
    runs = ui.get("/api/runs")["runs"]
    assert [r["role"] for r in runs] == ["candidate", "baseline"]
    r = ui.get(f"/api/runs/{runs[0]['id']}")
    assert r["conclusion"] == "1 fix verified."
    assert r["ran"] == {"total": 3, "replied": 2, "handed_off": 1, "failed": 0}
    assert r["groups"]["fixed"] == ["ebook-return-wrong-format"] and r["groups"]["regressed"] == []
    assert r["guards"]["label"] == {"text": "2 of 2 pass", "tone": "pass"}
    rows = {c["id"]: c for c in r["cases"]}
    assert rows["damaged-book-goes-to-claims"]["behaviour"] == {"text": "unchanged", "tone": "muted"}
    assert rows["damaged-book-goes-to-claims"]["ended"]["text"] == "handed off · damaged_item"
    assert r["commands"][0] == f"langreplay verify --run {runs[0]['id']}"
    base = ui.get(f"/api/runs/{runs[1]['id']}")
    assert base["run"]["role"] == "baseline" and base["groups"]["failing"] == ["ebook-return-wrong-format"]


def test_builds_traces_and_cases_lists(ui):
    b = ui.get("/api/builds")
    builds = {x["build"]: x for x in b["builds"]}
    assert builds["agent=v2"]["fixes_verified"] == 1 and builds["agent=v1"]["fixes_verified"] is None
    assert builds["agent=v1"]["guards"] == {"text": "not run", "tone": "none"}
    t = ui.get("/api/traces/demo-damaged")
    assert t["input"]["order_id"] == "<order_id>" and t["cases"] == ["damaged-book-goes-to-claims"]
    cases = {c["id"]: c["claim_label"]["text"] for c in ui.get("/api/cases")["cases"]}
    assert cases == {"delivery-time-answer": "Holds", "ebook-return-wrong-format": "Fixed · Guarded", "damaged-book-goes-to-claims": "Holds"}


def test_the_documentation_is_served_and_searchable(ui):
    index = ui.get("/api/docs")
    ids = [p["id"] for p in index["pages"]]
    assert ids[:8] == ["overview", "concepts", "case-file", "adapters", "mcp", "repair", "flow-studio", "roadmap"]
    assert index["pages"][0]["title"] == "LangReplay"
    page = ui.get("/api/docs/mcp")
    assert page["title"] == "MCP server" and "write_tools" in page["markdown"]
    found = ui.get("/api/docs/search?q=claim%20ladder")["results"]
    assert found and {r["id"] for r in found} >= {"concepts"}
    assert ui.request("/api/docs/nope")[0].status == 404
    assert ui.get("/api/docs/search?q=")["results"] == []


def test_every_answer_is_masked_and_unknown_addresses_are_404(ui):
    runs = ui.get("/api/runs")["runs"]
    paths = ["/api/project", "/api/cases", "/api/runs", "/api/builds", "/api/traces/demo-ebook", "/api/traces/demo-damaged",
             *[f"/api/cases/{c}" for c in ("ebook-return-wrong-format", "delivery-time-answer", "damaged-book-goes-to-claims")],
             *[f"/api/runs/{r['id']}" for r in runs]]
    for path in paths:
        res, body = ui.request(path)
        assert res.status == 200, path
        assert b"B-1001" not in body and b"B-1002" not in body and b"B-1003" not in body, path
    res, body = ui.request("/api/nothing/here")
    assert res.status == 404 and json.loads(body)["error"].startswith("no such address")
    assert ui.request("/api/cases/no-such-case")[0].status == 404


def test_the_ui_command_explains_a_busy_port(tmp_path, capsys):
    _demo(tmp_path, runs=False)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        assert main(["-C", str(tmp_path), "ui", "--port", str(port)]) == 2
    assert "choose another with --port" in capsys.readouterr().err


def test_health_answers_without_reading_the_project(ui):
    res, body = ui.request("/api/health")
    assert res.status == 200 and json.loads(body) == {"status": "ok", "version": __version__}


def test_listening_beyond_loopback_is_refused_outside_the_container(tmp_path, capsys, monkeypatch):
    _demo(tmp_path, runs=False)
    monkeypatch.delenv("LANGREPLAY_CONTAINER", raising=False)
    assert main(["-C", str(tmp_path), "ui", "--host", "0.0.0.0", "--port", "0"]) == 2
    assert "is for the container image" in capsys.readouterr().err


def test_a_published_port_is_accepted_as_this_machine_and_others_are_not(tmp_path):
    _demo(tmp_path, runs=False)
    server = make_server(tmp_path, port=0, public_port=7399)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for host, status in ((f"127.0.0.1:{port}", 200), ("127.0.0.1:7399", 200), ("localhost:7399", 200),
                             ("127.0.0.1:7398", 403), ("evil.example:7399", 403)):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.putrequest("GET", "/api/health", skip_host=True)
            conn.putheader("Host", host)
            conn.endheaders()
            assert conn.getresponse().status == status, host
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_in_a_container_the_project_and_the_user_come_from_the_host(ui, monkeypatch):
    monkeypatch.setenv("LANGREPLAY_PROJECT_NAME", "shop-assistant")
    monkeypatch.setenv("LANGREPLAY_PROJECT_PATH", "/home/jordan/shop-assistant")
    monkeypatch.setenv("LANGREPLAY_USER", "Jordan Example")
    info = json.loads(ui.request("/api/project")[1])
    assert (info["name"], info["root"]) == ("shop-assistant", "/home/jordan/shop-assistant")
    assert info["user"]["name"] == "Jordan Example" and info["user"]["initials"] == "JE"
