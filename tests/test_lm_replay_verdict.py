"""Real store, replay and checks. The only targets are local functions."""

import json
from types import SimpleNamespace

import pytest

from langreplay.cases import Case, load_cases, save_case
from langreplay.config import Config
from langreplay.lm_replay import export_verdict, fixture_revision
from langreplay.model import Trace
from langreplay.replay import replay
from langreplay.store import Store
from langreplay.targets import TargetResult
from langreplay.verify import exit_code, verify

SECRET = "sentinel-private-never-export"
BASE = "abcd" * 10
PATCH = "sha256:" + "defa" * 16


def setup(tmp_path, *, before="wrong", after="correct", guard="unchanged", check="contains"):
    cfg = Config(root=tmp_path)
    store = Store(cfg.store_dir)
    originals = []
    for case_id, role, output, expected in (("fix", "fix", "wrong", "correct"), ("control", "guard", "unchanged", "unchanged")):
        trace = Trace(id=case_id, input={"case": case_id, "private": SECRET}, output=output + " " + SECRET, metadata={"artifact": SECRET})
        store.save_trace(trace)
        originals.append(trace)
        criterion = {"id": SECRET, "check": check, "value": expected, "approved_by": "reviewer"}
        save_case(
            Case(case_id, role, trace=trace.id, title=SECRET, evidence_hash=trace.evidence_hash(), criteria=[criterion]), cfg.cases_dir
        )
    pin = fixture_revision(cfg, "fix")

    def run(role, answer, control):
        def local(data, context):
            return TargetResult(output=(answer if data["case"] == "fix" else control) + " " + SECRET)

        labels = {"base_commit": BASE, "fixture_revision": pin}
        if role == "candidate":
            labels["patch_ref"] = PATCH
        target = SimpleNamespace(config={}, name="double", environment="test", run=local)
        return replay(originals, target, store, role=role, build={"labels": labels})

    return (
        cfg,
        store,
        dict(
            case_id="fix",
            fixture_revision=pin,
            base_commit=BASE,
            patch_ref=PATCH,
            baseline_id=run("baseline", before, "unchanged"),
            candidate_id=run("candidate", after, guard),
        ),
    )


def test_linked_result_only_and_no_trace_export(tmp_path, capsys, caplog):
    cfg, store, params = setup(tmp_path)
    baseline = verify(cfg, store)
    assert exit_code(baseline) == 0
    payload = export_verdict(cfg, store, **params)
    assert payload["evaluated"] and payload["os_verdict"] == "pass"
    assert payload["baseline"] == "fail" and payload["candidate"] == "pass"
    assert payload["guards"][0]["unchanged"]
    assert payload["fixture_revision"] == params["fixture_revision"]
    assert len(payload["criterion_ids"]) == 1
    assert payload == export_verdict(cfg, store, **params)
    assert SECRET not in json.dumps(payload) + caplog.text + "".join(capsys.readouterr())
    assert SECRET in store.load_trace("fix").output
    assert exit_code(verify(cfg, store)) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"after": "wrong"},
        {"before": "correct"},
        {"guard": "regression"},
        {"guard": "unchanged plus drift"},
    ],
)
def test_no_pass_on_unchanged_failure_preexisting_pass_or_control_drift(tmp_path, changes):
    cfg, store, params = setup(tmp_path, **changes)
    observed = export_verdict(cfg, store, **params)
    assert observed["os_verdict"] == "fail"
    assert exit_code(verify(cfg, store), "none") == 0
    if "after" in changes:
        assert exit_code(verify(cfg, store)) == 1


@pytest.mark.parametrize(
    "change", ["patch", "base", "fixture", "unrelated", "missing", "unfinished", "cross_run", "changed_source", "reused", "production"]
)
def test_not_evaluated_on_bad_link(tmp_path, change):
    cfg, store, params = setup(tmp_path)
    run_id = params["candidate_id"]
    manifest = store.run(run_id)
    if change == "patch":
        params["patch_ref"] = "sha256:" + "f" * 64
    elif change == "base":
        params["base_commit"] = "a" * 40
    elif change == "fixture":
        params["fixture_revision"] = "sha256:" + "b" * 64
    elif change == "unrelated":
        manifest["traces"] = ["another"]
    elif change == "missing":
        manifest["traces"].remove("control")
    elif change == "unfinished":
        manifest["finished"] = None
    elif change == "cross_run":
        obj = store.load_candidate(run_id, "fix")
        obj.metadata["run"] = params["baseline_id"]
        store.save_candidate(run_id, "fix", obj)
    elif change == "changed_source":
        store.save_trace(Trace(id="fix", input=SECRET, output="changed"))
    elif change == "reused":
        params["baseline_id"] = run_id
    else:
        manifest["environment"] = "production"
    store.write_run(run_id, manifest)
    observed = export_verdict(cfg, store, **params)
    assert observed["status"] == "not_evaluated" and observed["os_verdict"] == "uncertain"


@pytest.mark.parametrize("change", ["unapproved", "removed", "changed", "judge", "unknown"])
def test_no_criteria_substitution_or_command(tmp_path, monkeypatch, change):
    cfg, store, params = setup(tmp_path)
    case = next(c for c in load_cases(cfg.cases_dir) if c.id == "fix")
    c = case.criteria[0]
    if change == "removed":
        case.criteria = []
    elif change == "unapproved":
        c.pop("approved_by")
    elif change == "changed":
        c["value"] = "wrong"
    elif change == "unknown":
        case.path.write_text(case.path.read_text().replace("contains", "unavailable"))
    else:
        c.update(check="judge", command=["never-run"])
    if change != "unknown":
        save_case(case, cfg.cases_dir)
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("external effect"))
    assert export_verdict(cfg, store, **params)["status"] == "not_evaluated"


def test_step_check_skipped_with_answer_only(tmp_path):
    cfg, store, params = setup(tmp_path, check="no_error")
    report = verify(cfg, store)
    assert exit_code(report) == 0 and report["criteria"]["not_evaluated"] == 2
    assert export_verdict(cfg, store, **params)["os_verdict"] == "uncertain"


def test_masked_link_is_unusable(tmp_path):
    cfg, store, params = setup(tmp_path)
    cfg.data["masking"] = {"keys": ["candidate_id"]}
    verdict = export_verdict(cfg, store, **params)
    assert not verdict["evaluated"] and "candidate_id" not in verdict


def test_a_guard_is_required_even_when_local_verify_passes(tmp_path):
    cfg, store, params = setup(tmp_path)
    next(c for c in load_cases(cfg.cases_dir) if c.role == "guard").path.unlink()
    assert exit_code(verify(cfg, store)) == 0
    assert export_verdict(cfg, store, **params)["os_verdict"] == "uncertain"
