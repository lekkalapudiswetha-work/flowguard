import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .benchmark import benchmark, write_tables
from .catalog import FIXTURES
from .fixtures import make_fixture
from .graph import Options, run
from .reporting import Report, render
from .schema import analyze, load_spec


def parser():
    command = argparse.ArgumentParser(prog="flowguard")
    command.add_argument(
        "--verbose", action="store_true", help="Log node timing and identifiers"
    )
    sub = command.add_subparsers(dest="command", required=True)
    schema = sub.add_parser("analyze", help="Analyze a local OpenAPI JSON or YAML file")
    source = schema.add_mutually_exclusive_group(required=True)
    source.add_argument("--spec", type=Path)
    source.add_argument("--fixture", choices=FIXTURES)
    for name in ("generate", "run", "demo"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--fixture", choices=FIXTURES, default="ecommerce")
        cmd.add_argument("--mode", choices=("offline", "live"), default="offline")
        cmd.add_argument("--count", type=int, default=10)
        cmd.add_argument("--sequential", action="store_true")
        cmd.add_argument("--faulty", action="store_true", default=name == "demo")
        cmd.add_argument(
            "--format", choices=("json", "markdown", "html"), default="json"
        )
        cmd.add_argument("--out", type=Path)
    bench = sub.add_parser("benchmark")
    bench.add_argument("--seed", type=int, default=42)
    bench.add_argument("--repetitions", type=int, choices=range(1, 11), default=3)
    bench.add_argument("--live", action="store_true")
    bench.add_argument("--out", type=Path, default=Path("benchmarks/results"))
    report = sub.add_parser("report")
    report.add_argument("source", type=Path)
    report.add_argument(
        "--format", choices=("json", "markdown", "html"), default="markdown"
    )
    report.add_argument("--out", type=Path)
    return command


async def dispatch(args):
    name = args.command
    if name == "analyze":
        spec = (
            load_spec(args.spec) if args.spec else make_fixture(args.fixture).openapi()
        )
        return analyze(spec).model_dump_json(indent=2)
    if name == "report":
        return render(Report.model_validate_json(args.source.read_text()), args.format)
    if name == "benchmark":
        raw = await benchmark(
            seed=args.seed, repetitions=args.repetitions, live=args.live
        )
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "raw.json").write_text(json.dumps(raw, indent=2) + "\n")
        write_tables(raw, args.out)
        return (args.out / "summary.md").read_text()
    state = await run(
        Options(
            fixture=args.fixture,
            mode=args.mode,
            count=args.count,
            parallel=not args.sequential,
            fault="all" if args.faulty else None,
            plan_only=name == "generate",
        )
    )
    if name == "generate":
        return json.dumps(
            {
                "mode": args.mode,
                "initially_valid": state["initial"],
                "workflows": [
                    w.model_dump(mode="json") for w in state["accepted"].values()
                ],
                "issues": [i.model_dump(mode="json") for i in state["issues"]],
                "semantic_suggestions": [
                    d.model_dump(mode="json") for d in state["semantic_suggestions"]
                ],
            },
            indent=2,
        )
    return render(state["report"], args.format)


def main():
    args = parser().parse_args()
    if args.verbose:
        logging.basicConfig(
            level=logging.INFO, format="%(levelname)s %(name)s %(message)s"
        )
        logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        output = asyncio.run(dispatch(args))
        destination = getattr(args, "out", None)
        if destination is not None and args.command != "benchmark":
            destination.write_text(output)
        else:
            print(output, end="" if output.endswith("\n") else "\n")
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"flowguard: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
