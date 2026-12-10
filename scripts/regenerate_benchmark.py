"""Regenerate benchmark tables and plots from a captured raw JSON file."""

import argparse
import json
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import PercentFormatter

from flowguard.benchmark import summarize, write_tables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    output = args.out or args.raw.parent
    raw = json.loads(args.raw.read_text())
    rows = summarize(raw)
    write_tables(raw, output)

    figure = Figure(figsize=(9.2, 4.8), layout="constrained")
    FigureCanvasAgg(figure)
    rates, timing = figure.subplots(1, 2, width_ratios=[1.6, 1])
    keys = ["coverage", "initial_validity", "final_validity", "recall"]
    labels = ["Coverage", "Initial validity", "Final validity", "Defect recall"]
    width = 0.75 / len(rows)
    colors = ["#517095", "#137577", "#88547a", "#ad6b27"]
    for index, row in enumerate(rows):
        positions = [
            n + (index - (len(rows) - 1) / 2) * width for n in range(len(keys))
        ]
        rates.barh(
            positions,
            [row[key] for key in keys],
            height=width,
            color=colors[index % len(colors)],
            label=row["strategy"].replace("_", " "),
        )
    rates.set_yticks(range(len(keys)), labels)
    rates.invert_yaxis()
    rates.set_xlim(0, 1.05)
    rates.xaxis.set_major_formatter(PercentFormatter(1))
    rates.set_title("Coverage, validity and defect recall", loc="left")
    rates.legend(loc="lower left", bbox_to_anchor=(0, -0.25), ncols=2, frameon=False)

    timed = next(row for row in rows if row["sequential_seconds"] is not None)
    times = [timed["sequential_seconds"], timed["parallel_seconds"]]
    bars = timing.bar(["Sequential", "Parallel"], times, color=[colors[0], colors[1]])
    timing.bar_label(bars, fmt="%.2f s", padding=3)
    timing.set_ylim(0, max(times) * 1.17)
    timing.set_ylabel("Seconds")
    timing.set_title("Rule-based execution", loc="left")
    for axis in [rates, timing]:
        axis.spines[["top", "right"]].set_visible(False)
    sample = raw["configuration"]["unique_workflows"]
    figure.suptitle(f"FlowGuard benchmark · {sample} synthetic workflows", fontsize=15)
    figure.savefig(output / "benchmark.png", dpi=160)


if __name__ == "__main__":
    main()
