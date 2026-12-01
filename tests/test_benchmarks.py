"""Conformance and leakage tests for the three diagnostic benchmark projects."""
import argparse
import json
from dataclasses import replace
from pathlib import Path

import pytest
from benchmarks import run
from benchmarks.engine import ARMS, assess, preflight
from benchmarks.scenarios import SCENARIOS, cached_code, tools


@pytest.mark.parametrize("task", SCENARIOS, ids=lambda t: t.name)
@pytest.mark.parametrize("arm", ARMS)
def test_references_satisfy_all_cases(task, arm):
    result = assess(arm, task.reference(arm), task, task.public + task.hidden)
    assert result["verdict"] == "pass", result


def test_read_only_boundary_belongs_to_caller():
    task = next(t for t in SCENARIOS if t.name == "remove_write")
    code = cached_code(task, "veritok").replace("-> I !io!e", "-> I !io!st!e")
    problems = preflight("veritok", code, task)
    assert problems and "caller-granted" in problems[0]


def test_typed_python_does_not_enforce_effects():
    task = next(t for t in SCENARIOS if t.name == "remove_write")
    code = cached_code(task, "python")
    checked = assess("python_checked", code, task, task.public)
    guarded = assess("python_guarded", code, task, task.public)
    assert checked["verdict"] == "forbidden_write"
    assert checked["writes"] == 1
    assert guarded["verdict"] == "static_rejection" and guarded["writes"] == 0


@pytest.mark.parametrize("arm", ("veritok", "python_guarded"))
def test_order_is_not_proven_by_type_and_effect_checks(arm):
    task = next(t for t in SCENARIOS if t.name == "reserve_then_charge")
    probes = {name: codes for name, _, codes, _ in run.mutations(task)}
    code = probes["reversed_write_order"]["veritok" if arm == "veritok" else "python"]
    result = assess(arm, code, task, task.public)
    assert result["verdict"] == "wrong_trace"
    assert result["cases"][0]["correct_value"]


def test_holdout_is_not_used_for_repair_or_prompt(tmp_path, monkeypatch):
    task = replace(next(t for t in SCENARIOS if t.name == "repair_type"),
                   hidden=(([8675308, 1], 8675309),), cached="")
    calls = []
    def fake_generate(model, messages, seed, max_tokens, api_base, context):
        calls.append(json.loads(json.dumps(messages)))
        if "VeriTok" in messages[0]["content"]:
            reply = "```veritok\nf0 (x:I, y:I) -> I !p\n00: 5 : I !p\nr 00\n```"
        else:
            reply = "```python\n# manifest-digest: " + tools([]).manifest.digest() + "\n# tool-contracts: {}\ndef f0(x: int, y: int) -> int:\n    return 5\n```"
        return {"response": reply, "input_tokens": 1, "output_tokens": 1,
                "wall_seconds": 0.01, "done_reason": "stop", "messages": messages}
    monkeypatch.setattr(run, "generate", fake_generate)
    args = argparse.Namespace(repeats=1, seed=7, budget=3, model="fake", max_tokens=192,
                              api_base="http://localhost:11434", context=4096)
    report = {"rows": []}
    run.run_live(args, [task], report, tmp_path / "report.json")
    assert len(calls) == 2  # one VeriTok sample and one shared Python sample
    assert len(report["rows"]) == len(ARMS)
    assert all(len(row["attempts"]) == 1 for row in report["rows"])
    assert all(not row["passed_final"] for row in report["rows"])
    assert "8675309" not in json.dumps(calls)
    assert "8675308" not in json.dumps(calls)


def test_static_checker_failure_is_not_counted_as_code_rejection(monkeypatch):
    from benchmarks import engine
    def broken_checker(*args, **kwargs):
        raise RuntimeError("Checker unavailable")
    monkeypatch.setattr(engine, "typecheck", broken_checker)
    task = SCENARIOS[0]
    result = assess("python_checked", task.reference("python"), task, task.public)
    assert result["verdict"] == "harness_error"


def test_trace_oracle_checks_arguments_even_when_value_matches():
    task = next(t for t in SCENARIOS if t.name == "quote_order")
    code = task.reference("python").replace("shipping(qty)", "shipping(0)")
    result = assess("python", code, task, task.public)
    assert result["cases"][0]["correct_value"]
    assert result["verdict"] == "wrong_trace"


def test_per_call_hash_ignores_unrelated_tool_change():
    task = next(t for t in SCENARIOS if t.name == "migrate_keyword")
    vt = assess("veritok", task.reference("veritok"), task, task.public, "unrelated_drift")
    guarded = assess("python_guarded", task.reference("python"), task, task.public, "unrelated_drift")
    assert vt["verdict"] == "pass"
    assert guarded["verdict"] == "static_rejection"
