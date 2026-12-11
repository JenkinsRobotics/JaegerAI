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

    class SlowBoard:
        def summary(self):
            started.set()
            release.wait(5)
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
                async with client.ws_connect("/v1/rpc/ws", timeout=1) as ws:
                    ready = await ws.receive_json(timeout=1)
                    assert ready["params"]["event"] == "gateway.ready"
                    await ws.send_json({"jsonrpc": "2.0", "id": "list", "method": "session.list"})
                    response = await ws.receive_json(timeout=1)
                    assert response["id"] == "list" and "result" in response
                assert (await asyncio.wait_for(toggle, 3)).status == 503
                assert (await client.get("/v1/board")).status == 409
            finally:
                release.set()
    finally:
        coordinator.close()
