import json

import pytest
import yaml

from langreplay import demo
from langreplay.cases import load_cases
from langreplay.cli import main
from langreplay.fingerprint import build_of
from langreplay.replay import replay
from langreplay.report import conclusion, render_json, render_markdown, render_text
from langreplay.store import Store
from langreplay.targets import Target
from langreplay.verify import exit_code, record, verify


@pytest.fixture
def project(tmp_path):
    config = demo.build(tmp_path)
    store = Store(config.store_dir)
    return config, store, [store.load_trace(i) for i in store.trace_ids()]


def run(config, store, originals, target, role="candidate"):
    return replay(originals, Target(config.target(target)), store, role=role, build=build_of(None, {"agent": target}))


def case(result, case_id):
    return next(r for r in result["cases"] if r["id"] == case_id)


def test_the_fixed_agent_is_fixed_and_guarded(project):
    config, store, originals = project
    run(config, store, originals, "v1", "baseline")
    run(config, store, originals, "v2")
    result = verify(config, store)
    fix = case(result, "ebook-return-wrong-format")
    assert fix["level"] == "guarded" and fix["notes"] == []
    assert all(a["ok"] for a in fix["anchors"])
    assert [c["original"]["status"] for c in fix["criteria"]] == ["fail", "fail", "fail", "pass"]
    assert [c["baseline"]["status"] for c in fix["criteria"]] == ["fail", "fail", "fail", "pass"]
    assert [c["candidate"]["status"] for c in fix["criteria"]] == ["pass"] * 4
    assert result["guards"] == {"total": 2, "passing": 2, "not_evaluated": 0}
    assert result["ran"] == {"total": 3, "replied": 2, "handed_off": 1, "failed": 0}
    assert result["behaviour"]["changed"] == 2 and result["behaviour"]["same"] == 1      # the guard's flow changed and it still holds
    assert case(result, "delivery-time-answer")["state"] == "pass"
    assert exit_code(result) == 0 and result["fixed"] == ["ebook-return-wrong-format"]


def test_the_unfixed_agent_reproduces_and_is_not_fixed(project):
    config, store, originals = project
    run(config, store, originals, "v1", "baseline")
    run(config, store, originals, "v1")
    result = verify(config, store)
    fix = case(result, "ebook-return-wrong-format")
    assert fix["level"] == "reproduced"
    assert any("failed on the candidate" in n for n in fix["notes"])
    assert result["failed_fixes"] == ["ebook-return-wrong-format"] and result["fixed"] == []
    assert (exit_code(result), exit_code(result, "regression"), exit_code(result, "none")) == (1, 0, 0)
    assert conclusion(result).startswith("No fix verified, 1 fix case still failing.")


def test_without_a_baseline_run_the_fix_is_fixed_and_says_it_was_not_reproduced(project):
    config, store, originals = project
    run(config, store, originals, "v2")
    fix = case(verify(config, store), "ebook-return-wrong-format")
    assert fix["level"] == "guarded"
    assert any(n.startswith("not reproduced: no baseline run") for n in fix["notes"])


def test_a_fix_that_breaks_a_guard_is_fixed_not_guarded_and_fails_the_gate(project, tmp_path, monkeypatch):
    config, store, originals = project
    (tmp_path / "v3.py").write_text(
        "from langreplay.demo import agent\n"
        "def run(payload):\n"
        "    if 'damaged' in payload['message']:\n"
        "        payload = {**payload, 'message': 'How long does delivery take?'}   # the regression\n"
        "    return agent.run(payload, version=2)\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    config.data["targets"]["v3"] = {"kind": "python", "environment": "local", "call": "v3:run"}
    run(config, store, originals, "v3")
    result = verify(config, store)
    fix, guard = case(result, "ebook-return-wrong-format"), case(result, "damaged-book-goes-to-claims")
    assert guard["state"] == "regressed" and "c1" in guard["notes"][0]
    assert fix["level"] == "fixed" and any("1 of 2 guard cases regressed" in n for n in fix["notes"])
    assert result["regressions"] == ["damaged-book-goes-to-claims"]
    assert (exit_code(result), exit_code(result, "criteria"), exit_code(result, "regression")) == (1, 0, 1)
    assert result["behaviour"]["routing"] == 1
    assert "REGRESSED" in render_text(result) and "1 guard regressed" in conclusion(result)


def test_proposed_criteria_are_shown_and_count_for_nothing(project):
    config, store, originals = project
    path = config.cases_dir / "ebook-return-wrong-format" / "case.yaml"
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    for crit in body["criteria"]:
        crit.pop("approved_by"), crit.pop("on")
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    run(config, store, originals, "v2")
    result = verify(config, store)
    fix = case(result, "ebook-return-wrong-format")
    assert fix["level"] == "cited" and "no approved criteria: nothing can be shown fixed" in fix["notes"]
    assert result["criteria"]["proposed"] == 4 and result["criteria"]["cases_without_criteria"] == 1
    assert result["fixed"] == [] and exit_code(result) == 0
    assert "[proposed]" in render_text(result)
    assert "1 case has no approved criteria, so quality is not established for it." in conclusion(result)


def test_a_target_that_returns_only_an_answer_leaves_step_criteria_not_evaluated(project, tmp_path, monkeypatch):
    config, store, originals = project
    (tmp_path / "bare.py").write_text("from langreplay.demo import agent\n"
                                      "def run(payload):\n    return agent.run(payload, version=2)['output']\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    config.data["targets"]["bare"] = {"kind": "python", "environment": "local", "call": "bare:run"}
    run(config, store, originals, "bare")
    result = verify(config, store)
    fix = case(result, "ebook-return-wrong-format")
    assert [c["candidate"]["status"] for c in fix["criteria"]] == ["not_evaluated", "not_evaluated", "pass", "pass"]
    assert fix["level"] == "cited" and any("could not be evaluated" in n for n in fix["notes"])
    assert result["behaviour"]["flow_unknown"] == 3
    assert result["criteria"]["not_evaluated"] >= 2
    assert "steps not recorded 3" in render_text(result)


def test_changed_evidence_is_flagged(project):
    config, store, originals = project
    ebook = store.load_trace("demo-ebook-return")
    ebook.output = {"outcome": "replied", "reply": "edited after the case was written"}
    store.save_trace(ebook)
    run(config, store, [store.load_trace(i) for i in store.trace_ids()], "v2")
    fix = case(verify(config, store), "ebook-return-wrong-format")
    assert fix["evidence"] == "changed" and any("evidence changed" in n for n in fix["notes"])


def test_recording_appends_a_proof_per_case_and_reports_are_masked_and_valid(project):
    config, store, originals = project
    run(config, store, originals, "v2")
    result = verify(config, store)
    assert len(record(result)) == 3
    proofs = yaml.safe_load((config.cases_dir / "ebook-return-wrong-format" / "proofs.yaml").read_text(encoding="utf-8"))
    assert proofs[0]["level"] == "guarded" and proofs[0]["build"] == "agent=v2" and proofs[0]["guards"] == "2/2"
    assert proofs[0]["criteria"] == {"c1": "pass", "c2": "pass", "c3": "pass", "c4": "pass"}
    data = json.loads(render_json(result))
    assert data["schema"] == "langreplay.report/v1" and not any(k.startswith("_") for k in data["cases"][0])
    md = render_markdown(result)
    assert "**1 fix verified.**" in md and "| `ebook-return-wrong-format` | fix | Fixed · Guarded |" in md
    assert "B-1001" not in render_text(result) + md


def test_the_command_line_from_import_to_verify(tmp_path, capsys, monkeypatch):
    project = tmp_path / "p"
    assert main(["-C", str(project), "init"]) == 0
    assert main(["-C", str(project), "init"]) == 2                    # never overwrites
    built = demo.build(tmp_path / "seed")
    export = tmp_path / "export.json"
    seed = Store(built.store_dir)
    export.write_text(json.dumps([seed.load_trace(i).to_dict() for i in seed.trace_ids()]), encoding="utf-8")
    (project / "langreplay.yaml").write_text((tmp_path / "seed" / "langreplay.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.chdir(project)

    assert main(["import", "file", str(export)]) == 0
    assert main(["list"]) == 0
    out = capsys.readouterr().out
    assert "imported demo-damaged: 4 steps, handed off (damaged_item)" in out and "3 traces" in out and "B-1003" not in out

    assert main(["case", "new", "demo-ebook", "--id", "ebook", "--title", "Wrong format"]) == 0
    assert main(["case", "new", "demo-delivery-time", "--id", "delivery", "--role", "guard"]) == 0
    assert main(["case", "new", "demo-delivery-time", "--id", "delivery", "--role", "guard"]) == 2      # already exists
    assert main(["case", "approve", "delivery", "--by", "jordan"]) == 0
    path = project / "cases" / "ebook" / "case.yaml"
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    body["criteria"] = [{"id": "c1", "check": "tool_called", "tool": "get_order", "before": "search_policies"}]
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    assert main(["case", "approve", "ebook", "c1", "--by", "jordan"]) == 0
    assert [len(c.approved) for c in load_cases(project / "cases")] == [3, 1]

    assert main(["verify"]) == 2                                      # nothing was replayed yet
    assert main(["replay", "--target", "v1"]) == 0
    assert main(["verify", "--fail-on", "criteria"]) == 1             # the unfixed build fails the fix case
    assert main(["replay", "--target", "v2", "--label", "model=scripted"]) == 0
    capsys.readouterr()
    assert main(["verify", "--format", "md", "--out", "report.md", "--record"]) == 0
    assert "Fixed · Guarded" in (project / "report.md").read_text(encoding="utf-8")
    assert (project / "cases" / "ebook" / "proofs.yaml").is_file()

    assert main(["diff", "ebook"]) == 0
    assert main(["show", "demo-ebook"]) == 0
    out = capsys.readouterr().out
    assert "+ call    get_order" in out and "<- first divergence" in out and "asks search_policies" in out
    assert main(["diff", "delivery", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "changed"
    assert main(["show", "nope"]) == 2
    assert main(["replay", "--target", "missing"]) == 2


def test_the_demo_command_runs_offline_and_ends_green(tmp_path, capsys):
    assert main(["-C", str(tmp_path / "demo"), "demo"]) == 0
    out = capsys.readouterr().out
    assert "Fixed · Guarded      ebook-return-wrong-format" in out and "Result: 1 fix verified." in out
