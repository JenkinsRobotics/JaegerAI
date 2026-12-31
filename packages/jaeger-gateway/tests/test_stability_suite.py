"""Unit tests for Phase 1 Hermes-ported stability modules."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from jaeger_gateway.runtime_modules.config_hot_reload import ConfigHotReloader
from jaeger_gateway.runtime_modules.process_watchdog import StartupWatchdog
from jaeger_models.oauth_health import check_provider_auth_health
from jaeger_orchestration.delivery_circuit_breaker import DeliveryCircuitBreaker
from jaeger_reliability.storage_guard import (
    check_disk_space,
    checkpoint_sqlite_databases,
    rescue_corrupt_json_files,
)


def test_startup_watchdog_milestones_and_registry(tmp_path: Path) -> None:
    wd = StartupWatchdog(state_dir=tmp_path, deadline_s=30.0)
    wd.mark("load_config")
    wd.register_child(999999, kind="mcp", label="shared-brain")
    reaped = wd.reap_stale_orphans(dry_run=True)
    assert isinstance(reaped, list)
    wd.unregister_child(999999)
    wd.mark_ready()
    snap = wd.snapshot()
    assert snap["ready"] is True
    assert snap["overdue"] is False
    assert len(snap["milestones"]) == 2


def test_config_hot_reloader_valid_and_invalid_json(tmp_path: Path) -> None:
    cfg = tmp_path / "model_routing.json"
    cfg.write_text(json.dumps({"primary": "omlx:gemma-4-e4b-it-4bit"}), encoding="utf-8")
    seen: list[tuple[str, dict]] = []
    reloader = ConfigHotReloader(state_dir=tmp_path)
    reloader.on_change("model_routing.json", lambda fn, data: seen.append((fn, data)))

    # No change yet
    assert reloader.poll_once() == []

    # Invalid JSON fails closed without invoking callback
    cfg.write_text("{broken json", encoding="utf-8")
    assert reloader.poll_once() == []
    assert "model_routing.json" in reloader.last_errors

    # Valid update fires callback and clears error
    cfg.write_text(json.dumps({"primary": "omlx:Ministral-3-3B-Instruct-2512-4bit"}), encoding="utf-8")
    assert reloader.poll_once() == ["model_routing.json"]
    assert len(seen) == 1
    assert seen[0][1]["primary"] == "omlx:Ministral-3-3B-Instruct-2512-4bit"
    assert reloader.last_errors == {}


def test_storage_guard_disk_wal_and_corrupt_json_rescue(tmp_path: Path) -> None:
    disk = check_disk_space(tmp_path, min_free_gb=0.01)
    assert disk.ok is True and disk.free_gb > 0

    db = tmp_path / "sample.sqlite3"
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    wal = checkpoint_sqlite_databases(tmp_path)
    assert "sample.sqlite3" in wal["checked"]
    assert wal["errors"] == {}

    (tmp_path / "good.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "bad.json").write_text("{truncated", encoding="utf-8")
    rescued = rescue_corrupt_json_files(tmp_path)
    assert rescued == ["bad.json"]
    assert (tmp_path / "good.json").exists()
    assert not (tmp_path / "bad.json").exists()


def test_circuit_breaker_idempotency_and_loop_guard() -> None:
    cb = DeliveryCircuitBreaker(failure_threshold=2, base_cooldown_s=10.0)
    assert cb.allow("ollama:local", now=100.0)[0] is True
    cb.record_failure("ollama:local", "404 model not found", now=100.0)
    assert cb.allow("ollama:local", now=101.0)[0] is True
    cb.record_failure("ollama:local", "404 model not found", now=102.0)
    allowed, reason = cb.allow("ollama:local", now=105.0)
    assert allowed is False and "quarantined" in reason
    assert cb.allow("ollama:local", now=120.0)[0] is True

    # Idempotency ledger
    assert cb.claim_delivery_key("mail:42", ttl_s=60.0, now=100.0) is True
    assert cb.claim_delivery_key("mail:42", ttl_s=60.0, now=110.0) is False
    assert cb.claim_delivery_key("mail:42", ttl_s=60.0, now=200.0) is True

    # Bot loop guard
    assert cb.check_bot_hop("c1", "jaeger")[0] is True
    assert cb.check_bot_hop("c1", "hermes")[0] is True
    assert cb.check_bot_hop("c1", "jaeger")[0] is True
    assert cb.check_bot_hop("c1", "hermes")[0] is True
    ok_loop, msg = cb.check_bot_hop("c1", "jaeger")
    assert ok_loop is False and "loop" in msg.lower()


def test_oauth_health_reads_secrets_without_exposing_values(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("OMLX_API_KEY=secret_value_123\n", encoding="utf-8")
    res = check_provider_auth_health(tmp_path, check_gh=False)
    text_dump = json.dumps(res)
    assert "secret_value_123" not in text_dump
    omlx_row = next(c for c in res["checks"] if c["provider"] == "omlx")
    assert omlx_row["status"] == "ok"
