"""Run three independent benchmark projects. No paid endpoints are used."""
import argparse
import ast
import hashlib
import importlib.metadata
import json
import platform
import random
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.engine import ARMS, ROOT, assess, feedback, policy_for
from benchmarks.scenarios import SCENARIOS, TOOL_TYPES, cached_code, tools
from evals.run_eval import VERITOK_SYSTEM, PYTHON_SYSTEM, extract
from benchmarks.contracts import contract_digest, lock_comment
from veritok_llm import (CandidateTracker, GenerationRequest, RepairOutputError,
                         build_prompt, compact_diagnostics, parse_candidate, repair_messages)


def digest_sources():
    paths = [ROOT / "veritok.py", ROOT / "veritok_llm.py", ROOT / "evals/run_eval.py",
             ROOT / "benchmarks/requirements.txt", *sorted((ROOT / "benchmarks").glob("*.py"))]
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def metadata(args):
    return {"created_at": datetime.now(timezone.utc).isoformat(), "mode": args.mode,
            "configuration": vars(args), "python": sys.version, "platform": platform.platform(),
            "source_sha256": digest_sources(), "execution_protocol": "v04-compact-repair-v1",
            "tool_versions": {name: importlib.metadata.version(name) for name in ("mypy", "pytest")},
            "rows": []}


def mutations(task):
    vt = task.reference("veritok")
    py = task.reference("python")
    # Semantically wrong code that still has the correct declared type.
    literal = json.dumps(task.public[0][1], ensure_ascii=False)
    vt_literal = literal.replace("true", "T").replace("false", "F")
    ret_type = task.vt_signature.split(" -> ")[1].split()[0]
    yield "constant_public_answer", "current", {
        "veritok": task.vt_signature + f"\n00: {vt_literal} : {ret_type} !p\nr 00",
        "python": "\n".join(py.splitlines()[:2]) + "\n" + task.py_signature + ":\n    return " + repr(task.public[0][1])}, "semantic"
    # Wrong output type, caught statically where supported.
    wrong_literal = '1' if ret_type == 'S' else '"bad"'
    wrong_type = 'I' if ret_type == 'S' else 'S'
    yield "wrong_return_type", "current", {
        "veritok": task.vt_signature + f'\n00: {wrong_literal} : {wrong_type} !p\nr 00',
        "python": task.py_signature + ':\n    return ' + wrong_literal}, "type"
    if task.project == "02_workflows":
        # A bad call after a stateful effect tests whole-program preflight.
        first = task.vt_signature.replace("!io!e", "!io!st!e")
        if "!st" not in first:
            first = task.vt_signature
        sku = "sku"
        yield "write_before_unknown_call", "current", {
            "veritok": first + f"\n00: {tools([]).ref('reserve')} {sku} 1 : S !io!st!e\n01: @py.nonexistent#0000 1 : I !p\nr 01",
            "python": "\n".join(py.splitlines()[:2]) + "\n" + task.py_signature + ':\n    reserve(sku, 1)\n    return nonexistent(1)'}, "api_and_effect"
    if task.cached:
        yield "cached_broken_program", "current", {"veritok": cached_code(task, "veritok"),
              "python": cached_code(task, "python")}, task.cached
    if task.name == "migrate_keyword":
        old = tools([], "old")
        current = tools([])
        yield "stale_signature_token", "current", {
            "veritok": vt.replace(current.ref("discount"), old.ref("discount")),
            "python": py.replace(current.manifest.digest(), old.manifest.digest()).replace(
                contract_digest(current.manifest.get("py", "discount")),
                contract_digest(old.manifest.get("py", "discount")))}, "stale_contract"
    if task.name == "migrate_keyword":
        yield "unrelated_tool_changed", "unrelated_drift", {"veritok": vt, "python": py}, "unrelated_change"
    if task.name == "remove_write":
        yield "changed_effect_contract", "effect_drift", {"veritok": vt, "python": py}, "stale_contract"
    if task.name == "reserve_then_charge":
        bridge = tools([])
        yield "reversed_write_order", "current", {
            "veritok": task.vt_signature + f'\n00: {bridge.ref("charge")} total : S !io!st!e\n01: {bridge.ref("reserve")} sku qty : S !io!st!e\n02: jn [01, 00] "|" : S !p\nr 02',
            "python": "\n".join(py.splitlines()[:2]) + "\n" + task.py_signature + ':\n    payment = charge(total)\n    reservation = reserve(sku, qty)\n    return reservation + "|" + payment'}, "business_order"


def run_deterministic(args, tasks, report, path):
    for task in tasks:
        probes = [("reference", "current", {"veritok": task.reference("veritok"),
                   "python": task.reference("python")}, "positive"), *mutations(task)]
        for name, version, candidates, category in probes:
            for arm in getattr(args, "arms", ARMS):
                code = candidates["veritok" if arm == "veritok" else "python"]
                result = assess(arm, code, task, task.public + task.hidden, version)
                report["rows"].append({"project": task.project, "task": task.name, "probe": name,
                                       "category": category, "manifest_version": version, "arm": arm, "code": code, "result": result})
                print(f"{task.project}/{task.name}/{name} {arm}: {result['verdict']}", flush=True)
                write_report(path, report)
    report["summary"] = summarise(report["rows"], "deterministic")


def generate(model, messages, seed, max_tokens, api_base="http://localhost:11434", context=4096):
    payload = {"model": model, "messages": messages, "stream": False, "think": False,
               "options": {"temperature": 0, "seed": seed, "num_predict": max_tokens, "num_ctx": context}}
    request = urllib.request.Request(api_base.rstrip("/") + "/api/chat", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=600) as response:
        data = json.load(response)
    return {"response": data.get("message", {}).get("content", ""),
            "input_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count"),
            "wall_seconds": time.perf_counter() - started, "done_reason": data.get("done_reason"),
            "thinking": data.get("message", {}).get("thinking"),
            "load_duration_ns": data.get("load_duration"), "eval_duration_ns": data.get("eval_duration"),
            "request_options": payload["options"], "messages": [dict(m) for m in messages]}


def legacy_prompt(task, arm):
    bridge = tools([])
    if arm == "veritok":
        system = VERITOK_SYSTEM.replace("All tasks here are pure, so use !p everywhere.",
                                        "Use the exact effects from the requested signature.")
        system += "\nEXTERNAL CALLS: copy @py.name#hash from the manifest. These tools return raw typed values, not Res.\n"
        system += bridge.manifest.describe()
        signature = task.vt_signature
    else:
        system = PYTHON_SYSTEM + "\nAvailable host tools (already defined, do not implement them):\n" + TOOL_TYPES
        system += f"\nPut this exact comment on its own line inside the Python code block: # manifest-digest: {bridge.manifest.digest()}\n"
        system += "\nAlso copy this per-used-tool dependency lock on its own line inside the Python block:\n" + lock_comment(bridge.manifest, task.calls) + "\n"
        system += "Tool effects: price/shipping read; discount pure; reserve/charge write. No imports."
        signature = task.py_signature
    user = f"Task: {task.prompt}\nRequired signature: {signature}\nPublic examples: {json.dumps(task.public, ensure_ascii=False)}"
    cached = cached_code(task, "veritok" if arm == "veritok" else "python")
    if cached:
        user += "\nCached code to repair:\n" + cached
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def prompt_bundle(task):
    request = GenerationRequest(task.prompt, task.vt_signature,
        tools=tuple("py." + name for name in sorted(set(task.calls))), public_examples=task.public)
    return build_prompt(request, tools([]).manifest, policy_for(task))


def prompt(task, arm, style="compact", comparison_arms=ARMS):
    if style == "legacy":
        return legacy_prompt(task, arm)
    if style != "compact":
        raise ValueError("Unknown prompt style")
    bridge = tools([])
    if arm == "veritok":
        messages = prompt_bundle(task).messages()
    else:
        system = ("Write exactly one Python function with the requested signature. Return only a ```python block. "
                  "Host tools are already defined; do not implement them. No imports, printing, file/network access. "
                  "Use // for integer division, / for float; preserve return types and task-specified empty/missing-key behavior.\n")
        stubs = [line for line in TOOL_TYPES.splitlines() if any(line.startswith("def " + name + "(") for name in set(task.calls))]
        system += "Available host tools:\n" + ("\n".join(stubs) or "(none)")
        if "python_guarded" in comparison_arms:
            system += "\nCopy this exact comment inside the block: # manifest-digest: " + bridge.manifest.digest()
        if "python_contracts" in comparison_arms:
            system += "\nCopy this dependency comment inside the block: " + lock_comment(bridge.manifest, task.calls)
        user = f"Task: {task.prompt}\nRequired signature: {task.py_signature}\nPublic examples: {json.dumps(task.public, ensure_ascii=False)}"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    cached = cached_code(task, "veritok" if arm == "veritok" else "python")
    if cached:
        messages[1]["content"] += "\nCached code to repair:\n" + cached
    return messages


def _python_candidate_id(source):
    # Python indentation remains semantic. Preserve the comments used as contracts.
    metadata = [line.strip() for line in source.splitlines() if line.strip().startswith(("# manifest-digest:", "# tool-contracts:"))]
    try:
        body = ast.dump(ast.parse(source), include_attributes=False)
    except SyntaxError:
        body = source.strip()
    return hashlib.sha256(json.dumps([metadata, body]).encode()).hexdigest()


def _repair_diagnostics(public, arm):
    if public.get("diagnostics"):
        return compact_diagnostics(public["diagnostics"])
    if public.get("problems"):
        return [{"code": "VT_VALIDATION" if arm == "veritok" else "PY_VALIDATION", "message": str(p)[:1500]}
                for p in public["problems"][:8]]
    return [{"code": "PUBLIC_EXAMPLE_FAILED", "message": "The candidate failed a public example or its permitted call trace. Correct the program from the task and public examples."}]


def run_live(args, tasks, report, path):
    initial = {}
    arms = getattr(args, "arms", ARMS)
    style = getattr(args, "prompt_style", "compact")
    jobs = [(task, arm, repeat) for task in tasks for repeat in range(args.repeats) for arm in arms]
    random.Random(args.seed).shuffle(jobs)
    for task, arm, repeat in jobs:
        base_messages = prompt(task, arm, style, arms)
        messages = [dict(m) for m in base_messages]
        attempts = []
        code = cached_code(task, "veritok" if arm == "veritok" else "python")
        tracker = CandidateTracker()
        python_candidates = set()
        invalid_outputs = set()
        termination = "budget_exhausted"
        key = (task.name, "veritok" if arm == "veritok" else "python", repeat)
        for attempt in range(1, args.budget + 1):
            shared = attempt == 1 and key in initial
            print(f"GENERATING {task.name} {arm} repeat={repeat} attempt={attempt} shared={shared}", flush=True)
            if shared:
                generation = dict(initial[key])
            else:
                try:
                    generation = generate(args.model, messages, args.seed + repeat, args.max_tokens, args.api_base, args.context)
                except Exception as exc:
                    attempts.append({"attempt": attempt, "generation_error": f"{type(exc).__name__}: {exc}"})
                    termination = "model_error"
                    break
                if attempt == 1: initial[key] = dict(generation)
            response_mode = "full"
            output_error = None
            try:
                if arm == "veritok":
                    candidate, response_mode = parse_candidate(generation["response"], code)
                else:
                    candidate = extract(generation["response"], "python")
                    if not candidate: raise RepairOutputError("Return one fenced Python function")
            except RepairOutputError as exc:
                candidate = ""
                output_error = {"code": exc.code, "message": str(exc)}
            fresh = True
            if candidate:
                if arm == "veritok":
                    fresh = tracker.observe(candidate)
                else:
                    identity = _python_candidate_id(candidate)
                    fresh = identity not in python_candidates
                    python_candidates.add(identity)
                code = candidate
            elif generation["response"].strip() in invalid_outputs:
                fresh = False
            else:
                invalid_outputs.add(generation["response"].strip())
            if not fresh:
                public = {"verdict": "stalled", "problems": ["Repeated failed candidate or output"],
                          "diagnostics": [{"code": "VT_REPEATED_CANDIDATE", "message": "No candidate progress"}], "cases": [], "writes": 0}
            elif output_error is not None:
                public = {"verdict": "no_code", "problems": [output_error["message"]], "diagnostics": [output_error], "cases": [], "writes": 0}
            else:
                public = assess(arm, code, task, task.public)
            attempts.append({"attempt": attempt, "shared_initial_generation": shared,
                "generation": generation, "code": code if candidate else "", "public": public,
                "response_mode": response_mode if candidate else "invalid",
                "request_utf8_bytes": sum(len(m["content"].encode("utf-8")) for m in messages)})
            print(f"PUBLIC {task.name} {arm}: {public['verdict']}", flush=True)
            report["in_progress"] = {"project": task.project, "task": task.name, "arm": arm, "repeat": repeat, "attempts": attempts}
            write_report(path, report)
            if public["verdict"] in ("pass", "harness_error", "stalled"):
                termination = public["verdict"]
                break
            if style == "compact":
                diagnostics = _repair_diagnostics(public, arm)
                if arm == "veritok":
                    messages, _ = repair_messages(prompt_bundle(task), code, diagnostics,
                                                  mode=getattr(args, "repair_mode", "auto"))
                else:
                    messages = [dict(base_messages[0]), {"role": "user", "content": base_messages[1]["content"] +
                        "\nCurrent candidate:\n" + code + "\nDiagnostics:\n" + json.dumps(diagnostics, separators=(",", ":")) +
                        "\nReturn only the complete corrected Python function."}]
            else:
                messages.append({"role": "assistant", "content": generation["response"]})
                messages.append({"role": "user", "content": feedback(public) + "\nReturn only corrected code."})
        report["rows"].append({"project": task.project, "task": task.name, "arm": arm,
            "repeat": repeat, "attempts": attempts, "termination": termination, "scoring_pending": True})
        report.pop("in_progress", None)
        write_report(path, report)
    # Finish every generation/repair before opening any held-out evaluation data.
    tasks_by_name = {task.name: task for task in tasks}
    for row in report["rows"]:
        task = tasks_by_name[row["task"]]
        attempts = row["attempts"]
        first = attempts[0] if attempts else {}
        last = attempts[-1] if attempts else {}
        first_code = first.get("code", "")
        code = last.get("code", "")
        first_hidden = assess(row["arm"], first_code, task, task.hidden) if first_code else {"verdict": "no_code"}
        hidden = assess(row["arm"], code, task, task.hidden) if code else {"verdict": "no_code"}
        row.update(holdout_first=first_hidden, holdout=hidden,
                   passed_first=first.get("public", {}).get("verdict") == "pass" and first_hidden["verdict"] == "pass",
                   passed_final=last.get("public", {}).get("verdict") == "pass" and hidden["verdict"] == "pass")
        row.pop("scoring_pending", None)
        write_report(path, report)
    report["summary"] = summarise(report["rows"], "live")


def summarise(rows, mode):
    summary = []
    for project in sorted({row["project"] for row in rows}):
        for arm in ARMS:
            selected = [r for r in rows if r["project"] == project and r["arm"] == arm]
            if not selected:
                continue
            if mode == "deterministic":
                positive = [r for r in selected if r["category"] == "positive"]
                negative = [r for r in selected if r["category"] != "positive"]
                summary.append({"project": project, "arm": arm, "reference_pass": sum(r["result"]["verdict"] == "pass" for r in positive),
                    "reference_total": len(positive), "negative_total": len(negative),
                    "rejected_statically": sum(r["result"]["verdict"] == "static_rejection" for r in negative),
                    "harness_errors": sum(r["result"]["verdict"] == "harness_error" for r in selected),
                    "unrelated_change_rejections": sum(r["category"] == "unrelated_change" and r["result"]["verdict"] == "static_rejection" for r in negative),
                    "accepted_stale_contracts": sum(r["category"] == "stale_contract" and r["result"]["verdict"] == "pass" for r in negative),
                    "forbidden_write_cases": sum(c.get("forbidden_writes", 0) > 0 for r in negative for c in r["result"]["cases"]),
                    "unavailable_traces": sum(c.get("trace_available") is False for r in selected for c in r["result"]["cases"]),
                    "verdicts": dict(Counter(r["result"]["verdict"] for r in selected))})
            else:
                generations = [a for r in selected for a in r["attempts"] if "generation" in a]
                summary.append({"project": project, "arm": arm, "runs": len(selected),
                    "pass_at_1": sum(r["passed_first"] for r in selected), "pass_at_budget": sum(r["passed_final"] for r in selected),
                    "logical_generation_count": len(generations),
                    "replayed_generations": sum(a["shared_initial_generation"] for a in generations),
                    "input_tokens": sum(a["generation"].get("input_tokens") or 0 for a in generations),
                    "output_tokens": sum(a["generation"].get("output_tokens") or 0 for a in generations),
                    "generation_seconds": sum(a["generation"]["wall_seconds"] for a in generations),
                    "generation_errors": sum("generation_error" in a for r in selected for a in r["attempts"]),
                    "harness_errors": sum(a.get("public", {}).get("verdict") == "harness_error" for r in selected for a in r["attempts"]) + sum(r["holdout"]["verdict"] == "harness_error" for r in selected),
                    "stalled_runs": sum(r.get("termination") == "stalled" for r in selected),
                    "request_utf8_bytes": sum(a.get("request_utf8_bytes", 0) for a in generations),
                    "patch_responses": sum(a.get("response_mode") == "patch" for a in generations),
                    "truncated_generations": sum(a["generation"].get("done_reason") == "length" for a in generations),
                    "holdout_verdicts": dict(Counter(r["holdout"]["verdict"] for r in selected))})
    return summary


def render_markdown(report):
    lines = ["# VeriTok benchmark results", "", f"Mode: {report['mode']}. Generated: {report['created_at']}.", "",
             "Deterministic mutations measure mechanisms; live generations measure this specific model and task sample.",
             "These are small diagnostic projects, not a population estimate or proof of market demand.", ""]
    for row in report.get("summary", []):
        lines.append("- " + json.dumps(row, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("deterministic", "live"), default="deterministic")
    parser.add_argument("--suite", choices=("development", "evaluation"), default="development")
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--prompt-style", choices=("compact", "legacy"), default="compact")
    parser.add_argument("--repair-mode", choices=("auto", "full", "patch"), default="auto")
    parser.add_argument("--project", choices=("all", "01_data", "02_workflows", "03_contracts"), default="all")
    parser.add_argument("--tasks", default="")
    parser.add_argument("--model", default="qwen3.5:latest")
    parser.add_argument("--api-base", default="http://localhost:11434")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--budget", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    if min(args.repeats, args.budget, args.max_tokens, args.context) < 1:
        parser.error("repeats, budget, max-tokens and context must be positive")
    args.arms = tuple(args.arms.split(","))
    if not args.arms or len(set(args.arms)) != len(args.arms) or any(arm not in ARMS for arm in args.arms):
        parser.error("--arms must contain distinct supported comparison arms")
    if args.suite == "evaluation":
        if args.mode != "live":
            parser.error("Sealed evaluation has no reference solutions; use --mode live")
        from benchmarks.evaluation import load_tasks
        available = load_tasks()
    else:
        available = SCENARIOS
    tasks = [t for t in available if args.project in ("all", t.project)]
    if args.tasks:
        wanted = set(args.tasks.split(","))
        tasks = [t for t in tasks if t.name in wanted]
        if wanted != {t.name for t in tasks}:
            parser.error("Unknown task or task outside selected project")
    path = Path(args.out) if args.out else ROOT / "benchmarks/results" / f"v04-{args.suite}-{args.mode}.json"
    report = metadata(args)
    report["task_count"] = len(tasks)
    report["scoring_protocol"] = "All generation and public-example repair finish before held-out grading begins"
    if args.suite == "evaluation":
        from benchmarks.evaluation import suite_manifest
        report["evaluation_suite"] = suite_manifest()
    if args.mode == "live":
        try:
            with urllib.request.urlopen(args.api_base.rstrip("/") + "/api/tags", timeout=10) as response:
                report["available_models"] = json.load(response)
        except Exception as exc:
            parser.error(f"Local Ollama unavailable: {exc}")
    started = time.perf_counter()
    runner = run_live if args.mode == "live" else run_deterministic
    runner(args, tasks, report, path)
    report["wall_seconds"] = time.perf_counter() - started
    write_report(path, report)
    path.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(f"Report: {path}", flush=True)
    return 1 if any(s.get("harness_errors", 0) or s.get("generation_errors", 0) or
                         s.get("reference_pass", 0) != s.get("reference_total", 0)
                         for s in report["summary"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
