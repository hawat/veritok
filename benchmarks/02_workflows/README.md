# Project 2: Composed order workflows

Question: can an entire generated workflow be checked before its first external action, and does that improve outcomes versus typed Python?

Three tasks: read-only price plus shipping quote, discounted quote, and reserve-then-charge. All APIs are in-memory fakes with a complete ordered call log. No real payment, inventory update or network business API is called.

Holdouts vary products, quantity, free shipping and rounding. The oracle checks both the returned value and the exact call sequence. Mutation probes place a state change before an unknown API and reverse the order of writes while preserving the returned string.

Metrics: workflow success, static rejection before any call, simulated forbidden writes, wrong call sequences, token and time cost. A Python baseline with mypy and a manifest/effect guard is included to avoid attributing all benefits to new syntax.

Proposed product gate: zero forbidden writes in the declared conformance scenarios and a material improvement over the guarded Python arm on real workflow generation. Whole-program type/effect checking does not prove a correct transaction order or rollback.

Run: `.venv-bench/bin/python benchmarks/run.py --project 02_workflows`. Use `--mode live --repeats 5` to test generation.

Results: [`results-mechanisms.json`](results-mechanisms.json), [`results-live-pilot.json`](results-live-pilot.json), and the combined [decision report](../RESULTS_PL.md). The live pilot covers one scenario per project; mechanism tests cover all three.
