# Architecture

FlowGuard uses a typed LangGraph state for one run. The command line and FastAPI service share the same graph.

1. `schema.analyze` expands supported local references and builds operation records with JSON schemas and security requirements. Explicit response-link mappings take precedence over a conservative field-name and type heuristic. Ambiguous matches remain candidates. Live suggestions refer to existing mappings and stay advisory.
2. `planning.Planner` creates workflow proposals from the fixture catalog. Offline mode constructs a dependency graph from captures and approved state constraints, then applies a stable topological order. The live provider receives indexed steps and returns typed permutations.
3. `validation.validate` checks the proposal against both the contract and the approved case. A model cannot introduce operations, URLs, commands, request values, or expectations. Valid proposals survive retries. A schema-invalid payload is permitted for an approved negative scenario expecting HTTP 422. A planned 409 tests a catalog-defined business-state rejection.
4. The dispatcher uses `Send` for one worker per workflow in parallel mode. A semaphore and LangGraph concurrency configuration cap fan-out. Sequential mode sends a single worker batch. Workers accumulate observations and return additive state updates. The diagnostic node receives the fan-in.
5. `execution.execute` creates a fresh FastAPI fixture and HTTPX ASGI transport for each scenario. A bounded timeout wraps each ASGI request. GET and HEAD get one additional attempt after a timeout or transport error. Writes are attempted once. Execution stops at the first unexpected failure. Metadata retains route templates, status, timing, and sanitized evidence.
6. `reporting.diagnose` groups evidence by operation, category, and message. Live summaries are advisory for uncertain status and server failures. Reporting computes counts and coverage from graph state. Renderers escape markup from findings.

## Responsibility boundaries

| Module | Inputs and outputs |
|---|---|
| `schema.py` | Local OpenAPI object to typed contract and diagnostics |
| `catalog.py` | Fixture and contract to trusted scenarios |
| `planning.py` | Scenario descriptions and feedback to candidate orderings |
| `validation.py` | Contract and workflow to structured issues |
| `execution.py` | Validated fixture workflow to observations |
| `graph.py` | Orchestration, bounded dispatch, traces, and run report |
| `reporting.py` | Evidence to findings and JSON, Markdown, or HTML |
| `benchmark.py` | Paired runs and ground truth to raw observations and metrics |
| `api.py`, `cli.py` | Local interfaces |

The fixture registry is closed and no execution client opens a socket to a request target. Incoming FastAPI requests select a fixture enum. The run queue and retention bounds limit memory and work in the service process. Provider credentials stay in the client environment. Reports omit authorization headers, response bodies, and resolved route parameters.

The LangGraph routing and fan-out follow the typed state and `Send` patterns. [LangGraph Send reference](https://reference.langchain.com/python/langgraph/types/Send)
