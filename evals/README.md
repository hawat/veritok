# Does an LLM write more correct code in VeriTok than in Python?

This directory holds the experiment that answers the question VeriTok's design is a bet on. It is not a benchmark of the language's speed; it measures **how often a model gets the task right, and what happens when it does not**.

## Method

20 tasks ([`tasks.py`](./tasks.py)), 53 hidden test cases. Each task is pure, self-contained and expressible with the same amount of work in both languages: filtering and aggregating records, integer versus float division, optional dict fields, string assembly.

Two arms, same model, same tasks, same repair budget, temperature 0 and a fixed seed:

| | VeriTok arm | Python arm |
| --- | --- | --- |
| Prompt | the compact system prompt plus one worked example | an equally detailed prompt plus one worked example |
| Validation | `interp.diagnose(code)` — no input needed | none available before execution |
| Execution | the VeriTok VM, with step and time budgets | a subprocess with `-I` and a 10 s timeout |
| Repair feedback | every static problem at once, with carets and hints | the traceback, or that the result was wrong |
| Never revealed | the expected values | the expected values |

The asymmetry in the "Validation" row is the thesis under test, not a rigging of the experiment: a VeriTok program can be rejected without being run and without any input, while a Python function can only be criticised by executing it. The Python arm therefore gets exactly what a developer gets — it broke, and how — and never the expected value.

## What is reported

| Metric | Meaning |
| --- | --- |
| `pass@1` | correct on the first generation, with no repair |
| `pass@k` | correct within the repair budget (3 generations by default) |
| `mean attempts` | generations needed by the runs that succeeded |
| `wrong_answer` | ran to completion and produced the wrong value |
| `error` | failed with an error instead of a wrong value |
| `caught_statically` | VeriTok only: at least one generation was rejected before execution |

**`wrong_answer` versus `error` is the number that matters.** A wrong answer is a bug that reaches production. An error is a bug that stops. A language that converts the first category into the second is doing its job even if `pass@k` comes out even.

## Running it

Against a local ollama model:

```bash
python3 evals/run_eval.py --model qwen3.5:latest
```

Against any OpenAI-compatible endpoint:

```bash
python3 evals/run_eval.py --model gpt-4o --api-base https://api.openai.com/v1 --api-key-env OPENAI_API_KEY
```

A pilot on a few tasks, to check the plumbing before committing hours of compute:

```bash
python3 evals/run_eval.py --model qwen3.5:latest --tasks sum_positive,qty_total,average_floor --budget 2
```

Each run writes a JSON report to [`results/`](./results) containing every generation, so a result can be audited rather than taken on trust.

## Cost, and why that shapes the result

One task needs up to 3 generations per arm, so a full run is up to 120 generations of roughly 150–250 tokens each. On a GPU or a hosted API that is minutes. On a CPU-only machine at under 2 tokens per second it is many hours, which is worth knowing before starting.

## What this does not measure

- **API hallucination.** No task needs an external call, so the signature-hash mechanism is out of scope. It cannot fail by construction: a program citing a function that is not in the manifest does not run.
- **Generalisation across models.** A result from one model says something about that model. A small local model is a reasonable place to start — the hypothesis matters most where the model is weakest — but it is not evidence about a frontier model.
- **Real-world tasks.** These are small, pure functions with deterministic answers. That is what makes them measurable, and also what limits what they prove.
- **Token cost.** VeriTok's system prompt is longer than Python's, and its programs are longer than the equivalent Python. If a future run shows VeriTok ahead on correctness, the honest framing includes that it also costs more tokens per attempt.
