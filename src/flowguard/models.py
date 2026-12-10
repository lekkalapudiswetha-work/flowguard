from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Fixture = Literal["ecommerce", "banking", "tasks"]
Mode = Literal["offline", "live"]
Kind = Literal["positive", "boundary", "negative", "authentication"]
Location = Literal["path", "query", "header", "cookie"]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Parameter(ContractModel):
    name: str
    location: Location
    required: bool
    schema_: dict[str, Any] = Field(alias="schema")


class Operation(ContractModel):
    id: str
    method: str
    path: str
    parameters: list[Parameter]
    body: dict[str, Any] | None = None
    body_required: bool = False
    responses: dict[str, dict[str, Any] | None]
    security: list[dict[str, list[str]]]


class Dependency(ContractModel):
    producer: str
    field: str
    consumer: str
    parameter: str
    location: Location
    status: str


class Contract(ContractModel):
    operations: dict[str, Operation]
    dependencies: list[Dependency]
    diagnostics: list[str]


class Ref(ContractModel):
    variable: str


class Assertion(ContractModel):
    field: str
    equals: str | int | bool


class Step(ContractModel):
    operation: str
    method: str
    status: int
    path: dict[str, str | int | Ref] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    bearer: Ref | None = None
    capture: dict[str, str] = Field(default_factory=dict)
    assertions: list[Assertion] = Field(default_factory=list)


class Workflow(ContractModel):
    id: str
    kind: Kind
    steps: list[Step] = Field(min_length=1, max_length=12)


class Issue(ContractModel):
    workflow: str
    step: int
    code: str
    message: str


class Observation(ContractModel):
    operation: str
    method: str
    path: str
    expected: int
    actual: int | None = None
    duration_ms: float
    attempts: int
    category: str | None = None
    evidence: str | None = None


class Outcome(ContractModel):
    workflow: str
    observations: list[Observation]
    passed: bool


class Diagnosis(ContractModel):
    operation: str
    category: str
    evidence: str
    recommendation: str
    attribution: Literal["application_candidate", "infrastructure", "test"]
    count: int
    model_summary: str | None = None
