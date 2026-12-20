"""Tests for the Hermes iPhone & native client HTTP + WebSocket bridge on Jaeger Gateway."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from aiohttp import ClientSession, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_hermes_iphone_bridge import (
    register_hermes_iphone_bridge_routes,
    verify_scrypt_password,
)


def _make_scrypt_hash(password: str) -> str:
    salt = b"0123456789abcdef"
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


@pytest.mark.asyncio
async def test_http_and_ws_bridge_proxies_headers_cookies_redirects_and_ws():
    # Mock upstream Hermes gateway
    upstream = web.Application()

    async def status_handler(req: web.Request) -> web.Response:
        return web.json_response({
            "version": "1.0.7",
            "gateway_state": "running",
            "seen_host": req.headers.get("X-Forwarded-Host"),
            "seen_proto": req.headers.get("X-Forwarded-Proto"),
        })

    async def login_redirect(req: web.Request) -> web.Response:
        resp = web.Response(status=302, headers={"Location": "/login"})
        resp.set_cookie("hermes_pkce", "pkce123", httponly=True, path="/")
        resp.headers.add("Set-Cookie", "second_cookie=abc; Path=/")
        return resp

    async def ws_handler(req: web.Request) -> web.WebSocketResponse:
        protos = [p.strip() for p in req.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
        chosen = "hermes-gateway-v1" if "hermes-gateway-v1" in protos else (protos[0] if protos else None)
        ws = web.WebSocketResponse(protocols=[chosen] if chosen else ())
        await ws.prepare(req)
        await ws.send_str(json.dumps({"event": "gateway.ready", "protocol": chosen}))
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                data = json.loads(msg.data)
                await ws.send_str(json.dumps({"id": data.get("id"), "result": {"echo": data.get("method")}}))
                break
        await ws.close()
        return ws

    upstream.router.add_get("/api/status", status_handler)
    upstream.router.add_get("/auth/native/authorize", login_redirect)
    upstream.router.add_get("/api/ws", ws_handler)

    async with TestServer(upstream) as up_srv:
        up_url = f"http://{up_srv.host}:{up_srv.port}"

        jaeger = web.Application()
        jaeger.router.add_get("/api/modules", lambda _r: web.json_response({"modules": ["jaeger"]}))
        register_hermes_iphone_bridge_routes(jaeger, upstream_url=up_url)

        async with TestClient(TestServer(jaeger)) as client:
            # 1. Existing Jaeger /api/modules route still wins
            mod = await client.get("/api/modules")
            assert mod.status == 200
            assert (await mod.json()) == {"modules": ["jaeger"]}

            # 2. /api/status proxies with X-Forwarded-Host and X-Forwarded-Proto
            st = await client.get("/api/status", headers={"Host": "test-mac.example.ts.net"})
            assert st.status == 200
            body = await st.json()
            assert body["version"] == "1.0.7"
            assert body["seen_host"] == "test-mac.example.ts.net"
            assert body["seen_proto"] == "https"

            # 3. 302 redirect and multiple Set-Cookie headers pass through intact
            auth = await client.get("/auth/native/authorize?code_challenge=abc", allow_redirects=False)
            assert auth.status == 302
            assert auth.headers["Location"] == "/login"
            cookies = auth.headers.getall("Set-Cookie")
            assert any("hermes_pkce=pkce123" in c for c in cookies)
            assert any("second_cookie=abc" in c for c in cookies)

            # 4. Bidirectional WS /api/ws with subprotocol negotiation
            async with client.ws_connect("/api/ws", protocols=["hermes-gateway-v1", "hermes-gateway-ticket.tok1"]) as ws:
                assert ws.protocol == "hermes-gateway-v1"
                ready = json.loads(await ws.receive_str())
                assert ready["event"] == "gateway.ready"
                await ws.send_str(json.dumps({"id": 1, "method": "client.hello"}))
                reply = json.loads(await ws.receive_str())
                assert reply == {"id": 1, "result": {"echo": "client.hello"}}


@pytest.mark.asyncio
async def test_standalone_fallback_verifies_scrypt_account_when_upstream_offline(tmp_path: Path):
    pw_hash = _make_scrypt_hash("correct-horse-battery")
    assert verify_scrypt_password("correct-horse-battery", pw_hash)
    assert not verify_scrypt_password("wrong-password", pw_hash)

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"dashboard:\n  basic_auth:\n    username: matthew\n    password_hash: '{pw_hash}'\n",
        encoding="utf-8",
    )

    class _DummyStore:
        def list_sessions(self, limit: int = 50):
            return [{"session_id": "s1", "title": "Jaeger Chat", "updated_at": 1700000000}]

    jaeger = web.Application()
    register_hermes_iphone_bridge_routes(
        jaeger,
        store=_DummyStore(),
        upstream_url="",  # force standalone fallback
        hermes_config_path=cfg,
    )

    async with TestClient(TestServer(jaeger)) as client:
        st = await client.get("/api/status")
        assert st.status == 200
        sdata = await st.json()
        assert sdata["overall"] == "ok"
        assert sdata["auth_required"] is True
        assert sdata["auth_providers"] == ["basic"]

        prov = await client.get("/api/auth/providers")
        assert (await prov.json())["providers"][0]["name"] == "basic"

        bad = await client.post("/auth/password-login", json={"provider": "basic", "username": "matthew", "password": "bad"})
        assert bad.status == 401

        good = await client.post("/auth/password-login", json={"provider": "basic", "username": "matthew", "password": "correct-horse-battery"})
        assert good.status == 200
        gdata = await good.json()
        assert gdata["ok"] is True
        token = gdata["access_token"]

        me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status == 200
        assert (await me.json())["display_name"] == "matthew"

        sess = await client.get("/api/sessions", headers={"Authorization": f"Bearer {token}"})
        assert sess.status == 200
        assert (await sess.json())["sessions"][0]["title"] == "Jaeger Chat"


@pytest.mark.asyncio
async def test_explicit_phone_login_uses_hermes_password_and_obeys_revocation(tmp_path):
    from jaeger_gateway.phone_transport import PhoneListener
    from jaeger_gateway.routes_hermes_mobile import MobileBridgeStore

    devices = MobileBridgeStore(tmp_path / "mobile.sqlite3")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("dashboard:\n  basic_auth:\n    username: visitor\n    password_hash: '" +
                   _make_scrypt_hash("test-only") + "'\n")
    login = dict(provider="basic", username="visitor", password="test-only")
    listener = PhoneListener(devices, None, login_device="testphone", login_config=str(cfg))
    assert PhoneListener(devices, None)._check_login("visitor", "test-only") is None
    assert listener._check_login("visitor", "test-only") is None
    device = devices.pair_device(device_id="testphone", name="Test", capabilities=["jaeger_chat"])
    assert listener._check_login("testphone", device["pair_token"]) is None
    try:
        await listener.start(port=0)
        base = "http://127.0.0.1:" + str(listener.runner.addresses[0][1])
        async with ClientSession() as client:
            path = base + "/auth/password-login"
            for invalid in (dict(login, password="wrong"), dict(login, username="wrong")):
                assert (await client.post(path, json=invalid)).status == 401
            response = await client.post(path, json=login)
            assert response.status == 200
            headers = {"Authorization": "Bearer " + (await response.json())["access_token"]}
            for route in ("/api/profiles/active", "/api/chat/workspaces", "/api/sessions", "/api/profiles/projects/tree"):
                assert (await client.get(base + route)).status == 401
                if route != "/api/sessions":
                    assert (await client.get(base + route, headers=headers)).status == 200
            me = await (await client.get(base + "/api/auth/me", headers=headers)).json()
            assert me["user_id"] == "testphone" and me["expires_at"] > 0
            cfg.write_text(cfg.read_text() + "\n")
            assert (await client.get(base + "/api/auth/me", headers=headers)).status == 401
            refreshed = await client.post(path, json=login)
            assert refreshed.status == 200
            headers = {"Authorization": "Bearer " + (await refreshed.json())["access_token"]}
            malformed = tmp_path / "invalid.yaml"
            malformed.write_text("dashboard: [")
            broken = PhoneListener(devices, None, login_device="testphone", login_config=str(malformed))
            assert broken._check_login("visitor", "test-only") is None
            assert broken._check_login("testphone", device["pair_token"]) is None
            devices.revoke_device("testphone")
            assert (await client.get(base + "/api/auth/me", headers=headers)).status == 401
            assert (await client.post(path, json=login)).status == 401
    finally:
        await listener.stop()
