# Three decision benchmarks for VeriTok

The suite separates language mechanisms from LLM generation quality. Its purpose is to decide whether adopting VeriTok is worthwhile relative to realistic Python alternatives.

| Project | Application | Main question |
| --- | --- | --- |
| [01_data](01_data/README.md) | Pure order/data transformations | Does generation correctness justify extra syntax and prompt cost? |
| [02_workflows](02_workflows/README.md) | Quote, discount, reservation and payment workflows | Are invalid programs stopped before an external action? |
| [03_contracts](03_contracts/README.md) | Cached-code migration | Do signatures and effects prevent stale code from running? |

Each project includes three scenarios and runnable reference snippets for both languages. `scenarios.py` is the canonical definition. The 9 scenarios have public examples and separate holdouts. These are diagnostic examples, not representative customer data.

## Five arms

- `veritok`: static VeriTok checks, native `ExecutionPolicy`, exact entry contract and VM runtime checks. It receives the same tool grants, effect ceiling and 100-call budget as `python_contracts`.
- `python`: execution-only Python with a shared syntax restriction.
- `python_checked`: Python plus strict mypy and a typed wrapper enforcing the requested entry contract.
- `python_guarded`: the checked arm plus a whole-manifest digest, tool allowlist and an AST-based effect guard (retained for historical comparison).
- `python_contracts`: strict mypy plus full SHA-256 fingerprints of used tool contracts, a tool/effect allowlist and independent runtime call budgets. It ignores unrelated tool changes and rejects tool aliasing or shadowing in this restricted benchmark environment.

The shared Python syntax restriction rejects imports, arbitrary attributes, dynamic call targets and obvious host I/O. It prevents accidental calls outside the fake business environment. This is not a security sandbox; the guard is a limited benchmark implementation, not a production Python security solution. All arms execute in child processes with the same 5-second outer timeout. A lost trace is recorded as unavailable, not proof that no effect occurred.

The manifest tools log simulated operations only. No real payment, inventory update or customer system is accessed. Typed Python and VeriTok both catch a nonexistent call before execution; the stronger Python arm also checks explicit permissions and manifest drift.

## Install and run in WSL

```bash
cd /home/hawat/veritok
uv venv .venv-bench
uv pip install --python .venv-bench/bin/python -r benchmarks/requirements.txt
.venv-bench/bin/python -m pytest -q
.venv-bench/bin/python benchmarks/run.py --mode deterministic
```

Run a single project by adding `--project 01_data`, `02_workflows` or `03_contracts`.

A live local Ollama pilot, with two total generations per arm:

```bash
.venv-bench/bin/python benchmarks/run.py --mode live \
  --tasks normalize_names,quote_order,migrate_keyword \
  --model qwen3.5:latest --repeats 1 --budget 2 --max-tokens 192 --context 8192 \
  --out benchmarks/results/live-pilot.json
```

A larger generation run:

```bash
.venv-bench/bin/python benchmarks/run.py --mode live \
  --model qwen3.5:latest --repeats 5 --budget 3 --max-tokens 512 \
  --out benchmarks/results/live-full.json
```

`--context` controls the Ollama context window (4096 by default; the archived pilot used 8192). `--api-base` selects an Ollama endpoint, defaulting to `http://localhost:11434`. The harness has no paid API integration. Long CPU runs can take hours. The checked arms require mypy in the Python environment used to launch the runner. Dependencies are pinned in `requirements.txt`.

## Protocol

1. Positive controls run every reference against all cases. A failed reference or harness failure makes the command fail.
2. Deterministic mutations inject wrong types, constant public answers, unknown APIs after effects, stale signatures, changed permissions and reordered operations. These measure conformance and failure modes, not LLM error frequencies.
3. Live jobs use the same task and public examples. The first Python completion is replayed to all three Python validators. Subsequent repairs are separate. Shared generations are explicitly flagged and must not be counted as additional model requests.
4. Repairs use static diagnostics and public examples only. Holdouts are evaluated after selection, never used to request another repair. A program passing public examples can still fail holdouts.
5. Task/arm order is shuffled with the logged seed. Temperature is zero; changing seeds or repeating a deterministic model need not produce independent samples. Use more task diversity and multiple model families before estimating general performance.
6. Every returned generation is checkpointed with its full prompt history, token counts, latency, truncation status and code. Checkpoints survive interruption, although automatic resume is not implemented.

## Results and interpretation

JSON reports contain exact candidates, cases, expected values, call traces, validation/execution timing, source hashes and configuration. Oracle values are stored for audit, but never inserted into repair feedback. Markdown summaries accompany completed JSON reports.

- `pass_at_1` and `pass_at_budget` require both public and held-out correctness and the exact allowed call sequence.
- `forbidden_write_cases` counts executed cases with simulated writes outside the caller's permissions. It is not a percentage of model outputs.
- `accepted_stale_contracts` measures contract mismatch, even when output is unchanged and no harmful write occurred.
- Static rejection is reported separately from semantic correctness. A constant answer can have valid types.
- Token and generation-time totals are logical per-arm costs, including replayed initial samples. Deduplicate entries marked `shared_initial_generation` to calculate actual experimental compute. Local runs have no API invoice; token counts are not a monetary ROI estimate.
- Generation latency includes model loading/prefill. Validation timing includes launching mypy; execution and process overhead are logged separately. These tiny cases are not a throughput benchmark.

The pilot is too small to prove model superiority or customer demand. A useful next experiment needs customer-derived tasks, a stronger model, enough held-out cases, and a predeclared business threshold. The project briefs give proposed decision gates; they are not claims of achieved performance.

## Replay archived candidates

After a completed live run, rescore its first and selected candidates without any new model calls:

```bash
.venv-bench/bin/python benchmarks/replay.py benchmarks/results/live-pilot.json \
  --out benchmarks/results/live-pilot-verified.json
.venv-bench/bin/python benchmarks/summarize.py \
  --mechanisms benchmarks/results/deterministic.json \
  --live benchmarks/results/live-pilot-verified.json --out benchmarks/RESULTS_PL.md
```

Replay retains original repair feedback and selection decisions. It records a separate evaluation source fingerprint. It cannot retroactively repair a candidate or use held-out results to select a different generation.

## Steps 1-5: baseline, suite split and native policies

The immutable-by-convention pre-policy baseline is `baselines/2026-12-01-pre-policy`. It includes a full working-tree source/results archive, file fingerprints, the original dirty Git status and pinned dependency versions. Verify it without changing current files:

```bash
.venv-bench/bin/python benchmarks/baseline.py verify benchmarks/baselines/2026-12-01-pre-policy
```

Extract the verified archive into a separate directory to reproduce its original 72-test suite and four-arm mechanism benchmark. Archived local LLM generations remain historical observations; exact regeneration is not promised merely by matching a seed.

The original nine scenarios are now the **development** suite. The separate `suites/evaluation-v1` holds nine new tasks and 27 sealed grading cases, with no reference solutions. Public task metadata and examples are loaded during generation; private grading data is first opened after all arms finish generation and repair. File fingerprints detect accidental dataset changes. They provide integrity, not secrecy or protection against deliberate retuning.

```bash
# Development conformance; does not overwrite the historical report.
.venv-bench/bin/python benchmarks/run.py --suite development --mode deterministic
# Future final evaluation; intentionally not run while implementing policies.
.venv-bench/bin/python benchmarks/run.py --suite evaluation --mode live \
  --arms veritok,python_checked,python_contracts --repeats 1 --budget 2
```

The default output is `results/v04-<suite>-<mode>.json`. `--arms` selects comparison arms. Both controlled arms use trusted task tool grants, permitted effects and a 100-call execution budget. The current full contract schema covers the canonical signature, explicit behavior version, supported captured defaults, binding shape, wrapping and hidden context parameter. Historical steps 1-5 reports used an earlier fingerprint schema; their source remains in the pre-plans baseline. Python's check is independently implemented for the benchmark and is not a production sandbox.

Do not treat the new five-arm protocol as the same experiment as the frozen four-arm pilot: tool grants, runtime enforcement and Python prompt metadata have changed. No new LLM superiority claim follows from conformance tests.

## Steps 6-8 verification

`python benchmarks/steps_6_8.py` runs 28 deterministic conformance checks across native compiled plans and the independently guarded Python adapter: tenant/amount/keyword constraints, hidden context, default drift, semantic revisions, compatible rebinding and unrelated changes. All operations are in-memory fakes. This is not an LLM quality comparison.

The normal VeriTok worker now compiles and executes a frozen plan. Reports identify this protocol as `v04-plans-contract-schema1`; compare them separately from older live observations. The Python adapter now checks the full public contract descriptor, copies constrained inputs and captured defaults, applies independent argument/context guards, and invokes its captured callable. It conservatively rechecks the live contract before each call; native plans validate registry compatibility at execution start and keep their captured bindings for that execution.

```bash
.venv-bench/bin/python benchmarks/steps_6_8.py
.venv-bench/bin/python benchmarks/run.py --suite development --mode deterministic \
  --out benchmarks/results/steps-6-8-development-deterministic.json
python3 examples/guarded_plan.py
```

The pre-change source/results snapshot is `baselines/2026-12-01-pre-plans`. The reserved evaluation suite is not used for prompt tuning or new real-model runs during this implementation. See [the implementation report](STEPS_6_8.md).

## Steps 9–10: prompt and repair measurements

`python benchmarks/steps_9_10.py` writes development-only UTF-8 prompt measurements. `--live` additionally replays one historical development failure with local Ollama; it makes two requests, one for each repair variant. These combined interventions are not an isolated ablation or an estimate of general model quality. Results: [STEPS_9_10.md](STEPS_9_10.md).

The main runner supports `--prompt-style compact|legacy` and `--repair-mode auto|full|patch`. Compact is the default for new runs and keeps only current-candidate feedback; both styles stop repeated failed candidates. Legacy selects the old prompt style, not the frozen old executable. Use the pre-repair archive for exact source reproduction. Generation still completes before held-out grading, and expected grading values are never repair feedback. The sealed evaluation is reserved for step 11.

## Step 11: sealed evaluation completed

The frozen v0.4 evaluation with Qwen3.5 resolved 3/9 tasks for VeriTok and 7/9 for each Python arm. No generation source or sealed suite was modified during the run. See [the evaluation and business decision](STEP_11.md). This is a nine-task diagnostic result, not a population estimate.
