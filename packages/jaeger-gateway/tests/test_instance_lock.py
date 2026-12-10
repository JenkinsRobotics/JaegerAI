"""Regression tests for single-instance OS Gateway lock (prevents split-brain SQLite recovery)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from jaeger_gateway.runtime_modules.instance_lock import (
    GatewayAlreadyRunningError,
    GatewayInstanceLock,
)
from jaeger_gateway.runtime_modules.serve_launcher import run_serve_modular_gateway


def test_gateway_instance_lock_blocks_second_holder_even_on_different_port(tmp_path: Path) -> None:
    lock1 = GatewayInstanceLock(tmp_path, port=33418)
    lock1.acquire(wait_s=0.0)
    try:
        # Same state_dir, same port -> blocked
        lock_same_port = GatewayInstanceLock(tmp_path, port=33418)
        with pytest.raises(GatewayAlreadyRunningError) as exc_same:
            lock_same_port.acquire(wait_s=0.0)
        assert "33418" in str(exc_same.value)
        assert lock1.lock_path == tmp_path / "run" / "gateway.lock"
        assert lock1.lock_path.is_file()

        # Same state_dir, DIFFERENT port -> MUST ALSO BE BLOCKED (one owner per SQLite DB)
        lock_diff_port = GatewayInstanceLock(tmp_path, port=33499)
        with pytest.raises(GatewayAlreadyRunningError) as exc_diff:
            lock_diff_port.acquire(wait_s=0.0)
        assert "port=33418" in str(exc_diff.value)
        assert "33499" in str(exc_diff.value)

        # Distinct state_dir -> allowed independently
        other_state = tmp_path / "isolated_state"
        lock_other = GatewayInstanceLock(other_state, port=33499)
        lock_other.acquire(wait_s=0.0)
        lock_other.release()
    finally:
        lock1.release()

    # Once released, another instance acquires cleanly
    lock3 = GatewayInstanceLock(tmp_path, port=33499)
    lock3.acquire(wait_s=0.0)
    lock3.release()


def test_serve_launcher_rejects_duplicate_before_instantiating_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A duplicate Gateway MUST fail on the state_dir lock BEFORE touching SQLite or ModularGatewayRuntime."""
    import jaeger_gateway.runtime as gw_runtime

    holder = GatewayInstanceLock(tmp_path, port=39918)
    holder.acquire(wait_s=0.0)
    runtime_constructed = False

    class _ExplodingRuntime:
        def __init__(self, *args, **kwargs):
            nonlocal runtime_constructed
            runtime_constructed = True
            raise AssertionError("ModularGatewayRuntime must NEVER be instantiated when lock is held!")

    monkeypatch.setattr(gw_runtime, "ModularGatewayRuntime", _ExplodingRuntime)
    monkeypatch.setenv("JAEGER_LOCK_WAIT_S", "0")
    try:
        # Even requesting a DIFFERENT port against the same state_dir must fail before boot
        with pytest.raises(GatewayAlreadyRunningError):
            asyncio.run(
                run_serve_modular_gateway(
                    host="127.0.0.1",
                    port=39999,
                    webui_port=39990,
                    state_dir=tmp_path,
                    workspace=tmp_path,
                )
            )
        assert runtime_constructed is False
    finally:
        holder.release()
