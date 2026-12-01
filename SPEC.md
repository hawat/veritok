# The VeriTok language specification

This document defines the complete syntax, the static type and effect systems, the API verification protocol and the execution semantics of the interpreter in [`veritok.py`](./veritok.py).

The version is `veritok.__version__`. Two things are part of the public contract and never change silently: the **SSA source syntax** and the **4-char API signature hash**, because the hash is embedded in every generated program and in every system prompt. [`CHANGELOG.md`](./CHANGELOG.md) records when they changed.

---

## 1. Program structure and SSA syntax

A VeriTok program is one or more function definitions in a flat structure: no indentation, no braces around blocks.

### 1.1. Comments and whitespace

- Blank lines are ignored.
- Line comments starting with `//` or `#` are ignored, except inside string literals and except the `#<hash>` of an `@ns.func#hash` call.
- For `#` to start a comment it must be at the beginning of the line or preceded by whitespace. That is what keeps `@py.sqrt#422a` from being truncated.
- String literals are Unicode text and go through no encoding conversion — `"zażółć gęślą jaźń 🦫"` reaches the runtime unchanged. Recognised escapes: `\n`, `\t`, `\r`, `\0`, `\a`, `\b`, `\f`, `\v`, `\\`, `\"`, `\'`, `\xHH`, `\uHHHH`, `\UHHHHHHHH`. An unknown escape (for example `\d` in `"\d+"`) is kept verbatim, as CPython does; a malformed `\x` / `\u` / `\U` is a `VeriTokSyntaxError`.

### 1.2. Function definition

```text
f<id> (<param1>:<type1>, <param2>:<type2>, ...) -> <return_type> <effects>
<instructions...>
r <register>
```

- A function name must start with `f` and match `^f[A-Za-z0-9_]+$` (`f0`, `f1`, `f_main`).
- Parameter names must be unique, must match `^[A-Za-z_][A-Za-z0-9_]*$` and may not be `T` or `F` (the reserved boolean literals).
- The `<effects>` annotation at the end of the header is **mandatory**.
- The body must end with a return statement `r <register>` (or `r _` for the return type `V`). No further instruction may follow `r` within the same function.

### 1.3. SSA instructions and registers

```text
<line_label>: <opcode> <args...> : <result_type> <effects>
```

- **Line continuity.** The first instruction of a function must be `00`, the next `01`, then `02` and so on (`line_index == 0, 1, 2, ...`). A gap or a duplicate is a `LineNumberError`.
- **A line label must carry a leading zero** (`^0[0-9]+$`): `00`, `01`, ... `09`, and then `010`, `011`, ... Neither `0` nor `10` is a valid label, and both are a `LineNumberError`. This rule is what makes the register/literal distinction total (below).
- **SSA immutability.** The result of line `00` is stored in register `00`; it cannot be reassigned, nor shadowed by a parameter of the same name.
- **Registers and integer literals are distinguished totally and without context** — the same token means the same thing everywhere in the program:
  - A token matching `^0[0-9]+$` (`00`, `01`, `09`, `010`, `012`) is **always** a register reference. A reference to an undefined or future register is an immediate `RegisterError`.
  - Every other integer (`0`, `1`, `2`, `10`, `42`, `-5`) is **always** a literal of type `I`.
  - So `011: + 010 10 : I !p` unambiguously means "register `010` plus the literal `10`". No token's meaning depends on which lines were defined before it.

---

## 2. Formal grammar (EBNF)

```ebnf
program        := { function_def } ;

function_def   := func_name "(" [ param_list ] ")" "->" type effects NEWLINE
                  { instruction NEWLINE }
                  "r" return_target NEWLINE ;

func_name      := "f" ident_chars ;
param_list     := param_def { "," param_def } ;
param_def      := ident ":" type ;
return_target  := register | ident | "_" ;

instruction    := reg_label ":" expr ":" type effects ;
reg_label      := "0" digit { digit } ;

expr           := bin_op expr expr
                | "mp" expr lambda
                | "fl" expr lambda
                | "gt" expr expr
                | "?" expr expr expr
                | "?ok" expr
                | "?df" expr expr
                | ( "Ok" | "ok" ) expr
                | ( "Err" | "err" ) expr
                | "Ok(" expr ")"
                | "Err(" expr ")"
                | builtin_op expr { expr } [ lambda ]
                | api_call { expr } { kwarg }
                | func_name { expr }
                | "(" expr ")"
                | atom ;

lambda         := "(" lambda_param { "," lambda_param } "->" expr ")" ;
lambda_param   := ident ":" type ;
kwarg          := ident "=" expr ;        (* no spaces around '=' *)
api_call       := "@" ident "." dotted_ident "#" hex4 ;

atom           := float_lit | int_lit | str_lit | "T" | "F" | "~" | "_"
                | list_lit | dict_lit | register | ident ;

list_lit       := "[" [ expr { "," expr } ] "]" ;
dict_lit       := "{" [ expr ":" expr { "," expr ":" expr } ] "}" ;

bin_op         := "+" | "-" | "*" | "/" | "%" | "=" | "!=" | "<" | ">" | "<=" | ">="
                | "&" | "|" ;

builtin_op     := "!" | "ln" | "sm" | "mn" | "mx" | "srt" | "rv" | "rd"
                | "rng" | "has" | "kz" | "vz" | "sp" | "jn" | "up" | "lo"
                | "tr" | "sub" | "ts" | "tf" | "ti" ;

type           := prim_type | "[" type "]" | "{" type ":" type "}"
                | "Res" [ "[" type "]" ] | type "?" ;
prim_type      := "I" | "F" | "S" | "B" | "V" | "Obj" ;

effects        := "!p" | effect_flag { effect_flag } ;
effect_flag    := "!e" | "!io" | "!st" ;
```

---

## 3. The type system

### 3.1. Types and literals

| Notation | Meaning | Python equivalent | Example literals |
| --- | --- | --- | --- |
| `I` | Integer | `int` | `0`, `42`, `-7` |
| `F` | Floating point | `float` | `1.23`, `-0.5`, `3.0`, `.5`, `2.`, `1e3`, `-1.5e-2` |
| `S` | String | `str` | `"hello"`, `'a:b'` |
| `B` | Boolean | `bool` | `T` (true), `F` (false) |
| `V` | No value (void) | `None` | `_` |
| `[T]` | Homogeneous list of `T` | `list[T]` | `[1, 2, 3]`, `[]` |
| `{K:V}` | Dict from `K` to `V` | `dict[K, V]` | `{"a": 1}`, `{}` |
| `Obj` | Any object (the top / dynamic type) | `Any` / `object` | any value |
| `T?` | Optional (`Optional[T]`) | `T \| None` | a `T`, or `~` (`None`) |
| `Res` | Result with an unknown payload; sugar for `Res[Obj]` | `Ok(val)` / `Err(msg)` | `Ok(42)`, `Err("fail")` |
| `Res[T]` | Result carrying a `T`, so `?ok` yields `T` without losing the type | `Ok(T)` / `Err(str)` | `Ok(4.0)` for `Res[F]` |

### 3.2. Type compatibility (`is_type_compatible`)

The validator asks whether an inferred type `actual` may flow into a slot expecting `expected`:

1. **Equality.** `actual == expected` is allowed.
2. **Empty collections.** An empty `[]` or `{}` carries a wildcard element type and fits any `[T]` or `{K:V}`.
3. **`Obj` as the universal type.** Any `T` is compatible with `Obj`, and `Obj` may be assigned to a target type `T` (which is what makes dynamic JSON and unannotated `@py.*` functions usable).
4. **Optionality (`T?`).**
   - `~` (`_Null`) fits any `T?`, but **not** a plain `T` — that needs unwrapping with `?df`.
   - A value of type `T` is compatible with `T?`.
   - `U?` is compatible with `T?` when `U` is compatible with `T`.
   - `T?` is **not** directly compatible with `T`; use `?df`.
5. **Containers.** `[U]` fits `[T]` when `U` fits `T`; likewise `{K1:V1}` into `{K2:V2}`.
6. **`Res[U]` fits `Res[T]`** when `U` fits `T`. `Err(...)` has a wildcard payload, so it fits every `Res[T]`. Bare `Res` is `Res[Obj]`, that is, a dynamic payload.
7. **No implicit conversion between `I`, `F`, `S`, `B` and `Res`.** `I` does not fit `F` directly (use `tf`), and `Res` does not fit `F` (use `?ok`).

> **`Obj` is a dynamically checked type, not a hole in the type system.** Rule 3 lets `Obj` flow both ways, because otherwise unannotated Python functions (`math.sqrt`, `json.loads`) would be useless. In exchange, the VM verifies the declared type of **every** instruction, call argument and entry argument (`runtime_type_matches`), so an `Obj` that lied fails with a `TypeContractError` on exactly the line that declared it — not three lines later on an inscrutable operator error. Annotating the Python function moves that check from phase 2 to phase 1 (`Res[F]` instead of `Res`).
>
> Container checks inspect every element recursively. Their cost grows with payload size. `VeriTokVM(check_types=False)` disables runtime type checks.

---

## 4. The effect system

### 4.1. Effect flags

- `!p` — **pure**: no side effects (the empty effect set). `!p` may not be combined with anything else; `!p!e` is a syntax error.
- `!e` — **error**: may fail or return `Err` early (`?ok`, `@py.*` calls).
- `!io` — **I/O**: input and output (printing, files, network).
- `!st` — **state**: reading or mutating external state.

Flags combine in any order (`!io!e`, `!st!e`). The canonical formatting order is `!io`, `!st`, `!e`.

### 4.2. The propagation rule

For every instruction *i* in a function *f*, two set relations must hold:

```
required(i) ⊆ declared(i) ⊆ effects(f)
```

1. An instruction that declares fewer effects than its opcode, API entry or lambda requires — for example trying to hide `!io` behind `!p` — is an `EffectViolationError`.
2. An instruction that declares an effect the function header does not have — an `!io` or `!e` line inside a `!p` function — is an `EffectViolationError`.

---

## 5. Opcode catalogue

### 5.1. Arithmetic, logic and comparison

| Opcode | Syntax | Argument types | Result | Required effects |
| --- | --- | --- | --- | --- |
| `+` | `+ a b` | `(I,I)->I`, `(I\|F,I\|F)->F`, `(S,S)->S`, `([T],[T])->[T]` | as shown | `!p` |
| `-`, `*` | `- a b`, `* a b` | `(I,I)->I`, `(I\|F,I\|F)->F` | as shown | `!p` |
| `/` | `/ a b` | `(I,I)->F`, or `I` when the line declares `: I` (then `//`), `(I\|F,I\|F)->F` | `F` / `I` | `!p` |
| `%` | `% a b` | `(I,I)->I`, `(I\|F,I\|F)->F` | as shown | `!p` |
| `=`, `!=` | `= a b`, `!= a b` | compatible types, or `(I, F)` | `B` | `!p` |
| `<`, `>`, `<=`, `>=` | `< a b`, `> a b` | both numeric (`I`/`F`) or both `S` | `B` | `!p` |
| `&`, `\|` | `& a b`, `\| a b` | both `B` | `B` | `!p` |

> Division or modulo by `0` raises `VeriTokRuntimeError` at runtime.
>
> `&` and `\|` **short-circuit**: the right-hand side is evaluated only when the left-hand side does not already decide the result. That is what makes the guard idiom work, which previously required nesting `?`:
>
> ```text
> 00: fl rows (r:{S:I} -> & (has r "qty") (> (gt r "qty") 0)) : [{S:I}] !p
> ```
>
> The validator still requires the **union** of both sides' effects. Declared effects are an upper bound, so short-circuiting stays consistent with the rule in §4.2. Negation is the `!` opcode from §5.5 (`! 00`), unrelated to the `!p` / `!e` effect annotation, which lives in a different slot of the line.

### 5.2. Collections and lambdas

A lambda body may use prefix operators, nested parenthesised subexpressions (`(> (* x 2) 10)`), outer registers defined before the current line, and API calls.

A lambda takes **one or more** comma-separated parameters: `(x:I -> * x 2)` for `mp` / `fl` / `srt`, and `(acc:A, x:T -> expr)` for `rd` (§5.5). The count must match the opcode, otherwise the parser rejects it with a `VeriTokSyntaxError`. Parameter names may not be `T` or `F`, and may not repeat.

| Opcode | Syntax | Semantics | Static requirements | Effects |
| --- | --- | --- | --- | --- |
| `mp` | `mp col (x:T -> expr)` | Map over the list `col` | `col: [T]`; `expr: U`; result `[U]` | from `col` and `expr` |
| `fl` | `fl col (x:T -> pred)` | Filter the list `col` | `col: [T]`; `pred: B`; result `[T]` | from `col` and `pred` |
| `gt` | `gt col key` | Index a list or look up a dict | list `[T]` + index `I`, or dict `{K:V}` + key `K` | from the arguments |

**`gt` at runtime, for a missing key or an out-of-range index:**

- If the instruction declares an optional type `T?` (`02: gt 01 "score" : I? !p`), a missing key or index yields `None` (`~`).
- If it declares a non-optional `T` (`02: gt 01 0 : I !p`), a missing key or index raises `VeriTokRuntimeError`.

### 5.3. Control flow, `Res` and `T?`

| Opcode | Syntax | Semantics | Static requirements | Required effects |
| --- | --- | --- | --- | --- |
| `?` | `? cond a b` | Conditional (`a` when `cond` is true, else `b`); only the chosen branch is evaluated | `cond: B`; `a` and `b` compatible | union of the arguments |
| `?ok` | `?ok res_reg` | For `Ok(v)` yields `v`; for `Err(m)` returns `Err(m)` from the whole function immediately | `res_reg: Res[T]` yields `T` (bare `Res` yields `Obj`, verified at runtime); **the function must return `Res`** (or `Obj`) | `!e` |
| `?df` | `?df opt default` | If `opt` is `~`, yields `default`, else the value of `opt`; `default` is evaluated lazily | `opt: T?`; `default: T`; result `T` | union of the arguments |
| `Ok` / `Err` | `Ok val` / `Ok(val)`, `Err msg` / `Err(msg)` | Constructors of the `Res` variants | for `Err`: `msg: S`; result `Res` | from the argument |

### 5.4. Calls to external APIs and user functions

- **External API:** `@<namespace>.<func>#<4_char_hash> <args...> [<name>=<expr> ...]`
  - It must exist in the `Manifest` under `(namespace, func)`.
  - The 4-char hash must match the manifest's exactly (case-insensitively).
  - Argument count, argument types and the return type must match the manifest entry.
  - The entry's effects must be contained in the instruction's effects.
  - **Keyword arguments:** Python parameters with a default and `KEYWORD_ONLY` parameters enter the manifest as `name?=Type` and are passed as `indent=2` (no spaces around `=`; the value may be any parenthesised expression, for example `retries=(+ n 1)`). The name must exist in the manifest — a typo is a phase-1 `TypeValidationError` listing the accepted names. A positional argument may not follow a keyword one, and a name may not repeat.
- **User functions:** `f<id> <args...>` — positional only; a keyword argument is a `VeriTokSyntaxError`.
  - Argument count and types, the return type and the propagation `callee.effects ⊆ instr.effects` are all checked.
  - The VM's call depth defaults to `64` (`max_call_depth`).

### 5.5. The builtin library

These opcodes are **part of the language**, not manifest entries: they have no signature hash (a misspelled opcode is already rejected by the parser) and they cost no prompt budget. All are pure (`!p`); an instruction's required effects are the union of its arguments' and its lambda body's effects.

| Opcode | Syntax | Arguments | Result |
| --- | --- | --- | --- |
| `!` | `! b` | `B` | `B` |
| `ln` | `ln col` | `[T]`, `{K:V}` or `S` | `I` |
| `sm` | `sm col` | `[I]` → `I`, `[F]` → `F` | as shown |
| `mn`, `mx` | `mn col` | `[T]` with `T` orderable (`I`/`F`/`S`) | `T` |
| `srt` | `srt col`, or `srt col (x:T -> key)` | `[T]`; an orderable key | `[T]` |
| `rv` | `rv col` | `[T]` | `[T]` |
| `rd` | `rd col init (acc:A, x:T -> expr)` | `[T]`, `init: A`, body → `A` | `A` |
| `rng` | `rng n`, or `rng a b` | `I` (`[0,n)` or `[a,b)`) | `[I]` |
| `has` | `has col key` | list + element, dict + key, `S` + substring | `B` |
| `kz`, `vz` | `kz d` | `{K:V}` | `[K]` / `[V]` |
| `sp` | `sp s sep` | `S`, `S` (a non-empty separator) | `[S]` |
| `jn` | `jn parts sep` | `[S]`, `S` | `S` |
| `up`, `lo`, `tr` | `up s` | `S` | `S` |
| `sub` | `sub s from to` | `S`, `I`, `I` (Python slice semantics) | `S` |
| `ts` | `ts v` | any value (Python `str()`, so `ts T` is `"True"`) | `S` |
| `tf`, `ti` | `tf v` | `I`/`F`/`B` (`ti` truncates toward zero) | `F` / `I` |

Notes:

- `tf` replaces the `* x 1.0` idiom for going from `I` to `F`.
- `mn` / `mx` of an empty list is a `VeriTokRuntimeError`: there is no sensible value to return.
- `rng` charges the length of its result against the step budget (§8.2), so `rng 100000000` cannot escape the sandbox by allocating memory.
- **There is no `zip`**, because the language has no tuple type and therefore no sensible result type. Pair by index with `rng` + `gt`:

```text
00: ln a : I !p
01: rng 00 : [I] !p
02: mp 01 (i:I -> + (gt a i) (gt b i)) : [I] !p
```

- Parsing a string into a number is deliberately **not** an opcode: it depends on locale and error policy, so it belongs to the host manifest (`bridge.register(int, param_types=["S"], effects="!e")` gives a `Res` entry whose bad input comes back as `Err("ValueError: ...")` and propagates through `?ok`).

---

## 6. The external manifest and the `@py.*` bridge

### 6.1. The signature hash (hallucination protection)

`compute_signature_hash(namespace, name, param_types, return_type, effects, variadic=False, kwarg_types=())` builds a canonical string (`canonical_signature`) and takes the first 4 hex characters of its SHA-256:

```python
sig = f"{namespace}.{name}({','.join(parts)})->{return_type}{format_effects(effects)}"
sig_hash = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:4]
```

Example: `py.sqrt` with one `F` parameter, returning `Res`, with the effect `!e`:
`py.sqrt(F)->Res!e` → SHA-256 prefix → `422a` → called in VeriTok as `@py.sqrt#422a`.

**The effect set is part of the signature.** If a function's trust level changes, its token changes too, so a cached prompt stops validating instead of running under an effect contract that no longer holds. A variadic function appends `...` to the parameter list, and keyword arguments append `name?=Type`. **The docstring is not part of the hash**: editing prose must not invalidate working programs.

The manifest as a whole has its own digest, independent of registration order: `Manifest.digest()` (8 characters, over `Manifest.canonical()`). Inject it together with the manifest (`describe(digest=True)`) and have the model echo it back — a mismatch means the program was written against a different toolset.

### 6.2. Automatic type mapping in `PyBridge`

`PyBridge.register(fn, ...)` inspects `inspect.signature(fn)` and `typing.get_type_hints(fn)`:

| Python annotation | VeriTok type |
| --- | --- |
| `int` | `I` |
| `float` | `F` |
| `str` | `S` |
| `bool` | `B` |
| `None` / `NoneType` | `V` |
| `list` / `list[T]` / `tuple[T]` | `[Obj]` / `[T]` |
| `dict` / `dict[K, V]` | `{Obj:Obj}` / `{K:V}` |
| `Optional[T]` / `T \| None` | `T?` |
| missing / `Any` / `object` | `Obj` |

Notes on `PyBridge`:

- Parameters with a default, and `KEYWORD_ONLY` parameters, become **keyword arguments** (`ManifestEntry.kwarg_types`, rendered as `name?=Type`), so they are reachable from VeriTok. `*args` sets `variadic=True`; `**kwargs` stays unreachable, because no names can be read from it. For C functions without annotations (`math.sqrt`, `json.loads`) pass `param_types=["F"]` explicitly, and override the keyword set with `kwarg_types={"indent": "I"}` (`{}` removes it).
- With `wrap_result=True` (the default) the manifest return type is `Res[T]`, where `T` comes from the callable's return annotation (`-> float` gives `Res[F]`, no annotation gives `Res`, that is `Res[Obj]`).
- **`effects` should always be passed.** Effects cannot be inferred from a Python object, so omitting them assumes the widest set: `!io!st!e`, or `!io!st` without a `Res` channel. Silence therefore costs the caller permissiveness, never safety — a function registered without `effects` can only be called from a VeriTok function that itself declares `!io!st`.
- `ManifestEntry.doc` is filled from the first line of the docstring, and `Manifest.describe()` appends it after `#`, because a model picks the right function far more reliably from a one-line description than from bare types.
- **Exception capture.** Every `@py.*` call runs inside `try ... except Exception as exc`. The exception becomes `Err(f"{type(exc).__name__}: {exc}")` **only where the call site has a `Res` channel** — that is, with `wrap_result=True`, or when the manifest entry's return type is a `Res`. For an entry with `wrap_result=False` returning `I` / `F` / `S`, returning `Err` would inject a `Res` value into a slot of another static type, so a `VeriTokRuntimeError` is raised instead.
- **Phase 2 raises only `VeriTokError`.** Operator faults (`+` on mismatched `Obj` values), Python's recursion limit and any other unexpected host exception are repackaged as `VeriTokRuntimeError` with `__cause__` preserved, so a caller — an LLM repair loop, for instance — can always tell a program fault from an environment failure.

---

## 7. Exception hierarchy

Besides its message, every exception carries where it came from (`function`, `line_label`, `source_line`, `raw`), an optional `hint`, and two methods: `render()` (message, the offending source line with a caret, and the hint) and `to_dict()` (a `kind` / `phase` / `message` / `function` / `line` / `source_line` / `raw` / `hint` payload, for code to branch on without parsing prose).

`StaticValidator.collect(program)` and `VeriTokInterpreter.diagnose(source)` return **every** phase-1 problem in one pass instead of stopping at the first. SSA is what makes this exact: a later line depends only on the **declared** types of the registers it reads, so one bad line does not poison the rest of the function. Syntax errors are recovered per instruction (the line gets a placeholder instruction with its declared type); structural problems — a malformed function header, a missing `r` — stay fatal and come back alone, because recovering from those would mean inventing a program nobody wrote.

```text
VeriTokError
├── VeriTokValidationError          # Phase 1: found BEFORE execution
│   ├── VeriTokSyntaxError          # Malformed syntax
│   ├── LineNumberError             # Broken SSA line continuity
│   ├── RegisterError               # Future, undefined or invalid register
│   ├── TypeValidationError         # Type mismatch
│   ├── EffectViolationError        # Effect contract broken (!p vs !io/!e/!st)
│   └── ManifestError               # Function missing from the API manifest
│       └── SignatureHashError      # Wrong 4-char hash (hallucination detected)
└── VeriTokRuntimeError             # Phase 2: VM fault (division by zero, bad index without T?)
    ├── TypeContractError           # A runtime value contradicts its declared type
    └── ResourceLimitError          # Step, time or call-depth budget exceeded
```

---

## 8. Evaluation order and execution limits

### 8.1. Instructions evaluate eagerly

A function's instructions execute **in order, all of them, unconditionally** — a line label is a position in a sequence, not a jump target. VeriTok has no jumps and no loops, and the only lazy positions are:

- the branches of `?` (`? cond a b` evaluates only the chosen branch), and
- the default of `?df` (evaluated only when `opt` is `~`).

That has a non-obvious consequence for recursion: **a base case on its own line will not stop a recursive call**, because the line holding the call runs anyway. This program never terminates correctly; it runs until `ResourceLimitError`:

```text
f0 (n:I) -> I !p
00: < n 2 : B !p
01: - n 1 : I !p
02: f0 01 : I !p          // runs ALWAYS, before '?' chooses anything
03: ? 00 n 02 : I !p
r 03
```

Recursion must sit **inside a lazy `?` branch**, as a parenthesised subexpression:

```text
f0 (n:I) -> I !p
00: < n 1 : B !p
01: - n 1 : I !p
02: ? 00 0 (+ n (f0 01)) : I !p
r 02
```

### 8.2. Execution budgets

`VeriTokVM` — and `VeriTokInterpreter`, which passes them through — takes four limits:

| Parameter | Default | Meaning |
| --- | --- | --- |
| `max_steps` | `5_000_000` | Evaluated expression nodes. `None` disables it. Exceeding it raises `ResourceLimitError`. |
| `max_seconds` | `None` | Wall-clock budget, checked every 1024 steps. |
| `max_call_depth` | `64` | Depth of the VeriTok call stack. |
| `check_types` | `True` | Runtime verification of declared types (§3.2). |

The depth limit alone is not enough: a function that calls itself twice inside one `?` branch fans out exponentially without ever going deeper than 64 frames (`fib(24)` is about 2.1 million steps; `fib(32)` takes minutes). The step budget is what makes executing generated code **finite** rather than merely shallow.

### Execution boundary

Time limits are cooperative: checked at expression boundaries and after successful host calls. They cannot interrupt a blocking Python callable or a single long-running native operation. There is no hard memory limit. Use a separate process with operating-system resource limits when hard isolation is required. External effects are trusted host declarations; determinism also depends on the registered functions and input values.

## Application execution policy (additive, unreleased)

`ExecutionPolicy` contains `allowed_tools` (qualified names), `allowed_effects` (`io`, `st`, `e`), `max_calls` (`None` or nonnegative integer), and `tool_call_limits` (nonnegative integers for granted names). Empty permissions deny external calls, including pure host calls. Pure language builtins remain available. Configured sets and limits are copied; the resulting object is immutable through its public fields.

`VeriTokInterpreter.guarded()` supplies a deny-by-default policy. Passing `policy=` to `VeriTokInterpreter`, `StaticValidator` or `VeriTokVM` also enables enforcement. Omitting it from the legacy constructor preserves existing behavior. `run`, `compile_and_validate` and `diagnose` propagate the selected entry name into validation.

Before execution the selected entry's declared effects must be a subset of the host ceiling. Every external call in the program, including helper and lambda bodies and unreachable branches, must name a granted tool with permitted manifest effects. This conservative validation does not infer reachability. Zero call limits are rejected statically. Program annotations never grant permissions and diagnostic hints do not recommend widening them in policy mode.

At runtime the VM checks the selected entry and each external call's current manifest effects and grant before invoking it. Nested argument calls consume the same budget. Limits count attempted host invocations, including exceptions, and are shared across internal functions, collection operations, recursion and reentrant invocations of the same VM in the current execution context. Context cleanup runs on success and failure. Independent top-level runs reset call counters. Host calls into a separately configured interpreter are a separate trust boundary.

Static denial raises `PolicyValidationError` (phase 1). Runtime denial raises `PolicyViolationError` (phase 2), before the denied host invocation. Runtime policy failures are not converted into `Err` by the bridge. Nonzero budgets are enforced during execution, so permitted effects can precede a later budget failure. No rollback is implied.

The original steps 1-5 policy API is extended by the argument/context and compiled-plan rules below. Policies do not detect undeclared behavior inside trusted tools or turn cooperative resource limits into hard isolation.

## Argument and context contracts (steps 6-8)

`ArgumentRule(parameter, path=(), min_value=None, max_value=None, allowed_values=None, equals_context=None)` addresses a model parameter by name or source positional index. Paths address dictionaries by string key and lists/tuples by nonnegative index. Missing constrained fields deny a call. Bounds are inclusive finite numbers and exclude bool. Allowlist equality requires the exact scalar type. `equals_context` compares with `ExecutionContext.tenant_id` or a scalar context attribute.

Rules are copied into immutable `ExecutionPolicy.argument_rules`, keyed by granted qualified tools. `require_context=True` rejects a missing context before execution. Static validation checks configured selectors, constant data and captured defaults; dynamic data is checked after evaluation and before invocation. Plan compilation also checks context-dependent constant values and requires every referenced context field to exist. Cyclic constrained data is rejected. Constrained ordinary dict/list/tuple arguments are copied before checking and invocation to keep caller mutations from changing authorized values; opaque host handles are not deep snapshots.

`ExecutionContext` requires a nonempty tenant ID and immutable scalar attributes. Its `tenant_id` field cannot be shadowed in attributes. The VM accepts it only through the host API and prevents replacing it during reentrant execution of the same VM. Host context is explicitly injected into an inspectable keyword-only parameter named by `PyBridge.register(context_parameter=...)`. That parameter is absent from model-visible keyword arguments. Host adapters must perform resource access in the supplied scope; equality of a caller-supplied tenant field is not independent proof of record ownership.

## Full tool contracts and dependency locks

Legacy signature hashing and tokens retain the v0.3 format. `ManifestEntry.contract_document()` defines full schema 1 with the canonical signature, explicit nonempty `behavior_version` (default `"1"`), result-wrapping mode, parameter names/kinds, required keyword parameters, hidden context parameter and captured default values. Defaults use tagged scalar/container encodings, preserving list/tuple distinction, scalar type and dictionary insertion order. Docstrings are excluded. The SHA-256 digest is `entry.contract_digest`.

Defaults are snapshotted at registration. Controlled calls bind and materialize those values explicitly, so changes to Python `__defaults__` or a source mutable default do not change the controlled call. Each invocation gets fresh supported mutable defaults. Unsupported opaque/nonfinite/cyclic defaults remain available to legacy/ordinary calls, but cannot form a full compiled contract; register an explicit wrapper. A compiled tool must have an inspectable signature. This metadata does not hash function code or observe undeclared semantic changes: the adapter owner must update `behavior_version`.

`DependencyLock` schema 1 contains a language version and a mapping from used qualified tool names to full SHA-256 contract fingerprints. `Manifest.dependency_lock(names)` creates one; `to_dict()`/`from_dict()` provide a strict metadata round trip. Validating against a current manifest rejects missing or changed used dependencies and a changed language version. Recompilation with a supplied cache lock validates the reachable used subset and prunes unused lock entries; unrelated changes do not force invalidation.

## Compiled execution plans

`compile_plan(source, entry="f0", context=None, dependencies=None)` is a policy-controlled API even when invoked on a legacy interpreter: without a policy it grants no external capabilities. It captures the registry before validation, computes transitive user-function reachability including both branches and lambda bodies, validates that reachable program, and retains only its bindings/dependencies. Unreachable user functions are pruned. It requires runtime type checks and validates the frozen policy, context and limits.

A `CompiledPlan` freezes its reachable AST/function table, binding table, policy, context, resource limits and dependency lock. Its fingerprint covers source bytes, entry, language version, full dependencies, policy, context and limits. It does not contain a signature of authorization. `to_dict()` is metadata only; no API reconstructs executable callables from it.

`execute_plan(plan, args, context=...)` requires an actual host-created plan. A context-bound plan requires the current request context explicitly, identical to the compiled context. Before effects, current used contracts, policy, language version and resource configuration must match. Execution then uses a fresh VM with the captured bindings, not live registry lookups. A compatible re-registration cannot replace the captured callable. Registry changes during execution do not hot-swap bindings; a new incompatible version blocks the next execution. This is snapshot execution, not instantaneous revocation of an in-flight execution.

The binding snapshot retains callable identities. It cannot freeze their mutable globals, closures, instance state, network services or database contents. Call budgets reset per top-level execution; argument denial, budget exhaustion or a later host failure does not roll back earlier permitted actions. Approval workflows, transaction protocols and idempotency are later work.

## Structured diagnostics and optional model repair (unreleased)

`VeriTokError.to_dict()` includes an additive stable `code` and a structured `details` mapping alongside the existing kind, phase, message and source location. Rendered text remains available for people. Specific codes include `VT_FILTER_PREDICATE`, `VT_RESULT_TYPE`, `VT_CALL_BINDING`, `VT_CONTRACT_STALE`, `VT_CONTEXT_REQUIRED`, and `VT_CONTEXT_FIELD`. Clients should tolerate new codes and detail keys. A filter predicate must return B; the diagnostic suggests `mp` for transformation without changing the program automatically.

The optional `veritok_llm` module accepts complete sources or bounded replacements of existing instructions. It binds patches to a source digest, preserves labels and function scope, and revalidates the whole program. Repair does not widen host policies, run tools, or refresh stale cached dependency locks. Prompt profiles are guidance, not new language restrictions. Short patch IDs and contract hashes are not approval signatures. A compiled candidate still requires separate semantic validation and a host execution decision.
