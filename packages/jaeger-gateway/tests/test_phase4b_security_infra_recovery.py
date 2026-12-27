"""Deterministic Phase 4B security, infrastructure wiring, and stalled-worker recovery tests."""

from __future__ import annotations

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.autodream_coordinator import autonomous_maintenance_step
from jaeger_gateway.runtime_modules.turn_runner import execute_turn
from jaeger_models.oauth_health import check_provider_auth_health
from jaeger_orchestration.delivery_circuit_breaker import DeliveryCircuitBreaker
from jaeger_orchestration.task_board import BoardError, TaskBoard, TaskBoardDispatcher


def _make_jwt(exp: float) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"sub": "u1", "exp": exp}).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def test_privacy_classifier_blocks_sensitive_prompt_from_cloud_model(tmp_path: Path, monkeypatch) -> None:
    """Sensitive financial/medical/legal prompts must never route to a cloud model when jev_sensitive_local_only=True."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        sid = rt.store.create_session(title="Privacy Gate")["session_id"]
        cloud_calls: list[str] = []

        class _FakeCloudModel:
            model_id = "openai:gpt-5.4"
            provider = "openai"

            def complete(self, *_a, **_kw):
                cloud_calls.append("called")
                return {"content": "leaked"}

        monkeypatch.setattr(rt, "_build_active_model", lambda **_kw: _FakeCloudModel())
        rt.routing.update(primary="openai:gpt-5.4", jev_sensitive_local_only=True)

        gen = rt.hub.open_generation(sid)
        out = execute_turn(
            rt,
            sid,
            "Please review my medical record and diagnosis for patient id 99812.",
            gen,
            rt.hub,
        )
        assert out["ok"] is False
        assert out.get("error_code") == "local_model_required" or "local" in str(out.get("content") or "").lower()
        assert cloud_calls == []
    finally:
        rt.close()


def test_inf01_to_inf05_runtime_wiring_and_persistence(tmp_path: Path, monkeypatch) -> None:
    """INF-01..05 helpers are live on ModularGatewayRuntime, quarantine corrupt JSON, checkpoint WALs, and persist breaker state."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    # Seed a corrupt JSON file before boot to prove INF-02 rescues it on startup
    (state_dir / "broken_seed.json").write_text("{corrupt truncated json", encoding="utf-8")

    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=state_dir)
    try:
        # INF-01: live StartupWatchdog marked ready
        assert rt.process_watchdog is not None
        assert rt.process_watchdog.snapshot()["ready"] is True

        # INF-02: corrupt JSON rescued into .quarantine/ + maintenance checkpoints SQLite WALs
        assert not (state_dir / "broken_seed.json").exists()
        assert list((state_dir / ".quarantine").glob("broken_seed.*.json"))
        maint = autonomous_maintenance_step(rt, {})
        assert maint["acted"] is True
        assert isinstance(maint.get("wal_checkpoint"), dict)
        assert "modular_gateway.sqlite3" in maint["wal_checkpoint"]["checked"]

        # INF-04: DeliveryCircuitBreaker persists across restarts
        assert rt.delivery_circuit_breaker is not None
        now_ts = time.time()
        for _ in range(3):
            rt.delivery_circuit_breaker.record_failure("webhook:dead", "404 Not Found", now=now_ts)
        assert rt.delivery_circuit_breaker.claim_delivery_key("msg:dedupe:1", ttl_s=600.0, now=now_ts) is True

        restarted = DeliveryCircuitBreaker(state_path=state_dir / "delivery_circuit_state.json")
        allowed, reason = restarted.allow("webhook:dead", now=now_ts + 5.0)
        assert allowed is False and "quarantined" in reason
        assert restarted.claim_delivery_key("msg:dedupe:1", ttl_s=600.0, now=now_ts + 5.0) is False

        # INF-05: live ConfigHotReloader detects valid routing JSON updates
        seen: list[str] = []
        rt.config_reloader.on_change("model_routing.json", lambda fn, _d: seen.append(fn))
        (state_dir / "model_routing.json").write_text(json.dumps({"primary": "omlx:qwen3-4b"}), encoding="utf-8")
        assert "model_routing.json" in rt.config_reloader.poll_once()
        assert seen == ["model_routing.json"]
    finally:
        rt.close()

    # INF-03: OAuth expiry & xAI/YouTube coverage without secret leaks
    now_fixed = 1_800_000_000.0
    expired_jwt = _make_jwt(now_fixed - 60.0)
    soon_jwt = _make_jwt(now_fixed + 3600.0)
    oauth_dir = tmp_path / "oauth_state"
    oauth_dir.mkdir(parents=True, exist_ok=True)
    (oauth_dir / "secrets.env").write_text(
        f"OMLX_API_KEY=secret_omlx_val\nXAI_API_KEY={expired_jwt}\nYOUTUBE_OAUTH_TOKEN={soon_jwt}\n",
        encoding="utf-8",
    )
    for var in ("OMLX_API_KEY", "XAI_API_KEY", "GROK_API_KEY", "YOUTUBE_API_KEY", "YOUTUBE_OAUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    health = check_provider_auth_health(oauth_dir, check_gh=False, now=now_fixed)
    by_provider = {c["provider"]: c for c in health["checks"]}
    assert by_provider["xai"]["status"] == "expired"
    assert by_provider["youtube"]["status"] == "expiring_soon"
    assert "secret_omlx_val" not in json.dumps(health)
    assert expired_jwt not in json.dumps(health)


def test_recovery_drill_1_no_early_reclaim_and_single_replacement_on_race(tmp_path: Path) -> None:
    """Controlled clock: no early reclaim before lease_grace_s; exactly one replacement when two supervisors race."""
    board = TaskBoard(tmp_path / "board.sqlite3")
    item = board.add_batch([{"title": "Long synthesis task", "brief": "Produce output"}], created_by="owner")[0]

    t0 = 1_700_000_000.0
    taken = board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="bot_a", now=t0)
    assert taken.state == "working" and taken.attempts == 1

    starts: list[tuple[str, int]] = []

    def _start(it, bot, _note):
        starts.append((bot, it.attempts))
        return True

    sup1 = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["bot_a", "bot_b"],
        is_bot_free=lambda _b: True,
        is_item_active=lambda _i: False,  # heartbeats stopped
        start_item=_start,
        lease_grace_s=30.0,
    )
    sup2 = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["bot_a", "bot_b"],
        is_bot_free=lambda _b: True,
        is_item_active=lambda _i: False,
        start_item=_start,
        lease_grace_s=30.0,
    )

    # Before lease expiry: no early reclaim
    early = sup1.tick_once(now=t0 + 29.0)
    assert early["reconciled"] == 0 and early["started"] == 0
    assert board.get(item.item_id).attempts == 1

    # After lease expiry: race two supervisors concurrently
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(sup1.tick_once, now=t0 + 35.0)
        f2 = pool.submit(sup2.tick_once, now=t0 + 35.0)
        r1, r2 = f1.result(), f2.result()

    assert r1["started"] + r2["started"] == 1
    assert len(starts) == 1
    cur = board.get(item.item_id)
    assert cur.state == "working" and cur.attempts == 2


def test_recovery_drill_2_restart_during_reclaim_bounded_retries_and_escalation(tmp_path: Path) -> None:
    """Restarting TaskBoard mid-reclaim preserves durable attempts, bounds retries, escalates to failed, zero duplicates."""
    db_path = tmp_path / "board.sqlite3"
    board1 = TaskBoard(db_path)
    item = board1.add_batch([{"title": "Flaky worker task", "brief": "Run once"}], created_by="owner")[0]
    t = 1_700_000_000.0
    board1.move(item.item_id, "take", actor_kind="dispatcher", bot_id="bot_a", now=t)

    # Simulate process restart with fresh TaskBoard + Dispatcher instances on each reclaim
    dispatches: list[int] = []
    for _ in range(3):
        t += 40.0
        restarted_board = TaskBoard(db_path)
        disp = TaskBoardDispatcher(
            board=restarted_board,
            list_bots=lambda: ["bot_a"],
            is_bot_free=lambda _b: True,
            is_item_active=lambda _i: False,
            start_item=lambda it, _b, _n: (dispatches.append(it.attempts) or True),
            lease_grace_s=30.0,
        )
        disp.tick_once(now=t)

    final_board = TaskBoard(db_path)
    final_item = final_board.get(item.item_id)
    assert final_item.state == "failed"
    assert final_item.attempts == 3
    # Attempt 1 was initial take; attempts 2 and 3 were reclaimed replacements; attempt 3 expired -> failed (no attempt 4)
    assert dispatches == [2, 3]


def test_recovery_drill_3_stale_callback_and_cancel_race_cannot_overwrite_or_revive(tmp_path: Path) -> None:
    """Stale attempt callbacks cannot overwrite a reassigned attempt (even same bot) or revive cancelled work."""
    board = TaskBoard(tmp_path / "board.sqlite3")
    item = board.add_batch([{"title": "Race target", "brief": "Strict fencing"}], created_by="owner")[0]
    t0 = 1_700_000_000.0

    # Attempt 1 claimed by bot_a, expires, reclaimed and re-assigned to bot_a as attempt 2
    att1 = board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="bot_a", now=t0)
    assert att1.attempts == 1
    board.move(item.item_id, "release", actor_kind="dispatcher", expected_attempt=1, now=t0 + 40.0)
    att2 = board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="bot_a", now=t0 + 41.0)
    assert att2.attempts == 2

    # Stale callback from attempt 1 must be rejected even though bot_a is still holder!
    with pytest.raises(BoardError) as stale_exc:
        board.move(
            item.item_id,
            "done",
            actor_kind="dispatcher",
            expected_attempt=1,
            text="stale attempt 1 result",
            now=t0 + 42.0,
        )
    assert stale_exc.value.code == "board_stale_attempt"
    assert board.get(item.item_id).state == "working"
    assert board.get(item.item_id).attempts == 2

    # Owner cancels the item; a concurrent/late recovery release or completion must NOT revive it
    board.move(item.item_id, "cancel", actor_kind="owner", text="Owner cancelled", now=t0 + 43.0)
    assert board.get(item.item_id).state == "cancelled"

    for action in ("release", "done", "take"):
        with pytest.raises(BoardError):
            board.move(item.item_id, action, actor_kind="dispatcher", bot_id="bot_b", now=t0 + 80.0)
    assert board.get(item.item_id).state == "cancelled"
