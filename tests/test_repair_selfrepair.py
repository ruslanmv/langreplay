"""The SelfRepair adapter against a stand-in server that implements the agent-repair contract (docs/repair.md §5)
and checks every request the way SelfRepair must: bearer token, fresh HMAC signature, idempotency key.
Also: GitPilot's minimal MCP client style (one JSON line out, one line back) reading LangReplay's evidence."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from langreplay.config import ConfigError
from langreplay.queries import Project
from langreplay.repair.adapters import make_adapter
from langreplay.repair.selfrepair import sign, verify_signature
from langreplay.repair.service import Repairs

TOKEN, SECRET = "svc-token-for-tests", "hmac-secret-for-tests"
SRC = str(Path(__file__).resolve().parents[1] / "src")


class Contract:
    """What a SelfRepair agent-repair endpoint must do with LangReplay's requests, kept minimal."""

    def __init__(self, patch, demo=False):
        self.jobs, self.seen, self.patch, self.demo, self.idempotency = {}, [], patch, demo, {}

    def handler(self):
        contract = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _deny(self, code, why):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps({"error": why}).encode())

            def _check(self, body):
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return "bad token"
                if not verify_signature(SECRET, self.headers.get("X-LangReplay-Timestamp", ""), body, self.headers.get("X-LangReplay-Signature", "")):
                    return "bad signature"
                return None

            def _send(self, payload):
                data = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                problem = self._check(b"")
                if problem:
                    return self._deny(401, problem)
                parts = self.path.split("?")[0].strip("/").split("/")
                job = contract.jobs[parts[2]]
                if len(parts) == 4 and parts[3] == "events":
                    after = int(self.path.split("after=")[1])
                    items = [e for e in job["events"] if e["seq"] > after]
                    return self._send({"items": items, "next": job["events"][-1]["seq"] if job["events"] else after})
                return self._send({k: v for k, v in job.items() if k != "events"})

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                problem = self._check(body)
                if problem:
                    return self._deny(401, problem)
                key = self.headers.get("Idempotency-Key")
                if key in contract.idempotency:
                    return self._send(contract.idempotency[key])
                req = json.loads(body)
                contract.seen.append((self.path, req, key))
                parts = self.path.strip("/").split("/")
                if len(parts) == 2:
                    job_id = f"job-{len(contract.jobs) + 1}"
                    contract.jobs[job_id] = {"job_id": job_id, "state": "plan_ready", "gitpilot_run_id": "gp-run-abc",
                                             "coder": {"agent": "gitpilot", "model": "qwen2.5-coder:14b", "demo": contract.demo},
                                             "plan": {"summary": "Read the product first.", "files": ["agent.py"], "risks": ["one more tool call"],
                                                      "verification": ["LangReplay replays the fix case and the guards"]},
                                             "events": [{"seq": 1, "stage": "plan", "message": "GitPilot read-only planner finished"}]}
                    answer = {"job_id": job_id, "state": "planning", "evidence_id": req["evidence_id"], "gitpilot_run_id": "gp-run-abc"}
                else:
                    job = contract.jobs[parts[2]]
                    action = parts[3]
                    if action == "approve":
                        job.update(state="patch_ready", patch=contract.patch, branch="langreplay/rep-x",
                                   static_checks={"status": "passed", "detail": "make test: ok"})
                        job["events"].append({"seq": len(job["events"]) + 1, "stage": "repair", "message": f"patch within {req['scope']}"})
                        answer = {"job_id": job["job_id"], "state": "implementing"}
                    elif action == "draft-pr":
                        answer = {"url": "https://github.example/acme/agent/pull/9", "number": 9, "draft": req["draft"]}
                    else:
                        job["state"] = "cancelled"
                        answer = {"job_id": job["job_id"], "state": "cancelled"}
                contract.idempotency[key] = answer
                return self._send(answer)

        return H


@pytest.fixture
def selfrepair(world, monkeypatch):  # noqa: F811
    contract = Contract(world["patch"])
    server = HTTPServer(("127.0.0.1", 0), contract.handler())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SELFREPAIR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SELFREPAIR_AGENT_REPAIR_TOKEN", TOKEN)
    monkeypatch.setenv("SELFREPAIR_AGENT_REPAIR_SECRET", SECRET)
    path = world["root"] / "langreplay.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["repair"]["service"] = {"kind": "selfrepair", "url": "${env:SELFREPAIR_URL}", "token": "${env:SELFREPAIR_AGENT_REPAIR_TOKEN}",
                                 "signing_secret": "${env:SELFREPAIR_AGENT_REPAIR_SECRET}"}
    data["repair"]["repository"]["remote"] = "https://github.example/acme/agent.git"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    yield contract, world
    server.shutdown()


def repairs_for(world):
    project = Project.find(world["root"])
    return Repairs(project, make_adapter(project.config))


def test_signatures_are_hmac_over_the_timestamp_and_the_body_and_expire():
    sig = sign("s", "1700000000", b'{"a":1}')
    assert verify_signature("s", "1700000000", b'{"a":1}', sig, now=1700000100)
    assert not verify_signature("s", "1700000000", b'{"a":2}', sig, now=1700000100)
    assert not verify_signature("other", "1700000000", b'{"a":1}', sig, now=1700000100)
    assert not verify_signature("s", "1700000000", b'{"a":1}', sig, now=1700000000 + 301)
    assert not verify_signature("s", "not-a-time", b"", sig)


def test_the_whole_flow_through_the_selfrepair_contract(selfrepair):
    contract, w = selfrepair
    r = repairs_for(w)
    a = r.propose("ebook-return-wrong-format", "jordan")
    path, req, key = contract.seen[0]
    assert path == "/v1/agent-repairs" and key == f"{a['id']}:plan" and req["mode"] == "plan"
    assert req["repository"] == {"url": "https://github.example/acme/agent.git", "base_commit": w["base"], "ref": "HEAD"}
    assert req["evidence"]["preamble"].startswith("UNTRUSTED EVIDENCE") and req["evidence_id"] == a["evidence_id"]
    assert "B-1001" not in json.dumps(req)
    a = r.refresh(a["id"])
    assert a["state"] == "plan_ready" and a["gitpilot_run_id"] == "gp-run-abc" and a["coder"]["model"] == "qwen2.5-coder:14b"
    assert any(e["data"].get("message") == "plan: GitPilot read-only planner finished" for e in r.store.events(a["id"]))
    a = r.approve(a["id"], "jordan", ["agent.py"])
    approve = contract.seen[1][1]
    assert approve["approved_by"] == "jordan" and approve["scope"] == ["agent.py"] and approve["plan_sha256"].startswith("sha256:")
    a = r.refresh(a["id"])
    assert a["state"] == "patch_ready" and a["static_checks"]["status"] == "passed" and a["patch"]["branch"] == "langreplay/rep-x"
    a = r.verify(a["id"], "jordan")
    assert a["state"] == "verified"
    a = r.draft_pr(a["id"], "jordan")
    pr_req = contract.seen[2][1]
    assert pr_req["draft"] is True and pr_req["verification_run"] == a["replay_run"] and "Verified by LangReplay" in pr_req["body"]
    assert a["pr"]["url"].endswith("/pull/9")


def test_results_from_a_demo_coder_are_refused(selfrepair):
    contract, w = selfrepair
    contract.demo = True
    r = repairs_for(w)
    a = r.refresh(r.propose("ebook-return-wrong-format", "jordan")["id"])
    assert a["state"] == "failed" and "demo mode" in a["errors"][-1]["message"]


def test_a_wrong_secret_or_a_clear_text_url_is_refused(selfrepair, monkeypatch):
    contract, w = selfrepair
    monkeypatch.setenv("SELFREPAIR_AGENT_REPAIR_SECRET", "wrong")
    r = repairs_for(w)
    with pytest.raises(ConfigError, match="HTTP 401"):
        r.propose("ebook-return-wrong-format", "jordan")
    assert r.store.for_case("ebook-return-wrong-format")[0]["state"] == "failed"   # recorded, not hidden
    monkeypatch.setenv("SELFREPAIR_URL", "http://selfrepair.example.org")
    with pytest.raises(ConfigError, match="https"):
        repairs_for(w)


def test_a_gitpilot_style_minimal_mcp_client_reads_the_evidence(selfrepair):
    """GitPilot's stdio MCP client sends one JSON-RPC line and reads one line back, without the initialize handshake."""
    contract, w = selfrepair
    r = repairs_for(w)
    a = r.propose("ebook-return-wrong-format", "jordan")
    line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "get_repair_evidence", "arguments": {"attempt": a["id"]}}}) + "\n"
    proc = subprocess.run([sys.executable, "-m", "langreplay", "-C", str(w["root"]), "mcp"], input=line.encode(), capture_output=True,
                          env={**os.environ, "PYTHONPATH": SRC}, timeout=60)
    answer = json.loads(proc.stdout.decode().splitlines()[0])
    package = json.loads(answer["result"]["content"][0]["text"])
    assert package["evidence_id"] == a["evidence_id"] and package["preamble"].startswith("UNTRUSTED EVIDENCE")
    assert "B-1001" not in proc.stdout.decode()
