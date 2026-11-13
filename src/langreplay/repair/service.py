"""The repair flow for one fix case, end to end. Every step is a function a person (through the UI, the CLI or MCP)
calls; nothing advances by itself except reading the repair service's status.

    propose   build the sanitized evidence, pin the repository's base commit, ask the service for a READ-ONLY plan
    refresh   ask the service where the job stands (server-to-server polling) and record what it reports
    approve   a person approves the plan and its file scope; only then may the service change code
    verify    LangReplay replays the fix case and the guards on the patch: the only source of "verified"
    draft_pr  a person asks for a DRAFT pull request; the body says what was measured and what was not
    cancel    stop the job; the evidence, the plan and any patch are kept
    retry     another implementation after a failed or unproven one, with a new approval, a bounded number of times

The repair service and its coding worker are reached through an adapter (adapters.py). Their words are recorded,
never trusted: a plan is shown for review, a patch is checked against the approved scope, and "fixed" is decided
only by `verify_patch`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from ..cases import load_cases
from ..config import ConfigError
from ..queries import Project
from ..store import now_iso
from . import evidence as ev
from .attempts import TERMINAL, AttemptError, Attempts
from .pr import body as pr_body
from .pr import title as pr_title
from .verify import PatchError, check_scope, patch_files, verify_patch

DEFAULT_MAX_RETRIES = 2
ACTIVE = {"planning", "implementing"}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=30, check=False)
    if proc.returncode != 0:
        raise ConfigError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return proc.stdout.decode("utf-8", "replace").strip()


def repository(project: Project) -> dict[str, Any]:
    """The authorized repository and its immutable base commit, from `repair.repository` in langreplay.yaml."""
    cfg = project.config.section("repair").get("repository") or {}
    if not cfg.get("path"):
        raise ConfigError("set repair.repository.path in langreplay.yaml: the agent's git checkout, relative to the project")
    path = project.config.root / str(cfg["path"])
    ref = str(cfg.get("ref") or "HEAD")
    commit = _git(path, "rev-parse", "--verify", f"{ref}^{{commit}}")
    remote = cfg.get("remote") or _git_or_none(path, "remote", "get-url", "origin")
    return {"path": str(cfg["path"]), "ref": ref, "base_commit": commit, "remote": remote,
            "name": cfg.get("name") or (remote.rstrip("/").removesuffix(".git").split("/")[-1] if remote else path.name)}


def _git_or_none(repo: Path, *args: str) -> str | None:
    try:
        return _git(repo, *args) or None
    except ConfigError:
        return None


class Repairs:
    def __init__(self, project: Project, adapter: Any) -> None:
        self.project = project
        self.adapter = adapter
        self.store = Attempts(project.store.root)
        self.max_retries = int(project.config.section("repair").get("max_retries", DEFAULT_MAX_RETRIES))

    # -- reading -----------------------------------------------------------------------------------------------------
    def view(self, attempt_id: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        return {**a, "events": self.store.events(attempt_id), "trail_intact": self.store.verify_chain(attempt_id),
                "patch_text": self.store.read_patch(attempt_id), "actions": self.actions(a)}

    def for_case(self, case_id: str) -> list[dict[str, Any]]:
        return [{**a, "actions": self.actions(a)} for a in self.store.for_case(case_id)]

    def actions(self, a: dict[str, Any]) -> list[str]:
        """What a person may do next, so the UI offers only what the server will accept."""
        s = a["state"]
        out = []
        if s in ACTIVE:
            out.append("refresh")
        if s == "plan_ready":
            out += ["approve", "reject"]
        if s == "patch_ready" and (a.get("static_checks") or {}).get("status") == "passed":
            out.append("verify")
        if s in ("verified", "not_verified") and not a.get("pr"):
            out.append("draft_pr")
        if s in ("not_fixed", "failed", "replay_failed", "not_verified") and a.get("retries", 0) < self.max_retries and a.get("plan"):
            out.append("retry")
        if s not in TERMINAL and s not in ("verified", "not_fixed", "not_verified", "replay_failed"):
            out.append("cancel")
        return out

    # -- the flow ----------------------------------------------------------------------------------------------------
    def propose(self, case_id: str, actor: str) -> dict[str, Any]:
        case = next((c for c in load_cases(self.project.config.cases_dir) if c.id == case_id), None)
        if case is None:
            raise LookupError(f"no case `{case_id}`")
        open_ = [a for a in self.store.for_case(case_id) if a["state"] not in TERMINAL and a["state"] not in ("not_fixed", "failed", "replay_failed", "verified", "not_verified")]
        if open_:
            raise AttemptError(f"case {case_id} already has an open repair attempt: {open_[0]['id']}")
        targets = [t for t in (self.project.config.data.get("targets") or {})]
        package = ev.build(self.project, case_id, targets=targets[:1] or None)
        repo = repository(self.project)
        attempt = self.store.create(case_id=case_id, evidence=package, repo=repo, actor=actor, adapter=self.adapter.name)
        try:
            job = self.adapter.submit_plan(attempt=attempt, evidence=package, repository=repo)
        except Exception as exc:  # the service refused or cannot be reached: recorded, not hidden
            self.store.update(attempt["id"], "langreplay", to="failed", _error={"step": "plan request", "message": str(exc)})
            raise
        return self.store.update(attempt["id"], self.adapter.name, to="planning", selfrepair_job_id=job.get("job_id"),
                                 gitpilot_run_id=job.get("run_id"), note="read-only plan requested")

    def refresh(self, attempt_id: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if a["state"] not in ACTIVE:
            return a
        status = self.adapter.poll(a)
        for e in status.get("events") or []:
            self.store.event(attempt_id, "service", self.adapter.name, {"message": str(e)[:500]})
        changes: dict[str, Any] = {}
        cursor = {**(a.get("service_cursor") or {}), **(status.get("cursor") or {})}
        if cursor != (a.get("service_cursor") or {}):          # only when events arrived: no audit noise per poll
            changes["service_cursor"] = cursor
        if status.get("run_id") and not a.get("gitpilot_run_id"):
            changes["gitpilot_run_id"] = status["run_id"]
        if status.get("coder"):
            changes["coder"] = status["coder"]
        state = status.get("state")
        if state == "failed":
            return self.store.update(attempt_id, self.adapter.name, to="failed", _error={"step": a["state"], "message": status.get("error") or "the service reported a failure"}, **changes)
        if state == "cancelled":
            return self.store.update(attempt_id, self.adapter.name, to="cancelled", **changes)
        if a["state"] == "planning" and state == "plan_ready":
            plan = status["plan"]
            sha = self.store.save_file(attempt_id, "plan.json", plan)
            return self.store.update(attempt_id, self.adapter.name, to="plan_ready", plan={**plan, "sha256": sha}, **changes)
        if a["state"] == "implementing" and state == "patch_ready":
            patch = status.get("patch") or ""
            scope = (a["approvals"][-1] if a["approvals"] else {}).get("scope") or []
            try:
                files = check_scope(patch, scope)
            except PatchError as exc:
                return self.store.update(attempt_id, "langreplay", to="failed", _error={"step": "scope check", "message": str(exc)},
                                         changed_files=patch_files(patch), **changes)
            saved = self.store.save_patch(attempt_id, patch)
            return self.store.update(attempt_id, self.adapter.name, to="patch_ready", changed_files=files,
                                     patch={**saved, "files": len(files), "branch": status.get("branch")},
                                     static_checks=status.get("static_checks") or {"status": "not run"}, **changes)
        if changes:
            return self.store.update(attempt_id, self.adapter.name, **changes)
        return a

    def approve(self, attempt_id: str, actor: str, scope: list[str] | None = None) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if a["state"] != "plan_ready":
            raise AttemptError(f"attempt {attempt_id} is {a['state']}: only a plan that is ready can be approved")
        planned = list((a.get("plan") or {}).get("files") or [])
        scope = list(scope if scope is not None else planned)
        outside = [f for f in scope if f not in planned and not any(f.startswith(p) for p in planned if p.endswith("/"))]
        if outside:
            raise AttemptError(f"the approved scope may only narrow the plan's files; not in the plan: {', '.join(outside)}")
        if not scope:
            raise AttemptError("approve at least one file of the plan")
        approval = {"by": actor, "at": now_iso(), "what": "plan", "scope": scope, "plan_sha256": a["plan"].get("sha256")}
        a = self.store.update(attempt_id, actor, to="approved", _approval=approval)
        return self._implement(a, approval)

    def _implement(self, a: dict[str, Any], approval: dict[str, Any]) -> dict[str, Any]:
        try:
            job = self.adapter.implement(attempt=a, scope=approval["scope"])
        except Exception as exc:
            self.store.update(a["id"], "langreplay", to="failed", _error={"step": "implementation request", "message": str(exc)})
            raise
        return self.store.update(a["id"], self.adapter.name, to="implementing", **({"selfrepair_job_id": job["job_id"]} if job.get("job_id") else {}))

    def reject(self, attempt_id: str, actor: str, reason: str = "") -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if a["state"] != "plan_ready":
            raise AttemptError("only a plan that is ready can be rejected")
        self._cancel_remote(a)
        return self.store.update(attempt_id, actor, to="rejected", note=reason or "plan rejected")

    def retry(self, attempt_id: str, actor: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if "retry" not in self.actions(a):
            raise AttemptError(f"attempt {attempt_id} cannot be retried now ({a['state']}, {a.get('retries', 0)} of {self.max_retries} retries used)")
        scope = (a["approvals"][-1] if a["approvals"] else {}).get("scope") or []
        approval = {"by": actor, "at": now_iso(), "what": "retry", "scope": scope, "plan_sha256": a["plan"].get("sha256")}
        a = self.store.update(attempt_id, actor, to="approved", retries=a.get("retries", 0) + 1, _approval=approval)
        return self._implement(a, approval)

    def verify(self, attempt_id: str, actor: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if a["state"] not in ("patch_ready", "replay_failed"):
            raise AttemptError(f"attempt {attempt_id} is {a['state']}: verification needs a patch")
        if (a.get("static_checks") or {}).get("status") != "passed":
            raise AttemptError("verification runs after the static checks pass")
        patch = self.store.read_patch(attempt_id) or ""
        scope = (a["approvals"][-1] if a["approvals"] else {}).get("scope") or []
        check_scope(patch, scope)
        a = self.store.update(attempt_id, actor, to="verifying")
        workspace = self.project.store.root / "repairs" / attempt_id / "workspace"
        try:
            result = verify_patch(self.project, a, patch, workspace)
        except (PatchError, ConfigError) as exc:
            return self.store.update(attempt_id, "langreplay", to="replay_failed", _error={"step": "verification", "message": str(exc)})
        self.store.save_file(attempt_id, "verification.json", result)
        return self.store.update(attempt_id, "langreplay", to=result["outcome"], replay_run=result["run"], verification=result)

    def draft_pr(self, attempt_id: str, actor: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if "draft_pr" not in self.actions(a):
            raise AttemptError(f"a draft pull request needs a verification that is verified or not verified (now {a['state']})")
        case = next(c for c in load_cases(self.project.config.cases_dir) if c.id == a["case"])
        title = pr_title(a, self.project.masker.text(case.title))
        text = pr_body(a, self.project.masker.text(case.title))
        approval = {"by": actor, "at": now_iso(), "what": "draft_pr"}
        pr = self.adapter.draft_pr(attempt=a, title=title, body=text)
        if not pr.get("draft", True):
            raise AttemptError("the service opened a pull request that is not a draft: refused")
        return self.store.update(attempt_id, actor, to="pr_draft", pr={**pr, "title": title}, _approval=approval)

    def cancel(self, attempt_id: str, actor: str) -> dict[str, Any]:
        a = self.store.get(attempt_id)
        if "cancel" not in self.actions(a):
            raise AttemptError(f"attempt {attempt_id} is {a['state']} and cannot be cancelled")
        self._cancel_remote(a)
        return self.store.update(attempt_id, actor, to="cancelled", note="cancelled by a person; evidence, plan and patch kept")

    def _cancel_remote(self, a: dict[str, Any]) -> None:
        if a.get("selfrepair_job_id"):
            try:
                self.adapter.cancel(attempt=a)
            except Exception as exc:
                self.store.event(a["id"], "error", "langreplay", {"step": "cancel", "message": str(exc)})
