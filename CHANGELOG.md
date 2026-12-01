# Changelog

All notable changes to VeriTok. Versions follow [Semantic Versioning](https://semver.org/),
where a breaking change means **a program or a cached LLM prompt written for the
previous version may stop validating**.

Two things are part of the public contract and are called out explicitly whenever
they change: the **SSA source syntax** and the **4-char API signature hash**, since
the hash is embedded in every generated program and in every system prompt.

## [0.3.0]

Language surface: the standard library a generated program needs, so it no longer
has to be injected through the manifest.

### Added
- Logical operators `&`, `|` and `!`. `&` and `|` **short-circuit**, which is what
  makes the guard idiom work: `& (has r "qty") (> (gt r "qty") 0)`.
- 21 pure builtin opcodes, part of the language rather than manifest entries (no
  signature hash to copy, no prompt budget): `ln`, `sm`, `mn`, `mx`, `srt`, `rv`,
  `rd`, `rng`, `has`, `kz`, `vz`, `sp`, `jn`, `up`, `lo`, `tr`, `sub`, `ts`, `tf`,
  `ti`.
- Multi-parameter lambdas, which is what `rd` (fold) needs:
  `rd col init (acc:A, x:T -> expr)`.
- Keyword arguments to `@ns.func` calls. Python parameters with defaults and
  `KEYWORD_ONLY` parameters are now reachable (`@py.dumps#a797 00 indent=2`)
  instead of being silently dropped; a misspelled name is a phase-1 error that
  lists the accepted ones.
- Float literals with an exponent or a bare dot: `1e3`, `.5`, `2.`, `-1.5e-2`.

### Changed (breaking)
- The signature hash now covers keyword arguments, so a callable with optional
  parameters gets a new token.

### Deliberately not added
- `zip`: the language has no tuple type, so it would have no sensible result
  type. Pair two lists by index with `rng` + `gt`.
- String-to-number parsing: it depends on locale and error policy, so it belongs
  to the host manifest (`register(int, param_types=["S"], effects="!e")`).

## [0.2.0]

Soundness: the places where the static guarantees did not actually hold.

### Added
- `Res[T]` carries the payload type, so `?ok` is checked statically. `PyBridge`
  derives it from the Python return annotation (`-> float` becomes `Res[F]`);
  bare `Res` stays `Res[Obj]`.
- A runtime type contract: the declared type of every instruction, call argument
  and entry argument is verified during execution (`TypeContractError`). This is
  what makes `Obj` a dynamically checked type instead of a hole in the type
  system — an `Obj` that lies now fails on the line that declared it.
- Execution budgets `max_steps` (default 5,000,000), `max_seconds` and the
  already-present `max_call_depth`, all reachable through `VeriTokInterpreter`
  (`ResourceLimitError`). The call-depth limit alone was not enough: a function
  that calls itself twice inside a `?` branch fans out exponentially without ever
  going deeper than 64 frames.
- `Manifest.digest()`, an 8-char digest of the whole toolset, and docstrings in
  `Manifest.describe()`.

### Changed (breaking)
- `PyBridge.register()` no longer guesses effects from the function name. Without
  an explicit `effects=` the widest set is assumed (`!io!st!e`, or `!io!st` with
  no `Res` channel). Previously a six-name allowlist meant that `fetch_url` or
  `delete_file` entered the manifest as a plain `!e`.
- The signature hash now covers the effect set and `variadic`, so a change in a
  function's trust level changes its call token and a stale prompt fails loudly
  instead of running under an effect contract that no longer holds.
  `@py.sqrt(F)->Res` with `!e` is `#422a`.

## [0.1.1]

Correctness fixes to 0.1. Nothing was added.

### Fixed
- String literals were corrupted: the `unicode_escape` path decoded UTF-8 bytes
  as latin-1, so `"zażółć"` came out as mojibake. Escape handling is now done on
  text, Python-compatible, with malformed `\x`/`\u` reported as a syntax error.
- A register reference and an integer literal could silently mean the same token:
  after line `10:` existed, `+ 10 10` read register 10 twice. **Breaking:** line
  labels now require a leading zero (`00`..`09`, then `010`, `011`), which makes
  the distinction total and context-free — every zero-padded token is a register,
  every other integer is a literal.
- Phase 2 could escape with a raw Python exception (`TypeError` from an operator
  on `Obj` values), which broke the documented self-repair loop. Everything is
  now wrapped in `VeriTokRuntimeError` with the cause preserved.
- An exception from a bridge call could inject `Err` into a slot statically typed
  as `F`. It is converted to `Err` only where the call site has a `Res` channel.

## [0.1.0]

Initial language: SSA syntax, static types, the effect lattice
`required ⊆ declared ⊆ function`, hash-verified external API calls, the `@py.*`
bridge and the VM.
