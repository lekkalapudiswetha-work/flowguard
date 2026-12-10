import csv
import json
import platform
import random
from collections import Counter
from dataclasses import replace
from pathlib import Path
from statistics import median
from time import perf_counter

from .catalog import FIXTURES, scenarios
from .fixtures import make_fixture
from .graph import Options, create_graph, run
from .planning import Planner
from .reporting import fraction
from .schema import analyze
from .validation import validate

# Benchmark-only truth. Graph, planning and diagnosis never import this module.
MANIFEST = {
    "ecommerce": {
        "products": ("products", "schema_mismatch"),
        "line": ("line", "schema_mismatch"),
        "get_order": ("get_order", "business_logic_violation"),
    },
    "banking": {
        "create_account": ("create_account", "unexpected_status"),
        "history": ("history", "business_logic_violation"),
        "withdraw": ("withdraw", "business_logic_violation"),
    },
    "tasks": {
        "get_project": ("get_project", "schema_mismatch"),
        "transition": ("transition", "business_logic_violation"),
        "get_task": ("get_task", "unexpected_status"),
    },
}


def score_defects(expected, healthy, faulty):
    expected_key = tuple(expected)
    # A finding also present on the control cannot establish detection of this seed.
    candidates = set(faulty) - set(healthy)
    true = {expected_key} & candidates
    false = candidates - true
    return len(true), len(false)


def findings(state):
    return sorted(
        {
            (f.operation, f.category)
            for f in state["findings"]
            if f.attribution == "application_candidate"
        }
    )


async def replay(options, planned, planner):
    initial = {
        key: planned[key]
        for key in ("contract", "accepted", "initial", "generation_seconds")
    }
    result = await create_graph(options, planner).ainvoke(
        initial,
        config={"max_concurrency": options.concurrency},
    )
    return {
        "report": result["report"].model_dump(mode="json"),
        "outcomes": [
            outcome.model_dump(mode="json") for outcome in result.get("results", [])
        ],
        "findings": findings(result),
        "traces": result.get("traces", []),
    }


def endpoint_plan(options, seed):
    rng = random.Random(seed)
    contract = analyze(make_fixture(options.fixture).openapi())
    cases = scenarios(options.fixture, contract, options.count)
    start = perf_counter()
    accepted = {}
    rejected = []
    proposals = {}
    for case in cases:
        candidate = case.workflow.model_copy(
            update={"steps": [rng.choice(case.workflow.steps)]}
        )
        proposals[candidate.id] = candidate
        issues = validate(contract, candidate)
        if not issues:
            accepted[candidate.id] = candidate
        else:
            rejected.extend(issues)
    return {
        "contract": contract,
        "accepted": accepted,
        "initial": len(accepted),
        "generation_seconds": perf_counter() - start,
        "issues": rejected,
        "proposals": proposals,
        "attempt": 1,
    }


async def benchmark(*, seed=42, repetitions=3, live=False):
    raw = {
        "configuration": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "seed": seed,
            "fixture_latency_seconds": 0.003,
            "workflows_per_fixture": 40,
            "unique_workflows": 120,
            "concurrency": 8,
            "timing_repetitions": repetitions,
            "live_requested": live,
            "mutation_isolation": True,
        },
        "runs": {},
    }
    strategies = [("endpoint_random", "offline", 0), ("dependency_rules", "offline", 0)]
    if live:
        strategies += [("llm_one_pass_gated", "live", 0), ("llm_hybrid", "live", 2)]
    for strategy, mode, regenerations in strategies:
        systems = {}
        for fixture in FIXTURES:
            planner = Planner(mode)
            options = Options(
                fixture, mode=mode, count=40, latency=0.003, regenerations=regenerations
            )
            planned = (
                endpoint_plan(options, seed)
                if strategy == "endpoint_random"
                else await run(replace(options, plan_only=True), planner)
            )
            healthy = await replay(options, planned, planner)
            paired_seconds = []
            if strategy == "dependency_rules":
                # Alternate measurement order to reduce systematic warm-up effects.
                for index in range(repetitions):
                    pair = {}
                    for parallel in [False, True] if index % 2 == 0 else [True, False]:
                        measured = await replay(
                            replace(options, parallel=parallel), planned, planner
                        )
                        key = "parallel" if parallel else "sequential"
                        pair[key] = measured["report"]["execution_seconds"]
                        pair[f"{key}_outcomes"] = len(measured["outcomes"])
                    paired_seconds.append(pair)
            mutants = {}
            for key, expected in MANIFEST[fixture].items():
                mutant = await replay(replace(options, fault=key), planned, planner)
                correct, incorrect = score_defects(
                    expected, healthy["findings"], mutant["findings"]
                )
                mutants[key] = {
                    "expected": expected,
                    "true": correct,
                    "false": incorrect,
                    **mutant,
                }
            systems[fixture] = {
                "plan": {
                    "accepted": {
                        key: w.model_dump(mode="json")
                        for key, w in planned["accepted"].items()
                    },
                    "initial_proposals": {
                        key: w.model_dump(mode="json")
                        for key, w in planned.get(
                            "initial_proposals", planned["proposals"]
                        ).items()
                    },
                    "initial_issues": [
                        i.model_dump(mode="json")
                        for i in planned.get("initial_issues", planned["issues"])
                    ],
                    "last_proposals": {
                        key: w.model_dump(mode="json")
                        for key, w in planned["proposals"].items()
                    },
                    "attempts": planned["attempt"],
                    "final_issues": [
                        i.model_dump(mode="json") for i in planned["issues"]
                    ],
                    "traces": planned.get("traces", []),
                    "model": planner.model_name if mode == "live" else None,
                },
                "healthy": healthy,
                "timing": paired_seconds,
                "mutants": mutants,
            }
        raw["runs"][strategy] = systems
    return raw


def summarize(raw):
    rows = []
    for strategy, systems in raw["runs"].items():
        count = Counter()
        sequential, parallel = 0.0, 0.0
        for run_data in systems.values():
            report = run_data["healthy"]["report"]
            count.update(
                {
                    "generated": report["generated"],
                    "initial": report["initially_valid"],
                    "final": report["finally_valid"],
                    "covered": len(report["covered_operations"]),
                    "eligible": report["eligible_operations"],
                    "executed": report["executed"],
                    "passed": report["passed"],
                    "generated_seconds": report["generation_seconds"],
                }
            )
            count["fp"] += len(run_data["healthy"]["findings"])
            for mutant in run_data["mutants"].values():
                count.update({"truth": 1, "tp": mutant["true"], "fp": mutant["false"]})
            if run_data["timing"]:
                sequential += median(p["sequential"] for p in run_data["timing"])
                parallel += median(p["parallel"] for p in run_data["timing"])
        rows.append(
            {
                "strategy": strategy,
                "sample": count["generated"],
                "executed": count["executed"],
                "passed": count["passed"],
                "coverage_n": count["covered"],
                "coverage_d": count["eligible"],
                "coverage": fraction(count["covered"], count["eligible"]),
                "initial_n": count["initial"],
                "initial_validity": fraction(count["initial"], count["generated"]),
                "final_n": count["final"],
                "final_validity": fraction(count["final"], count["generated"]),
                "recall_n": count["tp"],
                "recall_d": count["truth"],
                "recall": fraction(count["tp"], count["truth"]),
                "precision_n": count["tp"],
                "precision_d": count["tp"] + count["fp"],
                "precision": fraction(count["tp"], count["tp"] + count["fp"])
                if count["tp"] + count["fp"]
                else None,
                "generation_seconds": count["generated_seconds"],
                "sequential_seconds": sequential or None,
                "parallel_seconds": parallel or None,
            }
        )
    baseline = next(
        (
            row["generation_seconds"]
            for row in rows
            if row["strategy"] == "endpoint_random"
        ),
        None,
    )
    for row in rows:
        row["generation_change_vs_endpoint_percent"] = (
            (100 * (baseline - row["generation_seconds"]) / baseline)
            if baseline
            else None
        )
    return rows


def write_tables(raw, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    rows = summarize(raw)
    (output / "summary.json").write_text(json.dumps(rows, indent=2) + "\n")
    with (output / "summary.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    table = [
        "# FlowGuard benchmark",
        "",
        "| Strategy | Healthy pass / executed | Coverage | Initial validity | Final validity | Recall | Precision | Generation (s) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        precision = f"{row['precision']:.1%}" if row["precision"] is not None else "N/A"
        table.append(
            f"| {row['strategy']} | {row['passed']}/{row['executed']} | {row['coverage']:.1%} | "
            f"{row['initial_validity']:.1%} | {row['final_validity']:.1%} | {row['recall']:.1%} | "
            f"{precision} | {row['generation_seconds']:.4f} |"
        )
    table.extend(
        ["", "Sequential and parallel seconds below sum the per-fixture medians."]
    )
    for row in rows:
        if row["sequential_seconds"]:
            table.append(
                f"- {row['strategy']}: {row['sequential_seconds']:.4f} sequential, "
                f"{row['parallel_seconds']:.4f} parallel."
            )
    (output / "summary.md").write_text("\n".join(table) + "\n")
