"""Unit tests for scripts/run_pytest_with_flake_check.py."""

from __future__ import annotations

import json
from pathlib import Path

from scripts import run_pytest_with_flake_check as runner


def test_flake_runner_detects_flaky_test_passing_on_rerun(tmp_path: Path) -> None:
    marker = tmp_path / "attempt.txt"
    test_file = tmp_path / "test_flaky_sample.py"
    test_file.write_text(
        f"""from pathlib import Path

def test_passes_second_time():
    p = Path({str(marker)!r})
    if not p.exists():
        p.write_text("1", encoding="utf-8")
        assert False, "first attempt synthetic flake"
    assert True
""",
        encoding="utf-8",
    )
    report_path = tmp_path / "flake.json"
    rc, report = runner.run_with_flake_check(
        ["-q", "--no-header", str(test_file)],
        cache_dir=tmp_path / "ext-cache",
        report_json=report_path,
    )
    assert rc == 0
    assert report["status"] == "flaky"
    assert report["rerun_attempted"] is True
    assert report["rerun_exit_code"] == 0
    assert any("test_passes_second_time" in nid for nid in report["flaky_tests"])
    assert json.loads(report_path.read_text(encoding="utf-8"))["status"] == "flaky"


def test_flake_runner_does_not_hide_persistent_failure(tmp_path: Path) -> None:
    test_file = tmp_path / "test_always_fails.py"
    test_file.write_text("def test_real_failure():\n    assert False\n", encoding="utf-8")
    rc, report = runner.run_with_flake_check(
        ["-q", "--no-header", str(test_file)],
        cache_dir=tmp_path / "ext-cache",
    )
    assert rc == 1
    assert report["status"] == "failed"
    assert report["rerun_attempted"] is True
    assert report["rerun_exit_code"] == 1
