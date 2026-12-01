# Project 3: API migration and contract control

Question: does the manifest/hash/effect approach catch stale generated code reliably, and can a model repair it at an acceptable cost?

Three repair tasks: rename discount's percent keyword to pct; remove a formerly permitted write from a read-only operation; correct a string concatenation to integer addition. Additional fixed probes exercise stale signature tokens and changed effect contracts.

VeriTok validates per-call signature hashes. The strongest Python baseline checks a full manifest digest and effect permissions, in addition to mypy. These mechanisms have different granularity: a full digest can reject a cache because an unrelated tool changed. Passing a stale contract with unchanged observable output is reported as an accepted stale contract, not as a harmful write. An additional unchanged-program control modifies only an unused tool, measuring conservative rejection by the whole-manifest guard.

Metrics: stale contracts accepted, first-call rejection, false rejection of valid references, successful migration on holdouts, repair attempts, tokens and time. Simulated writes are measured separately from contract violations.

Proposed product gate: all explicit stale-contract conformance probes rejected with no valid-reference rejections; generation must then show a worthwhile cost or reliability benefit over guarded Python on a substantially larger migration set.

Run: `.venv-bench/bin/python benchmarks/run.py --project 03_contracts`. Use `--mode live --repeats 5` to test migration generation.

Results: [`results-mechanisms.json`](results-mechanisms.json), [`results-live-pilot.json`](results-live-pilot.json), and the combined [decision report](../RESULTS_PL.md). The live pilot covers one scenario per project; mechanism tests cover all three.
