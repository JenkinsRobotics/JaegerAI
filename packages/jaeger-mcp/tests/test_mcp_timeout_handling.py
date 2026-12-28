"""Tests for CB-023: bounded MCP connection timeout handling (no unhandled TimeoutError)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from jaeger_mcp.client import JaegerMCPManager
from jaeger_mcp.registry import MCPServerConfig


class _DummyToolRegistry:
    def __init__(self) -> None:
        self.registered: dict[str, object] = {}

    def register(self, name: str, *args, **kwargs) -> None:
        self.registered[name] = (args, kwargs)

    def unregister(self, name: str) -> None:
        self.registered.pop(name, None)


def test_connect_all_handles_outer_timeout_fail_closed(tmp_path: Path, monkeypatch) -> None:
    mgr = JaegerMCPManager(tmp_path)
    cfg = MCPServerConfig(
        name="slow_srv",
        transport="stdio",
        command="echo",
        args=["hi"],
        timeout_s=3.0,
    )
    mgr._configs[cfg.name] = cfg

    def _raising_run(coro, timeout=35.0):
        coro.close()
        raise TimeoutError("outer connect_all timeout")

    monkeypatch.setattr(mgr, "_run", _raising_run)

    tools = mgr.connect_all()
    assert tools == []
    health = mgr._health.get("slow_srv")
    assert health is not None
    assert health.connected is False
    assert "timed out" in (health.error or "").lower()


def test_register_into_registry_survives_outer_timeout(tmp_path: Path, monkeypatch) -> None:
    mgr = JaegerMCPManager(tmp_path)
    cfg = MCPServerConfig(
        name="stalled_srv",
        transport="stdio",
        command="echo",
        args=["hi"],
        timeout_s=3.0,
    )
    mgr._configs[cfg.name] = cfg

    def _raising_run(coro, timeout=35.0):
        coro.close()
        raise TimeoutError("stalled connect")

    monkeypatch.setattr(mgr, "_run", _raising_run)

    reg = _DummyToolRegistry()
    count = mgr.register_into_registry(reg)
    assert count == 0
    assert reg.registered == {}
    assert mgr._health["stalled_srv"].connected is False


def test_connect_all_isolates_per_server_timeout(tmp_path: Path, monkeypatch) -> None:
    mgr = JaegerMCPManager(tmp_path)
    slow = MCPServerConfig(name="slow", transport="stdio", command="echo", timeout_s=3.0)
    fast = MCPServerConfig(name="fast", transport="stdio", command="echo", timeout_s=3.0)
    mgr._configs["slow"] = slow
    mgr._configs["fast"] = fast

    async def _fake_connect_one(cfg: MCPServerConfig):
        if cfg.name == "slow":
            raise asyncio.TimeoutError("server handshake timed out")
        return [{"server": "fast", "name": "ping", "description": "pong", "parameters": {}}]

    monkeypatch.setattr(mgr, "_connect_one", _fake_connect_one)
    try:
        tools = mgr.connect_all()
        assert len(tools) == 1
        assert tools[0]["server"] == "fast"
        assert mgr._health["slow"].connected is False
        assert "timed out" in (mgr._health["slow"].error or "").lower()
    finally:
        mgr.close()
