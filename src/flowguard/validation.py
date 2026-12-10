from jsonschema import Draft202012Validator

from .catalog import Case
from .models import Contract, Issue, Ref, Workflow


def schema_errors(schema, value):
    return list(Draft202012Validator(schema).iter_errors(value))


def validate(
    contract: Contract, workflow: Workflow, case: Case | None = None
) -> list[Issue]:
    issues = []
    captures = {}
    if case:
        remaining = list(enumerate(case.workflow.steps))
        positions = {}
        for index, step in enumerate(workflow.steps):
            for position, approved in remaining:
                if approved == step:
                    positions[position] = index
                    remaining.remove((position, approved))
                    break
            else:
                issues.append(
                    Issue(
                        workflow=workflow.id,
                        step=index,
                        code="catalog",
                        message="Unknown step",
                    )
                )
        if remaining:
            issues.append(
                Issue(
                    workflow=workflow.id,
                    step=-1,
                    code="catalog",
                    message="Scenario steps missing",
                )
            )
        for first, second in case.domain_order:
            if (
                first in positions
                and second in positions
                and positions[first] >= positions[second]
            ):
                issues.append(
                    Issue(
                        workflow=workflow.id,
                        step=positions[second],
                        code="state_order",
                        message="Required state transition must precede this step",
                    )
                )
    for index, step in enumerate(workflow.steps):

        def issue(code, message):
            issues.append(
                Issue(workflow=workflow.id, step=index, code=code, message=message)
            )

        op = contract.operations.get(step.operation)
        if op is None:
            issue("endpoint", "Unknown operation")
            continue
        if step.method != op.method:
            issue("method", "Method differs from the contract")
        if step.bearer:
            if captures.get(step.bearer.variable) != ("login", "token"):
                issue("authentication", "Bearer binding must follow fixture sign-in")
        elif op.security and {} not in op.security:
            issue("authentication", "Required authentication binding is missing")
        parameters = {p.name: p for p in op.parameters if p.location == "path"}
        for param in op.parameters:
            if param.required and (
                param.location != "path" or param.name not in step.path
            ):
                issue(
                    "parameter",
                    f"Missing required {param.location} parameter {param.name}",
                )
        for name, value in step.path.items():
            if name not in parameters:
                issue("parameter", f"Undeclared path parameter {name}")
                continue
            candidates = {
                (d.producer, d.field)
                for d in contract.dependencies
                if d.consumer == op.id and d.location == "path" and d.parameter == name
            }
            if isinstance(value, Ref):
                producer = captures.get(value.variable)
                if producer is None:
                    issue("dependency", f"Undefined binding {value.variable}")
                elif candidates and producer not in candidates:
                    issue(
                        "dependency", f"Binding {value.variable} has the wrong producer"
                    )
            elif candidates:
                issue("dependency", f"{name} must reference a produced value")
            elif schema_errors(parameters[name].schema_, value):
                issue("parameter", f"Invalid value for {name}")
        if op.body_required and step.body is None:
            issue("body", "Required JSON body is missing")
        elif step.body is not None:
            if op.body is None:
                issue("body", "Operation has no JSON body")
            elif schema_errors(op.body, step.body):
                if workflow.kind != "negative" or step.status != 422:
                    issue("body", "JSON payload violates its contract schema")
            elif workflow.kind == "negative" and step.status == 422:
                issue("body", "No schema violation for the expected 422")
        if str(step.status) not in op.responses and (workflow.kind, step.status) != (
            "negative",
            409,
        ):
            issue("status", "Expected status is absent from the operation contract")
        response = op.responses.get(str(step.status)) or {}
        for variable, field in step.capture.items():
            if variable in captures or field not in response.get("properties", {}):
                issue("capture", f"Invalid capture {variable}")
            else:
                captures[variable] = (op.id, field)
    return issues
