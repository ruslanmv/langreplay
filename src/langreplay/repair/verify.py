"""Verify a candidate patch with LangReplay's own replay: the only thing that can call a repair verified.

1. The patch is checked against the approved scope: no path outside the approved files, no absolute path, no `..`.
2. The base commit is extracted with `git archive` into a disposable folder, and the patch applied there. The
   agent's checkout, its history and the stored evidence are never touched.
3. The fix case's trace and every approved guard are replayed against a target that runs that folder: the
   project names it under `repair.verify_target`, and `${workspace}` in that target is replaced by the folder.
4. `verify` measures the run against the cases, and the outcome is read from it, never from a coder's message:

     verified      the fix case reached Fixed, its approved criteria all pass, and no guard regressed
     not_fixed     an approved criterion of the fix case failed, or a guard regressed
     not_verified  the criteria could not be evaluated (for example the candidate's steps were not recorded)
     replay_failed the fix case did not run to an end on the patched build

Running fine is reported apart from answer quality: fewer tool errors, a different answer or a passing unit test
never count as improvement here.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

from ..cases import load_cases
from ..config import ConfigError
from ..fingerprint import build_of
from ..queries import Project
from ..replay import replay
from ..sources import StepRules
from ..targets import Target
from ..verify import verify

_DIFF_PATH = re.compile(r"^(?:\+\+\+|---) (?:[ab]/)?(\S+)", re.M)
_DIFF_GIT = re.compile(r"^diff --git a/(\S+) b/(\S+)", re.M)


class PatchError(Exception):
    """The patch is outside the approved scope or cannot be applied to the base commit."""


def patch_files(patch: str) -> list[str]:
    files: list[str] = []
    for a, b in _DIFF_GIT.findall(patch):
        for p in (a, b):
            if p not in files:
                files.append(p)
    for p in _DIFF_PATH.findall(patch):
        if p != "/dev/null" and p not in files:
            files.append(p)
    return files


def check_scope(patch: str, allowed: list[str]) -> list[str]:
    """The files a patch touches, if all are inside the approved scope; PatchError otherwise.
    `allowed` holds file paths or directory prefixes ending in `/`."""
    files = patch_files(patch)
    if not files:
        raise PatchError("the patch touches no file")
    for f in files:
        p = PurePosixPath(f)
        if p.is_absolute() or ".." in p.parts or f.startswith("~"):
            raise PatchError(f"the patch names a path outside the repository: {f}")
        if not any(f == a or (a.endswith("/") and f.startswith(a)) for a in allowed):
            raise PatchError(f"the patch changes {f}, which is outside the approved scope ({', '.join(allowed) or 'nothing approved'})")
    return files


def materialize(repo: Path, base_commit: str, patch: str, into: Path) -> Path:
    """The base commit plus the patch, in a new folder. The repository is only read."""
    if into.exists():
        shutil.rmtree(into)
    into.mkdir(parents=True)
    proc = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", base_commit], capture_output=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise PatchError(f"git archive of {base_commit} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        for member in tar.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                continue      # nothing may land outside the folder
            tar.extract(member, into)
    applied = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], input=patch.encode("utf-8"), cwd=into,
                             capture_output=True, timeout=60, check=False)
    if applied.returncode != 0:
        raise PatchError(f"the patch does not apply to {base_commit[:12]}: {applied.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return into


def _substitute(value: Any, workspace: str) -> Any:
    if isinstance(value, str):
        return value.replace("${workspace}", workspace)
    if isinstance(value, list):
        return [_substitute(v, workspace) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, workspace) for k, v in value.items()}
    return value


def classify(report: dict[str, Any], case_id: str) -> dict[str, Any]:
    """The outcome of a verification, read only from the kernel's report."""
    row = next((r for r in report["cases"] if r["id"] == case_id), None)
    limitations: list[str] = []
    if row is None or not row.get("in_run"):
        return {"outcome": "replay_failed", "quality": "not_verified", "reason": "the fix case was not replayed", "limitations": limitations}
    comp = row.get("comparison") or {}
    ended = (comp.get("candidate") or {}).get("outcome") or {}
    criteria = {c["id"]: (c["candidate"] or {}).get("status", "not_evaluated") for c in row["criteria"]
                if c["approved"] and not (c.get("candidate") or {}).get("judged")}
    regressions = list(report["regressions"])
    guards = report["guards"]
    if not guards["total"]:
        limitations.append("no guard case was evaluated, so nothing shows that answers which worked still work")
    if report["criteria"]["judged"]:
        limitations.append("judged criteria are shown apart and were not counted")
    level = row.get("level")
    if ended.get("kind") == "failed":
        outcome, reason = "replay_failed", f"the fix case failed to run on the patched build: {ended.get('reason') or 'error'}"
    elif any(s == "fail" for s in criteria.values()):
        outcome, reason = "not_fixed", "approved criteria failed on the patched build: " + ", ".join(k for k, s in criteria.items() if s == "fail")
    elif regressions:
        outcome, reason = "not_fixed", "guards regressed: " + ", ".join(regressions)
    elif any(s == "not_evaluated" for s in criteria.values()) or level not in ("fixed", "guarded"):
        outcome, reason = "not_verified", "; ".join(row.get("notes") or []) or "the criteria could not be evaluated"
    else:
        outcome, reason = "verified", f"the fix case reached {level}"
    return {
        "outcome": outcome, "quality": "verified" if outcome == "verified" else "not_fixed" if outcome == "not_fixed" else "not_verified",
        "reason": reason, "level": level, "criteria": criteria, "notes": row.get("notes") or [],
        "guards": {"total": guards["total"], "passing": guards["passing"], "regressed": regressions},
        "execution": {"ran": report["ran"], "fix_case_ended": ended or None},
        "behaviour": {k: comp.get(k) for k in ("verdict", "routing_changed", "answer_changed", "flow_changed", "tool_drift")},
        "limitations": limitations,
    }


def verify_patch(project: Project, attempt: dict[str, Any], patch: str, workspace: Path) -> dict[str, Any]:
    """Materialize the patch, replay the fix case and the guards on it, and return what was measured."""
    cfg = project.config.section("repair")
    target_name = cfg.get("verify_target")
    if not target_name:
        raise ConfigError("set repair.verify_target in langreplay.yaml: the target that runs the agent from ${workspace}")
    repo = attempt["repository"]
    folder = materialize(project.config.root / str(repo["path"]), repo["base_commit"], patch, workspace)
    raw = project.config.target(str(target_name))
    target = Target(_substitute(raw, str(folder)))
    cases = load_cases(project.config.cases_dir)
    case = next(c for c in cases if c.id == attempt["case"])
    stored = set(project.store.trace_ids())
    ids = [case.trace] + [g.trace for g in cases if g.role == "guard" and g.approved and g.trace in stored]
    originals = [project.store.load_trace(i) for i in dict.fromkeys(ids)]
    labels = {"repair": attempt["id"], "base": repo["base_commit"][:12], "patch": (attempt.get("patch") or {}).get("sha256", "")[7:19]}
    run_id = replay(originals, target, project.store, role="candidate", build=build_of(None, labels),
                    rules=StepRules(project.config.section("steps")))
    report = verify(project.config, project.store, run_id=run_id)
    result = classify(report, case.id)
    result.update({"run": run_id, "target": target.name, "environment": target.environment, "workspace": "disposable, removed after the run"})
    shutil.rmtree(folder, ignore_errors=True)
    return result
