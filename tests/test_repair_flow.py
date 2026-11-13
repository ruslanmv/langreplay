"""The repair flow through the service and the UI's API, with a stand-in repair service that follows the adapter
contract (repair/adapters.py). The real SelfRepair adapter has its own tests against its documented API."""

import http.client
import json
import threading

import pytest
import yaml

from langreplay.queries import Project
from langreplay.repair import adapters
from langreplay.repair.attempts import AttemptError
from langreplay.repair.service import Repairs
from langreplay.ui.server import make_server


class StandIn:
    """Plays the repair service: a plan on the second poll, the patch on the second poll after approval."""

    name = "stand-in"
    calls: list = []
    patch = ""
    plan_files = ["agent.py"]
    checks = "passed"

    def __init__(self, service, config):
        self.polls = 0

    def submit_plan(self, *, attempt, evidence, repository):
        StandIn.calls.append(("submit_plan", evidence["evidence_id"], repository["base_commit"]))
        assert evidence["preamble"].startswith("UNTRUSTED EVIDENCE")
        return {"job_id": "job-1", "run_id": "gp-1"}

    def poll(self, attempt):
        StandIn.calls.append(("poll", attempt["state"]))
        if attempt["state"] == "planning":
            return {"state": "plan_ready", "coder": {"agent": "gitpilot", "model": "qwen2.5-coder:14b"},
                    "plan": {"summary": "Read the customer's product before searching.", "files": StandIn.plan_files,
                             "risks": ["the product lookup adds one tool call"], "verification": ["replay the fix case and the guards"]},
                    "events": ["planner finished"]}
        return {"state": "patch_ready", "patch": StandIn.patch, "branch": "langreplay/repair-x",
                "static_checks": {"status": StandIn.checks, "detail": "pytest: 3 passed"}}

    def implement(self, *, attempt, scope):
        StandIn.calls.append(("implement", tuple(scope)))
        return {"job_id": "job-2"}

    def draft_pr(self, *, attempt, title, body):
        StandIn.calls.append(("draft_pr", title, body))
        return {"url": "https://github.example/acme/agent/pull/7", "number": 7, "draft": True}

    def cancel(self, *, attempt):
        StandIn.calls.append(("cancel",))
        return {}


@pytest.fixture
def repairs(world, monkeypatch):  # noqa: F811
    StandIn.calls, StandIn.patch, StandIn.plan_files, StandIn.checks = [], world["patch"], ["agent.py"], "passed"
    monkeypatch.setitem(adapters.ADAPTERS, "stand-in", StandIn)
    path = world["root"] / "langreplay.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["repair"]["service"] = {"kind": "stand-in"}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    project = Project.find(world["root"])
    return Repairs(project, adapters.make_adapter(project.config)), world


def test_from_a_failed_case_to_a_verified_patch_and_a_draft_pr(repairs):
    r, w = repairs
    a = r.propose("ebook-return-wrong-format", "jordan")
    assert a["state"] == "planning" and a["selfrepair_job_id"] == "job-1" and a["gitpilot_run_id"] == "gp-1"
    assert a["repository"]["base_commit"] == w["base"] and len(a["repository"]["base_commit"]) == 40
    with pytest.raises(AttemptError, match="already has an open repair attempt"):
        r.propose("ebook-return-wrong-format", "jordan")
    a = r.refresh(a["id"])
    assert a["state"] == "plan_ready" and a["plan"]["files"] == ["agent.py"] and a["coder"]["agent"] == "gitpilot"
    assert ("implement", ("agent.py",)) not in StandIn.calls                  # nothing changes code before approval
    with pytest.raises(AttemptError, match="only narrow"):
        r.approve(a["id"], "jordan", ["agent.py", "deploy.sh"])
    a = r.approve(a["id"], "jordan", ["agent.py"])
    assert a["state"] == "implementing" and a["approvals"][-1]["by"] == "jordan" and a["approvals"][-1]["scope"] == ["agent.py"]
    a = r.refresh(a["id"])
    assert a["state"] == "patch_ready" and a["changed_files"] == ["agent.py"] and a["patch"]["file"] == "patch-1.diff"
    assert r.actions(a) == ["verify", "cancel"]
    a = r.verify(a["id"], "jordan")
    assert a["state"] == "verified" and a["verification"]["quality"] == "verified" and a["replay_run"]
    assert w["repo"].joinpath("agent.py").read_text(encoding="utf-8").count("VERSION = 1") == 1   # the checkout is untouched
    a = r.draft_pr(a["id"], "jordan")
    assert a["state"] == "pr_draft" and a["pr"]["draft"] is True and a["pr"]["url"].endswith("/pull/7")
    title, body = next(c[1:] for c in StandIn.calls if c[0] == "draft_pr")
    assert title.startswith("[LangReplay ebook-return-wrong-format]") and "**Verified by LangReplay" in body
    view = r.view(a["id"])
    assert view["trail_intact"] is True and view["actions"] == []
    assert [e["data"].get("to") for e in view["events"] if e["kind"] == "state"] == [
        "planning", "plan_ready", "approved", "implementing", "patch_ready", "verifying", "verified", "pr_draft"]


def test_a_patch_outside_the_approved_scope_is_refused_and_kept(repairs):
    r, w = repairs
    StandIn.plan_files = ["agent.py", "README.md"]
    a = r.refresh(r.propose("ebook-return-wrong-format", "jordan")["id"])
    a = r.approve(a["id"], "jordan", ["README.md"])                          # the person narrowed the scope
    a = r.refresh(a["id"])                                                    # the coder still changed agent.py
    assert a["state"] == "failed" and "outside the approved scope" in a["errors"][-1]["message"]
    assert a["changed_files"] == ["agent.py"] and a["patch"] is None
    assert "verify" not in r.actions(a)


def test_failing_static_checks_block_verification_and_a_failed_fix_offers_a_bounded_retry(repairs):
    r, w = repairs
    StandIn.checks = "failed"
    a = r.refresh(r.approve(r.refresh(r.propose("ebook-return-wrong-format", "jordan")["id"])["id"], "jordan")["id"])
    assert a["state"] == "patch_ready" and "verify" not in r.actions(a)
    with pytest.raises(AttemptError, match="after the static checks pass"):
        r.verify(a["id"], "jordan")
    r.cancel(a["id"], "jordan")
    assert r.store.get(a["id"])["state"] == "cancelled" and ("cancel",) in StandIn.calls

    StandIn.checks = "passed"
    StandIn.patch = w["patch"].replace("VERSION = 2", "VERSION = 1  # no real change")
    a = r.refresh(r.approve(r.refresh(r.propose("ebook-return-wrong-format", "jordan")["id"])["id"], "jordan")["id"])
    a = r.verify(a["id"], "jordan")
    assert a["state"] == "not_fixed" and "draft_pr" not in r.actions(a) and "retry" in r.actions(a)
    with pytest.raises(AttemptError, match="needs a verification"):
        r.draft_pr(a["id"], "jordan")
    StandIn.patch = w["patch"]
    a = r.retry(a["id"], "kim")
    assert a["state"] == "implementing" and a["approvals"][-1] == {**a["approvals"][-1], "what": "retry", "by": "kim"}
    a = r.verify(r.refresh(a["id"])["id"], "kim")
    assert a["state"] == "verified" and a["patch"]["file"] == "patch-2.diff" and a["retries"] == 1
    assert r.store.read_file(a["id"], "patch-1.diff") != r.store.read_file(a["id"], "patch-2.diff")   # both kept


def test_retries_are_bounded(repairs):
    r, w = repairs
    StandIn.patch = w["patch"].replace("VERSION = 2", "VERSION = 1  # no real change")
    a = r.verify(r.refresh(r.approve(r.refresh(r.propose("ebook-return-wrong-format", "jordan")["id"])["id"], "jordan")["id"])["id"], "jordan")
    for n in range(r.max_retries):
        a = r.verify(r.refresh(r.retry(a["id"], "jordan")["id"])["id"], "jordan")
        assert a["state"] == "not_fixed"
    assert "retry" not in r.actions(a)
    with pytest.raises(AttemptError, match="cannot be retried"):
        r.retry(a["id"], "jordan")


def test_a_guard_or_a_case_without_approved_criteria_cannot_be_repaired(repairs):
    r, w = repairs
    with pytest.raises(ValueError, match="guard"):
        r.propose("delivery-time-answer", "jordan")


class UI:
    def __init__(self, root):
        self.server = make_server(root, port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.token = self.get("/api/session")["token"]

    def raw(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        data = json.dumps(body).encode() if body is not None else b""
        conn.request(method, path, body=data, headers={"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        res = conn.getresponse()
        out = res.status, json.loads(res.read() or b"{}")
        conn.close()
        return out

    def get(self, path):
        status, body = self.raw("GET", path)
        assert status == 200, body
        return body

    def post(self, path, body=None, **headers):
        return self.raw("POST", path, body or {}, {"Content-Type": "application/json", "X-LangReplay-Token": self.token, **headers})


def test_the_case_page_actions_need_the_session_token_and_this_origin(repairs):
    r, w = repairs
    ui = UI(w["root"])
    try:
        session = ui.get("/api/session")
        assert session["repair"] == {"enabled": True, "service": "stand-in", "verify_target": "candidate"}
        assert ui.raw("POST", "/api/repairs", {"case": "ebook-return-wrong-format"}, {"Content-Type": "application/json"})[0] == 403
        assert ui.post("/api/repairs", {"case": "ebook-return-wrong-format"}, **{"X-LangReplay-Token": "wrong"})[0] == 403
        assert ui.post("/api/repairs", {"case": "ebook-return-wrong-format"}, Origin="https://evil.example")[0] == 403
        status, a = ui.post("/api/repairs", {"case": "ebook-return-wrong-format"}, Origin=f"http://127.0.0.1:{ui.port}")
        assert status == 200 and a["state"] == "planning" and a["label"]["text"] == "Planning (read-only)"
        assert ui.post("/api/repairs", {"case": "ebook-return-wrong-format"})[0] == 409
        a = ui.post(f"/api/repairs/{a['id']}/refresh")[1]
        assert a["state"] == "plan_ready" and a["actions"] == ["approve", "reject", "cancel"]
        a = ui.post(f"/api/repairs/{a['id']}/approve", {"scope": ["agent.py"]})[1]
        a = ui.post(f"/api/repairs/{a['id']}/refresh")[1]
        a = ui.post(f"/api/repairs/{a['id']}/verify")[1]
        assert a["state"] == "verified" and a["label"] == {"text": "Verified", "tone": "pass"}
        listed = ui.get("/api/repairs?case=ebook-return-wrong-format")
        assert listed["enabled"] is True and listed["attempts"][0]["id"] == a["id"]
        assert ui.post(f"/api/repairs/{a['id']}/nonsense")[0] == 404
        assert ui.raw("PUT", "/api/repairs", {}, {"Content-Type": "application/json"})[0] == 405
    finally:
        ui.server.shutdown()
        ui.server.server_close()
