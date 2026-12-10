import asyncio

import httpx
import pytest

from flowguard import graph
from flowguard.api import create_app
from flowguard.benchmark import MANIFEST, score_defects
from flowguard.catalog import FIXTURES
from flowguard.execution import classify_status, execute
from flowguard.graph import Options, run
from flowguard.models import Workflow
from flowguard.planning import Planner
from flowguard.reporting import render


class ReverseFirst(Planner):
    def __init__(self):
        super().__init__("offline")
        self.calls = 0

    async def plan(self, cases, issues):
        self.calls += 1
        if self.calls == 1:
            return {
                c.workflow.id: c.workflow.model_copy(
                    update={"steps": c.workflow.steps[::-1]}
                )
                for c in cases
            }
        assert issues
        return await super().plan(cases, issues)


class NoProposal(Planner):
    async def plan(self, cases, issues):
        return {}


@pytest.mark.parametrize("fixture", FIXTURES)
async def test_healthy_end_to_end(fixture):
    state = await run(Options(fixture, count=10))
    report = state["report"]
    assert report.generated == report.passed == report.executed == 10
    assert report.endpoint_coverage == report.initial_valid_rate == 1
    assert {t["node"] for t in state["traces"]} >= {"schema", "execute", "report"}
    assert {t["run_id"] for t in state["traces"]} == {report.run_id}


async def test_regenerates_once_with_feedback():
    planner = ReverseFirst()
    state = await run(Options("tasks", count=2), planner)
    assert planner.calls == 2
    assert state["report"].initially_valid == 0
    assert state["report"].finally_valid == 2
    assert state["report"].passed == 2


async def test_stops_regeneration_and_produces_report():
    state = await run(
        Options("banking", count=2, regenerations=2), NoProposal("offline")
    )
    assert state["attempt"] == 3
    assert state["report"].executed == 0
    assert state["report"].findings[0].attribution == "test"


@pytest.mark.parametrize(("parallel", "expected"), [(True, 2), (False, 1)])
async def test_executor_fanout_is_bounded(monkeypatch, parallel, expected):
    active = peak = 0

    async def track(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.004)
            return await execute(*args, **kwargs)
        finally:
            active -= 1

    monkeypatch.setattr(graph, "execute", track)
    result = await run(Options("ecommerce", count=4, concurrency=2, parallel=parallel))
    assert peak == expected
    assert len(result["results"]) == 4


async def test_transport_timeout_retry_respects_method():
    state = await run(Options("ecommerce", plan_only=True, count=2))
    workflow = state["accepted"]["ecommerce-001"]
    read = Workflow(id="read", kind="positive", steps=[workflow.steps[2]])
    write = Workflow(id="write", kind="positive", steps=[workflow.steps[0]])
    for test, expected in [(read, 2), (write, 1)]:
        result = await execute(
            "ecommerce", state["contract"], test, latency=0.02, timeout=0.001
        )
        assert result.observations[0].attempts == expected
        assert result.observations[0].category == "timeout"


@pytest.mark.parametrize(
    ("fixture", "fault", "expected"),
    [
        (f, fault, expected)
        for f, cases in MANIFEST.items()
        for fault, expected in cases.items()
    ],
)
async def test_seeded_regression_detected(fixture, fault, expected):
    state = await run(Options(fixture, fault=fault))
    actual = [(f.operation, f.category) for f in state["report"].findings]
    assert expected in actual


def test_classification_and_metrics():
    assert classify_status(403) == "authorization_failure"
    assert classify_status(503) == "server_failure"
    assert score_defects(
        ("op", "expected"), [], [("op", "expected"), ("op", "other")]
    ) == (1, 1)
    assert score_defects(
        ("op", "expected"), [("op", "expected")], [("op", "expected")]
    ) == (0, 0)


async def test_report_formats_escape_untrusted_text():
    result = await run(Options("tasks", count=2, fault="get_project"))
    report = result["report"]
    report.findings[0].model_summary = "<script>alert(1)</script>"
    assert '"executed": 2' in render(report, "json")
    assert "| Metric | Value |" in render(report, "markdown")
    assert "<script>" not in render(report, "html")
    assert "&lt;script&gt;" in render(report, "html")


async def test_service_status_workflows_reports_and_target_policy():
    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app)
        ) as client,
    ):
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/runs/unknown")).status_code == 404
        for payload in (
            {"fixture": "ecommerce", "url": "http://169.254.169.254"},
            {"fixture": "unknown"},
            {"fixture": "ecommerce", "mode": "live"},
        ):
            assert (await client.post("/runs", json=payload)).status_code == 422
        started = await client.post("/runs", json={"fixture": "tasks", "count": 2})
        assert started.status_code == 202
        run_id = started.json()["run_id"]
        async with asyncio.timeout(5):
            while (await client.get(f"/runs/{run_id}")).json()["status"] != "completed":
                await asyncio.sleep(0.01)
        assert (
            len((await client.get(f"/runs/{run_id}/workflows")).json()["results"]) == 2
        )
        assert (await client.get(f"/runs/{run_id}/metrics")).json()["passed"] == 2
        response = await client.get(f"/runs/{run_id}/report", params={"format": "html"})
        assert response.headers["content-type"].startswith("text/html")
