"""Canonical chat sockets must carry a JPEG the Nexus composer already accepts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.routes_runs_ws import MAX_RUN_IMAGE_BYTES


def test_image_limit_matches_composer_six_megabyte_acceptance() -> None:
    assert MAX_RUN_IMAGE_BYTES >= 6 * 1024 * 1024


@pytest.mark.asyncio
async def test_canonical_ws_accepts_frame_larger_than_aiohttp_default(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_a, **_k: {"verdict": "complete", "content": "ok"})
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    # Larger than aiohttp's 4 MiB default, smaller than one base64-encoded 6 MiB JPEG (~8 MiB).
    payload = "x" * (5 * 1024 * 1024)
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH, max_msg_size=16 * 1024 * 1024) as ws:
                extensions = ws._response.headers.get("Sec-WebSocket-Extensions", "")
                assert "deflate" not in extensions.lower()
                await ws.send_str(payload)
                msg = await ws.receive(timeout=10)
                while msg.type == WSMsgType.TEXT and "gateway.ready" in msg.data:
                    msg = await ws.receive(timeout=10)
                assert msg.type == WSMsgType.TEXT, msg
                body = json.loads(msg.data)
                assert body["error"]["code"] == -32700
    finally:
        coord.close()
