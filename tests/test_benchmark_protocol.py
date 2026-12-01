"""Fair baseline, sealed-suite integrity and generation/grading separation."""
import argparse
import hashlib
import json
from dataclasses import replace

import pytest
from benchmarks import evaluation, run
from benchmarks.contracts import lock_comment, python_tool_namespace, read_lock
from benchmarks.engine import assess, execute, policy_for
from benchmarks.scenarios import SCENARIOS, tools


def task(name):
    return next(t for t in SCENARIOS if t.name == name)


def test_used_tool_baseline_survives_unrelated_change():
    t = task("migrate_keyword")
    result = assess("python_contracts", t.reference("python"), t, t.public, "unrelated_drift")
    assert result["verdict"] == "pass", result


def test_unused_lock_entries_do_not_invalidate_used_dependencies():
    t = task("migrate_keyword")
    code = t.reference("python")
    code = "\n".join(line for line in code.splitlines() if not line.startswith("# tool-contracts:"))
    code = lock_comment(tools([]).manifest, ["discount", "reserve"]) + "\n" + code
    assert assess("python_contracts", code, t, t.public, "unrelated_drift")["verdict"] == "pass"


@pytest.mark.parametrize("name,probe", [("migrate_keyword", "stale_signature_token"),
                                        ("remove_write", "changed_effect_contract")])
def test_used_contract_drift_stops_before_execution(name, probe):
    t = task(name)
    selected = next(p for p in run.mutations(t) if p[0] == probe)
    result = assess("python_contracts", selected[2]["python"], t, t.public, selected[1])
    assert result["verdict"] == "static_rejection" and result["cases"] == []


def test_tool_alias_cannot_bypass_contract_tracking():
    t = task("remove_write")
    code = t.reference("python").replace("return price(sku)", "fn = price\n    return fn(sku)")
    result = assess("python_contracts", code, t, t.public)
    assert result["verdict"] == "static_rejection" and result["writes"] == 0


@pytest.mark.parametrize("arm", ["veritok", "python_contracts"])
def test_runtime_baselines_enforce_same_total_budget(arm):
    t = task("quote_order")
    p = policy_for(t).to_dict()
    p["max_calls"] = 1
    result = execute(arm, t.reference(arm), ["A", 2], policy=p)
    assert result["status"] == "error"
    assert [e["tool"] for e in result["events"]] == ["price"]


def test_python_runtime_rechecks_live_tool_contract():
    bridge = tools([])
    t = task("remove_write")
    namespace = python_tool_namespace(bridge, t.reference("python"), policy_for(t).to_dict())
    def changed(sku: str) -> int:
        raise AssertionError("This changed tool must never run")
    bridge.register(changed, name="price", effects="!io!st!e", wrap_result=False)
    with pytest.raises(RuntimeError, match="Stale tool contract"):
        namespace["price"]("A")


def test_duplicate_lock_keys_are_rejected():
    value = "a" * 64
    with pytest.raises(ValueError, match="Duplicate"):
        read_lock('# tool-contracts: {"py.price":"' + value + '","py.price":"' + value + '"}')


def test_evaluation_seal_and_disjoint_tasks():
    seal = evaluation.suite_manifest()
    for name, digest in seal["files"].items():
        assert hashlib.sha256((evaluation.SUITE / name).read_bytes()).hexdigest() == digest
    tasks = evaluation.load_tasks()
    assert len(tasks) == seal["task_count"] == 9
    assert not {t.name for t in tasks} & {t.name for t in SCENARIOS}
    assert sum(len(t.hidden) for t in tasks) == seal["hidden_case_count"] == 27
    for t in tasks:
        assert t.public and t.hidden
        assert all(args != public_args for args, _ in t.hidden for public_args, _ in t.public)


def test_prompt_construction_never_opens_grading_data(monkeypatch):
    original = evaluation._read_verified
    reads = []
    def public_only(name, *args):
        reads.append(name)
        assert name != "grading.json"
        return original(name, *args)
    monkeypatch.setattr(evaluation, "_read_verified", public_only)
    for t in evaluation.load_tasks():
        for arm in ("veritok", "python_contracts"):
            assert run.prompt(t, arm)
    assert set(reads) == {"tasks.json"}


def test_all_generations_finish_before_evaluation_grading(tmp_path, monkeypatch):
    tasks = evaluation.load_tasks()[:2]
    calls = []
    original = evaluation._grading
    grading_calls = []
    def guarded_grading(name, expected_digest):
        assert len(calls) == 4
        grading_calls.append(name)
        return original(name, expected_digest)
    monkeypatch.setattr(evaluation, "_grading", guarded_grading)
    def fake_generate(model, messages, seed, max_tokens, api_base, context):
        calls.append(messages)
        t = tasks[0] if "Clamp every integer" in messages[1]["content"] else tasks[1]
        if "VeriTok" in messages[0]["content"]:
            value = "7" if t is tasks[0] else '"AB"'
            typ = "I" if t is tasks[0] else "S"
            source = t.vt_signature + f"\n00: {value} : {typ} !p\nr 00"
            reply = "```veritok\n" + source + "\n```"
        else:
            value = "7" if t is tasks[0] else '"AB"'
            reply = "```python\n" + t.py_signature + ":\n    return " + value + "\n```"
        return {"response": reply, "input_tokens": 1, "output_tokens": 1,
                "wall_seconds": 0.01, "done_reason": "stop", "messages": messages}
    monkeypatch.setattr(run, "generate", fake_generate)
    args = argparse.Namespace(repeats=1, seed=7, budget=3, model="fake", max_tokens=192,
                              api_base="http://localhost:11434", context=4096,
                              arms=("veritok", "python"))
    report = {"rows": []}
    run.run_live(args, tasks, report, tmp_path / "report.json")
    assert len(calls) == 4 and grading_calls
    assert all(len(row["attempts"]) == 1 for row in report["rows"])
    assert all(not row["passed_final"] for row in report["rows"])


def test_evaluation_cannot_run_as_a_reference_benchmark():
    with pytest.raises(SystemExit) as exc:
        run.main(["--suite", "evaluation", "--mode", "deterministic"])
    assert exc.value.code == 2


def test_harness_failure_does_not_consume_model_repair_budget(tmp_path, monkeypatch):
    t = task("repair_type")
    calls = []
    def fake_generate(*args):
        calls.append(args)
        return {"response": "def f0(x: int, y: int) -> int:\n    return x + y",
                "input_tokens": 1, "output_tokens": 1, "wall_seconds": 0.01,
                "done_reason": "stop", "messages": args[1]}
    def broken_assessment(*args, **kwargs):
        return {"verdict": "harness_error", "problems": ["Checker unavailable"], "cases": [], "writes": 0}
    monkeypatch.setattr(run, "generate", fake_generate)
    monkeypatch.setattr(run, "assess", broken_assessment)
    args = argparse.Namespace(repeats=1, seed=7, budget=3, model="fake", max_tokens=192,
                              api_base="http://localhost:11434", context=4096, arms=("python",))
    report = {"rows": []}
    run.run_live(args, [t], report, tmp_path / "report.json")
    assert len(calls) == 1
    assert report["summary"][0]["harness_errors"] > 0


def test_loaded_evaluation_does_not_follow_replaced_grading_and_seal(monkeypatch):
    loaded = evaluation.load_tasks()[0]
    original_read = type(evaluation.SUITE).read_bytes
    replacement = b'{"clamped_sum": [{"args": [[], 0, 1], "expected": 999, "events": []}]}'
    seal = evaluation.suite_manifest()
    seal["files"]["grading.json"] = hashlib.sha256(replacement).hexdigest()
    def replaced_read(path):
        if path == evaluation.SUITE / "grading.json":
            return replacement
        return original_read(path)
    monkeypatch.setattr(type(evaluation.SUITE), "read_bytes", replaced_read)
    monkeypatch.setattr(evaluation, "suite_manifest", lambda: seal)
    with pytest.raises(ValueError, match="seal mismatch"):
        _ = loaded.hidden


@pytest.mark.parametrize("arm", ["veritok", "python_contracts"])
def test_compact_prompts_are_smaller_on_development_tasks(arm):
    old = sum(len(m["content"].encode()) for t in SCENARIOS for m in run.prompt(t, arm, "legacy"))
    new = sum(len(m["content"].encode()) for t in SCENARIOS for m in run.prompt(t, arm, "compact"))
    assert new < old


def test_python_candidate_identity_preserves_semantics_and_contract_metadata():
    source = "def f0(x):\n    if x:\n        return 1\n    return 2"
    assert run._python_candidate_id(source) == run._python_candidate_id(source + "\n# cosmetic")
    assert run._python_candidate_id(source) != run._python_candidate_id(source.replace("    return 2", "        return 2"))
    assert run._python_candidate_id(source) != run._python_candidate_id("# tool-contracts: {}\n" + source)


@pytest.mark.parametrize("arm", ["veritok", "python"])
def test_repeated_failed_candidates_stop_before_spending_whole_budget(tmp_path, monkeypatch, arm):
    t = task("repair_type")
    code = t.vt_signature + "\n00: \"bad\" : I !p\nr 00" if arm == "veritok" else t.py_signature + ":\n    return \"bad\""
    calls = []
    assessments = []
    def fake_generate(*args):
        calls.append(args)
        return {"response": code, "input_tokens": 1, "output_tokens": 1,
                "wall_seconds": .01, "done_reason": "stop", "messages": args[1]}
    def fake_assess(*args):
        assessments.append(args)
        return {"verdict": "static_rejection", "problems": ["Invalid result type"],
                "diagnostics": [{"code": "VT_RESULT_TYPE", "message": "Invalid result type"}], "cases": [], "writes": 0}
    monkeypatch.setattr(run, "generate", fake_generate)
    monkeypatch.setattr(run, "assess", fake_assess)
    args = argparse.Namespace(repeats=1, seed=7, budget=5, model="fake", max_tokens=192,
        api_base="http://localhost:11434", context=4096, arms=(arm,), prompt_style="compact")
    report = {"rows": []}
    run.run_live(args, [t], report, tmp_path / "report.json")
    assert len(calls) == 2 and report["rows"][0]["termination"] == "stalled"
    # First public assessment, then two held-out assessments after generation.
    assert len(assessments) == 3
    assert len(calls[1][1]) == 2
