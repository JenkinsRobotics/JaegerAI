"""Phone GET /api/sessions/{id}/messages matches Hermes public wire (api_content present, sidecars null)."""
from __future__ import annotations

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.phone_protocol import PUBLIC_WIRE_KEYS, transcript
from jaeger_gateway.phone_transport import CHAT_WS, PHONE_SESSIONS, PhoneListener
from jaeger_gateway.routes_hermes_mobile import MobileBridgeStore


def test_transcript_includes_nullable_api_content_and_strips_sidecars() -> None:
    rows = transcript([
        {
            "id": 1, "role": "user", "content": "hi", "created_at": 1.0,
            "api_content": "DO-NOT-LEAK", "reasoning": "secret", "display_metadata": {"nested": {"private": "DO-NOT-LEAK"}},
        },
        {"id": 2, "role": "assistant", "content": "hello", "created_at": 2.0},
    ])
    assert len(rows) == 2
    assert rows[0]["display_metadata"] is None
    for row in rows:
        for key in PUBLIC_WIRE_KEYS:
            assert key in row
        assert row["api_content"] is None
        assert row["reasoning"] is None
        assert row["reasoning_content"] is None
        assert "metadata" not in row
    assert rows[0]["text"] == "hi" and rows[1]["text"] == "hello"


def test_phone_messages_endpoint_wire_pagination_privacy_and_auth(tmp_path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True})
    app = create_gateway_app(store=store, coordinator=coord, hub=hub)
    sid = store.main_chat_session()["session_id"]
    store.append_message(sid, "user", "first", metadata={"api_content": "SIDECAR", "reasoning": "hidden"})
    store.append_message(sid, "assistant", "second")
    devices = MobileBridgeStore(tmp_path / "mobile.sqlite3")
    listener = PhoneListener(devices, app[CHAT_WS], session_list=app[PHONE_SESSIONS])

    async def body() -> None:
        await listener.start(port=0)
        try:
            from aiohttp import ClientSession
            base = "http://127.0.0.1:" + str(listener.runner.addresses[0][1])
            device = devices.pair_device(name="Test phone", capabilities=["jaeger_chat"])
            async with ClientSession() as client:
                assert (await client.get(base + f"/api/sessions/{sid}/messages")).status == 401
                login = await client.post(base + "/auth/password-login", json={
                    "provider": "basic", "username": device["device_id"], "password": device["pair_token"],
                })
                token = (await login.json())["access_token"]
                headers = {"Authorization": f"Bearer {token}"}
                page = await (await client.get(
                    base + f"/api/sessions/{sid}/messages?limit=1&offset=0&order=oldest", headers=headers,
                )).json()
                assert page["pagination"]["returned"] == 1
                first = page["messages"][0]
                assert first["content"] == "first"
                assert first["api_content"] is None
                assert first["reasoning"] is None
                nxt = await (await client.get(
                    base + f"/api/sessions/{sid}/messages?limit=1&offset=1&order=oldest", headers=headers,
                )).json()
                assert nxt["pagination"]["returned"] == 1
                assert nxt["messages"][0]["text"] == "second"
                rest = await (await client.get(
                    base + f"/api/sessions/{sid}/messages?limit=10&offset=0&order=oldest", headers=headers,
                )).json()
                assert [m["text"] for m in rest["messages"]] == ["first", "second"]
                for m in rest["messages"]:
                    for key in PUBLIC_WIRE_KEYS:
                        assert key in m
                    assert m["api_content"] is None
                    assert "SIDECAR" not in str(m)
                    assert "hidden" not in str(m.get("reasoning") or "")
                other = await client.get(
                    base + f"/api/sessions/{sid}/messages?profile=other", headers=headers,
                )
                assert other.status in (400, 404)
        finally:
            await listener.stop()
            coord.close()

    asyncio.run(body())