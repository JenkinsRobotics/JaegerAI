#!/usr/bin/env python3
"""Pytest runner with single-pass flake detection.

Runs pytest with an external cache directory (keeping the repo free of
.pytest_cache). On exit code 1 (test failure), reruns only the failed tests
once with --lf:
- If the rerun also fails, exits non-zero (real failure is never hidden).
- If the rerun passes, records every flaky test nodeid to the JSON report and
  GITHUB_STEP_SUMMARY (when set), emits GitHub Actions warning annotations, and
  exits 0 (or 1 if --fail-on-flake is passed).
- Collection/usage/internal errors (exit code >= 2) fail immediately.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def parse_failed_nodeids(junit_xml: Path) -> list[str]:
    if not junit_xml.is_file():
        return []
    tree = ET.parse(junit_xml)
    failed: list[str] = []
    for case in tree.getroot().iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            classname = case.attrib.get("classname", "")
            name = case.attrib.get("name", "")
            failed.append(f"{classname}::{name}" if classname else name)
    return failed


def write_summary(summary_path: Path | None, flaky_tests: list[str], rerun_rc: int | None) -> None:
    if not summary_path or not flaky_tests:
        return
    bt = chr(96)
    lines = [
        f"### Flaky Tests Detected (Passed on {bt}--lf{bt} Rerun)",
        "",
        f"- Flaky count: **{len(flaky_tests)}** (rerun exit code: {bt}{rerun_rc}{bt})",
    ]
    for nodeid in flaky_tests:
        lines.append(f"- {bt}{nodeid}{bt}")
    lines.append("")
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def run_with_flake_check(
    pytest_args: list[str],
    *,
    python_exe: str = sys.executable,
    cache_dir: Path | None = None,
    report_json: Path | None = None,
    fail_on_flake: bool = False,
) -> tuple[int, dict]:
    cleaned_args = [a for a in pytest_args if a != "--"]
    filtered_args: list[str] = []
    skip_next = False
    for idx, arg in enumerate(cleaned_args):
        if skip_next:
            skip_next = False
            continue
        if arg == "-p" and idx + 1 < len(cleaned_args) and cleaned_args[idx + 1] == "no:cacheprovider":
            skip_next = True
            continue
        if arg == "-pno:cacheprovider":
            continue
        filtered_args.append(arg)

    with tempfile.TemporaryDirectory(prefix="jaeger-pytest-flake-") as td:
        tmp_path = Path(td)
        ext_cache = cache_dir if cache_dir is not None else tmp_path / "cache"
        ext_cache.mkdir(parents=True, exist_ok=True)
        junit_initial = tmp_path / "initial-junit.xml"

        base_cmd = [python_exe, "-B", "-m", "pytest", "-o", f"cache_dir={ext_cache}"]
        initial_cmd = [*base_cmd, f"--junitxml={junit_initial}", *filtered_args]
        first = subprocess.run(initial_cmd)

        report: dict = {
            "initial_exit_code": first.returncode,
            "rerun_attempted": False,
            "rerun_exit_code": None,
            "flaky_tests": [],
            "status": "passed" if first.returncode == 0 else "failed",
        }

        if first.returncode == 0:
            rc = 0
        elif first.returncode != 1:
            rc = first.returncode
        else:
            failed_first = parse_failed_nodeids(junit_initial)
            report["rerun_attempted"] = True
            print(
                f"[flake-check] Initial pytest run failed ({len(failed_first)} failed test(s)); "
                "rerunning failed tests once with --lf...",
                flush=True,
            )
            rerun_cmd = [*base_cmd, "--lf", *filtered_args]
            second = subprocess.run(rerun_cmd)
            report["rerun_exit_code"] = second.returncode
            if second.returncode == 0:
                report["flaky_tests"] = failed_first
                report["status"] = "flaky"
                for nodeid in failed_first:
                    print(f"::warning::Flaky test passed on rerun: {nodeid}", flush=True)
                summary_env = os.environ.get("GITHUB_STEP_SUMMARY")
                if summary_env:
                    write_summary(Path(summary_env), failed_first, second.returncode)
                rc = 1 if fail_on_flake else 0
            else:
                report["status"] = "failed"
                rc = second.returncode

        if report_json is not None:
            report_json.parent.mkdir(parents=True, exist_ok=True)
            report_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return rc, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run pytest with single-pass --lf flake detection.")
    parser.add_argument("--cache-dir", type=Path, default=None, help="External pytest cache dir (never inside repo).")
    parser.add_argument("--report-json", type=Path, default=None, help="Optional path to write flake report JSON.")
    parser.add_argument(
        "--fail-on-flake",
        action="store_true",
        help="Exit non-zero even when failed tests pass on rerun.",
    )
    args, pytest_args = parser.parse_known_args(argv)
    rc, _ = run_with_flake_check(
        pytest_args,
        cache_dir=args.cache_dir,
        report_json=args.report_json,
        fail_on_flake=args.fail_on_flake,
    )
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
