from collections import Counter
from types import SimpleNamespace

from flowguard.catalog import scenarios
from flowguard.fixtures import make_fixture
from flowguard.planning import Batch, Ordering, Planner
from flowguard.schema import analyze


class StructuredProvider:
    def __init__(self, plans):
        self.plans = plans

    def with_structured_output(self, schema, *, method, include_raw):
        assert schema is Batch
        assert method == "function_calling"
        assert include_raw
        return self

    async def ainvoke(self, prompt):
        assert "captures" in prompt[1][1]
        return {
            "raw": SimpleNamespace(
                usage_metadata={"input_tokens": 10, "output_tokens": 5}
            ),
            "parsed": Batch(plans=self.plans),
        }


async def test_structured_proposal_only_materializes_catalog_steps():
    case = scenarios("tasks", analyze(make_fixture("tasks").openapi()), 1)[0]
    planner = Planner("offline")
    planner.client = StructuredProvider(
        [
            Ordering(scenario="invented", order=[0]),
            Ordering(scenario=case.workflow.id, order=[1, 0]),
        ]
    )
    proposals = await planner.plan([case], [])
    assert proposals == {case.workflow.id: case.workflow}
    assert planner.tokens == Counter(input_tokens=10, output_tokens=5)


async def test_structured_proposal_rejects_duplicate_and_out_of_range_indexes():
    case = scenarios("tasks", analyze(make_fixture("tasks").openapi()), 1)[0]
    planner = Planner("offline")
    for orders in ([[1, 0], [1, 0]], [[1, 2]], [[0, 0]]):
        planner.client = StructuredProvider(
            [Ordering(scenario=case.workflow.id, order=order) for order in orders]
        )
        assert await planner.plan([case], []) == {}
