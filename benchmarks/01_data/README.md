# Project 1: Order and data transformations

Question: does VeriTok improve generation of small, pure business rules enough to offset prompt and runtime overhead?

Three tasks: invoice totals with missing fields, normalization of customer names, and weighted aggregates. Each has a public worked input and held-out empty, Unicode, negative or incomplete-input cases. References are supplied in both languages.

Mutation controls: wrong return type and a constant answer that passes the public example but fails holdouts. The latter establishes that static validation does not establish semantic correctness.

Metrics: first-generation and final holdout success, static rejections, wrong answers, input/output tokens, generation time, validation and execution time. All Python arms share the same initial sample. Hidden cases never select a repair.

Proposed product gate: at least 95% final holdout success on a larger customer-derived set, then either a 20% lower token/time cost per successful rule or an operational advantage a customer values. This is a proposed decision criterion, not a result of the small pilot.

Run: `.venv-bench/bin/python benchmarks/run.py --project 01_data` for mechanism probes. Add `--mode live --repeats 5` for local model generation.

Results: [`results-mechanisms.json`](results-mechanisms.json), [`results-live-pilot.json`](results-live-pilot.json), and the combined [decision report](../RESULTS_PL.md). The live pilot covers one scenario per project; mechanism tests cover all three.
