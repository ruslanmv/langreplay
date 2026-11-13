"""Adapters to a repair service. LangReplay never edits code: it hands a sanitized evidence package to a service
that owns planning, permissions, policy, workspaces and the coding worker, and records what that service reports.

An adapter has five calls, each made by the LangReplay server, never by the browser:

    submit_plan(attempt, evidence, repository) -> {"job_id", "run_id"?}         a READ-ONLY planning job
    poll(attempt) -> {"state", "plan"?, "patch"?, "static_checks"?, "branch"?,
                      "coder"?, "run_id"?, "events"?, "error"?}                 server-to-server polling
    implement(attempt, scope) -> {"job_id"?}                                  after a person approved the plan
    draft_pr(attempt, title, body) -> {"url", "number"?, "draft": True}       never a ready-for-review PR
    cancel(attempt) -> {}

`state` is one of planning, plan_ready, implementing, patch_ready, failed, cancelled. Everything else an adapter
returns is recorded as the service's words; nothing it returns can make an attempt verified.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..config import Config, ConfigError


class RepairAdapter(Protocol):
    name: str

    def submit_plan(self, *, attempt: dict[str, Any], evidence: dict[str, Any], repository: dict[str, Any]) -> dict[str, Any]: ...
    def poll(self, attempt: dict[str, Any]) -> dict[str, Any]: ...
    def implement(self, *, attempt: dict[str, Any], scope: list[str]) -> dict[str, Any]: ...
    def draft_pr(self, *, attempt: dict[str, Any], title: str, body: str) -> dict[str, Any]: ...
    def cancel(self, *, attempt: dict[str, Any]) -> dict[str, Any]: ...


from .selfrepair import SelfRepairAdapter  # noqa: E402

ADAPTERS: dict[str, Any] = {"selfrepair": SelfRepairAdapter}


def configured(config: Config) -> bool:
    cfg = config.section("repair")
    return bool(cfg.get("service") and cfg.get("verify_target") and (cfg.get("repository") or {}).get("path"))


def make_adapter(config: Config) -> RepairAdapter:
    cfg = config.section("repair")
    service = cfg.get("service") or {}
    kind = str(service.get("kind") or "")
    if not configured(config):
        raise ConfigError("repair is not configured: set repair.service, repair.repository.path and repair.verify_target (docs/repair.md)")
    if kind not in ADAPTERS:
        raise ConfigError(f"unknown repair service `{kind}` (known: {', '.join(sorted(ADAPTERS)) or 'none'})")
    return ADAPTERS[kind](service, config)
