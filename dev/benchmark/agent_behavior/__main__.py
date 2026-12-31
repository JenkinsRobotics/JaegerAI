"""CLI runner & regression gate for dev.benchmark.agent_behavior."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .metrics import BenchmarkReceipt, evaluate_gate, render_markdown_summary
from .scenarios import SCENARIOS, run_benchmark


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dev.benchmark.agent_behavior",
        description="Run the 17-scenario Jaeger agent behavior benchmark or evaluate a regression gate.",
    )
    parser.add_argument(
        "--mode",
        choices=("scripted", "real"),
        default="scripted",
        help="Execution mode: deterministic scripted SSE provider (default) or real configured model.",
    )
    parser.add_argument(
        "--scenarios",
        nargs="*",
        default=None,
        help="Optional subset of scenario IDs to run.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all registered scenario IDs and exit.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Path to write the JSON receipt.",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="Optional path to write a Markdown summary table.",
    )
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Enable regression gate comparison against --baseline.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Baseline JSON receipt path for --gate mode.",
    )
    parser.add_argument(
        "--current",
        type=Path,
        default=None,
        help="Existing current JSON receipt to gate against --baseline instead of running live.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="In --gate mode, also fail if any scenario fails its target threshold.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list:
        for spec in SCENARIOS:
            print(f"{spec.id}\t[{spec.category}]\t{spec.name}")
        return 0

    if args.current is not None:
        receipt = BenchmarkReceipt.read_json(args.current)
    else:
        receipt = asyncio.run(run_benchmark(mode=args.mode, scenario_ids=args.scenarios))

    if args.output is not None:
        receipt.write_json(args.output)
    md = render_markdown_summary(receipt)
    if args.summary is not None:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(md, encoding="utf-8")

    print(
        f"[agent_behavior] commit={receipt.commit[:9]} mode={receipt.mode} "
        f"passed={receipt.passed_count}/{len(receipt.scenarios)} failed={receipt.failed_count}"
    )

    if args.gate:
        if args.baseline is None:
            print("[agent_behavior] ERROR: --gate requires --baseline <receipt.json>", file=sys.stderr)
            return 2
        baseline = BenchmarkReceipt.read_json(args.baseline)
        outcome = evaluate_gate(receipt, baseline, strict=args.strict)
        for imp in outcome.improvements:
            print(f"  [+] {imp}")
        for warn in outcome.warnings:
            print(f"  [!] {warn}")
        for reg in outcome.regressions:
            print(f"  [-] REGRESSION: {reg}", file=sys.stderr)
        if not outcome.passed:
            print(
                f"[agent_behavior] GATE FAILED ({len(outcome.regressions)} regressions)",
                file=sys.stderr,
            )
            return 1
        print("[agent_behavior] GATE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

