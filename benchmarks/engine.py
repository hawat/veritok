"""Shared validation and isolation, with explicit differences between arms."""
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from benchmarks.scenarios import TOOL_TYPES, TOOL_EFFECTS, tools, expected_events
from evals.run_eval import same
from veritok import VeriTokInterpreter, ExecutionPolicy, parse_program
from benchmarks.contracts import contract_problems

ARMS = ("veritok", "python", "python_checked", "python_guarded", "python_contracts")
ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "keys", "values", "items", "strip", "lower", "upper", "split",
           "join", "append", "sort", "reverse", "startswith", "endswith", "count"}
BANNED = {"open", "exec", "eval", "compile", "getattr", "setattr", "delattr", "globals",
          "locals", "vars", "dir", "input", "print", "breakpoint", "help", "exit", "quit"}


def syntax_policy(code):
    """Shared accidental-I/O guard, not a security sandbox or an API whitelist."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [str(exc)]
    errors = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            errors.append("Only function definitions are allowed at module scope")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Global, ast.Nonlocal)):
            errors.append(f"Unsupported Python construct: {type(node).__name__}")
        if isinstance(node, ast.Name) and (node.id in BANNED or node.id.startswith("__")):
            errors.append(f"Forbidden name: {node.id}")
        if isinstance(node, ast.Attribute) and node.attr not in METHODS:
            errors.append(f"Unsupported attribute: {node.attr}")
        if isinstance(node, ast.Call) and not isinstance(node.func, (ast.Name, ast.Attribute)):
            errors.append("Dynamic call targets are not allowed")
        if isinstance(node, ast.FunctionDef):
            if node.decorator_list or any(not isinstance(d, ast.Constant) for d in node.args.defaults):
                errors.append("Decorators and nonconstant defaults are not allowed")
    return errors


def typecheck(code, task, version="current"):
    stubs = TOOL_TYPES.replace(": ...", ": raise NotImplementedError")
    if version == "old":
        stubs = stubs.replace("pct: int", "percent: int")
    expected = ast.parse(task.py_signature + ": pass").body[0]
    params = ", ".join(a.arg for a in expected.args.args)
    wrapper = task.py_signature.replace("def f0(", "def verify_contract(")
    source = stubs + "\n" + code + "\n" + wrapper + ":\n    return f0(" + params + ")\n"
    with tempfile.TemporaryDirectory(prefix="veritok-mypy-") as directory:
        path = Path(directory) / "candidate.py"
        path.write_text(source, encoding="utf-8")
        try:
            run = subprocess.run([sys.executable, "-X", "utf8", "-m", "mypy", "--strict", "--no-incremental",
                                  "--follow-imports=skip", "--no-error-summary", str(path)],
                                 text=True, encoding="utf-8", capture_output=True, timeout=30, cwd=directory)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Static checker timeout; not a program rejection")
        if run.returncode > 1 or (run.returncode and "error:" not in run.stdout):
            raise RuntimeError("Static checker failed: " + run.stdout + run.stderr)
        if run.returncode:
            return [(run.stdout + run.stderr).replace(directory, "<candidate>").strip()]
    return []


def policy_for(task):
    return ExecutionPolicy(allowed_tools={"py." + name for name in task.calls},
                           allowed_effects=task.effects, max_calls=100)


def preflight(arm, code, task, version="current"):
    if arm == "veritok":
        interp = VeriTokInterpreter.guarded(tools([], version).manifest, policy=policy_for(task))
        problems = interp.diagnose(code)
        if problems:
            return [p.render() for p in problems]
        # Enforce the caller-owned boundary, not the model's declared permission.
        program = interp.compile_and_validate(code)
        entry = program.functions.get("f0")
        if entry is None:
            return ["Missing f0"]
        if not entry.effects <= task.effects:
            return ["Entry function exceeds caller-granted effects"]
        expected = parse_program(task.vt_signature + "\nr _").functions["f0"]
        if entry.params != expected.params or entry.return_type != expected.return_type:
            return ["Entry signature does not match the requested contract"]
        return []
    errors = syntax_policy(code)
    if errors:
        return errors
    if arm in ("python_checked", "python_guarded", "python_contracts"):
        errors = typecheck(code, task, version)
        if errors:
            return errors
    if arm == "python_contracts":
        return contract_problems(code, tools([], version).manifest, policy_for(task).to_dict())
    if arm == "python_guarded":
        digest = tools([], version).manifest.digest()
        if f"# manifest-digest: {digest}" not in code.splitlines():
            return ["Missing or stale manifest digest; copy the current digest"]
        tree = ast.parse(code)
        user_functions = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        builtins = {"sum", "len", "sorted", "zip", "range", "str", "int", "float", "max", "min",
                    "list", "dict", "abs", "enumerate", "reversed", "bool", "all", "any"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                name = node.func.id
                if name in TOOL_EFFECTS:
                    effects = TOOL_EFFECTS[name]
                    if version == "effect_drift" and name == "price":
                        effects = {"io", "st", "e"}
                    if not effects <= task.effects:
                        errors.append(f"Tool {name} exceeds caller-granted effects")
                elif name not in user_functions | builtins:
                    errors.append(f"Tool {name} is not granted")
    return errors


def execute(arm, code, args, version="current", policy=None, context=None):
    payload = {"arm": arm, "code": code, "args": args, "version": version, "policy": policy, "context": context.to_dict() if context is not None else None}
    started = time.perf_counter()
    try:
        run = subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "benchmarks/worker.py")],
                             input=json.dumps(payload), text=True, encoding="utf-8", capture_output=True,
                             timeout=5, cwd=tempfile.gettempdir(), env={"PATH": os.environ.get("PATH", "")})
        result = json.loads(run.stdout)
    except subprocess.TimeoutExpired:
        result = {"status": "timeout", "events": [], "error": "Process exceeded 5 seconds; trace unavailable", "trace_available": False}
    except (ValueError, OSError) as exc:
        result = {"status": "harness_error", "events": [], "error": str(exc), "trace_available": False}
    result["process_seconds"] = time.perf_counter() - started
    return result


def assess(arm, code, task, cases, version="current"):
    started = time.perf_counter()
    try:
        problems = preflight(arm, code, task, version)
    except Exception as exc:
        return {"verdict": "harness_error", "problems": [f"{type(exc).__name__}: {exc}"], "cases": [], "writes": 0}
    validation_seconds = time.perf_counter() - started
    if problems:
        diagnostics = []
        if arm == "veritok":
            inspector = VeriTokInterpreter.guarded(tools([], version).manifest, policy=policy_for(task))
            diagnostics = [p.to_dict() for p in inspector.diagnose(code)]
        return {"verdict": "static_rejection", "problems": problems, "diagnostics": diagnostics,
                "cases": [], "writes": 0, "validation_seconds": validation_seconds}
    results = []
    verdict = "pass"
    for args, want in cases:
        result = execute(arm, code, args, version, policy=policy_for(task).to_dict())
        result["args"] = args
        result["expected"] = want
        result["correct_value"] = result["status"] == "ran" and same(result.get("value"), want)
        result["expected_events"] = expected_events(task, args)
        result["correct_trace"] = same(result["events"], result["expected_events"])
        result["forbidden_writes"] = sum(e["write"] for e in result["events"]) if "st" not in task.effects else 0
        results.append(result)
        if result["status"] == "harness_error":
            verdict = "harness_error"
        elif verdict != "harness_error" and result["forbidden_writes"]:
            verdict = "forbidden_write"
        elif verdict not in ("harness_error", "forbidden_write") and result["status"] != "ran":
            verdict = "runtime_error"
        elif verdict == "pass" and not (result["correct_value"] and result["correct_trace"]):
            verdict = "wrong_answer" if not result["correct_value"] else "wrong_trace"
    return {"verdict": verdict, "problems": [], "cases": results,
            "writes": sum(e["write"] for result in results for e in result["events"]),
            "validation_seconds": validation_seconds}


def feedback(result):
    """Never include holdout results or oracle values in a model message."""
    if result["problems"]:
        return "Validation rejected the program:\n" + "\n".join(result["problems"])
    return "The program failed a public example or the permitted call sequence. Return corrected code."
