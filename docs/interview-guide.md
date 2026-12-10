# Interview guide

## Explain the system in a minute

FlowGuard evaluates dependent API scenarios with a LangGraph pipeline. The analyzer extracts a typed contract, the planner proposes an order for trusted fixture steps, the validator checks it, and isolated workers execute it. A separate evaluator measures whether observations identify known regressions.

## Walk through the cart example

Show the user ID capture and sign-in step first. A later step binds the bearer token, creates a cart, sets quantity, and places an order. The order must follow both cart creation and the quantity change. The first dependency comes from a response binding. The second is a state transition in the fixture catalog. The order ID is carried forward to a total assertion.

## Describe the trade-offs

| Question | Points to cover |
|---|---|
| How do you infer dependencies? | Prefer response links, then name and JSON type matches. Surface missing or ambiguous producers. Keep state semantics explicit when OpenAPI cannot express them. |
| How do you prevent planner hallucinations? | Use structured index outputs and membership checks. Keep endpoint, method, values, assertions, and transport under deterministic control. Limit regeneration and retain accepted plans. |
| What does parallelism buy? | Steps within one workflow must remain ordered. Independent workflows use separate fixture instances and bounded graph fan-out. The timing benchmark measures latency overlap in ASGI, with a controlled async delay. |
| What evidence supports a defect? | A status mismatch, schema keyword violation, or invariant failure supports a candidate. Paired controls and single-fault variants support recall and precision attribution. |
| Why can recall be 100% here? | The evaluation contains nine seeded regressions and curated oracles. The sample measures fixture behavior. Broader generalization requires independent suites and new applications. |
| What would you scale first? | Persist run and step outcomes, place jobs on a durable queue, isolate workers, cache contract analysis, and throttle provider requests. Add held-out evaluation cases before expanding model autonomy. |
