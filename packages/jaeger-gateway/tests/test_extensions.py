"""Prove the Gateway remains responsive if an extension readiness probe hangs."""

from __future__ import annotations

import asyncio
import threading

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app


@pytest.mark.asyncio
async def test_hung_board_probe_does_not_stall_canonical_requests(tmp_path):
    started = threading.Event()
    release = threading.Event()
    calls = 0

    class SlowBoard:
        def summary(self):
            nonlocal calls
            calls += 1
            started.set()
            release.wait(10)
            return {}

    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True, "content": "done"})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, kanban_board=SlowBoard())
    try:
        async with TestClient(TestServer(app)) as client:
            toggle = asyncio.ensure_future(client.put("/v1/extensions/kanban", json={"enabled": True}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                concurrent = asyncio.create_task(client.put("/v1/extensions/kanban", json={"enabled": True}))
                async with client.ws_connect("/v1/rpc/ws", timeout=1) as ws:
                    ready = await ws.receive_json(timeout=1)
                    assert ready["params"]["event"] == "gateway.ready"
                    await ws.send_json({"jsonrpc": "2.0", "id": "list", "method": "session.list"})
                    response = await ws.receive_json(timeout=1)
                    assert response["id"] == "list" and "result" in response
                assert (await asyncio.wait_for(toggle, 3)).status == 503
                assert (await asyncio.wait_for(concurrent, 3)).status == 503
                assert (await client.put("/v1/extensions/kanban", json={"enabled": True})).status == 503
                assert calls == 1
                assert (await client.get("/v1/board")).status == 409
            finally:
                release.set()
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_later_disable_wins_over_inflight_enable_and_board_stays_lazy(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class Board:
        def __init__(self):
            started.set()
            release.wait(5)

        def summary(self):
            return {}

    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, kanban_board_provider=Board)
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/v1/board")).status == 409
            response = await client.get("/v1/extensions/kanban/health")
            assert (await response.json())["extension"]["healthy"] is None
            assert not started.is_set()
            enable = asyncio.create_task(client.put("/v1/extensions/kanban", json={"enabled": True}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                assert (await client.put("/v1/extensions/kanban", json={"enabled": False})).status == 200
            finally:
                release.set()
            assert (await asyncio.wait_for(enable, 2)).status == 409
            assert (await client.get("/v1/board")).status == 409
    finally:
        coordinator.close()
