"""Tests for Jaeger-owned Hermes iPhone HTTP + WebSocket routes."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

_BRIDGE_PATH = (
    Path(__file__).resolve().parents[1]
    / "packages/jaeger-gateway/src/jaeger_gateway/routes_hermes_iphone_bridge.py"
)
_spec = importlib.util.spec_from_file_location("jaeger_iphone_bridge", _BRIDGE_PATH)
assert _spec is not None and _spec.loader is not None
_bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_bridge)
OWNED_HTTP_PATHS = _bridge.OWNED_HTTP_PATHS
OWNED_WS_PATHS = _bridge.OWNED_WS_PATHS
register_hermes_iphone_bridge_routes = _bridge.register_hermes_iphone_bridge_routes
verify_scrypt_password = _bridge.verify_scrypt_password

GAP_MANIFEST = Path(__file__).resolve().parents[1] / "packages" / "jaeger-gateway" / "docs" / "hermes_route_gaps.md"


def _make_scrypt_hash(password: str) -> str:
    salt = b"0123456789abcdef"
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def _write_basic(tmp_path: Path, username: str = "matthew", password: str = "correct-horse-battery") -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        f"dashboard:\n  basic_auth:\n    username: {username}\n    password_hash: '{_make_scrypt_hash(password)}'\n",
        encoding="utf-8",
    )
    return cfg


@pytest.mark.asyncio
async def test_owned_phone_routes_never_forward_to_hermes():
    hits: list[str] = []

    async def trap(request: web.Request) -> web.Response:
        hits.append(request.path)
        return web.json_response({"from": "hermes", "path": request.path})

    upstream = web.Application()
    upstream.router.add_route("*", "/{tail:.*}", trap)
    async with TestServer(upstream) as server:
        url = str(server.make_url("/"))
        jaeger = web.Application()

        async def modules(_r: web.Request) -> web.Response:
            return web.json_response({"modules": ["jaeger"]})

        jaeger.router.add_get("/api/modules", modules)
        register_hermes_iphone_bridge_routes(jaeger, upstream_url=url)
        async with TestClient(TestServer(jaeger)) as client:
            mod = await client.get("/api/modules")
            assert mod.status == 200
            assert await mod.json() == {"modules": ["jaeger"]}

            st = await client.get("/api/status")
            assert st.status == 200
            body = await st.json()
            assert body["backend"] == "jaeger"
            assert body["overall"] == "ok"
            assert "from" not in body

            health = await client.get("/api/health")
            assert health.status == 200
            assert (await health.json())["backend"] == "jaeger"

            login_page = await client.get("/login")
            assert login_page.status == 200
            assert "Jaeger" in await login_page.text()

            leftover = await client.get("/api/cron/jobs")
            assert leftover.status == 200
            leftover_body = await leftover.json()
            assert leftover_body["from"] == "hermes"

    assert "/api/status" not in hits
    assert "/api/health" not in hits
    assert "/login" not in hits
    assert "/api/cron/jobs" in hits


@pytest.mark.asyncio
async def test_standalone_phone_contract_with_hermes_upstream_off(tmp_path: Path):
    pw_hash = _make_scrypt_hash("correct-horse-battery")
    assert verify_scrypt_password("correct-horse-battery", pw_hash)
    assert not verify_scrypt_password("wrong-password", pw_hash)
    cfg = _write_basic(tmp_path)

    class _DummyStore:
        def list_sessions(self, *, limit: int = 50):
            assert limit == 50
            return [{"session_id": "s1", "title": "Jaeger Chat", "updated_at": 1700000000}]

    jaeger = web.Application()
    register_hermes_iphone_bridge_routes(
        jaeger,
        store=_DummyStore(),
        upstream_url="",
        hermes_config_path=cfg,
    )

    async with TestClient(TestServer(jaeger)) as client:
        st = await client.get("/api/status")
        assert st.status == 200
        sdata = await st.json()
        assert sdata["overall"] == "ok"
        assert sdata["auth_required"] is True
        assert sdata["auth_providers"] == ["basic"]
        assert sdata["backend"] == "jaeger"

        health = await client.get("/api/health")
        assert health.status == 200
        assert (await health.json())["ok"] is True

        prov = await client.get("/api/auth/providers")
        assert (await prov.json())["providers"][0]["name"] == "basic"

        bad = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "matthew", "password": "bad"},
        )
        assert bad.status == 401

        good = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "matthew", "password": "correct-horse-battery"},
        )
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

        cookie_sess = await client.get("/api/sessions")
        assert cookie_sess.status == 200
        client.session.cookie_jar.clear()
        unauth = await client.get("/api/sessions")
        assert unauth.status == 401

        missing = await client.get("/api/cron/jobs")
        assert missing.status == 404
        assert (await missing.json())["error"] == "not_implemented"


@pytest.mark.asyncio
async def test_standalone_native_pkce_and_session_websocket(tmp_path: Path):
    cfg = _write_basic(tmp_path)
    jaeger = web.Application()
    register_hermes_iphone_bridge_routes(jaeger, upstream_url="", hermes_config_path=cfg)
    verifier = "phone-verifier-value"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    async with TestClient(TestServer(jaeger)) as client:
        status = await client.get("/api/status")
        assert "native_pkce" in (await status.json())["auth_flows"]
        start = await client.get("/auth/native/authorize", params={
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "redirect_uri": "http://127.0.0.1:9/callback",
            "state": "phone-state",
        })
        assert start.status == 200
        page = await start.text()
        assert "Jaeger" in page
        broker = page.split('value="', 1)[1].split('"', 1)[0]
        done = await client.post(
            "/auth/native/finish",
            data={"broker": broker, "username": "matthew", "password": "correct-horse-battery"},
            allow_redirects=False,
        )
        assert done.status == 302
        location = done.headers["Location"]
        assert location.startswith("http://127.0.0.1:9/callback")
        code = location.split("code=", 1)[1].split("&", 1)[0]
        token = await client.post("/auth/native/token", json={"code": code, "code_verifier": verifier})
        assert token.status == 200
        body = await token.json()
        assert body["token_type"] == "Bearer"
        assert body["user_id"] == "basic:matthew"
        again = await client.post("/auth/native/token", json={"code": code, "code_verifier": verifier})
        assert again.status == 400
        refreshed = await client.post("/auth/native/refresh", json={"refresh_token": body["refresh_token"]})
        assert refreshed.status == 200
        new_access = (await refreshed.json())["access_token"]
        assert new_access != body["access_token"]

        async with client.ws_connect(
            "/api/ws",
            protocols=["hermes-gateway-v1"],
            headers={"Authorization": f"Bearer {new_access}"},
        ) as ws:
            assert ws.protocol == "hermes-gateway-v1"
            ready = json.loads(await ws.receive_str())
            assert ready["event"] == "gateway.ready"
            assert ready["backend"] == "jaeger"
            assert ready["params"]["type"] == "gateway.ready"
            await ws.send_str(json.dumps({"id": 1, "method": "client.hello"}))
            hello = json.loads(await ws.receive_str())
            assert hello["id"] == 1
            assert hello["result"] == {"ok": True, "backend": "jaeger"}
            await ws.send_str(json.dumps({"id": 2, "method": "cron.list"}))
            missing = json.loads(await ws.receive_str())
            assert missing["error"]["code"] == -32601

        minted = await client.post(
            "/api/auth/ws-ticket",
            headers={"Authorization": f"Bearer {new_access}"},
        )
        assert minted.status == 200
        ticket = (await minted.json())["ticket"]
        async with client.ws_connect(
            "/api/ws",
            protocols=["hermes-gateway-v1", f"hermes-gateway-ticket.{ticket}"],
        ) as ticketed:
            assert ticketed.protocol == "hermes-gateway-v1"
            assert (json.loads(await ticketed.receive_str()))["params"]["payload"]["backend"] == "jaeger"


def test_gap_manifest_lists_unimplemented_hermes_routes_only():
    text = GAP_MANIFEST.read_text(encoding="utf-8")
    assert "Hermes routes Jaeger does not implement" in text
    unimplemented = text.split("## Unimplemented", 1)[-1]
    listed = {
        line.strip()[3:].rstrip("`")
        for line in unimplemented.splitlines()
        if line.startswith("- `")
    }
    for owned in sorted(OWNED_HTTP_PATHS | OWNED_WS_PATHS):
        assert owned not in listed
    assert "/api/cron/jobs" in listed
    assert "/auth/login" in listed
    for path in (
        "/api/audio/speak-stream",
        "/api/audio/transcribe-stream",
        "/api/console",
        "/api/display/ws",
        "/api/events",
        "/api/host-terminal",
        "/api/pty",
        "/api/pub",
    ):
        assert path in listed, path
    assert "HTTP 200" in text
