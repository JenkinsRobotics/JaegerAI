#!/usr/bin/env python3
"""On-demand per-package pytest runner and evidence ingestor for jaeger-status.

Runs pytest for one or more packages/jaeger-* packages (or ingests an already
completed package test result) and appends receipt-backed package.test_result
evidence into the SQLite EvidenceLedger (honoring JAEGER_STATE_DIR).

Strictly on-demand -- no background scheduler or daemon.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

_PASSED_RE = re.compile(r"(\d+)\s+passed")
_FAILED_RE = re.compile(r"(\d+)\s+failed")
_ERRORS_RE = re.compile(r"(\d+)\s+error")
_SKIPPED_RE = re.compile(r"(\d+)\s+skipped")


def _ensure_src_paths(repo_root: Path) -> None:
    for src in sorted((repo_root / "packages").glob("jaeger-*/src")):
        s = str(src)
        if s not in sys.path:
            sys.path.insert(0, s)


def _parse_pytest_counts(output: str) -> dict[str, int]:
    def _last_int(pat: re.Pattern[str]) -> int:
        matches = pat.findall(output)
        return int(matches[-1]) if matches else 0

    return {
        "passed": _last_int(_PASSED_RE),
        "failed": _last_int(_FAILED_RE),
        "errors": _last_int(_ERRORS_RE),
        "skipped": _last_int(_SKIPPED_RE),
    }


def _git_head_sha(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except OSError:
        return ""
    return ""


def ingest_result(
    *,
    module: str,
    passed: int,
    failed: int,
    errors: int = 0,
    skipped: int = 0,
    exit_code: int = 0,
    command: str = "",
    receipt_ref: str = "",
    repo_root: Path = REPO_ROOT,
    ledger_path: Path | None = None,
    write_receipt_dir: Path | None = None,
) -> dict[str, Any]:
    """Ingest a single per-package test result into the evidence ledger."""
    _ensure_src_paths(repo_root)
    from jaeger_status.graph import ModuleGraph
    from jaeger_status.ingestion import StatusEventIngestor
    from jaeger_status.ledger import EvidenceLedger

    graph = ModuleGraph.from_repo(repo_root)
    node = graph.get_node(module)
    pkg_hash = node.content_hash if node is not None else ""
    commit_sha = _git_head_sha(repo_root)
    outcome = "pass" if (exit_code == 0 and failed == 0 and errors == 0) else "fail"

    written_receipt = ""
    if write_receipt_dir is not None:
        write_receipt_dir.mkdir(parents=True, exist_ok=True)
        ts_slug = int(time.time())
        rfile = write_receipt_dir / f"pkg-test-{module}-{ts_slug}.json"
        rpayload = {
            "receipt_id": f"pkg-test-{module}-{ts_slug}",
            "module": module,
            "modules": [module],
            "kind": "unit_test",
            "outcome": outcome,
            "status": "passed" if outcome == "pass" else "failed",
            "commit_sha": commit_sha,
            "package_hash": pkg_hash,
            "command": command or f"pytest packages/{module}/tests",
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "skipped": skipped,
            "exit_code": exit_code,
            "timestamp": time.time(),
        }
        rfile.write_text(json.dumps(rpayload, indent=2) + "\n", encoding="utf-8")
        written_receipt = str(rfile)

    effective_ref = receipt_ref or written_receipt or f"pytest:{module}:{int(time.time())}"
    ledger = EvidenceLedger(db_path=ledger_path)
    try:
        ingestor = StatusEventIngestor(
            ledger=ledger,
            graph=graph,
            commit_sha=commit_sha,
        )
        inserted = ingestor.ingest_event(
            "package.test_result",
            {
                "module": module,
                "command": command or f"pytest packages/{module}/tests",
                "passed": passed,
                "failed": failed,
                "errors": errors,
                "skipped": skipped,
                "exit_code": exit_code,
                "outcome": outcome,
                "commit_sha": commit_sha,
                "receipt_ref": effective_ref,
                "producer": "scripts.ingest_package_tests",
            },
        )
        return {
            "module": module,
            "outcome": outcome,
            "inserted": len(inserted),
            "ledger_path": str(ledger.db_path or ""),
            "receipt_file": written_receipt,
        }
    finally:
        ledger.close()


def run_package_tests(
    *,
    module: str,
    repo_root: Path = REPO_ROOT,
    timeout_s: int = 180,
    ledger_path: Path | None = None,
    write_receipt_dir: Path | None = None,
) -> dict[str, Any]:
    """Run pytest for packages/<module>/tests and ingest the result."""
    tests_dir = repo_root / "packages" / module / "tests"
    if not tests_dir.is_dir():
        return {"module": module, "skipped": True, "reason": "no tests directory"}

    env = dict(os.environ)
    src_paths = [str(p) for p in sorted((repo_root / "packages").glob("jaeger-*/src"))]
    src_paths.append(str(repo_root))
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(src_paths + ([existing_pp] if existing_pp else []))
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    cmd = [sys.executable, "-B", "-m", "pytest", "-q", str(tests_dir)]
    proc = subprocess.run(
        cmd,
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    counts = _parse_pytest_counts(combined)
    return ingest_result(
        module=module,
        passed=counts["passed"],
        failed=counts["failed"],
        errors=counts["errors"],
        skipped=counts["skipped"],
        exit_code=proc.returncode,
        command=" ".join(cmd),
        repo_root=repo_root,
        ledger_path=ledger_path,
        write_receipt_dir=write_receipt_dir,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="On-demand per-package test runner / evidence ingestor for jaeger-status."
    )
    parser.add_argument("--module", action="append", default=[], help="Package name (e.g. jaeger-finance)")
    parser.add_argument("--all", action="store_true", help="Run all packages/jaeger-* that have a tests/ directory")
    parser.add_argument("--record-only", action="store_true", help="Ingest provided counts without running pytest")
    parser.add_argument("--passed", type=int, default=0)
    parser.add_argument("--failed", type=int, default=0)
    parser.add_argument("--errors", type=int, default=0)
    parser.add_argument("--skipped", type=int, default=0)
    parser.add_argument("--exit-code", type=int, default=0)
    parser.add_argument("--command", default="")
    parser.add_argument("--receipt-ref", default="")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--ledger", default="", help="Override ledger path (defaults to JAEGER_STATE_DIR/module_status.sqlite3)")
    parser.add_argument("--write-receipt", action="store_true", help="Also write receipt JSON into <state_dir>/evidence/receipts/")
    args = parser.parse_args(argv)

    ledger_path = Path(args.ledger).expanduser() if args.ledger else None
    write_dir: Path | None = None
    if args.write_receipt:
        state_env = str(os.environ.get("JAEGER_STATE_DIR") or "").strip()
        base = Path(state_env).expanduser() if state_env else (Path.home() / ".jaeger")
        write_dir = base / "evidence" / "receipts"

    results: list[dict[str, Any]] = []
    if args.record_only:
        if not args.module:
            parser.error("--record-only requires at least one --module")
        for mod in args.module:
            results.append(
                ingest_result(
                    module=mod,
                    passed=args.passed,
                    failed=args.failed,
                    errors=args.errors,
                    skipped=args.skipped,
                    exit_code=args.exit_code,
                    command=args.command,
                    receipt_ref=args.receipt_ref,
                    ledger_path=ledger_path,
                    write_receipt_dir=write_dir,
                )
            )
    else:
        modules = list(args.module)
        if args.all:
            modules = sorted(p.name for p in (REPO_ROOT / "packages").glob("jaeger-*") if p.is_dir())
        if not modules:
            parser.error("Provide --module <pkg> or --all")
        for mod in modules:
            results.append(
                run_package_tests(
                    module=mod,
                    timeout_s=args.timeout,
                    ledger_path=ledger_path,
                    write_receipt_dir=write_dir,
                )
            )

    print(json.dumps({"ok": True, "results": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
