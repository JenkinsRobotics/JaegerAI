"""Unit tests for awake-aware TurnLivenessWatchdog (sleep immunity, touch renewal, stalled abort)."""

from __future__ import annotations

import threading

import pytest

from jaeger_loop.liveness import (
    DEFAULT_TURN_LIVENESS_POLL_S,
    DEFAULT_TURN_LIVENESS_TIMEOUT_S,
    ActivitySnapshot,
    TurnLivenessWatchdog,
    resolve_turn_liveness_settings,
)


def test_resolve_turn_liveness_settings_handles_invalid_and_disable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_TURN_LIVENESS_TIMEOUT_S", "nan")
    monkeypatch.setenv("JAEGER_TURN_LIVENESS_POLL_S", "-3")
    timeout_s, poll_s = resolve_turn_liveness_settings()
    assert timeout_s == DEFAULT_TURN_LIVENESS_TIMEOUT_S
    assert poll_s == DEFAULT_TURN_LIVENESS_POLL_S

    disabled, _ = resolve_turn_liveness_settings(timeout_s=0)
    assert disabled is None


def test_watchdog_ignores_host_sleep_when_awake_clock_pauses() -> None:
    # Awake clock pauses at 100.0 even while wall clock advances across host sleep
    awake_now = [100.0]
    fired = threading.Event()

    wd = TurnLivenessWatchdog(
        session_id="sess_sleep",
        timeout_s=10.0,
        poll_s=0.01,
        generation=3,
        on_timeout=lambda _snap, _reason: fired.set(),
        awake_clock=lambda: awake_now[0],
    ).start()
    try:
        # 5 seconds of awake time -> still below 10s limit
        awake_now[0] = 105.0
        assert not fired.wait(0.06)
        assert not wd.fired

        # Activity touch resets awake idle to 0
        wd.touch(label="stream_delta")
        awake_now[0] = 114.0
        assert not fired.wait(0.06)
        assert not wd.fired

        # Crossing 10s awake idle since last touch fires cleanly with exact generation
        awake_now[0] = 116.0
        assert fired.wait(1.0)
        assert wd.fired
    finally:
        wd.stop()


def test_watchdog_fires_with_verified_snapshot_and_stop_prevents_abort() -> None:
    captured: list[tuple[ActivitySnapshot, str]] = []
    fired = threading.Event()
    awake_now = [50.0]

    def on_timeout(snap: ActivitySnapshot, reason: str) -> None:
        captured.append((snap, reason))
        fired.set()

    wd = TurnLivenessWatchdog(
        session_id="sess_stall",
        timeout_s=0.05,
        poll_s=0.01,
        generation=7,
        on_timeout=on_timeout,
        awake_clock=lambda: awake_now[0],
    ).start()
    try:
        awake_now[0] = 50.2
        assert fired.wait(1.0)
        assert len(captured) == 1
        snap, reason = captured[0]
        assert snap.generation == 7
        assert snap.awake_idle_s >= 0.19
        assert "generation=7" in reason
    finally:
        wd.stop()

    # Stopping cleanly before timeout never fires
    fired2 = threading.Event()
    wd2 = TurnLivenessWatchdog(
        session_id="sess_clean",
        timeout_s=5.0,
        poll_s=0.01,
        on_timeout=lambda _s, _r: fired2.set(),
    ).start()
    wd2.stop()
    assert not fired2.is_set()


def test_model_idle_limit_renews_on_stream_and_ends_before_tools():
    now = [0.0]
    wd = TurnLivenessWatchdog(session_id="test", generation=1, timeout_s=600, poll_s=1,
                              on_timeout=lambda *_: None, awake_clock=lambda: now[0])
    wd.touch(label="step_1_model")
    now[0] = 85
    wd.touch(label="stream_delta")
    now[0] = 120
    assert wd._check_once() is None
    wd.touch(label="step_1_model_done")
    wd.touch(label="tool_start:shell")
    now[0] = 350
    assert wd._check_once() is None
    wd.touch(label="step_2_model")
    now[0] = 440
    assert "limit 90.0s" in wd._check_once()[1]
    assert wd._check_once() is None
