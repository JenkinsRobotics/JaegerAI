"""Regression tests for audit-ci.md defects D1, D2, and D5."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_status.catalog import compute_package_content_hash
from jaeger_status.graph import ModuleGraph
from jaeger_status.ledger import EvidenceLedger, default_ledger_path
from jaeger_status.service import ModuleStatusService


REPO_ROOT = Path(__file__).resolve().parents[3]


def test_d1_batch_filter_tools_matches_per_tool_and_is_fast(tmp_path: Path) -> None:
    """D1: ModuleStatusService.filter_tools batches evaluation into one snapshot."""
    graph = ModuleGraph.from_repo(REPO_ROOT)
    ledger = EvidenceLedger(tmp_path / "status.sqlite3")
    try:
        svc = ModuleStatusService(
            ledger=ledger,
            graph=graph,
            disabled_modules_provider=lambda: {"jaeger-vision", "jaeger-droid"},
            tool_module_map={"live_vision_start": "jaeger-vision", "identify_room_people": "jaeger-droid"},
        )
        tool_names = [
            "live_vision_start",
            "live_vision_stop",
            "identify_room_people",
            "memory_recall",
            "web_search",
        ] + [f"synthetic_tool_{i}" for i in range(180)]

        t0 = time.perf_counter()
        batch = svc.filter_tools(tool_names)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        assert elapsed_ms < 1000.0, f"filter_tools took {elapsed_ms:.1f}ms (expected < 1000ms)"
        for nm in tool_names[:5]:
            single = svc.tool_eligibility(nm)
            assert batch[nm] == (single.eligible, single.reason)
        assert batch["live_vision_start"][0] is False
        assert batch["identify_room_people"][0] is False
        assert batch["memory_recall"][0] is True
    finally:
        ledger.close()


def test_d1_package_hash_cache_invalidates_immediately_on_edit(tmp_path: Path) -> None:
    """D1: stat-signature cache must invalidate immediately when any package file changes."""
    pkg_dir = tmp_path / "jaeger-sample"
    src_dir = pkg_dir / "src" / "jaeger_sample"
    src_dir.mkdir(parents=True)
    init_file = src_dir / "__init__.py"
    init_file.write_text("X = 1\n", encoding="utf-8")

    h1 = compute_package_content_hash(pkg_dir)
    h1_cached = compute_package_content_hash(pkg_dir)
    assert h1 == h1_cached

    init_file.write_text("X = 22\n", encoding="utf-8")
    h2 = compute_package_content_hash(pkg_dir)
    assert h2 != h1

    init_file.write_text("X = 1\n", encoding="utf-8")
    h3 = compute_package_content_hash(pkg_dir)
    assert h3 == h1


def test_d5_default_ledger_path_honors_jaeger_state_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D5: EvidenceLedger() resolves JAEGER_STATE_DIR before ~/.jaeger."""
    state_dir = tmp_path / "custom_state"
    monkeypatch.setenv("JAEGER_STATE_DIR", str(state_dir))

    expected = state_dir / "module_status.sqlite3"
    assert default_ledger_path() == expected

    ledger = EvidenceLedger()
    try:
        assert ledger.db_path == expected
        assert expected.is_file()
    finally:
        ledger.close()

    monkeypatch.delenv("JAEGER_STATE_DIR", raising=False)
    assert default_ledger_path() == Path.home() / ".jaeger" / "module_status.sqlite3"


def test_d2_ingest_package_tests_cli_writes_ledger_and_receipt(tmp_path: Path) -> None:
    """D2: scripts/ingest_package_tests.py ingests per-package results honoring JAEGER_STATE_DIR."""
    state_dir = tmp_path / "cli_state"
    env = dict(os.environ)
    env["JAEGER_STATE_DIR"] = str(state_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    src_paths = [str(p) for p in sorted((REPO_ROOT / "packages").glob("jaeger-*/src"))]
    src_paths.append(str(REPO_ROOT))
    env["PYTHONPATH"] = os.pathsep.join(src_paths)

    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(REPO_ROOT / "scripts" / "ingest_package_tests.py"),
            "--record-only",
            "--module",
            "jaeger-finance",
            "--passed",
            "12",
            "--failed",
            "0",
            "--exit-code",
            "0",
            "--write-receipt",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["results"][0]["inserted"] == 1
    assert payload["results"][0]["outcome"] == "pass"

    ledger_file = state_dir / "module_status.sqlite3"
    assert ledger_file.is_file()
    ledger = EvidenceLedger(ledger_file)
    try:
        rows = ledger.list_for_module("jaeger-finance")
        assert len(rows) == 1
        assert rows[0].producer == "scripts.ingest_package_tests"
    finally:
        ledger.close()

    receipt_files = list((state_dir / "evidence" / "receipts").glob("pkg-test-jaeger-finance-*.json"))
    assert len(receipt_files) == 1

    from jaeger_gateway.runtime_modules.module_status_adapter import GatewayModuleStatusAdapter

    fresh_state = tmp_path / "fresh_gateway_state"
    (fresh_state / "evidence" / "receipts").mkdir(parents=True)
    target_receipt = fresh_state / "evidence" / "receipts" / receipt_files[0].name
    target_receipt.write_text(receipt_files[0].read_text(encoding="utf-8"), encoding="utf-8")

    fake_rt = SimpleNamespace(state_dir=fresh_state, module_manager=None, tools=None)
    adapter = GatewayModuleStatusAdapter(fake_rt, repo_root=REPO_ROOT)
    try:
        loaded = adapter.ingest_on_disk_receipts()
        assert loaded > 0
        st = adapter.service.status_answer("jaeger-finance")[0]
        assert st.health.value == "healthy"
        assert len(st.evidence_ids) >= 1
    finally:
        adapter.close()
