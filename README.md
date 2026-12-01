# VeriTok

**A deterministic, statically typed, effect-checked SSA intermediate language for code written by LLMs.**

An LLM asked for code gets three things wrong in ways that are expensive to find later: it invents APIs that do not exist, it loses track of types across a long function, and it quietly performs I/O where you expected a pure computation. VeriTok makes all three a *compile error* — before a single instruction runs.

```veritok
f0 (rows:[{S:I}], label:S) -> S !p
00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
01: mp 00 (r:{S:I} -> gt r "qty") : [I] !p
02: rd 01 0 (acc:I, q:I -> + acc q) : I !p
03: ln 00 : I !p
04: jn [(up label), ": ", (ts 03), " rows, ", (ts 02), " units"] "" : S !p
r 04
```

Flat SSA, one instruction per line, no indentation and no brace matching to get wrong. Every line declares its own result type and its own side effects, and the validator checks both before execution. `!p` means pure: if any line in this function tried to read a file, the program would not run.

## What it catches, and when

| Mistake | Caught | How |
| --- | --- | --- |
| Called an API that does not exist | before execution | the call token carries a 4-char hash of the real signature |
| Copied a stale call token from an older prompt | before execution | the hash covers the effect set and the keyword arguments too |
| Lost a type across ten lines | before execution | every line declares its type; `Res[T]` carries it through the error path |
| Hid I/O inside a function declared pure | before execution | `required(line) ⊆ declared(line) ⊆ effects(function)` |
| Referenced a register that does not exist yet | before execution | SSA registers are append-only and never forward-referenced |
| Got a value whose real type contradicts the declaration | at that line | the VM verifies the declared type of every instruction |
| Unbounded interpreted recursion or iteration | at the step budget | cooperative step, time and call-depth budgets |

A mistake reported before execution costs an LLM one round trip. The same mistake found three lines deeper into a Python traceback costs several, and may not be found at all.

```
$ veritok check broken.vt
Function 'f0' line 01 (src 3): expression has type 'I', incompatible with declared 'F'
  3 | 01: + 00 1 : F !p
    |     ^^^^^^
  hint: convert it with 'tf', or declare the line ': I'

Function 'f0' (src 4): signature hash mismatch (possible hallucination) for '@py.sqrt': got '#dead', expected '#422a'
  4 | 02: @py.sqrt#dead x : Res !e
    |     ^^^^^^^^^^^^^^^
  hint: copy the token from the manifest verbatim: @py.sqrt#422a

2 problems found in broken.vt
```

`diagnose()` returns **every** phase-1 problem in one pass, so one repair round trip can fix all of them. This is a property of the language, not a trick: SSA plus a mandatory declared type on every line means a later line depends only on the *declared* types of the registers it reads, so one bad line cannot poison the rest of the function.

## Design

- **Token-friendly SSA.** The result of line `00` goes into the immutable register `00`. Labels always carry a leading zero (`00`..`09`, then `010`, `011`), which makes the register/literal distinction total: every zero-padded token is a register, every other integer is a literal.
- **Hash-verified external calls.** `@py.sqrt#422a` is only callable if `py.sqrt` is in the manifest *and* the hash matches `SHA-256("py.sqrt(F)->Res!e")[:4]`. A hallucinated function or a drifted signature is a `SignatureHashError` before execution. The hash covers the effect set deliberately: if a function's trust level changes, its call token changes, and a cached prompt fails loudly instead of running under a contract that no longer holds.
- **Effects as a lattice.** `!p` pure, `!e` may error, `!io`, `!st`. A line may not declare fewer effects than its operations require, and may not declare effects its function does not have.
- **A typed error path.** `Res[T]` carries the payload type, so `?ok` — which unwraps `Ok` or returns `Err` from the whole function — is statically checked. `PyBridge` derives `T` from the Python return annotation.
- **`Obj` is dynamically checked, not an escape hatch.** Unannotated Python functions yield `Obj`, which flows anywhere statically; in exchange the VM verifies the declared type of every instruction and argument, so an `Obj` that lies fails on the line that declared it rather than three lines later.
- **Capabilities are granted, never assumed.** The manifest starts empty. Effects cannot be inferred from a Python object, so registering without an explicit `effects=` assumes the widest set (`!io!st!e`) — silence costs the caller permissiveness, never safety.
- **Budgets.** `max_steps` (5,000,000 by default), `max_seconds`, `max_call_depth`. The depth limit alone is not enough: a function that calls itself twice inside a `?` branch fans out exponentially without ever going deeper than 64 frames.
- **No dependencies.** One file, Python 3.11+, standard library only.

## Quick start

Check and run a program:

```bash
python3 veritok.py check examples/01_filter_and_stats.vt
```

```bash
python3 veritok.py run examples/01_filter_and_stats.vt --args '[[4, -2, 91, 7, 2000], 0]'
```

`check` reports every phase-1 problem and exits 1 if it found any (`--json` for a machine-readable payload). `@py.*` functions exist only if you grant them, so a program calling anything external is refused unless you point at a manifest factory:

```bash
python3 veritok.py run examples/02_error_propagation.vt --args '[16.0]' --manifest examples.tools:bridge
```

From Python:

```python
import math
from veritok import PyBridge, VeriTokInterpreter, Ok

# 1. Grant capabilities explicitly; `effects` is a trust statement.
bridge = PyBridge()
bridge.register(math.sqrt, param_types=["F"], effects="!e")
print(bridge.manifest.describe(digest=True))
# @py.sqrt#422a (F) -> Res !e  # Return the square root of x.
# # manifest-digest: 422a3e53

# 2. VeriTok source, typically generated by an LLM from that manifest.
source = f"""
f0 (nums:[I], threshold:I) -> Res !e
00: fl nums (x:I -> & (> x threshold) (< x 100)) : [I] !p
01: mx 00 : I !p
02: tf 01 : F !p
03: {bridge.ref("sqrt")} 02 : Res !e
04: ?ok 03 : F !e
05: Ok 04 : Res !p
r 05
"""

# 3. Phase 1 (static validation) and phase 2 (the VM).
interp = VeriTokInterpreter(bridge.manifest)
print(interp.run(source, entry="f0", args=[[-3, 16, 25], 0]))  # Ok(5.0)

# Or collect every problem at once, for a repair loop.
for problem in interp.diagnose(source):
    print(problem.render())
```

Run the tests (pytest optional):

```bash
python3 tests/test_veritok.py
```

```bash
python3 -m pytest
```

## Host-owned execution policies

Use `VeriTokInterpreter.guarded(manifest, policy=...)` for application-controlled execution. With no policy argument it grants no external tools. The existing constructor without `policy=` retains legacy behavior.

```python
from veritok import ExecutionPolicy, PyBridge, VeriTokInterpreter

bridge = PyBridge()
def read_total(order_id: str) -> int:
    return {"A": 1200}[order_id]
bridge.register(read_total, effects="!io!e", wrap_result=False)
policy = ExecutionPolicy(
    allowed_tools={"py.read_total"},
    allowed_effects={"io", "e"},
    max_calls=1,
    tool_call_limits={"py.read_total": 1},
)
interp = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
source = f"f0 (order_id:S) -> I !io!e\n00: {bridge.ref('read_total')} order_id : I !io!e\nr 00"
assert interp.run(source, args=["A"]) == 1200
```

Permissions are copied into an immutable policy. Program declarations cannot widen them. The validator checks the selected entry's effect ceiling and external calls in every function, including helper and lambda bodies. The VM rechecks permissions immediately before host calls and counts attempted calls across helpers, lambdas, recursion and reentrant calls to the same VM. A fresh top-level execution starts a fresh call budget; host failures consume budget too.

Static policy failures are `PolicyValidationError`; runtime permission/budget failures are `PolicyViolationError`. A positive call limit can stop a program after earlier permitted effects have happened: this is not a transaction or an idempotency guarantee. Argument restrictions, trusted tenant context and frozen compiled plans are available as described below.

## Argument constraints and compiled plans (steps 6-8, unreleased)

`ArgumentRule` constrains a parameter name or source positional index, optionally at a dictionary/list path. It supports inclusive numeric bounds, a type-strict scalar allowlist, and equality to a field of an application-owned `ExecutionContext`. Numeric bounds reject booleans and nonfinite numbers. Rules apply to effective values, including captured defaults. Constrained ordinary containers are isolated before checking and invocation; they are passed as value snapshots rather than mutable shared input handles.

```python
from veritok import ArgumentRule, ExecutionContext, ExecutionPolicy, VeriTokInterpreter

policy = ExecutionPolicy(
    allowed_tools={"py.charge"}, allowed_effects={"io", "st", "e"}, max_calls=1,
    require_context=True,
    argument_rules={"py.charge": [
        ArgumentRule("tenant_id", equals_context="tenant_id"),
        ArgumentRule("amount", min_value=1, max_value=10000),
        ArgumentRule("currency", allowed_values=("PLN",)),
    ]},
)
# Register the real adapter with context_parameter="ctx" and behavior_version="gross-cents-v1".
# The ctx parameter must be keyword-only and is never exposed to model-generated code.
interpreter = VeriTokInterpreter.guarded(bridge.manifest, policy=policy)
request_context = ExecutionContext("tenant-A", {"actor_id": "operator-7"})
plan = interpreter.compile_plan(source, context=request_context)
result = interpreter.execute_plan(plan, ["tenant-A", 1200], context=request_context)
```

A context-bound plan requires the explicit **current host context** at execution, matching the compiled context. Generated arguments cannot supply or replace it. A tool adapter must use that context for its actual data access; VeriTok cannot infer resource ownership from an arbitrary record ID.

`compile_plan()` captures a read-only reachable program, tool bindings, policy, context, resource limits and a full used-dependency lock. `execute_plan()` first checks current policy, language version, limits and used contracts, then executes only the captured bindings. Replacing a tool with a compatible registration cannot hot-swap the approved callable. A used semantic revision or default change blocks the old plan; unrelated tools do not invalidate it.

The legacy four-character call hash remains unchanged. Full contract fingerprints additionally cover `behavior_version`, supported captured defaults (with container and scalar types), binding shape, result wrapping and context injection. Defaults are captured on registration, and controlled calls explicitly materialize fresh copies. Update a registration when changing its declared contract. Host implementations, globals, closures and remote state are trusted; behavior revisions must be maintained by the integrator.

For source caches, persist `plan.dependencies.to_dict()` next to the source, restore it using `DependencyLock.from_dict()`, and pass it as `dependencies=` to `compile_plan()`. This rejects stale used contracts and language versions. Omitting the saved lock means compiling a fresh candidate against current contracts; it cannot detect that the source came from an old semantic cache.

Compiled-plan metadata is inspectable with `plan.to_dict()` and `plan.fingerprint`. Metadata is not an executable plan or a signed authorization. Plans require inspectable host signatures and supported serializable defaults; wrap opaque bindings explicitly. A complete standard-library-only demo is [`examples/guarded_plan.py`](./examples/guarded_plan.py).

## How execution works

```
VeriTok source (.vt / str)
        │
        ▼
  parse_program()          ──▶ AST (Program / FunctionDef / Instruction)
        │
        ▼
  StaticValidator          ──▶ [phase 1] line continuity, SSA registers, types,
  (with the Manifest)          effect propagation, 4-char API hash
        │                      errors here mean nothing was executed
        ▼
  VeriTokVM                ──▶ [phase 2] SSA execution + the @py.* bridge
                               (Python exceptions become Res(Err), declared
                                types verified, step/time/depth budgets)
```

## Repository

| Path | Contents |
| --- | --- |
| [`veritok.py`](./veritok.py) | Parser, static validator, VM, `@py.*` bridge and CLI. One file, standard library only. |
| [`SPEC.md`](./SPEC.md) | The full specification: EBNF grammar, types, effects, opcodes, the hash algorithm, VM semantics, evaluation order, limits. |
| [`LLM_INTEGRATION.md`](./LLM_INTEGRATION.md) | Ready system prompts, manifest injection, and the *generate → validate → self-repair* loop. |
| [`examples/`](./examples) | Three working programs, each stating its own expected output, plus a manifest factory. |
| [`tests/test_veritok.py`](./tests/test_veritok.py) | The test suite: under pytest, or standalone with no dependencies. |
| [`CHANGELOG.md`](./CHANGELOG.md) | Version history, with breaking changes called out. |

## Decision benchmarks

[`benchmarks/`](./benchmarks/README.md) contains three application projects comparing VeriTok with execution-only, statically checked and manifest-guarded Python: pure data rules, API workflows and cached-contract migration. Deterministic probes and live local-model runs are reported separately.

Implementation steps 1-5 (baseline snapshot, reserved evaluation suite, per-tool Python baseline and native execution policies) are documented in [`benchmarks/STEPS_1_5.md`](./benchmarks/STEPS_1_5.md).

Implementation steps 6-8 and their verification are documented in [`benchmarks/STEPS_6_8.md`](./benchmarks/STEPS_6_8.md).

## Status

VeriTok is a working language, not a finished product. The mechanisms described above are implemented and tested; what is *not* yet established is the claim that motivates the whole thing — that an LLM writes more correct code in VeriTok than in Python.

<!-- EVAL-RESULTS -->

Known limits, stated plainly:

- Time limits are cooperative and cannot interrupt blocking Python calls or single native operations. There is no hard memory limit. External effects are trusted declarations; deterministic results require deterministic host functions and inputs.

- The `/` opcode picks integer division from the declared type of its *instruction*, so it is only selectable at the top level of a line, not inside a nested subexpression.
- Instructions evaluate eagerly, so a recursive call must sit inside a lazy `?` branch; a base case on its own line will not stop it (see SPEC §8.1).
- There is no `zip`, because there is no tuple type and therefore no sensible result type. Pair two lists by index with `rng` + `gt`.
- Validation reports structural problems — a malformed function header, a missing `r` — one at a time; recovering from those would mean inventing a program nobody wrote.
- The threat model is **LLM mistakes and hallucinations, not adversarial code**. The sandbox shape is good (no attribute access, no `exec`, no imports, no loops), but the real boundary is the set of functions you register.

## License

[MIT](./LICENSE) — Copyright (c) 2026 Piotr Kostrzewa, original author of the VeriTok language.

Use, copy, modify, merge, publish, distribute, sublicense and sell it, in closed products too, on one condition: **the copyright notice and the license text must be kept in all copies and substantial portions.**

## Compact generation and repair (unreleased)

The optional stdlib-only `veritok_llm` module builds task-scoped prompts and repairs candidates without executing tools. `generate_plan()` returns a statically checked plan; the host decides when to execute it. It stops duplicate candidates and cycles, checks bounded instruction patches against the current source, and preserves host permissions and dependency locks. See [integration](LLM_INTEGRATION.md#recommended-compile-only-generation-and-repair) and [steps 9–10 results](benchmarks/STEPS_9_10.md).

## Step 11: sealed evaluation completed

The frozen v0.4 evaluation with Qwen3.5 resolved 3/9 tasks for VeriTok and 7/9 for each Python arm. No generation source or sealed suite was modified during the run. See [the evaluation and business decision](benchmarks/STEP_11.md). This is a nine-task diagnostic result, not a population estimate.
