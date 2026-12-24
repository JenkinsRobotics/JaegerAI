"""Exercise the actual Gateway with a disposable state root and no owner data."""
from contextlib import asynccontextmanager

import pytest
from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH


@asynccontextmanager
async def gateway(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("private app")
    monkeypatch.setenv("JAEGER_WEBUI_DIR", str(dist))
    app = create_gateway_app(store=GatewayStore(tmp_path / "gateway.db"), coordinator=None, hub=SessionEventHub())
    async with TestClient(TestServer(app)) as client:
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize("compat", ["1", "0"])
async def test_fresh_web_browser_must_authenticate(tmp_path, monkeypatch, compat):
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", compat)
    async with gateway(tmp_path, monkeypatch) as client:
        origin = str(client.make_url("/")).rstrip("/")
        for path in ("/", "/index.html", "/sessions/example"):
            r = await client.get(path, allow_redirects=False)
            assert r.status == 302 and r.headers["Location"].startswith("/web/login")
            assert "no-store" in r.headers["Cache-Control"]
            assert "private app" not in await r.text()
        for path in ("/v1/sessions", "/v1/account", "/agent/history", "/api/modules"):
            r = await client.get(path, headers={"Sec-Fetch-Site": "same-origin"})
            assert r.status == 401 and r.content_type == "application/json", path
        with pytest.raises(WSServerHandshakeError) as rejected:
            await client.ws_connect(CANONICAL_WS_PATH, origin=origin)
        assert rejected.value.status == 401
        assert (await client.get("/health")).status == 200
        assert "web-password" in await (await client.get("/web/login")).text()


@pytest.mark.asyncio
async def test_web_session_lifecycle(tmp_path, monkeypatch):
    from jaeger_gateway.web_login import set_web_password

    password = "a disposable test phrase"
    set_web_password(tmp_path, "sample", password)
    async with gateway(tmp_path, monkeypatch) as client:
        origin = str(client.make_url("/")).rstrip("/")
        async def login(secret=password, source=origin):
            return await client.post("/web/login", headers={"Origin": source},
                data={"username": "sample", "password": secret, "next": "//elsewhere.invalid/"},
                allow_redirects=False)
        assert (await login("wrong")).status == 401
        assert (await login(source="http://elsewhere.invalid")).status == 403
        response = await login()
        assert response.status == 303 and response.headers["Location"] == "/"
        cookie = response.cookies["jaeger_web_session"]
        assert cookie["httponly"] and cookie["samesite"] == "Strict"
        assert cookie.value not in await response.text()
        headers = {"Cookie": f"{cookie.key}={cookie.value}", "Sec-Fetch-Site": "same-origin"}
        client.session.cookie_jar.clear()
        assert (await client.get("/v1/sessions")).status == 401
        assert await (await client.get("/settings", headers=headers)).text() == "private app"
        assert (await client.get("/v1/sessions", headers=headers)).status == 200
        assert (await (await client.get("/health", headers=headers)).json())["account_name"] == "sample"
        assert (await client.get("/v1/sessions", headers={**headers, "Origin": "http://localhost:1234"})).status == 403
        async with client.ws_connect(CANONICAL_WS_PATH, headers=headers, origin=origin) as ws:
            assert (await ws.receive_json(timeout=5))["method"] == "event"
            assert (await client.post("/web/logout", headers={**headers, "Origin": origin}, allow_redirects=False)).status == 303
            assert (await ws.receive(timeout=3)).type.name in ("CLOSE", "CLOSED", "CLOSING")
        assert (await client.get("/v1/sessions", headers=headers)).status == 401
        new = (await login()).cookies[cookie.key]
        client.session.cookie_jar.clear()
        set_web_password(tmp_path, "sample", password + " changed")
        assert (await client.get("/v1/sessions", headers={**headers, "Cookie": f"{new.key}={new.value}"})).status == 401


@pytest.mark.asyncio
async def test_web_login_accepts_existing_portal_scrypt_credentials(tmp_path, monkeypatch):
    """Browser & Mac app reuse existing portal basic_auth (scrypt$...) without needing a second password."""
    import base64
    import hashlib

    salt = b"0123456789abcdef"
    pw = "my-portal-pass"
    dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    scrypt_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    (tmp_path / "phone-login.yaml").write_text(
        f"dashboard:\n  basic_auth:\n    username: portal_owner\n    password_hash: \"{scrypt_hash}\"\n",
        encoding="utf-8",
    )
    async with gateway(tmp_path, monkeypatch) as client:
        origin = str(client.make_url("/")).rstrip("/")
        page = await (await client.get("/web/login")).text()
        assert "web-password" not in page
        assert 'name="username"' in page and 'name="password"' in page

        bad = await client.post(
            "/web/login",
            headers={"Origin": origin},
            data={"username": "portal_owner", "password": "wrong", "next": "/"},
            allow_redirects=False,
        )
        assert bad.status == 401

        ok = await client.post(
            "/web/login",
            headers={"Origin": origin},
            data={"username": "portal_owner", "password": pw, "next": "/"},
            allow_redirects=False,
        )
        assert ok.status == 303 and ok.headers["Location"] == "/"
        cookie = ok.cookies["jaeger_web_session"]
        headers = {"Cookie": f"{cookie.key}={cookie.value}", "Sec-Fetch-Site": "same-origin"}
        assert (await client.get("/v1/sessions", headers=headers)).status == 200
        assert (await (await client.get("/health", headers=headers)).json())["account_name"] == "portal_owner"
