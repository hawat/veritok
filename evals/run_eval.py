# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Piotr Kostrzewa
"""Does an LLM write more correct code in VeriTok than in Python?

Two arms, same tasks, same model, same repair budget, temperature 0:

  veritok  generate -> diagnose() -> repair -> run in the VM -> compare
  python   generate -> run in a subprocess -> repair -> compare

This baseline uses no Python static checker. It measures the complete
VeriTok validation loop against execution-only Python, not against Python
with static analysis. The Python arm therefore gets the
feedback a developer would get -- the traceback from calling the function on
the first test case's arguments -- and never sees the expected value.

What is reported per arm:

  pass@1            correct on the first generation, no repair
  pass@k            correct within the repair budget
  attempts          mean generations needed by the runs that succeeded
  wrong_answer      ran to completion and produced the wrong value
  error             failed with an error instead of a wrong value
  caught_statically VeriTok only: rejected before execution

`wrong_answer` versus `error` is the number that matters. A wrong answer is a
bug that reaches production; an error is a bug that stops.

Usage:
    python3 evals/run_eval.py --model qwen3.5:latest
    python3 evals/run_eval.py --model qwen3.5:latest --tasks sum_positive,qty_total
    python3 evals/run_eval.py --model gpt-4o --api-base https://api.openai.com/v1 \
        --api-key-env OPENAI_API_KEY
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tasks import TASKS, Task  # noqa: E402

from veritok import VeriTokError, VeriTokInterpreter, __version__  # noqa: E402

VERITOK_SYSTEM = """You write programs exclusively in VeriTok (flat SSA IR, no indentation, no braces).

FORMAT:
f<id> (<param>:<Type>, ...) -> <ReturnType> <Effects>
00: <opcode> <args...> : <Type> <Effects>
01: <opcode> <args...> : <Type> <Effects>
r <register>

RULES:
1. Line labels start at 00 and increment by one, always with a leading zero: 00, 01, ... 09, 010, 011. The result of line 00 is register 00.
2. Zero-padded tokens (00, 01, 010) are ALWAYS registers. Unpadded numbers (0, 1, 2, 10, 42) are ALWAYS integer literals. Never reference a register before it is defined.
3. Every instruction ends with `: <Type> <Effects>`. The function ends with `r <register>` (or `r _` for void).
4. TYPES: I (int), F (float), S (str), B (bool: T/F), V (void: _), [T] (list), {K:V} (dict), Obj (any), T? (optional, ~ is none), Res (Ok/Err), Res[T].
   I does not become F implicitly: use `tf <reg>` to convert.
5. EFFECTS: !p pure, !e error, !io I/O, !st state. Combine as !io!e. A !p function may contain only !p instructions. All tasks here are pure, so use !p everywhere.
6. OPCODES, all prefix:
   - arithmetic: + - * / %   ( `/` on two I gives F unless the line declares `: I`, which makes it floor division )
   - compare: = != < > <= >=   logic: & | and `! b`   (`&` and `|` need B operands and short-circuit)
   - collections: `mp col (x:T -> expr)` map, `fl col (x:T -> bool)` filter, `gt col key_or_index` get
   - library: `ln` length, `sm` sum, `mn`/`mx` min/max, `srt col` sort (or `srt col (x:T -> key)`), `rv` reverse,
     `rd col init (acc:A, x:T -> expr)` fold, `rng n` or `rng a b` range, `has col key` membership,
     `kz d`/`vz d` dict keys/values, `sp s sep` split, `jn parts sep` join, `up`/`lo`/`tr` case and trim,
     `sub s from to` substring, `ts v` to string, `tf v` to float, `ti v` to int
   - control: `? cond a b` conditional, `?df opt default` optional fallback, `?ok res` unwrap
   - `gt` on a missing dict key raises unless the line declares an optional type `T?`, which yields `~`
7. There is no loop and no zip. Pair two lists by index with `rng` + `gt`. Accumulate with `rd`.
8. Output ONLY the program inside one ```veritok code block. No prose, no explanation.

EXAMPLE
Task: return the count of numbers in nums above lo, as a string prefixed with "n=".
```veritok
f0 (nums:[I], lo:I) -> S !p
00: fl nums (x:I -> > x lo) : [I] !p
01: ln 00 : I !p
02: + "n=" (ts 01) : S !p
r 02
```
"""

PYTHON_SYSTEM = """You write a single Python function.

FORMAT:
- Exactly one top-level function, named f0, with the signature given in the task.
- Standard library only, and no imports at all unless the task needs one.
- No printing, no input, no file or network access. Return the value.

RULES:
1. Use the exact signature given in the task, including the type annotations.
2. Integer division is `//`, float division is `/`. Be careful which one the task wants.
3. Handle the empty-input case: an empty list or dict must not raise.
4. A missing dict key must not raise; use `.get()` with a default where the task asks for one.
5. Return exactly the type in the signature: `int` is not `float`, and `2.0 != 2` for a caller comparing types.
6. Output ONLY the function inside one ```python code block. No prose, no explanation, no tests.

EXAMPLE
Task: return the count of numbers in nums above lo, as a string prefixed with "n=".
```python
def f0(nums: list[int], lo: int) -> str:
    return "n=" + str(len([x for x in nums if x > lo]))
```
"""

PY_RUNNER = r"""
import json, sys
src = json.loads(sys.stdin.read())
ns = {}
try:
    exec(src["code"], ns)
except Exception as exc:
    print(json.dumps({"status": "error", "error": f"{type(exc).__name__}: {exc}"}))
    raise SystemExit(0)
fn = ns.get("f0")
if not callable(fn):
    print(json.dumps({"status": "error", "error": "no callable named f0 was defined"}))
    raise SystemExit(0)
out = []
for args in src["calls"]:
    try:
        value = fn(*args)
        out.append({"ok": True, "value": value})
    except Exception as exc:
        out.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
print(json.dumps({"status": "ran", "results": out}, default=repr))
"""


# ---------------------------------------------------------------------------
# Model backends
# ---------------------------------------------------------------------------


class Backend:
    """Minimal chat interface over either ollama or an OpenAI-compatible API."""

    def __init__(
        self,
        model: str,
        api_base: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 1800.0,
        num_predict: int = 600,
    ) -> None:
        self.model = model
        self.api_base = api_base
        self.api_key = os.environ.get(api_key_env) if api_key_env else None
        self.timeout = timeout
        self.num_predict = num_predict
        self.calls = 0
        self.generated_tokens = 0
        self.seconds = 0.0
        self.history: list[dict[str, Any]] = []

    def chat(self, system: str, messages: list[dict[str, str]]) -> str:
        started = time.time()
        if self.api_base:
            text, tokens = self._openai(system, messages)
        else:
            text, tokens = self._ollama(system, messages)
        self.history.append({
            "system": system,
            "messages": [dict(m) for m in messages],
            "response": text,
            "generated_tokens": tokens,
            "seconds": time.time() - started,
        })
        self.calls += 1
        self.generated_tokens += tokens
        self.seconds += time.time() - started
        return text

    def _post(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers=headers
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.load(response)

    def _ollama(self, system: str, messages: list[dict[str, str]]) -> tuple[str, int]:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0,
                "seed": 7,
                "num_predict": self.num_predict,
                "num_ctx": 4096,
            },
        }
        data = self._post(
            "http://localhost:11434/api/chat", body, {"Content-Type": "application/json"}
        )
        return data.get("message", {}).get("content", ""), int(data.get("eval_count") or 0)

    def _openai(self, system: str, messages: list[dict[str, str]]) -> tuple[str, int]:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": 0,
            "max_tokens": self.num_predict,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = self._post(f"{self.api_base.rstrip('/')}/chat/completions", body, headers)
        text = data["choices"][0]["message"]["content"]
        tokens = int((data.get("usage") or {}).get("completion_tokens") or 0)
        return text, tokens


# ---------------------------------------------------------------------------
# Arms
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    task: str
    arm: str
    passed: bool
    attempts: int
    verdict: str
    """pass | wrong_answer | error | no_code"""
    caught_statically: bool
    detail: str
    code: str
    generations: list[dict[str, Any]] = field(default_factory=list)


def extract(text: str, lang: str) -> str:
    match = re.search(rf"```(?:{lang})?\s*\n(.*?)```", text, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    # A model that forgot the fence still gets credit if the body looks right.
    stripped = text.strip()
    if lang == "veritok" and stripped.startswith("f0 ("):
        return stripped
    if lang == "python" and stripped.startswith("def f0"):
        return stripped
    return ""


def same(got: Any, want: Any) -> bool:
    """Equality that does not let 2.0 pass for 2, nor True for 1."""
    if type(got) is not type(want):
        return False
    if isinstance(want, float):
        return got == want or abs(got - want) < 1e-9
    if isinstance(want, (list, tuple)):
        return len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))
    if isinstance(want, dict):
        unmatched = list(got.items())
        for key, value in want.items():
            for i, (other_key, other_value) in enumerate(unmatched):
                if same(other_key, key) and same(other_value, value):
                    unmatched.pop(i)
                    break
            else:
                return False
        return not unmatched
    return got == want


def run_veritok_arm(task: Task, backend: Backend, budget: int) -> Outcome:
    interp = VeriTokInterpreter(max_steps=500_000, max_seconds=10.0)
    user = (
        f"Task: {task.prompt}\n"
        f"The function signature must be exactly:\n{task.signature}\n"
    )
    messages: list[dict[str, str]] = [{"role": "user", "content": user}]
    code = ""
    caught_statically = False

    for attempt in range(1, budget + 1):
        reply = backend.chat(VERITOK_SYSTEM, messages)
        code = extract(reply, "veritok")
        messages.append({"role": "assistant", "content": reply})
        if not code:
            messages.append(
                {
                    "role": "user",
                    "content": "You produced no ```veritok block. Output only the program.",
                }
            )
            continue

        problems = interp.diagnose(code)
        if problems:
            caught_statically = True
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"The VeriTok validator rejected this before running it, with "
                        f"{len(problems)} problem(s):\n\n"
                        + "\n\n".join(p.render() for p in problems)
                        + "\n\nFix all of them and return only the corrected "
                        "```veritok block."
                    ),
                }
            )
            continue

        failures = []
        for args, want in task.cases:
            try:
                got = interp.run(code, entry="f0", args=list(args))
            except VeriTokError as exc:
                failures.append(("error", f"{exc.kind}: {exc}", args))
                break
            if not same(got, want):
                failures.append(("wrong_answer", f"f0{tuple(args)} -> {got!r}, want {want!r}", args))
                break

        if not failures:
            return Outcome(task.name, "veritok", True, attempt, "pass",
                           caught_statically, "", code)

        kind, detail, _ = failures[0]
        if attempt == budget:
            return Outcome(task.name, "veritok", False, attempt, kind,
                           caught_statically, detail, code)
        messages.append(
            {
                "role": "user",
                "content": (
                    f"The program validated, but running it failed: {detail.split(', want')[0]}\n"
                    "Fix it and return only the corrected ```veritok block."
                ),
            }
        )

    return Outcome(task.name, "veritok", False, budget, "no_code",
                   caught_statically, "no usable program", code)


def run_python_in_subprocess(code: str, calls: list[list[Any]], timeout: float = 10.0) -> dict[str, Any]:
    """Execute generated Python off-process, so a hang or a crash cannot take the eval with it."""
    payload = json.dumps({"code": code, "calls": calls})
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-c", PY_RUNNER],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd="/tmp",
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "error": f"did not finish within {timeout:.0f}s"}
    if completed.returncode != 0:
        return {"status": "error", "error": (completed.stderr or "").strip()[-400:]}
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"status": "error", "error": (completed.stdout or "")[-400:]}


def run_python_arm(task: Task, backend: Backend, budget: int) -> Outcome:
    user = (
        f"Task: {task.prompt}\n"
        f"The function signature must be exactly:\n{task.py_signature}:\n"
    )
    messages: list[dict[str, str]] = [{"role": "user", "content": user}]
    code = ""

    for attempt in range(1, budget + 1):
        reply = backend.chat(PYTHON_SYSTEM, messages)
        code = extract(reply, "python")
        messages.append({"role": "assistant", "content": reply})
        if not code:
            messages.append(
                {
                    "role": "user",
                    "content": "You produced no ```python block. Output only the function.",
                }
            )
            continue

        calls = [list(args) for args, _ in task.cases]
        outcome = run_python_in_subprocess(code, calls)

        if outcome["status"] != "ran":
            detail = f"{outcome['status']}: {outcome.get('error', '')}"
            if attempt == budget:
                return Outcome(task.name, "python", False, attempt, "error", False, detail, code)
            # The feedback a developer gets: it broke, and how. Never the expected value.
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Running the function failed: {detail}\n"
                        "Fix it and return only the corrected ```python block."
                    ),
                }
            )
            continue

        failures = []
        for (args, want), result in zip(task.cases, outcome["results"]):
            if not result["ok"]:
                failures.append(("error", f"f0{tuple(args)} raised {result['error']}"))
                break
            if not same(result["value"], want):
                failures.append(
                    ("wrong_answer", f"f0{tuple(args)} -> {result['value']!r}, want {want!r}")
                )
                break

        if not failures:
            return Outcome(task.name, "python", True, attempt, "pass", False, "", code)

        kind, detail = failures[0]
        if attempt == budget:
            return Outcome(task.name, "python", False, attempt, kind, False, detail, code)
        # Symmetric with the VeriTok arm: the model is told it is wrong and how the
        # call behaved, never what the right answer is.
        hint = detail.split(", want")[0] if kind == "wrong_answer" else detail
        messages.append(
            {
                "role": "user",
                "content": (
                    f"The function ran but is wrong: {hint}\n"
                    "Fix it and return only the corrected ```python block."
                ),
            }
        )

    return Outcome(task.name, "python", False, budget, "no_code", False, "no usable function", code)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def summarise(outcomes: list[Outcome], arm: str) -> dict[str, Any]:
    rows = [o for o in outcomes if o.arm == arm]
    passed = [o for o in rows if o.passed]
    first_try = [o for o in passed if o.attempts == 1]
    return {
        "arm": arm,
        "tasks": len(rows),
        "pass_at_1": len(first_try),
        "pass_at_k": len(passed),
        "mean_attempts_of_passing": (
            round(sum(o.attempts for o in passed) / len(passed), 2) if passed else None
        ),
        "wrong_answer": sum(1 for o in rows if o.verdict == "wrong_answer"),
        "error": sum(1 for o in rows if o.verdict == "error"),
        "no_code": sum(1 for o in rows if o.verdict == "no_code"),
        "caught_statically": sum(1 for o in rows if o.caught_statically),
    }


def render_table(summaries: list[dict[str, Any]], total: int) -> str:
    head = (
        f"| Arm | pass@1 | pass@k | mean attempts | wrong answer | error | no code |\n"
        f"| --- | --- | --- | --- | --- | --- | --- |\n"
    )
    body = ""
    for s in summaries:
        body += (
            f"| {s['arm']} | {s['pass_at_1']}/{total} | {s['pass_at_k']}/{total} | "
            f"{s['mean_attempts_of_passing'] or '-'} | {s['wrong_answer']} | "
            f"{s['error']} | {s['no_code']} |\n"
        )
    return head + body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-base", default=None, help="OpenAI-compatible endpoint; omit for ollama")
    parser.add_argument("--api-key-env", default=None)
    parser.add_argument("--budget", type=int, default=3, help="generations per task, including repairs")
    parser.add_argument("--tasks", default=None, help="comma-separated task names")
    parser.add_argument("--arms", default="veritok,python")
    parser.add_argument("--num-predict", type=int, default=600)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    if args.budget < 1 or args.num_predict < 1:
        parser.error("--budget and --num-predict must be positive")

    selected = TASKS
    if args.tasks:
        wanted = {name.strip() for name in args.tasks.split(",")}
        selected = tuple(t for t in TASKS if t.name in wanted)
        missing = wanted - {t.name for t in selected}
        if missing:
            parser.error(f"unknown task(s): {', '.join(sorted(missing))}")

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    if not arms or any(arm not in ("veritok", "python") for arm in arms):
        parser.error("--arms must contain veritok and/or python")
    backend = Backend(args.model, args.api_base, args.api_key_env, num_predict=args.num_predict)
    runners = {"veritok": run_veritok_arm, "python": run_python_arm}

    outcomes: list[Outcome] = []
    started = time.time()
    for index, task in enumerate(selected, 1):
        for arm in arms:
            t0 = time.time()
            history_start = len(backend.history)
            outcome = runners[arm](task, backend, args.budget)
            outcome.generations = backend.history[history_start:]
            outcomes.append(outcome)
            mark = "PASS" if outcome.passed else f"FAIL {outcome.verdict}"
            print(
                f"[{index:>2}/{len(selected)}] {task.name:<22} {arm:<8} "
                f"{mark:<18} attempts={outcome.attempts} {time.time() - t0:>5.0f}s",
                flush=True,
            )
            if outcome.detail:
                print(f"       {textwrap.shorten(outcome.detail, 150)}", flush=True)

    summaries = [summarise(outcomes, arm) for arm in arms]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "veritok_version": __version__,
        "model": args.model,
        "api_base": args.api_base or "ollama://localhost:11434",
        "budget": args.budget,
        "tasks": len(selected),
        "test_cases": sum(len(t.cases) for t in selected),
        "wall_seconds": round(time.time() - started, 1),
        "model_calls": backend.calls,
        "generated_tokens": backend.generated_tokens,
        "model_seconds": round(backend.seconds, 1),
        "summaries": summaries,
        "outcomes": [asdict(o) for o in outcomes],
    }

    out_path = Path(args.out) if args.out else (
        Path(__file__).resolve().parent
        / "results"
        / f"{args.model.replace(':', '-').replace('/', '-')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print(render_table(summaries, len(selected)))
    print(f"wall {report['wall_seconds']}s, {backend.calls} model calls, "
          f"{backend.generated_tokens} generated tokens")
    print(f"written to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
