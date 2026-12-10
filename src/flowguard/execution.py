import asyncio
from time import perf_counter
from urllib.parse import quote

import httpx

from .fixtures import make_fixture
from .models import Contract, Fixture, Observation, Outcome, Ref, Workflow
from .schema import field_value
from .validation import schema_errors

READ_METHODS = {"GET", "HEAD"}


def classify_status(status):
    if status >= 500:
        return "server_failure"
    return {
        401: "authentication_failure",
        403: "authorization_failure",
        409: "dependency_failure",
        422: "input_validation_failure",
    }.get(status, "unexpected_status")


async def execute(
    fixture: Fixture,
    contract: Contract,
    workflow: Workflow,
    *,
    fault: str | None = None,
    latency: float = 0,
    timeout: float = 5,
) -> Outcome:
    app = make_fixture(fixture, fault, latency)
    variables = {}
    observations = []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://flowguard-fixture.invalid",
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        for step in workflow.steps:
            operation = contract.operations[step.operation]
            path = operation.path
            for name, value in step.path.items():
                resolved = (
                    variables[value.variable] if isinstance(value, Ref) else value
                )
                path = path.replace("{" + name + "}", quote(str(resolved), safe=""))
            headers = {}
            if step.bearer:
                headers["Authorization"] = f"Bearer {variables[step.bearer.variable]}"
            start = perf_counter()
            attempts = 0
            response = None
            category = evidence = None
            for attempts in range(1, 3 if step.method in READ_METHODS else 2):
                try:
                    async with asyncio.timeout(timeout):
                        response = await client.request(
                            step.method, path, headers=headers, json=step.body
                        )
                except (TimeoutError, httpx.TimeoutException):
                    category, evidence = "timeout", "Request exceeded its deadline"
                except httpx.RequestError:
                    category, evidence = (
                        "network_failure",
                        "The client transport failed",
                    )
                else:
                    category = evidence = None
                    break
            actual = None if response is None else response.status_code
            if response is not None:
                if actual != step.status:
                    category = classify_status(actual)
                    evidence = f"Expected HTTP {step.status}, observed HTTP {actual}"
                else:
                    try:
                        schema = operation.responses.get(str(actual))
                        # Expected error status is the negative-case oracle.
                        if actual < 400 and (schema or step.assertions or step.capture):
                            value = response.json()
                            if schema:
                                failures = schema_errors(schema, value)
                                if failures:
                                    first = failures[0]
                                    location = (
                                        "/".join(map(str, first.absolute_path)) or "$"
                                    )
                                    category = "schema_mismatch"
                                    evidence = f"{location} violates response keyword {first.validator}"
                            if category is None:
                                for assertion in step.assertions:
                                    observed = field_value(value, assertion.field)
                                    expected = assertion.equals
                                    if (
                                        type(observed) is not type(expected)
                                        or observed != expected
                                    ):
                                        category = "business_logic_violation"
                                        evidence = f"Response field {assertion.field} violates its equality assertion"
                                        break
                            if category is None:
                                variables.update(
                                    {
                                        key: field_value(value, field)
                                        for key, field in step.capture.items()
                                    }
                                )
                    except (ValueError, TypeError, KeyError, IndexError):
                        category, evidence = (
                            "schema_mismatch",
                            "Expected JSON value is absent or malformed",
                        )
            observations.append(
                Observation(
                    operation=operation.id,
                    method=operation.method,
                    path=operation.path,
                    expected=step.status,
                    actual=actual,
                    attempts=attempts,
                    duration_ms=(perf_counter() - start) * 1000,
                    category=category,
                    evidence=evidence,
                )
            )
            if category:
                break
    return Outcome(
        workflow=workflow.id,
        passed=all(o.category is None for o in observations),
        observations=observations,
    )
