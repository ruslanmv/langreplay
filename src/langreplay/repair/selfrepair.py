"""The SelfRepair adapter: LangReplay as a client of SelfRepair's agent-repair API (contract in docs/repair.md §5).

SelfRepair owns orchestration, permissions, policy, job history, repository validation and audit; it uses GitPilot
as its coding worker. This adapter only sends what LangReplay owns (the sanitized evidence, the pinned base commit,
a person's approval and scope, the PR text) and polls for what SelfRepair reports.

Every request is server to server, from the LangReplay process, never from a browser:

    Authorization: Bearer <token>                    SelfRepair's service token for LangReplay
    X-LangReplay-Timestamp: <unix seconds>
    X-LangReplay-Signature: v1=<hex hmac-sha256(secret, timestamp + "." + body)>
    Idempotency-Key: <attempt id>:<action>          a retried request never starts a second job

    repair:
      service:
        kind: selfrepair
        url: ${env:SELFREPAIR_URL}                    e.g. http://127.0.0.1:8000
        token: ${env:SELFREPAIR_AGENT_REPAIR_TOKEN}
        signing_secret: ${env:SELFREPAIR_AGENT_REPAIR_SECRET}
        allow_demo_coder: false                       refuse results produced by a demo or stub coder

What SelfRepair returns is checked, not trusted: an unknown state is an error, a result from a demo coder is
refused unless the project allows it, and the patch is checked against the approved scope by repair.service.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from typing import Any

from ..config import Config, ConfigError, expand

STATES = {"planning", "plan_ready", "implementing", "patch_ready", "failed", "cancelled"}
API = "/v1/agent-repairs"


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return "v1=" + hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, body: bytes, signature: str, *, now: float | None = None, skew_s: int = 300) -> bool:
    """For the receiving side, and for tests: the signature matches and the timestamp is recent."""
    try:
        if abs((now or time.time()) - int(timestamp)) > skew_s:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), signature or "")


class SelfRepairAdapter:
    name = "selfrepair"

    def __init__(self, service: dict[str, Any], config: Config) -> None:
        cfg = expand(service)
        self.url = str(cfg.get("url") or "").rstrip("/")
        self.token = str(cfg.get("token") or "")
        self.secret = str(cfg.get("signing_secret") or "")
        self.timeout_s = float(cfg.get("timeout_s") or 30)
        self.allow_demo = bool(cfg.get("allow_demo_coder", False))
        if not (self.url and self.token and self.secret):
            raise ConfigError("repair.service needs url, token and signing_secret (from the environment: ${env:...})")
        if not self.url.startswith(("http://127.0.0.1", "http://localhost", "https://")):
            raise ConfigError("repair.service.url must be https, or http on this machine: the token and evidence must not travel in clear text")

    # -- transport ---------------------------------------------------------------------------------------------------
    def _call(self, method: str, path: str, payload: dict[str, Any] | None = None, idempotency: str | None = None) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") if payload is not None else b""
        ts = str(int(time.time()))
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json", "X-LangReplay-Timestamp": ts,
                   "X-LangReplay-Signature": sign(self.secret, ts, body)}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if idempotency:
            headers["Idempotency-Key"] = idempotency
        req = urllib.request.Request(self.url + path, data=body if payload is not None else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310 (a configured service)
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ConfigError(f"SelfRepair answered HTTP {exc.code} to {method} {path}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise ConfigError(f"SelfRepair at {self.url} cannot be reached: {exc.reason}") from exc

    def _job(self, attempt: dict[str, Any]) -> str:
        job = attempt.get("selfrepair_job_id")
        if not job:
            raise ConfigError(f"attempt {attempt['id']} has no SelfRepair job")
        return str(job)

    # -- the adapter -------------------------------------------------------------------------------------------------
    def submit_plan(self, *, attempt: dict[str, Any], evidence: dict[str, Any], repository: dict[str, Any]) -> dict[str, Any]:
        if not repository.get("remote"):
            raise ConfigError("the repository has no remote: set repair.repository.remote so SelfRepair can clone it")
        answer = self._call("POST", API, {
            "source": "langreplay", "attempt_id": attempt["id"], "case_id": attempt["case"],
            "evidence_id": evidence["evidence_id"], "evidence": evidence,
            "repository": {"url": repository["remote"], "base_commit": repository["base_commit"], "ref": repository.get("ref")},
            "mode": "plan", "requested_by": attempt.get("created_by"),
        }, idempotency=f"{attempt['id']}:plan")
        if answer.get("evidence_id") not in (None, evidence["evidence_id"]):
            raise ConfigError("SelfRepair acknowledged a different evidence package")
        return {"job_id": answer.get("job_id"), "run_id": answer.get("gitpilot_run_id")}

    def poll(self, attempt: dict[str, Any]) -> dict[str, Any]:
        job = self._job(attempt)
        status = self._call("GET", f"{API}/{job}")
        after = int((attempt.get("service_cursor") or {}).get(job, 0))
        events = self._call("GET", f"{API}/{job}/events?after={after}")
        state = status.get("state")
        if state not in STATES:
            return {"state": "failed", "error": f"SelfRepair reported an unknown state `{state}`"}
        coder = status.get("coder") or {}
        if coder.get("demo") and not self.allow_demo and state in ("plan_ready", "patch_ready"):
            return {"state": "failed", "error": "the coding worker ran in demo mode (GITPILOT_CODER_DEMO): its plan or patch is not real; turn demo mode off"}
        out: dict[str, Any] = {"state": state, "coder": coder or None, "run_id": status.get("gitpilot_run_id"),
                               "events": [f"{e.get('stage', '')}: {e.get('message', '')}".strip(": ") for e in events.get("items") or []],
                               "cursor": {job: events.get("next", after)}}
        if state == "plan_ready":
            plan = status.get("plan") or {}
            out["plan"] = {"summary": str(plan.get("summary") or ""), "files": [str(f) for f in plan.get("files") or []],
                           "risks": [str(r) for r in plan.get("risks") or []],
                           "verification": [str(v) for v in plan.get("verification") or []], "steps": plan.get("steps") or []}
        if state == "patch_ready":
            out.update(patch=str(status.get("patch") or ""), branch=status.get("branch"),
                       static_checks=status.get("static_checks") or {"status": "not run"})
        if state == "failed":
            out["error"] = str(status.get("error") or "SelfRepair reported a failure")
        return out

    def implement(self, *, attempt: dict[str, Any], scope: list[str]) -> dict[str, Any]:
        approval = attempt["approvals"][-1]
        self._call("POST", f"{API}/{self._job(attempt)}/approve", {
            "approved_by": approval["by"], "approved_at": approval["at"], "what": approval["what"], "scope": scope,
            "plan_sha256": approval.get("plan_sha256"), "retry": attempt.get("retries", 0),
        }, idempotency=f"{attempt['id']}:approve:{attempt.get('retries', 0)}")
        return {}

    def draft_pr(self, *, attempt: dict[str, Any], title: str, body: str) -> dict[str, Any]:
        answer = self._call("POST", f"{API}/{self._job(attempt)}/draft-pr", {
            "title": title, "body": body, "draft": True, "requested_by": attempt["approvals"][-1]["by"] if attempt["approvals"] else None,
            "patch_sha256": (attempt.get("patch") or {}).get("sha256"), "verification_run": attempt.get("replay_run"),
        }, idempotency=f"{attempt['id']}:draft-pr")
        return {"url": answer.get("url"), "number": answer.get("number"), "draft": answer.get("draft", False)}

    def cancel(self, *, attempt: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", f"{API}/{self._job(attempt)}/cancel", {"reason": "cancelled in LangReplay"},
                          idempotency=f"{attempt['id']}:cancel")
