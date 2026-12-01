"""Development-only prompt measurements and optional local repair replay; no sealed evaluation."""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.engine import assess, policy_for
from benchmarks.run import digest_sources, generate, prompt, write_report
from benchmarks.scenarios import SCENARIOS, tools
from evals.run_eval import extract
from veritok import VeriTokInterpreter
from veritok_llm import GenerationRequest, ModelReply, generate_plan

ROOT = Path(__file__).resolve().parents[1]


def prompt_measurements():
    rows = []
    for task in SCENARIOS:
        for arm in ("veritok", "python_contracts"):
            old = prompt(task, arm, "legacy")
            new = prompt(task, arm, "compact")
            count = lambda messages: sum(len(m["content"].encode("utf-8")) for m in messages)
            rows.append({"task": task.name, "arm": arm, "legacy_utf8_bytes": count(old),
                         "compact_utf8_bytes": count(new), "reduction": 1 - count(new)/count(old),
                         "legacy_messages": old, "compact_messages": new})
    return rows


def live_repair(args, report, path):
    task = next(t for t in SCENARIOS if t.name == "normalize_names")
    historical = json.loads((ROOT / "benchmarks/results/live-pilot.json").read_text(encoding="utf-8"))
    row = next(r for r in historical["rows"] if r["task"] == task.name and r["arm"] == "veritok")
    bad_source = row["attempts"][0]["code"]
    baseline_messages = row["attempts"][1]["generation"]["messages"]
    report["live_configuration"] = {"model": args.model, "context": args.context, "seed": args.seed,
        "max_tokens": args.max_tokens, "repair_calls_per_arm": 1,
        "protocol": "One repair of the same historical DEVELOPMENT failure. Historical feedback versus current compact feedback; combined intervention, not an isolated prompt ablation."}
    with urllib.request.urlopen(args.api_base.rstrip("/") + "/api/tags", timeout=10) as response:
        report["available_models"] = json.load(response)
    results = []
    print("Generating historical repair replay", flush=True)
    generation = generate(args.model, baseline_messages, args.seed, args.max_tokens, args.api_base, args.context)
    baseline_source = extract(generation["response"], "veritok")
    results.append({"variant": "historical_repair", "generation": generation, "source": baseline_source})
    report["live_repairs"] = results
    write_report(path, report)
    print("Generating compact repair", flush=True)
    compiler = VeriTokInterpreter.guarded(tools([]).manifest, policy=policy_for(task))
    request = GenerationRequest(task.prompt, task.vt_signature, tools=(), public_examples=task.public)
    generations = []
    def model(messages):
        data = generate(args.model, messages, args.seed, args.max_tokens, args.api_base, args.context)
        generations.append(data)
        return ModelReply(data["response"], data.get("input_tokens"), data.get("output_tokens"), data["wall_seconds"])
    result = generate_plan(compiler, request, model, initial_source=bad_source, max_attempts=1)
    results.append({"variant": "compact_repair", "status": result.status, "generation": generations[0] if generations else None,
                    "source": result.source, "repair_result": result.to_dict()})
    # Score the development cases only AFTER both generations are complete.
    for entry in results:
        entry["assessment"] = assess("veritok", entry["source"], task, task.public + task.hidden) if entry["source"] else {"verdict": "no_code"}
    report["live_repairs"] = results
    write_report(path, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", default="qwen3.5:latest")
    parser.add_argument("--api-base", default="http://localhost:11434")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--max-tokens", type=int, default=192)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.context < 1 or args.max_tokens < 1: parser.error("Token and context limits must be positive")
    rows = prompt_measurements()
    report = {"scope": "development_only", "source_sha256": digest_sources(), "prompt_measurements": rows,
              "measurement_units": "UTF-8 bytes for offline prompts; token counts only when reported by a real provider"}
    path = ROOT / "benchmarks/results/steps-9-10-live.json" if args.live else ROOT / "benchmarks/results/steps-9-10-prompts.json"
    write_report(path, report)
    for arm in ("veritok", "python_contracts"):
        subset = [r for r in rows if r["arm"] == arm]
        old = sum(r["legacy_utf8_bytes"] for r in subset)
        new = sum(r["compact_utf8_bytes"] for r in subset)
        print(arm, "prompt bytes", old, "->", new, "reduction", round(100*(1-new/old),1), "%", flush=True)
    if args.live:
        live_repair(args, report, path)
    print(path, flush=True)


if __name__ == "__main__":
    main()
