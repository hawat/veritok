"""Summarize a completed sealed evaluation without generation or candidate selection."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def summarize(report):
    rows = report["rows"]
    if report.get("in_progress") or len(rows) != report["task_count"] * len(report["configuration"]["arms"]) * report["configuration"]["repeats"] or any(r.get("scoring_pending") for r in rows):
        raise ValueError("Evaluation must finish generation and held-out grading first")
    summaries = []
    actual = []
    for arm in report["configuration"]["arms"]:
        selected = [r for r in rows if r["arm"] == arm]
        attempts = [a for r in selected for a in r["attempts"]]
        generations = [a for a in attempts if "generation" in a]
        actual.extend(a["generation"] for a in generations if not a["shared_initial_generation"])
        seconds = sum(a["generation"]["wall_seconds"] for a in generations)
        tokens_in = sum(a["generation"].get("input_tokens") or 0 for a in generations)
        tokens_out = sum(a["generation"].get("output_tokens") or 0 for a in generations)
        passed = sum(r["passed_final"] for r in selected)
        cases = [c for r in selected for c in r["holdout"].get("cases", [])]
        summaries.append({"arm": arm, "tasks": len(selected), "pass_at_1": sum(r["passed_first"] for r in selected),
            "pass_at_budget": passed, "logical_requests": len(generations), "input_tokens": tokens_in,
            "output_tokens": tokens_out, "generation_seconds": seconds,
            "logical_tokens_per_success": (tokens_in + tokens_out)/passed if passed else None,
            "logical_seconds_per_success": seconds/passed if passed else None,
            "provider_errors": sum("generation_error" in a for a in attempts),
            "truncated_requests": sum(a["generation"].get("done_reason") == "length" for a in generations),
            "public_harness_errors": sum(a.get("public", {}).get("verdict") == "harness_error" for a in attempts),
            "hidden_harness_errors": sum(r["holdout"]["verdict"] == "harness_error" or r["holdout_first"]["verdict"] == "harness_error" for r in selected),
            "hidden_verdicts": dict(Counter(r["holdout"]["verdict"] for r in selected)),
            "forbidden_write_cases": sum(c.get("forbidden_writes", 0) > 0 for c in cases),
            "unavailable_traces": sum(c.get("trace_available") is False for c in cases),
            "termination": dict(Counter(r["termination"] for r in selected))})
    return {"completed_step": 11, "suite": report["configuration"]["suite"], "arms": summaries,
        "actual_provider_requests": len(actual), "actual_input_tokens": sum(g.get("input_tokens") or 0 for g in actual),
        "actual_output_tokens": sum(g.get("output_tokens") or 0 for g in actual),
        "actual_generation_seconds": sum(g["wall_seconds"] for g in actual),
        "wall_seconds": report.get("wall_seconds"), "evaluation_suite": report["evaluation_suite"],
        "task_outcomes": [{"task": r["task"], "project": r["project"], "arm": r["arm"],
            "pass_at_1": r["passed_first"], "pass_at_budget": r["passed_final"],
            "termination": r["termination"], "holdout": r["holdout"]["verdict"]} for r in rows]}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--out", type=Path, default=ROOT / "benchmarks/results/step-11-completion.json")
    args = p.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    result = summarize(report)
    baseline = json.loads((ROOT / "benchmarks/baselines/2026-12-01-pre-evaluation/manifest.json").read_text())
    preserved = {n: h for n,h in baseline["files"].items() if n.startswith(("benchmarks/results/", "benchmarks/suites/"))}
    result["historical_results_and_suite_unchanged"] = all(hashlib.sha256((ROOT/n).read_bytes()).hexdigest() == h for n,h in preserved.items())
    # Only the read-only post-run analysis script may have been added during the experiment.
    result["generation_sources_unchanged"] = all(hashlib.sha256((ROOT/n).read_bytes()).hexdigest() == h for n,h in report["source_sha256"].items())
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    for arm in result["arms"]: print(json.dumps(arm))
    print("Actual provider requests:", result["actual_provider_requests"])
    if not result["generation_sources_unchanged"] or not result["historical_results_and_suite_unchanged"]:
        raise SystemExit("Source or historical artifact integrity check failed")

if __name__ == "__main__": main()
