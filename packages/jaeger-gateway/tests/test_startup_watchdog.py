"""Unit tests for Gateway StartupWatchdog (deadlock detection, leases, race-free disarm)."""

from __future__ import annotations

import json
from pathlib import Path
import threading

import pytest

from jaeger_gateway.runtime_modules.startup_watchdog import (
    DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S,
    MIN_STARTUP_WATCHDOG_TIMEOUT_S,
    SERVICE_RESTART_EXIT_CODE,
    StartupWatchdogHandle,
    arm_startup_watchdog,
    resolve_startup_watchdog_timeout,
)


def test_timeout_resolution_handles_invalid_nan_inf_and_floor() -> None:
    assert resolve_startup_watchdog_timeout("") == DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("not-a-number") == DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("nan") == DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("inf") == DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("-5") == DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("5") == MIN_STARTUP_WATCHDOG_TIMEOUT_S
    assert resolve_startup_watchdog_timeout("120") == 120.0


def test_watchdog_fires_on_wedged_startup_and_writes_stack_dump(tmp_path: Path) -> None:
    fired = threading.Event()
    exit_codes: list[int] = []

    def fake_exit(code: int) -> None:
        exit_codes.append(code)
        fired.set()

    handle = StartupWatchdogHandle(
        state_dir=tmp_path,
        timeout_s=0.08,
        poll_slice_s=0.02,
        cpu_clock=lambda: 0.0,  # Zero CPU delta simulates parked deadlock
        exit_fn=fake_exit,
    ).start()
    handle.report_progress("sqlite_open", lease_s=0.08)

    assert fired.wait(2.0), "Watchdog should have fired on parked startup"
    assert exit_codes == [SERVICE_RESTART_EXIT_CODE]
    assert handle.state == "firing"
    assert handle.disarm() is False  # Disarm loses once firing starts
    assert handle.dump_path.is_file()
    dump_text = handle.dump_path.read_text(encoding="utf-8")
    assert "startup_watchdog_fired" in dump_text
    assert "sqlite_open" in dump_text
    assert "Current thread" in dump_text or "Thread 0x" in dump_text


def test_watchdog_disarm_prevents_firing_and_leases_extend_deadline(tmp_path: Path) -> None:
    fired = threading.Event()
    fake_now = [100.0]

    handle = StartupWatchdogHandle(
        state_dir=tmp_path,
        timeout_s=0.1,
        poll_slice_s=0.01,
        clock=lambda: fake_now[0],
        cpu_clock=lambda: 0.0,
        exit_fn=lambda _c: fired.set(),
    ).start()

    # Extending phase lease moves deadline out beyond initial 100.1
    assert handle.report_progress("mcp_discovery", lease_s=1.0) is True
    fake_now[0] = 100.5
    assert not fired.wait(0.08)
    assert handle.phase == "mcp_discovery"

    assert handle.disarm(reason="listeners_bound") is True
    assert handle.state == "disarmed"
    fake_now[0] = 999.0
    assert not fired.wait(0.08)


def test_watchdog_cpu_fallback_extends_bounded_times_then_fires(tmp_path: Path) -> None:
    fired = threading.Event()
    fake_now = [0.0]
    fake_cpu = [0.0]

    def clock() -> float:
        fake_now[0] += 0.2
        return fake_now[0]

    def cpu_clock() -> float:
        # Always burns CPU -> earns exactly 3 capped extensions, then fires on 4th expiry
        fake_cpu[0] += 5.0
        return fake_cpu[0]

    handle = StartupWatchdogHandle(
        state_dir=tmp_path,
        timeout_s=0.05,
        poll_slice_s=0.01,
        clock=clock,
        cpu_clock=cpu_clock,
        exit_fn=lambda _c: fired.set(),
    ).start()
    assert fired.wait(2.0)
    assert handle.state == "firing"


def test_arm_startup_watchdog_respects_env_opt_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_STARTUP_WATCHDOG", "0")
    assert arm_startup_watchdog(state_dir=tmp_path) is None
    monkeypatch.delenv("JAEGER_STARTUP_WATCHDOG", raising=False)
    h = arm_startup_watchdog(state_dir=tmp_path, timeout_s=60.0)
    assert h is not None
    assert h.disarm() is True
    assert json.loads(json.dumps({"ok": True}))["ok"] is True
