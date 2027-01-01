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
        cookie = response.cookies[f"jaeger_web_session_http_{client.port}"]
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
        cookie = ok.cookies[f"jaeger_web_session_http_{client.port}"]
        headers = {"Cookie": f"{cookie.key}={cookie.value}", "Sec-Fetch-Site": "same-origin"}
        assert (await client.get("/v1/sessions", headers=headers)).status == 200
        assert (await (await client.get("/health", headers=headers)).json())["account_name"] == "portal_owner"


@pytest.mark.asyncio
async def test_web_login_supports_tailscale_serve_https_proxy_and_blocks_http_or_foreign_hosts(tmp_path, monkeypatch):
    """MacBook browser connecting via local Tailscale Serve HTTPS (`*.ts.net`) can sign in and use APIs/WS securely."""
    from jaeger_gateway.web_login import set_web_password

    set_web_password(tmp_path, "owner", "tailnet-test-phrase")
    async with gateway(tmp_path, monkeypatch) as client:
        ts_host = "studio.example-tailnet.ts.net:8445"
        ts_origin = f"https://{ts_host}"
        ts_https = {"Host": ts_host, "X-Forwarded-Proto": "https", "X-Forwarded-For": "100.64.0.9"}

        # Plain HTTP forwarded proxy MUST still fail closed (403)
        r_http = await client.get("/web/login", headers={"Host": ts_host, "X-Forwarded-Proto": "http", "X-Forwarded-For": "100.64.0.9"})
        assert r_http.status == 403

        # Tailscale HTTPS proxy loads /web/login cleanly (200) and issues Secure session cookie
        r_get = await client.get("/web/login", headers=ts_https)
        assert r_get.status == 200
        r_post = await client.post(
            "/web/login",
            headers={**ts_https, "Origin": ts_origin},
            data={"username": "owner", "password": "tailnet-test-phrase", "next": "/"},
            allow_redirects=False,
        )
        assert r_post.status == 303 and r_post.headers["Location"] == "/"
        cookie = r_post.cookies["jaeger_web_session_https_8445"]
        assert cookie["secure"]
        auth_hdrs = {**ts_https, "Cookie": f"{cookie.key}={cookie.value}", "Sec-Fetch-Site": "same-origin"}
        assert (await client.get("/v1/sessions", headers=auth_hdrs)).status == 200
        # Cross-origin from HTTP scheme MUST still be rejected
        assert (await client.get("/v1/sessions", headers={**auth_hdrs, "Origin": f"http://{ts_host}"})).status == 403


@pytest.mark.asyncio
async def test_owner_can_revoke_one_device_only(tmp_path, monkeypatch):
    import re

    from jaeger_gateway.web_login import set_web_password

    password = "a disposable test phrase"
    set_web_password(tmp_path, "sample", password)
    async with gateway(tmp_path, monkeypatch) as client:
        origin = str(client.make_url("/")).rstrip("/")
        path = "/web/devices"
        assert (await client.get(path, allow_redirects=False)).status in (401, 403)
        auth = []
        for label in ("iPhone-12345678", "iPad-ABCDEF12"):
            response = await client.post("/web/login", headers={"Origin": origin, "User-Agent": f"JaegerIOS/{label}"},
                                         data={"username": "sample", "password": password}, allow_redirects=False)
            cookie = response.cookies[f"jaeger_web_session_http_{client.port}"]
            auth.append({"Cookie": f"{cookie.key}={cookie.value}", "Origin": origin})
            client.session.cookie_jar.clear()
        page = await (await client.get(path, headers=auth[0])).text()
        assert "iPad-ABCDEF12" in page and "iPhone-12345678" in page
        assert all(header["Cookie"].split("=")[1] not in page for header in auth)
        form = {"revoke": re.search(r'name="revoke" value="([0-9a-f]+)"', page)[1]}
        hostile = dict(auth[0], Origin="https://foreign.example")
        assert (await client.post(path, headers=hostile, data=form, allow_redirects=False)).status == 403
        assert (await client.get("/v1/sessions", headers=auth[1])).status == 200
        assert (await client.post(path, headers=auth[0], data=form, allow_redirects=False)).status == 303
        assert (await client.get("/v1/sessions", headers=auth[1])).status == 401
        assert (await client.get("/v1/sessions", headers=auth[0])).status == 200
