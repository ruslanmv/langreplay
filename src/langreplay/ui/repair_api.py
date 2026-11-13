"""The repair actions of the Case page, as the UI's API. Everything is delegated to repair.service; this file only
shapes answers for the page (labels and tones, like views.py) and names the person acting."""

from __future__ import annotations

from typing import Any

from ..queries import Project
from ..repair.adapters import configured, make_adapter
from ..repair.service import Repairs

STATE_WORDS = {
    "created": ("Evidence prepared", "neutral"), "planning": ("Planning (read-only)", "neutral"),
    "plan_ready": ("Plan ready for review", "warn"), "approved": ("Approved", "neutral"), "implementing": ("Implementing", "neutral"),
    "patch_ready": ("Patch ready", "neutral"), "verifying": ("Verifying with LangReplay", "neutral"),
    "verified": ("Verified", "pass"), "not_fixed": ("Not fixed", "fail"), "not_verified": ("Not verified", "none"),
    "replay_failed": ("Replay failed", "fail"), "failed": ("Failed", "fail"), "rejected": ("Plan rejected", "muted"),
    "cancelled": ("Cancelled", "muted"), "pr_draft": ("Draft PR opened", "neutral"),
}


def _label(state: str) -> dict[str, str]:
    text, tone = STATE_WORDS.get(state, (state, "neutral"))
    return {"text": text, "tone": tone}


def status(p: Project) -> dict[str, Any]:
    cfg = p.config.section("repair")
    return {"repair": {"enabled": configured(p.config), "service": (cfg.get("service") or {}).get("kind"),
                       "verify_target": cfg.get("verify_target")}}


def _repairs(p: Project) -> Repairs:
    return Repairs(p, make_adapter(p.config))


def _shape(a: dict[str, Any]) -> dict[str, Any]:
    return {**a, "label": _label(a["state"])}


def list_for_case(p: Project, case_id: str) -> dict[str, Any]:
    if not configured(p.config):
        return {"enabled": False, "attempts": [], "note": "repair is not configured: see docs/repair.md"}
    r = _repairs(p)
    attempts = [_shape(a) for a in r.for_case(case_id)]
    if attempts:                       # the latest attempt with its whole trail, for the activity thread
        attempts[0] = _shape(r.view(attempts[0]["id"]))
    return {"enabled": True, "attempts": attempts}


def view(p: Project, attempt_id: str) -> dict[str, Any]:
    return _shape(_repairs(p).view(attempt_id))


def propose(p: Project, case_id: str, who: str) -> dict[str, Any]:
    return _shape(_repairs(p).propose(case_id, who))


def act(p: Project, attempt_id: str, action: str, body: dict[str, Any], who: str) -> dict[str, Any]:
    r = _repairs(p)
    if action == "refresh":
        r.refresh(attempt_id)
    elif action == "approve":
        scope = body.get("scope")
        r.approve(attempt_id, who, [str(s) for s in scope] if isinstance(scope, list) else None)
    elif action == "reject":
        r.reject(attempt_id, who, str(body.get("reason") or ""))
    elif action == "verify":
        r.verify(attempt_id, who)
    elif action == "draft-pr":
        r.draft_pr(attempt_id, who)
    elif action == "cancel":
        r.cancel(attempt_id, who)
    elif action == "retry":
        r.retry(attempt_id, who)
    return _shape(r.view(attempt_id))
