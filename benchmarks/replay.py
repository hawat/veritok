"""Rescore archived live candidates without generating or repairing new code."""
import argparse
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.engine import assess
from benchmarks.run import digest_sources, render_markdown, summarise, write_report
from benchmarks.scenarios import SCENARIOS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.input.read_text(encoding="utf-8"))
    if report.get("in_progress") or "summary" not in report:
        parser.error("The live run must be complete before replay")
    report["original_mode"] = report["mode"]
    report["mode"] = "live_replay"
    report["replay_of"] = str(args.input)
    report["evaluation_source_sha256"] = digest_sources()
    report["replay_protocol"] = "Rescore first and selected candidates; no new generation, repair or holdout-based reselection. Original attempts and feedback retained."
    if report.get("configuration", {}).get("suite") == "evaluation":
        from benchmarks.evaluation import load_tasks
        tasks = {t.name: t for t in load_tasks()}
    else:
        tasks = {t.name: t for t in SCENARIOS}
    for row in report["rows"]:
        task = tasks[row["task"]]
        attempts = row["attempts"]
        first_code = attempts[0].get("code", "") if attempts else ""
        code = attempts[-1].get("code", "") if attempts else ""
        def score(source, cases):
            return assess(row["arm"], source, task, cases) if source else {"verdict": "no_code"}
        row["rescored_public_first"] = score(first_code, task.public)
        row["rescored_public_final"] = score(code, task.public)
        row["holdout_first"] = score(first_code, task.hidden)
        row["holdout"] = score(code, task.hidden)
        row["passed_first"] = row["rescored_public_first"]["verdict"] == row["holdout_first"]["verdict"] == "pass"
        row["passed_final"] = row["rescored_public_final"]["verdict"] == row["holdout"]["verdict"] == "pass"
        print(row["task"], row["arm"], row["passed_final"], flush=True)
    report["summary"] = summarise(report["rows"], "live")
    write_report(args.out, report)
    args.out.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")


if __name__ == "__main__":
    main()
