from pathlib import Path

import pytest

from flowguard.catalog import FIXTURES, scenarios
from flowguard.fixtures import make_fixture
from flowguard.models import Ref
from flowguard.planning import rule_plan
from flowguard.schema import analyze, load_spec
from flowguard.validation import validate


def test_yaml_local_refs_and_links(tmp_path: Path):
    path = tmp_path / "openapi.yaml"
    path.write_text("""
openapi: 3.1.0
paths:
  /widgets:
    post:
      operationId: create
      responses:
        '201':
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Widget'}
          links:
            readWidget:
              operationId: read
              parameters:
                path.id: '$response.body#/widget_id'
  /widgets/{id}:
    parameters:
      - {in: path, name: id, required: true, schema: {type: string}}
    get:
      operationId: read
      responses: {'200': {description: Ready}}
components:
  schemas:
    Widget: {type: object, properties: {widget_id: {type: string}}}
""")
    contract = analyze(load_spec(path))
    assert (
        contract.operations["create"].responses["201"]["properties"]["widget_id"][
            "type"
        ]
        == "string"
    )
    assert [
        (d.producer, d.consumer, d.field, d.parameter) for d in contract.dependencies
    ] == [
        ("create", "read", "widget_id", "id"),
    ]


def test_external_ref_is_rejected():
    spec = {
        "openapi": "3.0.0",
        "paths": {"/test": {"$ref": "https://example.invalid/spec"}},
    }
    with pytest.raises(ValueError, match="Only local"):
        analyze(spec)


def test_detects_missing_producer():
    spec = make_fixture("banking").openapi()
    spec["paths"]["/accounts"]["post"]["responses"]["201"].pop("links")
    contract = analyze(spec)
    assert any("destination_id" in note for note in contract.diagnostics)


@pytest.mark.parametrize("fixture", FIXTURES)
def test_all_catalog_scenarios_validate_and_are_distinct(fixture):
    contract = analyze(make_fixture(fixture).openapi())
    cases = scenarios(fixture, contract)
    assert len(cases) == 40
    assert (
        len({tuple(s.model_dump_json() for s in c.workflow.steps) for c in cases}) == 40
    )
    for case in cases:
        assert not validate(contract, case.workflow, case)


def test_invalid_order_and_variable_reference():
    contract = analyze(make_fixture("ecommerce").openapi())
    case = scenarios("ecommerce", contract)[1]
    reverse = case.workflow.model_copy(update={"steps": case.workflow.steps[::-1]})
    errors = validate(contract, reverse, case)
    assert {e.code for e in errors} >= {"dependency", "authentication", "state_order"}
    steps = list(case.workflow.steps)
    steps[-1] = steps[-1].model_copy(
        update={"path": {"order_id": Ref(variable="missing")}}
    )
    wrong = case.workflow.model_copy(update={"steps": steps})
    assert {e.code for e in validate(contract, wrong, case)} >= {
        "dependency",
        "catalog",
    }


def test_method_endpoint_and_payload_are_checked():
    contract = analyze(make_fixture("banking").openapi())
    case = scenarios("banking", contract)[1]
    steps = list(case.workflow.steps)
    steps[0] = steps[0].model_copy(update={"method": "GET", "body": {"name": "x"}})
    steps[-1] = steps[-1].model_copy(update={"operation": "made_up"})
    wrong = case.workflow.model_copy(update={"steps": steps})
    assert {e.code for e in validate(contract, wrong)} >= {"method", "body", "endpoint"}


def test_negative_422_needs_actual_schema_violation():
    contract = analyze(make_fixture("ecommerce").openapi())
    case = scenarios("ecommerce", contract)[3]
    steps = list(case.workflow.steps)
    steps[-1] = steps[-1].model_copy(update={"body": {"quantity": 1}})
    workflow = case.workflow.model_copy(update={"steps": steps})
    assert [e.code for e in validate(contract, workflow)] == ["body"]


def test_rule_planner_resolves_bindings_when_steps_arrive_out_of_order():
    contract = analyze(make_fixture("ecommerce").openapi())
    case = scenarios("ecommerce", contract)[0]
    scrambled = type(case)(case.ordered([1, 0]))
    assert rule_plan(scrambled) == case.workflow
