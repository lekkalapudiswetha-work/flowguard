# FlowGuard

**Multi-agent workflow evaluation for synthetic REST APIs**

FlowGuard turns trusted fixture scenarios into dependency-aware contract tests. It checks a proposed sequence before making any request, runs independent scenarios with bounded concurrency, and diagnoses regressions from observed statuses, response schemas, and business assertions. It also inspects local OpenAPI JSON or YAML documents and reports candidate dependencies.

Endpoint tests often miss errors that only surface after several valid state transitions. In the storefront fixture, for example, the order total is meaningful only after creating a cart and changing its quantity. FlowGuard retains that context in a typed workflow and checks the sequence without entrusting request execution to a model.

## Architecture

```mermaid
flowchart LR
    Start([START]) --> Schema["Schema Analyzer"]
    Schema --> Plan["Test Planner"]
    Plan --> Validate["Deterministic Validator"]
    Validate -- "Repair budget remains" --> Plan
    Validate -- "Accepted scenarios" --> Dispatch["Bounded dispatch"]
    Dispatch --> W1["Workflow worker"]
    Dispatch --> W2["Workflow worker"]
    W1 --> Diagnose["Failure Analyzer"]
    W2 --> Diagnose
    Dispatch -- "No accepted scenarios" --> Diagnose
    Diagnose --> Report["Report Generator"]
    Report --> End([END])
```

| Component | Responsibility |
|---|---|
| Schema Analyzer | Reads OpenAPI 3.x paths, request and response schemas, authentication requirements, local references, and response links. Reports missing or ambiguous producers and potential cycles. Live mode can suggest a mapping from known candidates. |
| Test Planner | Orders trusted positive, boundary, ordinary validation-error, and sign-in scenarios. Offline mode uses a topological sort. Live mode uses Pydantic-structured index proposals from the configured model. |
| Validator | Checks operation, method, request body, bound path values, sign-in order, fixture-state prerequisites, and response capture fields. Returns per-scenario feedback for up to two regeneration rounds by default. |
| Executor | Executes dependent steps in order through HTTPX ASGI transport. Uses LangGraph `Send` and result reducers for independent workflows. Each workflow has a fresh fixture instance and a separate variable store. |
| Failure Analyzer | Classifies evidence and distinguishes test-generation errors, infrastructure failures, and candidate application defects. Live mode can summarize a bounded number of ambiguous status or server failures. |
| Report Generator | Exports JSON, Markdown, and HTML with coverage, validity, findings, timing, token usage, and estimated model cost when rates are configured. |

## Quick start

Use Python 3.11–3.14 and [uv](https://docs.astral.sh/uv/). The dependency lock covers the application and development tools.

```sh
uv sync --locked
uv run flowguard demo --format markdown
uv run flowguard run --fixture banking --count 10 --out report.json
uv run flowguard report report.json --format html --out report.html
uv run flowguard generate --fixture tasks --count 2
uv run flowguard analyze --fixture ecommerce
uv run flowguard analyze --spec ./openapi.yaml
```

`demo` uses the faulty e-commerce fixture by default. A healthy run uses `run` with no fault flag. Add `--sequential` to execute one workflow at a time. Use `--verbose` before the subcommand for run and node timing logs.

| Fixture | Example sequence |
|---|---|
| E-commerce | Create user → sign in → view product → create cart → set quantity → place order → verify total → simulate payment |
| Banking | Create user → sign in → open accounts → deposit → transfer → verify remaining balance and transaction history |
| Tasks | Create user → sign in → create project → add task → move to active → move to done → verify status |

A shortened step from `generate --fixture ecommerce --count 2` looks like this.

```json
{
  "operation": "get_order",
  "method": "GET",
  "status": 200,
  "path": {"order_id": {"variable": "order"}},
  "bearer": {"variable": "token"},
  "assertions": [{"field": "total", "equals": 5}]
}
```

### Live planner

Export `OPENAI_API_KEY` in your shell. For a local environment file, copy `.env.example`, supply the key locally, and pass the file to uv.

```sh
uv run --env-file .env flowguard generate --fixture ecommerce --mode live --count 2
uv run --env-file .env flowguard run --fixture tasks --mode live
uv run --env-file .env flowguard benchmark --live --out benchmarks/live-results
```

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | Required for live CLI runs |
| `FLOWGUARD_MODEL` | Defaults to `gpt-4o-mini` |
| `FLOWGUARD_INPUT_USD_PER_MTOK`, `FLOWGUARD_OUTPUT_USD_PER_MTOK` | Optional prices per million tokens for an estimate |

Live mode sends synthetic scenario metadata to the model provider. The local service accepts offline runs. External OpenAPI files are analysis inputs only. Request execution uses the three built-in fixtures in process, with no caller-supplied target URL.

### Service and containers

```sh
uv run uvicorn flowguard.api:app --host 127.0.0.1 --port 8000
curl -s http://127.0.0.1:8000/health
curl -s -X POST http://127.0.0.1:8000/runs \
  -H 'Content-Type: application/json' \
  -d '{"fixture":"tasks","count":10,"faulty":true}'
```

Use the returned ID with `GET /runs/{run_id}` to poll status. Completed runs expose `/workflows`, `/metrics`, and `/report?format=json|markdown|html`. The service retains recent runs in memory and binds locally in the example. Run `docker compose up --build` for the service or `docker compose --profile fixtures up --build` to include the standalone example APIs on ports 8001–8003. The evaluation engine continues to use isolated in-process fixtures.

## Offline benchmark

Seed 42 generated 120 distinct scenario/input combinations, 40 per fixture. Each strategy was run against the healthy fixtures and nine isolated mutations. Endpoint coverage uses 23 eligible fixture/method/path combinations. See [the measured results](benchmarks/results/summary.md), [raw observations](benchmarks/results/raw.json), and [methodology](docs/evaluation.md).

| Strategy | Endpoint coverage | Initial / final validity | Defect recall | Defect precision |
|---|---:|---:|---:|---:|
| Random endpoint | 4/23 | 42/120 / 42/120 | 1/9 | 1/1 |
| Dependency-aware rules | 23/23 | 120/120 / 120/120 | 9/9 | 9/9 |

The rule-based suite took 3.593 s sequentially and 0.673 s in parallel across the per-fixture medians, a 5.34× speedup. Planning plus validation took 11.6 ms for the dependency-aware strategy and 1.5 ms for the single-step baseline.


```sh
uv run flowguard benchmark --seed 42 --repetitions 3
uv run python scripts/regenerate_benchmark.py benchmarks/results/raw.json
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The checked-in benchmark is offline. The live smoke test was blocked by provider authentication. The fixture suite and its oracles are curated, so their measured recall is evidence about these nine regressions. Benchmark targets are discussed in the evaluation notes.

## Scope and future work

- OpenAPI inspection handles local JSON pointers, JSON body schemas, operation IDs, and a subset of OpenAPI links. External references, recursive schema validation, and general OpenAPI serialization are outside the implemented subset.
- Execution covers the approved fixture operations and scenario inputs. Live planning orders catalog steps. Fixture authentication tests exercise sign-in and authenticated business flows.
- The service runs in one process with bounded queue and history. Durable runs, worker recovery, shared state, and access control would be required for a hosted multi-user deployment.
- Larger held-out fixture suites, frequency-weighted metrics, uncertainty intervals, and measured live-model comparisons are natural extensions.

[Architecture](docs/architecture.md) · [Evaluation](docs/evaluation.md) · [Design decisions](docs/design-decisions.md) · [Interview guide](docs/interview-guide.md) · [MIT license](LICENSE)
