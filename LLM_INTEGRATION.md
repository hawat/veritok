# Using VeriTok with an LLM

Ready-made system prompts, the manifest-injection pattern and the *generate → validate → self-repair* loop, so you can add **VeriTok** support to any model — local or hosted.

---

## 1. Why VeriTok suits an LLM

1. **Unambiguous SSA with no indentation.** Every line stands on its own and starts with a sequential label (`00:`, `01:`, ...), which removes brace matching and indentation from the set of things a model can get wrong.
2. **Hallucination protection is built into the call syntax.** The model **must** copy the exact `@namespace.func#xxxx` token from the manifest it was given. An invented function or a mangled hash is stopped by `StaticValidator` (`SignatureHashError` / `ManifestError`) before any code runs.
3. **Types and effects as deterministic feedback.** If the model gets a type wrong or performs `!io` inside a `!p` function, the validator answers with the exact line and the reason, so the model can fix it without anything being executed.
4. **Every error in one pass.** `interp.diagnose(code)` returns the whole list of problems — `render()` for the model (source line, caret, hint), `to_dict()` for your code — so one repair round trip can address multiple reported problems. Model output may still be wrong; always revalidate.

---

## 2. System prompts

### Variant A: compact (low token cost)

Paste into the `system` prompt together with the output of `bridge.manifest.describe()`:

```text
You write programs exclusively in VeriTok v0.3 (flat SSA IR, no indentation, no braces).

FORMAT:
f<id> (<param>:<Type>, ...) -> <ReturnType> <Effects>
00: <opcode> <args...> : <Type> <Effects>
01: <opcode> <args...> : <Type> <Effects>
r <register>

RULES:
1. Line numbers MUST start at 00 and increment by 1 (00, 01, 02...). Output of line 00 is register 00. Labels ALWAYS keep a leading zero: after 09 comes 010, then 011 (never 10).
2. NEVER reference future or undefined registers. Zero-padded tokens (00, 01, 010, ...) are ALWAYS registers; unpadded numbers (0, 1, 2, 10, 42) are ALWAYS int literals.
3. Every instruction MUST end with `: <Type> <Effects>`. Function MUST end with `r <reg>` (or `r _` for void `V`).
4. TYPES: I (int), F (float), S (str), B (bool: T/F), V (void: _), [T] (list), {K:V} (dict), Obj (any), T? (optional, ~=None), Res (Ok(v)/Err(msg)), Res[T] (result carrying a T). Copy the exact result type from the MANIFEST: `?ok` of a `Res[F]` yields `F`.
5. EFFECTS: !p (pure), !e (error), !io (I/O), !st (state), combinable like !io!e. A !p function CANNOT contain !e, !io, or !st instructions.
6. OPCODES (prefix notation):
   - Math: + - * / % (e.g. `* 01 1.23 : F !p`)
   - Compare/logic: = != < > <= >= & | and `! b` (negation). `&`/`|` need B operands: `& (> x 0) (< x 10)`.
   - Collections: `mp col (x:T -> expr)`, `fl col (x:T -> bool_expr)`, `gt col key_or_idx` (use `: T?` to return ~ if missing)
   - Library (all pure): `ln` length, `sm` sum, `mn`/`mx` min/max, `srt col [(x:T -> key)]`, `rv` reverse, `rd col init (acc:A, x:T -> expr)` fold, `rng n` / `rng a b`, `has col key`, `kz`/`vz` dict keys/values, `sp s sep` split, `jn parts sep` join, `up`/`lo`/`tr`, `sub s from to`, `ts` to-string, `tf` to-float, `ti` to-int
   - Control: `? cond true_val false_val`, `?df opt_val default_val`, `?ok res_reg` (unwraps Ok or early-returns Err; requires `!e` and function return type `Res`)
   - Result constructors: `Ok val`, `Err msg`
   - External APIs: ONLY call APIs listed in the MANIFEST below using exact `@ns.name#hash`! Named arguments shown as `name?=Type` are passed as `name=value` with no spaces.
   - There is no `zip` and no loop: pair two lists with `rng` + `gt`, and use `rd` to accumulate.
7. Output ONLY raw VeriTok code inside a ```veritok code block, with no extra prose.

MANIFEST:
{{MANIFEST}}
```

### Variant B: with examples (few-shot — recommended for smaller models)

Append this section directly under `MANIFEST:` in variant A when you are driving a smaller model (7B–14B):

```text
EXAMPLES:

Example 1 (pure list filter + map + arithmetic):
```veritok
f0 (nums:[I]) -> F !p
00: fl nums (x:I -> > x 0) : [I] !p
01: mp 00 (x:I -> * x 2) : [I] !p
02: gt 01 0 : I !p
03: * 02 1.5 : F !p
r 03
```

Example 2 (external @py.* call + ?ok error propagation):
```veritok
f0 (x:F) -> Res !e
00: @py.sqrt#422a x : Res !e
01: ?ok 00 : F !e
02: + 01 1.0 : F !p
03: Ok 02 : Res !p
r 03
```

Example 3 (optional dict access + ?df + conditional ?):
```veritok
f0 (cfg:{S:I?}) -> I !p
00: gt cfg "retries" : I? !p
01: ?df 00 3 : I !p
02: > 01 0 : B !p
03: ? 02 01 1 : I !p
r 03
```

Example 4 (builtin library: guard with short-circuiting `&`, fold, strings — no manifest needed):
```veritok
f0 (rows:[{S:I}], label:S) -> S !p
00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
01: mp 00 (r:{S:I} -> gt r "qty") : [I] !p
02: rd 01 0 (acc:I, q:I -> + acc q) : I !p
03: ln 00 : I !p
04: jn [(up label), (ts 03), (ts 02)] ":" : S !p
r 04
```
```

> **About example 2:** replace `#422a` with whatever `bridge.manifest.describe()` returns. The hash covers the effect set, so `py.sqrt(F)->Res!e` gives `422a`, but the same function registered with different effects has a different token — never copy a hash from another prompt.

---

## 3. What LLMs get wrong, and how to stop it

| Mistake the model makes | How `veritok.py` catches it | Prompt or repair hint |
| --- | --- | --- |
| Missing `: <Type> <Effects>` at the end of a line | `VeriTokSyntaxError` | Remind it: every instruction ends with `: Type !eff`. |
| Invented hash or API name (hallucination) | `SignatureHashError` / `ManifestError` | Inject `bridge.manifest.describe()` and point at the exact `@py.foo#xxxx` string. |
| Confusing register `01` with the literal `1` | `RegisterError` | Registers always carry a leading zero (`00`, `01`, `010`); constants never do (`1`, `2`, `10`). |
| A line label without a leading zero (`10:` instead of `010:`) | `LineNumberError` | After `09` comes `010`, not `10` — otherwise the token `10` would be both a label and a literal. |
| Forgetting the `I` → `F` conversion | `TypeValidationError` | `I` does not become `F` implicitly; use `tf <reg>` (or `/ a b : F !p`). |
| Using `?ok` in a function that returns `F` instead of `Res` | `TypeValidationError` | `?ok` may return `Err`, so the header must be `-> Res !e`. |
| Calling an `@py.*` (`!e` / `!io`) function inside a `!p` function | `EffectViolationError` | Widen the function's effects, or drop the effectful instruction. |
| A gap in the line numbering after an edit | `LineNumberError` | Renumber from `00` with no gaps. |
| Declaring `: I` on the result of `?ok` of a bare `Res` that is something else at runtime | `TypeContractError` (phase 2) | Annotate the Python function (`-> int` gives `Res[I]`) so the error moves to phase 1. |
| Recursion with the base case on its own line | `ResourceLimitError` | Put the call inside a `?` branch: `? 00 0 (+ n (f0 01))`. |
| Copying a hash from another prompt or an older manifest | `SignatureHashError` | The hash depends on the effects too — only use tokens from the current `describe()`. |

---

## 4. The *generate → validate → self-repair* loop

The template below is independent of any provider — supply your own `call_llm(messages) -> str`:

```python
import json
import math
import re
from typing import Callable

from veritok import (
    PyBridge,
    VeriTokError,
    VeriTokInterpreter,
    VeriTokValidationError,
    Ok,
    Err,
)


def extract_veritok_code(text: str) -> str:
    """Pull the VeriTok code out of a ```veritok ... ``` block, or return it raw."""
    m = re.search(r"```(?:veritok)?\s*\n(.*?)```", text, flags=re.DOTALL)
    return m.group(1).strip() if m else text.strip()


def build_system_prompt(bridge: PyBridge) -> str:
    # digest=True appends '# manifest-digest: ...'; have the model echo it back in
    # a comment to catch a program written against a different toolset.
    manifest_text = bridge.manifest.describe(digest=True) or "(empty manifest)"
    return f"""You write programs exclusively in VeriTok v0.3 (flat SSA IR, no indentation, no braces).
FORMAT:
f<id> (<param>:<Type>, ...) -> <ReturnType> <Effects>
00: <opcode> <args...> : <Type> <Effects>
r <register>

RULES:
- Sequential line numbers starting at 00 (00, 01, 02... 09, 010, 011 — always a leading zero). Zero-padded tokens (00, 01, 010) are ALWAYS registers; unpadded numbers (0, 1, 10) are ALWAYS int literals.
- Instructions run eagerly, top to bottom. Only `?` branches and the `?df` default are lazy, so a recursive call MUST sit inside a `?` branch: `02: ? 00 0 (+ n (f0 01)) : I !p`.
- Every instruction ends with `: <Type> <Effects>`. Effects: !p, !e, !io, !st (combinable e.g. !io!e).
- Types: I, F, S, B (T/F), V (_), [T], {{K:V}}, Obj, T? (~=None), Res (Ok/Err), Res[T].
- Opcodes: + - * / % = != < > <= >= & | ! / mp / fl / gt / ? / ?ok / ?df / Ok / Err / @ns.func#hash[ name=value]
- Library: ln sm mn mx srt rv rd rng has kz vz sp jn up lo tr sub ts tf ti (all pure, no hash needed)
- Use ONLY exact @ns.func#hash signatures from MANIFEST. Output ONLY a ```veritok code block.

MANIFEST:
{manifest_text}
"""


def run_with_llm_repair(
    user_task: str,
    call_llm: Callable[[list[dict[str, str]]], str],
    bridge: PyBridge,
    *,
    entry: str = "f0",
    args: list | None = None,
    max_retries: int = 3,
):
    # The budgets are what close the sandbox: without them, recursion fanning out
    # inside a '?' branch can burn CPU indefinitely without exceeding the call
    # depth limit.
    interp = VeriTokInterpreter(bridge.manifest, max_steps=2_000_000, max_seconds=5.0)
    messages = [
        {"role": "system", "content": build_system_prompt(bridge)},
        {"role": "user", "content": user_task},
    ]

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        raw_reply = call_llm(messages)
        code = extract_veritok_code(raw_reply)
        messages.append({"role": "assistant", "content": raw_reply})

        # Phase 1: collect independent problems for a possible repair
        # instead of one per error. render() adds the source line, a caret and a
        # hint; to_dict() is there for branching in your own code.
        problems = interp.diagnose(code)
        if problems:
            last_error = problems[0]
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"VeriTok static validation found {len(problems)} problem(s):\n\n"
                        + "\n\n".join(p.render() for p in problems)
                        + "\n\nFix ALL of them and return ONLY the corrected "
                        "```veritok block."
                    ),
                }
            )
            continue

        try:
            # Phase 2: safe execution in the VM
            program = interp.compile_and_validate(code)
            return {
                "status": "ok",
                "attempts": attempt,
                "code": code,
                "result": interp.vm.execute_program(program, entry=entry, args=args or []),
            }
        except VeriTokError as exc:
            # Both phases raise only VeriTokError, so one branch handles both kinds
            # of feedback; a host failure propagates instead.
            last_error = exc
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"VeriTok execution failed with {exc.kind}:\n{exc.render()}\n"
                        "Fix the VeriTok program and return ONLY the corrected ```veritok block."
                    ),
                }
            )

    return {
        "status": "failed",
        "attempts": max_retries,
        "error": f"{type(last_error).__name__}: {last_error}",
    }
```

---

## 5. As a tool for an agent

To use VeriTok as a **computational sandbox** for an LLM agent, instead of handing the agent `exec()`:

1. Register only the tools you mean to grant (`math.sqrt`, `json.loads`, read-only queries) and **pass `effects` explicitly for each one** — that is the only place where you state a trust level, and omitting it assumes the widest set, `!io!st!e`.
2. Expose a single tool `run_veritok(code: str, entry: str, args_json: str)` whose description contains `bridge.manifest.describe(digest=True)`.
3. In the tool handler, call `VeriTokInterpreter(bridge.manifest).run(code, entry=entry, args=json.loads(args_json))`.
4. Return `Ok(...)` / `Err(...)` or the `VeriTokError` to the agent — it may propose a corrected program on the next tool call. Revalidate it under the host policy; corrections are not guaranteed.
5. Set the budgets (`max_steps`, `max_seconds`) and leave `check_types=True`. The threat model is **model mistakes and hallucinations, not adversarial code**: the security boundary is the set of registered functions, not the language itself.

## Host policies and repair boundaries

For controlled integrations construct the interpreter with `VeriTokInterpreter.guarded(bridge.manifest, policy=host_policy, ...)`. `host_policy` is an `ExecutionPolicy` created by application code, never parsed from model output. An omitted policy grants no external tools. The earlier legacy constructor examples remain compatible but do not impose a separate host effect ceiling.

Return policy diagnostics to the model without suggesting broader grants. The model may remove a forbidden operation; only the host can replace a policy. `PolicyValidationError` occurs before any execution, while a `PolicyViolationError` may follow earlier permitted calls. Do not automatically execute repaired stateful programs after a runtime failure: resolve the previous execution's effects through the integration first. Call budgets reset per top-level execution and do not implement a global retry or customer quota.

The development suite is available for prompt changes. `benchmarks/suites/evaluation-v1` is reserved for final evaluation. Do not use its tasks or grading feedback to tune prompts, examples or diagnostics. If it becomes development material, publish a new evaluation suite version.

## Compiling a host-controlled plan

For execution and caching use `compile_plan(source, context=request_context, dependencies=saved_lock)` followed by `execute_plan(plan, args, context=request_context)`. Supply `saved_lock` only when restoring cached source; persist it with the source and reject or review a stale cache rather than silently replacing its lock. Fresh generation may omit the lock. The context is application data, never a field copied from model output.

Declare an adapter's hidden keyword-only context using `register(..., context_parameter="ctx", behavior_version="...")`. Keep authorization and resource lookup in that adapter scoped to the injected context. Register a new semantic version whenever the meaning changes, even with identical argument/return types. The short call token is for legacy signature compatibility; the full dependency lock covers semantics and supported defaults.

A plan's current request context, policy, used contracts and execution limits are checked before running. Runtime argument checks apply to computed values, so earlier permitted effects can precede a later rejection. Do not retry stateful execution merely because a model supplied a repaired program. Use the adapter's own idempotency and error-resolution process.

## Recommended compile-only generation and repair

The full prompt and execution-retry loop above are legacy examples. For current integrations use the task-scoped prompt and bounded compile-only controller:

```python
from veritok import VeriTokInterpreter
from veritok_llm import GenerationRequest, ModelReply, generate_plan

compiler = VeriTokInterpreter.guarded()  # no external grants
request = GenerationRequest(
    "Strip whitespace from each string, preserving every element.",
    "f0 (xs:[S]) -> [S] !p",
    tools=(),
)
# Provider adapter: return text or ModelReply(text, input_tokens, output_tokens, seconds).
# result = generate_plan(compiler, request, call_model, max_attempts=3)
# if result.status == "ready":
#     output = compiler.execute_plan(result.plan, [[" a ", ""]])
```

A runnable deterministic adapter is in [examples/repair_plan.py](examples/repair_plan.py). `ready` means static validity, not correctness against the requested business behavior. Validate semantic behavior independently before execution. The controller never runs candidate programs or their host tools. Supply trusted `context` and a saved `dependencies` lock when appropriate; stale contracts, missing host context and host configuration changes stop generation rather than asking the model to invent privileges or silently upgrade a cache.

Each repair receives a fresh two-message context with the task, selected manifest, current candidate or local instruction context, and bounded structured diagnostics. It does not accumulate conversation history. Repeated candidates, cosmetic rewrites and A→B→A cycles stop early. Provider errors remain distinct from program errors, and attempts retain actual requests and reported token usage.

`repair_mode="auto"` requests full source for small or structural fixes; for sources of at least 1200 UTF-8 bytes with at most eight locatable instruction errors it requests replacements. A patch includes `PATCH <current-source-id>` and `f0/00: expression : Type Effects` lines. It can replace existing instructions only. The entire result is compiled again. The 12-character model-facing source ID prevents accidental stale edits; it is not an authorization signature. Hosts using `SourcePatch` directly provide the complete SHA-256.

`build_prompt()` selects tools allowed by both the host policy and requested entry effects. Optional explicit tool/profile selections can narrow the prompt, never grant permissions. Profiles describe relevant builtins; they do not restrict the language. Documentation is bounded, hidden host context stays out of the manifest, and required keywords are rendered as required. Byte metrics are UTF-8 sizes; token costs require a provider tokenizer or reported usage.
