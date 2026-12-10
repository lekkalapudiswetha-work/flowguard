from collections import Counter
from html import escape
from typing import Literal

from .models import Contract, ContractModel, Diagnosis, Outcome
from .planning import Planner, Summary

RECOMMENDATIONS = {
    "authentication_failure": "Compare the sign-in result and the documented session requirements.",
    "authorization_failure": "Verify that the authenticated fixture identity owns the resource.",
    "input_validation_failure": "Compare server-side request validation with the request contract.",
    "schema_mismatch": "Compare the response serializer with the declared response schema.",
    "dependency_failure": "Check persisted state from the preceding successful steps.",
    "business_logic_violation": "Check the calculation or state transition for the indicated field.",
    "unexpected_status": "Compare the handler status code with the expected scenario outcome.",
    "server_failure": "Inspect server errors for the indicated operation and scenario.",
    "timeout": "Investigate fixture scheduling and request latency.",
    "network_failure": "Check the request transport.",
    "invalid_test_generation": "Review the scenario proposal and deterministic validation feedback.",
}


class Report(ContractModel):
    run_id: str
    fixture: str
    mode: Literal["offline", "live"]
    execution_mode: Literal["sequential", "parallel"]
    generated: int
    executed: int
    passed: int
    failed: int
    invalid: int
    initially_valid: int
    finally_valid: int
    initial_valid_rate: float
    final_valid_rate: float
    endpoint_coverage: float
    covered_operations: list[str]
    eligible_operations: int
    method_coverage: dict[str, dict[str, int]]
    generation_seconds: float
    execution_seconds: float
    tokens: dict[str, int]
    estimated_llm_cost_usd: float | None
    model_errors: int
    failure_categories: dict[str, int]
    findings: list[Diagnosis]


async def diagnose(
    outcomes: list[Outcome], invalid: int, planner: Planner
) -> list[Diagnosis]:
    evidence = Counter(
        (obs.operation, obs.category, obs.evidence)
        for outcome in outcomes
        for obs in outcome.observations
        if obs.category and obs.evidence
    )
    if invalid:
        evidence[
            (
                "planner",
                "invalid_test_generation",
                "No validated proposal after bounded planning",
            )
        ] = invalid
    findings = []
    for (op, category, detail), count in sorted(evidence.items()):
        attribution = "application_candidate"
        if category in {"timeout", "network_failure"}:
            attribution = "infrastructure"
        elif category == "invalid_test_generation":
            attribution = "test"
        findings.append(
            Diagnosis(
                operation=op,
                category=category,
                evidence=detail,
                attribution=attribution,
                count=count,
                recommendation=RECOMMENDATIONS[category],
            )
        )
    if planner.client is not None:
        ambiguous = [
            f for f in findings if f.category in {"unexpected_status", "server_failure"}
        ]
        for finding in ambiguous[:3]:
            result = await planner.structured(
                Summary,
                [
                    (
                        "system",
                        "Summarize the observed contract regression. State uncertainty. "
                        "Use only the supplied evidence and avoid speculative causes.",
                    ),
                    ("human", finding.model_dump_json()),
                ],
            )
            if result:
                finding.model_summary = result.text
    return findings


def fraction(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def build_report(
    *,
    run_id,
    fixture,
    mode,
    parallel,
    contract: Contract,
    generated,
    initial,
    final,
    outcomes,
    findings,
    generation_seconds,
    execution_seconds,
    planner,
):
    covered = {
        o.operation for w in outcomes for o in w.observations if o.actual is not None
    }
    pairs = {(op.method, op.path) for op in contract.operations.values()}
    exercised = {
        (contract.operations[op].method, contract.operations[op].path) for op in covered
    }
    method_coverage = {}
    for method in sorted({method for method, _ in pairs}):
        method_coverage[method] = {
            "covered": sum(m == method for m, _ in exercised),
            "eligible": sum(m == method for m, _ in pairs),
        }
    categories = Counter()
    for finding in findings:
        categories[finding.category] += finding.count
    # Configured estimates should use prices applicable to the selected model and account.
    cost = 0.0 if mode == "offline" else None
    if mode == "live" and planner.tokens:
        import os

        rates = [
            os.getenv(f"FLOWGUARD_{kind}_USD_PER_MTOK") for kind in ("INPUT", "OUTPUT")
        ]
        if all(rate is not None for rate in rates):
            cost = sum(
                float(rate) * planner.tokens[f"{kind}_tokens"] / 1_000_000
                for rate, kind in zip(rates, ("input", "output"), strict=True)
            )
    return Report(
        run_id=run_id,
        fixture=fixture,
        mode=mode,
        execution_mode="parallel" if parallel else "sequential",
        generated=generated,
        executed=len(outcomes),
        passed=sum(w.passed for w in outcomes),
        failed=sum(not w.passed for w in outcomes),
        invalid=generated - final,
        initially_valid=initial,
        finally_valid=final,
        initial_valid_rate=fraction(initial, generated),
        final_valid_rate=fraction(final, generated),
        endpoint_coverage=fraction(len(exercised), len(pairs)),
        covered_operations=sorted(covered),
        eligible_operations=len(pairs),
        method_coverage=method_coverage,
        generation_seconds=generation_seconds,
        execution_seconds=execution_seconds,
        tokens=dict(planner.tokens),
        estimated_llm_cost_usd=cost,
        model_errors=planner.model_errors,
        failure_categories=dict(categories),
        findings=findings,
    )


def render(report: Report, format_: str) -> str:
    if format_ == "json":
        return report.model_dump_json(indent=2)
    summary = [
        ("Fixture", report.fixture),
        ("Mode", report.mode),
        ("Execution", report.execution_mode),
        ("Generated / executed", f"{report.generated} / {report.executed}"),
        (
            "Passed / failed / invalid",
            f"{report.passed} / {report.failed} / {report.invalid}",
        ),
        ("Endpoint coverage", f"{report.endpoint_coverage:.1%}"),
        ("Method coverage", report.method_coverage),
        (
            "Initial / final validity",
            f"{report.initial_valid_rate:.1%} / {report.final_valid_rate:.1%}",
        ),
        ("Generation seconds", f"{report.generation_seconds:.4f}"),
        ("Execution seconds", f"{report.execution_seconds:.4f}"),
        ("LLM tokens", report.tokens),
        ("Estimated LLM cost in USD", report.estimated_llm_cost_usd),
        ("Failure categories", report.failure_categories),
    ]
    findings = [
        (
            f"{f.operation} / {f.category} ({f.count}, {f.attribution})",
            f"{f.evidence}. {f.recommendation}"
            + (f" {f.model_summary}" if f.model_summary else ""),
        )
        for f in report.findings
    ]
    if format_ == "markdown":

        def md(value):
            return escape(str(value)).replace("|", r"\|").replace("\n", " ")

        rows = [f"# FlowGuard · {report.run_id}", "", "| Metric | Value |", "|---|---|"]
        rows.extend(f"| {key} | {md(value)} |" for key, value in summary)
        rows.extend(["", "## Findings", ""])
        rows.extend(f"- **{md(key)}** — {md(value)}" for key, value in findings)
        return "\n".join(rows) + "\n"
    if format_ == "html":
        rows = "".join(
            f"<tr><th>{escape(k)}</th><td>{escape(str(v))}</td></tr>"
            for k, v in summary
        )
        items = "".join(
            f"<li><strong>{escape(k)}</strong> — {escape(v)}</li>" for k, v in findings
        )
        return (
            "<!doctype html><html lang='en'><meta charset='utf-8'><title>FlowGuard report</title>"
            f"<h1>FlowGuard · {escape(report.run_id)}</h1><table>{rows}</table>"
            f"<h2>Findings</h2><ul>{items}</ul></html>\n"
        )
    raise ValueError("Unknown report format")
