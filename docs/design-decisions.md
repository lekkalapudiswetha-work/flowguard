# Design decisions

## Use typed orderings for model output

The model receives trusted scenario steps in reverse presentation order and predicts an ordering. A structured completion identifies scenarios and indices. The application retains all request and assertion semantics. The validator rejects missing, duplicate, invented, or infeasible step selections. The model can propose which binding should precede another without holding credentials or making requests.

This bounds the model's action space while keeping sequence evaluation meaningful. It limits the amount of workflow discovery possible from a new OpenAPI document.

## Validate the workflow and the API response separately

Schema failures in a generated request belong to planning. Status, response schema, and invariant failures belong to execution evidence. Some negative tests intentionally send a schema-invalid amount or an unsupported application state. The trusted case declares the expected rejection, and a response with that status passes.

Dependency hints have different strengths. OpenAPI links are explicit. Matching names and types yields candidates. Authorization, capture provenance, and approved ordering constraints are deterministic checks. The validator conservatively keeps candidate producer sets when ambiguity remains.

## Use one app instance per scenario

Banking, cart, and task state live in local fixture objects. Fresh instances make sequential and parallel runs comparable and prevent data races across scenarios. ASGI transport removes infrastructure and credential configuration from ordinary evaluation. It also prevents using the engine to make external HTTP requests.

## Separate mutation evidence from application findings

A response mismatch is an application candidate. A matched mutation and a healthy control support benchmark attribution. Failure text is grouped and scrubbed before optional model summarization. The planner has no manifest input.

## Local operational model

The service uses bounded asynchronous jobs and an in-memory run registry, suitable for one local process. A durable deployment would need a database-backed run record, an idempotent queue, retries across process restarts, authenticated callers, and per-tenant resource quotas.
