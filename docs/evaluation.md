# Evaluation protocol

## Dataset and comparisons

The catalog contains 10 scenario shapes per fixture and four synthetic input variants per shape for 120 distinct cases. E-commerce, banking, and tasks are the three fixed domains. Seed 42 samples one approved step per case for the random endpoint baseline. The rule-based planner uses all cases and orders dependencies and fixture-state constraints.

With valid OpenAI access, `--live` adds one-pass LLM proposals and LLM proposals with deterministic feedback and up to two repair rounds. Both strategies use the execution gate. One-pass measures what the provider proposes initially. Hybrid measures how many accepted cases survive or are recovered by feedback. The offline baseline and rule strategy have no provider calls.

Each accepted suite is evaluated on the healthy fixture and on each of that domain's three single-fault variants. Every workflow gets an isolated application instance. Each mutation is scored from the normalized observed operation and category. For example, a duplicate deposit entry is observed through a history-count assertion. The manifest is consumed only by benchmark scoring. Each healthy finding contributes a false-positive candidate once per fixture. A candidate reproduced in the healthy control does not count as a detection of a mutation.

## Metrics

| Metric | Definition |
|---|---|
| Endpoint coverage | Unique fixture/method/path combinations receiving a response in the healthy run, divided by 23 eligible combinations |
| Initial validity | Proposals accepted on their first pass divided by intended scenarios, with missing proposals counted as invalid |
| Final validity | Accepted plans following bounded repair divided by the same denominator |
| Seeded defect recall | Distinct isolated mutations detected, divided by nine seeded mutations |
| Defect precision | True mutation findings divided by the sum of true and unique false findings, including healthy-control findings |
| Generation time | Wall time from proposal generation through validation and any repair, excluding schema extraction, catalog construction, and fixture execution |
| Generation change versus endpoint baseline | Baseline generation time minus strategy generation time, divided by baseline generation time, multiplied by 100. A negative value means slower generation. |

Execution timing compares the same accepted rule-based plans under serial and bounded parallel dispatch, alternating order across three repetitions. The reported suite time adds the median of each fixture's repetitions. The ASGI fixture simulates 3 ms of asynchronous delay per request. Latency and parallel speedup depend on workload and host. No concurrent model-generation optimization was tested, so the proposed 38% generation-time reduction has no corresponding measurement.

## Reproduce

```sh
uv run flowguard benchmark --seed 42 --repetitions 3
uv run python scripts/regenerate_benchmark.py benchmarks/results/raw.json
```

The [summary table](../benchmarks/results/summary.md) and [plot](../benchmarks/results/benchmark.png) are regenerated from [raw JSON](../benchmarks/results/raw.json). Expanded [CSV metrics](../benchmarks/results/summary.csv) retain counts and generation times.

The 92% coverage, 87% validity, and 83% recall figures in the project brief were goals. Curated operations, assertions, and isolated mutations make the suite a regression measurement. A useful generalization study would add independently authored scenarios, hidden mutations, and a larger sample across APIs. Variants of one template are correlated. Live model performance is unmeasured because the smoke call returned an authentication error.
