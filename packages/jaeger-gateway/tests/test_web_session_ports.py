"""Use one real cookie jar across loopback gateways, with no personal credentials."""

import secrets
import time
from contextlib import asynccontextmanager

import pytest
from aiohttp import ClientSession, CookieJar
from aiohttp.test_utils import TestServer
from yarl import URL

from jaeger_gateway import GatewayStore, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.web_login import WEB_LOGIN, set_web_password


@asynccontextmanager
async def listener(root, port=None):
    app = create_gateway_app(store=GatewayStore(root / "gateway.db"), coordinator=None, hub=SessionEventHub())
    async with TestServer(app, host="127.0.0.1", port=port) as server:
        yield str(server.make_url("/")).rstrip("/"), server.port


async def sign_in(client, origin, password, name="owner"):
    response = await client.post(origin + "/web/login", headers={"Origin": origin},
                                 data={"username": name, "password": password}, allow_redirects=False)
    assert response.status == 303
    return response


@pytest.mark.asyncio
async def test_two_previews_share_a_browser_without_displacing_each_other(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_WEBUI_DIR", str(tmp_path))
    first, second = tmp_path / "a", tmp_path / "b"
    passwords = [secrets.token_urlsafe(20) for _ in range(2)]
    for folder, password in zip((first, second), passwords, strict=True):
        set_web_password(folder, "owner", password)
    async with ClientSession(cookie_jar=CookieJar(unsafe=True)) as client, listener(second) as (b, _):
        async with listener(first) as (a, port):
            await sign_in(client, a, passwords[0])
            assert (await client.get(b + "/web/me")).status == 401
            await sign_in(client, b, passwords[1])
            assert (await client.get(b + "/web/me")).status == 200
            assert (await client.get(a + "/web/me")).status == 200
        async with listener(first, port) as (restarted, _):
            assert restarted == a
            assert (await client.get(a + "/v1/sessions")).status == 200
            async with client.ws_connect(a + CANONICAL_WS_PATH, origin=a) as ws:
                assert (await ws.receive_json(timeout=5))["params"]["event"] == "gateway.ready"
            assert (await client.post(b + "/web/logout", headers={"Origin": b}, allow_redirects=False)).status == 303
            assert (await client.get(b + "/web/me")).status == 401
            assert (await client.get(a + "/web/me")).status == 200


@pytest.mark.asyncio
async def test_valid_old_login_migrates_and_renews_only_on_trusted_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_WEBUI_DIR", str(tmp_path))
    password = secrets.token_urlsafe(20)
    set_web_password(tmp_path, "owner", password)
    app = create_gateway_app(store=GatewayStore(tmp_path / "gateway.db"), coordinator=None, hub=SessionEventHub())
    jar = CookieJar(unsafe=True)
    async with ClientSession(cookie_jar=jar) as client, TestServer(app, host="127.0.0.1") as server:
        origin = str(server.make_url("/")).rstrip("/")
        name = f"jaeger_web_session_http_{server.port}"
        login = await sign_in(client, origin, password)
        jar.clear()
        jar.update_cookies({"jaeger_web_session": login.cookies[name].value}, response_url=URL(origin))
        me = origin + "/web/me"
        migrated = await client.get(me)
        assert migrated.status == 200
        assert set(jar.filter_cookies(URL(origin))) == {name}
        assert migrated.cookies[name]["httponly"] and migrated.cookies[name]["samesite"] == "Strict"
        assert not (await client.get(me)).cookies
        session, = app[WEB_LOGIN].sessions.values()
        session.expires = time.time() + 300
        denied = await client.get(me, headers={"Origin": "https://example.invalid"})
        assert denied.status == 403 and not denied.cookies
        assert session.expires <= time.time() + 300
        renewed = await client.get(me)
        assert renewed.status == 200 and int(renewed.cookies[name]["max-age"]) > 6 * 86400
        assert renewed.cookies[name]["httponly"] and renewed.cookies[name]["samesite"] == "Strict"
        await client.post(origin + "/web/logout", headers={"Origin": origin}, allow_redirects=False)
        assert (await client.get(me)).status == 401
