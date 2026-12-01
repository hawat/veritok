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
| Wrote code that never terminates | at the step budget | step, time and call-depth budgets |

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

## Status

VeriTok is a working language, not a finished product. The mechanisms described above are implemented and tested; what is *not* yet established is the claim that motivates the whole thing — that an LLM writes more correct code in VeriTok than in Python.

<!-- EVAL-RESULTS -->

Known limits, stated plainly:

- The `/` opcode picks integer division from the declared type of its *instruction*, so it is only selectable at the top level of a line, not inside a nested subexpression.
- Instructions evaluate eagerly, so a recursive call must sit inside a lazy `?` branch; a base case on its own line will not stop it (see SPEC §8.1).
- There is no `zip`, because there is no tuple type and therefore no sensible result type. Pair two lists by index with `rng` + `gt`.
- Validation reports structural problems — a malformed function header, a missing `r` — one at a time; recovering from those would mean inventing a program nobody wrote.
- The threat model is **LLM mistakes and hallucinations, not adversarial code**. The sandbox shape is good (no attribute access, no `exec`, no imports, no loops), but the real boundary is the set of functions you register.

## License

[MIT](./LICENSE) — Copyright (c) 2026 Piotr Kostrzewa, original author of the VeriTok language.

Use, copy, modify, merge, publish, distribute, sublicense and sell it, in closed products too, on one condition: **the copyright notice and the license text must be kept in all copies and substantial portions.**
