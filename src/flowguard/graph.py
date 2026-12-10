import asyncio
import logging
import operator
from dataclasses import dataclass
from time import perf_counter
from typing import Annotated, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from .catalog import Case, scenarios
from .execution import execute
from .fixtures import make_fixture
from .models import (
    Contract,
    Dependency,
    Diagnosis,
    Fixture,
    Issue,
    Mode,
    Outcome,
    Workflow,
)
from .planning import Planner
from .reporting import Report, build_report, diagnose
from .schema import analyze
from .validation import validate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Options:
    fixture: Fixture
    mode: Mode = "offline"
    count: int = 10
    parallel: bool = True
    concurrency: int = 8
    regenerations: int = 2
    fault: str | None = None
    latency: float = 0
    plan_only: bool = False
    run_id: str = ""


class Trace(TypedDict):
    node: str
    run_id: str
    workflow_id: str | None
    elapsed_seconds: float


class State(TypedDict, total=False):
    contract: Contract
    semantic_suggestions: list[Dependency]
    cases: list[Case]
    proposals: dict[str, Workflow]
    accepted: dict[str, Workflow]
    issues: list[Issue]
    attempt: int
    initial: int
    initial_proposals: dict[str, Workflow]
    initial_issues: list[Issue]
    results: Annotated[list[Outcome], operator.add]
    traces: Annotated[list[Trace], operator.add]
    findings: list[Diagnosis]
    report: Report
    planning_start: float
    execution_start: float
    generation_seconds: float
    execution_seconds: float


class Work(TypedDict):
    contract: Contract
    workflows: list[Workflow]


def create_graph(options: Options, planner: Planner | None = None):
    if not 1 <= options.count <= 40 or not 1 <= options.concurrency <= 32:
        raise ValueError("Count must be 1–40 and concurrency 1–32")
    if not 0 <= options.regenerations <= 3 or not 0 <= options.latency <= 0.1:
        raise ValueError("Regenerations must be 0–3 and fixture latency 0–0.1 seconds")
    planner = planner or Planner(options.mode)
    run_id = options.run_id or uuid4().hex
    gate = asyncio.Semaphore(options.concurrency)

    def trace(node, start, workflow_id=None):
        elapsed = perf_counter() - start
        logger.info(
            "flowguard_node run=%s node=%s workflow=%s seconds=%.6f",
            run_id,
            node,
            workflow_id,
            elapsed,
        )
        return Trace(
            node=node, run_id=run_id, workflow_id=workflow_id, elapsed_seconds=elapsed
        )

    async def schema(_: State):
        start = perf_counter()
        contract = analyze(make_fixture(options.fixture).openapi())
        suggestions = await planner.resolve_ambiguities(contract)
        return {
            "contract": contract,
            "semantic_suggestions": suggestions,
            "cases": scenarios(options.fixture, contract, options.count),
            "planning_start": perf_counter(),
            "traces": [trace("schema", start)],
        }

    async def plan(state: State):
        start = perf_counter()
        accepted = state.get("accepted", {})
        pending = [case for case in state["cases"] if case.workflow.id not in accepted]
        proposals = await planner.plan(pending, state.get("issues", []))
        return {
            "proposals": proposals,
            "attempt": state.get("attempt", 0) + 1,
            "traces": [trace("plan", start)],
        }

    async def validate_node(state: State):
        start = perf_counter()
        accepted = dict(state.get("accepted", {}))
        issues = []
        for case in state["cases"]:
            key = case.workflow.id
            if key in accepted:
                continue
            proposal = state["proposals"].get(key)
            if (
                proposal is None
                or proposal.id != key
                or proposal.kind != case.workflow.kind
            ):
                issues.append(
                    Issue(
                        workflow=key,
                        step=-1,
                        code="proposal",
                        message="Missing or malformed scenario ordering",
                    )
                )
                continue
            failures = validate(state["contract"], proposal, case)
            if failures:
                issues.extend(failures)
            else:
                accepted[key] = proposal
        return {
            "accepted": accepted,
            "issues": issues,
            "initial_proposals": state["proposals"]
            if state["attempt"] == 1
            else state["initial_proposals"],
            "initial_issues": issues
            if state["attempt"] == 1
            else state["initial_issues"],
            "initial": len(accepted) if state["attempt"] == 1 else state["initial"],
            "generation_seconds": perf_counter() - state["planning_start"],
            "traces": [trace("validate", start)],
        }

    def after_validation(state: State):
        if state["issues"] and state["attempt"] <= options.regenerations:
            return "plan"
        return END if options.plan_only else "prepare"

    async def prepare(_: State):
        return {"execution_start": perf_counter()}

    def dispatch(state: State):
        workflows = [
            state["accepted"][key] for key in sorted(state.get("accepted", {}))
        ]
        if not workflows:
            return "diagnose"
        batches = [[w] for w in workflows] if options.parallel else [workflows]
        return [
            Send("execute", Work(contract=state["contract"], workflows=batch))
            for batch in batches
        ]

    async def worker(state: Work):
        results, traces = [], []
        async with gate:
            for workflow in state["workflows"]:
                start = perf_counter()
                results.append(
                    await execute(
                        options.fixture,
                        state["contract"],
                        workflow,
                        fault=options.fault,
                        latency=options.latency,
                    )
                )
                traces.append(trace("execute", start, workflow.id))
        return {"results": results, "traces": traces}

    async def diagnose_node(state: State):
        start = perf_counter()
        findings = await diagnose(
            state.get("results", []),
            options.count - len(state.get("accepted", {})),
            planner,
        )
        return {
            "findings": findings,
            "execution_seconds": start - state["execution_start"],
            "traces": [trace("diagnose", start)],
        }

    async def report_node(state: State):
        start = perf_counter()
        return {
            "report": build_report(
                run_id=run_id,
                fixture=options.fixture,
                mode=options.mode,
                parallel=options.parallel,
                contract=state["contract"],
                generated=options.count,
                initial=state["initial"],
                final=len(state["accepted"]),
                outcomes=state.get("results", []),
                findings=state["findings"],
                generation_seconds=state["generation_seconds"],
                execution_seconds=state["execution_seconds"],
                planner=planner,
            ),
            "traces": [trace("report", start)],
        }

    graph = StateGraph(State)
    graph.add_node("schema", schema)
    graph.add_node("plan", plan)
    graph.add_node("validate", validate_node)
    graph.add_node("prepare", prepare)
    graph.add_node("execute", worker)
    graph.add_node("diagnose", diagnose_node)
    graph.add_node("report", report_node)
    graph.add_conditional_edges(
        START,
        lambda state: "prepare" if "accepted" in state else "schema",
        ["prepare", "schema"],
    )
    graph.add_edge("schema", "plan")
    graph.add_edge("plan", "validate")
    graph.add_conditional_edges("validate", after_validation, ["plan", "prepare", END])
    graph.add_conditional_edges("prepare", dispatch, ["execute", "diagnose"])
    graph.add_edge("execute", "diagnose")
    graph.add_edge("diagnose", "report")
    graph.add_edge("report", END)
    return graph.compile()


async def run(options: Options, planner: Planner | None = None) -> State:
    return await create_graph(options, planner).ainvoke(
        {}, config={"max_concurrency": options.concurrency}
    )
