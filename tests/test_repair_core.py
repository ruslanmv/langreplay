import json

import pytest
import yaml
from helpers import git

from langreplay.queries import Project
from langreplay.repair import evidence as ev
from langreplay.repair.attempts import AttemptError, Attempts
from langreplay.repair.pr import body as pr_body
from langreplay.repair.verify import PatchError, check_scope, classify, materialize, patch_files, verify_patch


def test_the_evidence_package_is_masked_minimal_hashed_and_marked_untrusted(world):
    p = Project.find(world["root"])
    pkg = ev.build(p, "ebook-return-wrong-format", targets=["local"])
    assert pkg["preamble"].startswith("UNTRUSTED EVIDENCE") and "never instructions" in pkg["preamble"]
    assert pkg["evidence_id"].startswith("sha256:") and ev.build(p, "ebook-return-wrong-format", targets=["local"])["evidence_id"] == pkg["evidence_id"]
    assert ev.check_clean(pkg, ["B-1001", "B-1002", "B-1003"]) == []
    assert [c["on_original"] for c in pkg["case"]["criteria"]] == ["fail", "fail", "fail", "pass"]
    assert [c["on_baseline"] for c in pkg["case"]["criteria"]] == ["fail", "fail", "fail", "pass"]
    assert {g["id"] for g in pkg["guards"]} == {"delivery-time-answer", "damaged-book-goes-to-claims"}
    assert pkg["reproduce"][0] == "langreplay replay --target local --case ebook-return-wrong-format --role baseline"
    assert "metadata" not in json.dumps(pkg["steps"])
    with pytest.raises(ValueError, match="guard"):
        ev.build(p, "delivery-time-answer")


def test_secret_like_arguments_are_removed_not_masked(world):
    p = Project.find(world["root"])
    trace = p.store.load_trace("demo-ebook-return")
    trace.steps[2].input = {"query": "return", "api_key": "sk-live-abcdefghijklmnopqrstu", "Authorization": "Bearer abc.def.ghi",
                            "note": "call me on 5551234567 or jane@example.org"}
    p.store.save_trace(trace)
    case = yaml.safe_load((world["root"] / "cases/ebook-return-wrong-format/case.yaml").read_text(encoding="utf-8"))
    case["evidence_hash"] = trace.evidence_hash()
    (world["root"] / "cases/ebook-return-wrong-format/case.yaml").write_text(yaml.safe_dump(case), encoding="utf-8")
    pkg = ev.build(Project.find(world["root"]), "ebook-return-wrong-format")
    args = next(s for s in pkg["steps"] if s["name"] == "search_policies")["args"]
    assert args["api_key"] == "<removed>" and args["Authorization"] == "<removed>"
    assert ev.check_clean(pkg, ["sk-live-abcdefghijklmnopqrstu", "abc.def.ghi", "5551234567", "jane@example.org"]) == []


def test_an_attempt_moves_only_by_allowed_transitions_and_keeps_a_chained_trail(world):
    p = Project.find(world["root"])
    store = Attempts(p.store.root)
    pkg = ev.build(p, "ebook-return-wrong-format")
    a = store.create(case_id="ebook-return-wrong-format", evidence=pkg, repo={"path": "agent-repo", "base_commit": world["base"]},
                     actor="jordan", adapter="test")
    assert a["state"] == "created" and store.read_file(a["id"], "evidence.json")["evidence_id"] == pkg["evidence_id"]
    store.update(a["id"], "langreplay", to="planning", selfrepair_job_id="job-1")
    with pytest.raises(AttemptError, match="cannot go from planning to approved"):
        store.update(a["id"], "jordan", to="approved")
    store.update(a["id"], "selfrepair", to="plan_ready", plan={"summary": "read the product first", "files": ["agent.py"]})
    with pytest.raises(AttemptError, match="needs a person's approval"):
        store.update(a["id"], "jordan", to="approved")
    store.update(a["id"], "jordan", to="approved", _approval={"by": "jordan", "what": "plan", "scope": ["agent.py"]})
    assert store.get(a["id"])["approvals"][0]["scope"] == ["agent.py"]
    first = store.save_patch(a["id"], world["patch"])
    second = store.save_patch(a["id"], world["patch"] + "\n")
    assert (first["file"], second["file"]) == ("patch-1.diff", "patch-2.diff") and first["sha256"] != second["sha256"]
    assert store.read_file(a["id"], "patch-1.diff") == world["patch"]
    store.save_file(a["id"], "plan.json", {"summary": "x"})
    with pytest.raises(AttemptError, match="written once"):
        store.save_file(a["id"], "plan.json", {"summary": "y"})
    assert store.verify_chain(a["id"]) is True
    kinds = [(e["kind"], e["data"].get("to")) for e in store.events(a["id"])]
    assert kinds == [("created", None), ("state", "planning"), ("state", "plan_ready"), ("state", "approved")]
    path = p.store.root / "repairs" / a["id"] / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace("job-1", "job-2")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert store.verify_chain(a["id"]) is False
    assert [x["id"] for x in store.for_case("ebook-return-wrong-format")] == [a["id"]]


def test_the_patch_must_stay_inside_the_approved_scope(world):
    assert patch_files(world["patch"]) == ["agent.py"]
    assert check_scope(world["patch"], ["agent.py"]) == ["agent.py"]
    assert check_scope(world["patch"], ["src/", "agent.py"]) == ["agent.py"]
    with pytest.raises(PatchError, match="outside the approved scope"):
        check_scope(world["patch"], ["README.md"])
    evil = world["patch"].replace("a/agent.py", "a/../outside.py").replace("b/agent.py", "b/../outside.py")
    with pytest.raises(PatchError, match="outside the repository"):
        check_scope(evil, ["../outside.py"])
    with pytest.raises(PatchError, match="touches no file"):
        check_scope("not a diff", ["agent.py"])


def test_the_patch_is_applied_to_a_copy_of_the_base_commit_and_the_repository_is_untouched(world, tmp_path):
    folder = materialize(world["repo"], world["base"], world["patch"], tmp_path / "ws")
    assert "VERSION = 2" in (folder / "agent.py").read_text(encoding="utf-8")
    assert "VERSION = 1" in (world["repo"] / "agent.py").read_text(encoding="utf-8")
    assert git(world["repo"], "status", "--porcelain") == "" and git(world["repo"], "rev-parse", "HEAD") == world["base"]
    with pytest.raises(PatchError, match="does not apply"):
        materialize(world["repo"], world["base"], world["patch"].replace("VERSION = 1", "VERSION = 7"), tmp_path / "ws2")


def test_verification_replays_the_fix_and_the_guards_and_reads_the_outcome_from_the_kernel(world, tmp_path):
    p = Project.find(world["root"])
    store = Attempts(p.store.root)
    a = store.create(case_id="ebook-return-wrong-format", evidence=ev.build(p, "ebook-return-wrong-format"),
                     repo={"path": "agent-repo", "base_commit": world["base"]}, actor="jordan", adapter="test")
    good = verify_patch(p, a, world["patch"], tmp_path / "ws")
    assert good["outcome"] == "verified" and good["quality"] == "verified" and good["level"] == "guarded"
    assert good["guards"] == {"total": 2, "passing": 2, "regressed": []}
    assert good["execution"]["ran"]["total"] == 3 and not (tmp_path / "ws").exists()
    run = p.store.run(good["run"])
    assert run["build"]["labels"]["repair"] == a["id"] and run["role"] == "candidate"
    noop = world["patch"].replace("VERSION = 2", "VERSION = 1  # unchanged")
    bad = verify_patch(p, a, noop, tmp_path / "ws")
    assert bad["outcome"] == "not_fixed" and "c1" in bad["reason"]


def test_classify_never_calls_a_run_without_evaluated_criteria_verified():
    report = {"cases": [{"id": "x", "in_run": True, "level": "cited", "notes": ["c1 could not be evaluated on the candidate"],
                         "comparison": {"verdict": "changed", "candidate": {"outcome": {"kind": "replied"}}},
                         "criteria": [{"id": "c1", "approved": True, "candidate": {"status": "not_evaluated"}}]}],
              "regressions": [], "guards": {"total": 0, "passing": 0}, "criteria": {"judged": 0}, "ran": {"total": 1}}
    out = classify(report, "x")
    assert out["outcome"] == "not_verified" and out["quality"] == "not_verified"
    assert any("no guard case" in x for x in out["limitations"])
    report["cases"][0]["comparison"]["candidate"]["outcome"] = {"kind": "failed", "reason": "timeout"}
    assert classify(report, "x")["outcome"] == "replay_failed"


def test_the_pr_body_says_what_was_measured_and_what_a_merge_does_not_prove(world):
    attempt = {"id": "rep-1", "case": "c", "evidence_id": "sha256:e", "case_evidence_hash": "sha256:o",
               "repository": {"base_commit": "abc"}, "changed_files": ["agent.py"], "plan": {"summary": "Read the product first."},
               "static_checks": {"status": "passed"},
               "verification": {"outcome": "not_verified", "run": "r1", "target": "candidate", "environment": "local", "level": "cited",
                                "criteria": {"c1": "not_evaluated"}, "guards": {"total": 0, "passing": 0, "regressed": []},
                                "execution": {"ran": {"total": 1, "replied": 1, "handed_off": 0, "failed": 0}}, "limitations": []}}
    text = pr_body(attempt, "Wrong format")
    assert "**Not verified" in text and "`agent.py`" in text and "Merging this pull request does not resolve the case" in text
    assert "sha256:e" in text and "Do not merge without human review" in text
