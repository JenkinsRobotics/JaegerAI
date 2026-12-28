#!/usr/bin/env python3
"""CLI runner for the F-024 DeepResearchEngine reliability battery and verification receipt."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
for pkg_src in sorted((REPO_ROOT / "packages").glob("*/src")):
    if str(pkg_src) not in sys.path:
        sys.path.insert(0, str(pkg_src))

from jaeger_orchestration.deep_research import DeepResearchEngine, run_research_battery  # noqa: E402
from jaeger_tools.web_search import web_search  # noqa: E402

DEFAULT_TOPICS: tuple[str, ...] = (
    "Python 3.12 dataclasses slots performance",
    "SQLite WAL mode concurrency",
    "Model Context Protocol JSON-RPC transport",
)


def _git_head() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10.0,
            check=True,
        )
        return proc.stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the F-024 Deep Research reliability battery.")
    parser.add_argument("--topics", nargs="+", default=list(DEFAULT_TOPICS), help="Research topics to evaluate.")
    parser.add_argument("--max-queries", type=int, default=2)
    parser.add_argument("--results-per-query", type=int, default=3)
    parser.add_argument("--max-sources", type=int, default=4)
    parser.add_argument("--timeout-s", type=float, default=10.0)
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs/evidence/research_battery_report.json",
        help="Path for the battery JSON report.",
    )
    parser.add_argument(
        "--receipt",
        type=Path,
        default=None,
        help="Optional path to emit a jaeger-verification-receipt/v1 JSON receipt.",
    )
    args = parser.parse_args(argv)

    engine = DeepResearchEngine(
        search_fn=lambda q, lim: web_search(
            q,
            limit=lim,
            provider="auto",
            timeout_s=args.timeout_s,
            include_telemetry=True,
        ),
        model=None,
    )
    report = run_research_battery(
        engine,
        list(args.topics),
        max_queries=args.max_queries,
        results_per_query=args.results_per_query,
        max_sources=args.max_sources,
        fetch_pages=True,
        save=False,
        output_path=args.output,
    )
    payload = report.to_dict()
    payload["synthesis_mode"] = "deterministic_fallback_no_model"
    args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.receipt is not None:
        report_sha = _sha256_file(args.output)
        rel_report = (
            str(args.output.resolve().relative_to(REPO_ROOT))
            if args.output.resolve().is_relative_to(REPO_ROOT)
            else str(args.output)
        )
        commit_sha = _git_head()
        receipt = {
            "schema": "jaeger-verification-receipt/v1",
            "receipt_id": "rcpt_research_reliability_battery",
            "requirement_ids": ["F-024"],
            "test_identity": "scripts/run_research_battery.py::live_free_backend_research_battery",
            "environment_class": "isolated_local_cli",
            "evidence_tier": "live_free_backend_search_and_fetch",
            "executed_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "git_commit": commit_sha,
            "runtime_build_id": f"0.0.9+{commit_sha[:10]} (free-backends; model=None deterministic synthesis)",
            "methodology": (
                f"Executed DeepResearchEngine via scripts/run_research_battery.py across {report.total_tasks} "
                "live technical topics using free/keyless web_search(provider='auto', include_telemetry=True) "
                "and SSRF-hardened safe_fetch_text ($0 paid API quota). Reports were synthesized by "
                "DeepResearchEngine's deterministic offline fallback (model=None; no LLM synthesis)."
            ),
            "outcome": "pass" if report.success_rate == 1.0 and report.invalid_citations == 0 else "partial",
            "owner_acceptance": "pending",
            "metrics": {
                "total_tasks": report.total_tasks,
                "succeeded_tasks": report.succeeded_tasks,
                "success_rate": report.success_rate,
                "providers_used": list(report.providers_used),
                "fallback_count": report.fallback_count,
                "total_sources": report.total_sources,
                "fetched_sources": report.fetched_sources,
                "fetch_rate": report.fetch_rate,
                "total_citations": report.total_citations,
                "valid_citation_tasks": report.valid_citation_tasks,
                "invalid_citations": report.invalid_citations,
                "avg_source_coverage": report.avg_source_coverage,
                "elapsed_ms": report.elapsed_ms,
                "synthesis_mode": "deterministic_fallback_no_model",
            },
            "remaining_limitations": [
                "Synthesis used DeepResearchEngine deterministic fallback (model=None); LLM-synthesized prose citations were not exercised in this $0 battery.",
            ],
            "artifact_refs": [
                {
                    "kind": "battery_report",
                    "path": rel_report,
                    "sha256": report_sha,
                }
            ],
        }
        receipt_bytes = json.dumps(receipt, indent=2, sort_keys=True).encode("utf-8")
        receipt["integrity_sha256"] = hashlib.sha256(receipt_bytes).hexdigest()
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(json.dumps({
        "success_rate": report.success_rate,
        "providers_used": list(report.providers_used),
        "fallback_count": report.fallback_count,
        "fetched_sources": f"{report.fetched_sources}/{report.total_sources}",
        "total_citations": report.total_citations,
        "invalid_citations": report.invalid_citations,
        "synthesis_mode": "deterministic_fallback_no_model",
        "output": str(args.output),
        "receipt": str(args.receipt) if args.receipt else None,
    }, indent=2))
    return 0 if report.succeeded_tasks > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
