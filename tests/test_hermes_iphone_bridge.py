"""Tests for the Hermes iPhone & native client HTTP + WebSocket bridge on Jaeger Gateway."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import pytest
from aiohttp import ClientSession, web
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
async def test_online_hermes_never_receives_phone_requests(monkeypatch):
    hits = []

    async def trap(request):
        hits.append(request.path)
        return web.json_response({"profiles": ["Hermes · Dispatch"]})

    upstream = web.Application()
    upstream.router.add_route("*", "/{tail:.*}", trap)
    async with TestServer(upstream) as server:
        url = str(server.make_url("/"))
        monkeypatch.setenv("JAEGER_HERMES_BRIDGE_UPSTREAM", url)
        app = web.Application()
        register_hermes_iphone_bridge_routes(app, upstream_url=url)
        async with TestClient(TestServer(app)) as client:
            assert (await (await client.get("/api/status")).json()).get("backend") == "jaeger"
            for path in ("/api/profiles", "/api/sessions", "/api/sessions/demo/messages", "/webapp/private"):
                assert (await client.get(path)).status in (401, 404)
            assert (await client.get("/api/ws", headers={"Upgrade": "websocket"})).status in (401, 404)
            assert not hits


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
            assert (await client.get(base + "/api/auth/me", headers=headers)).status == 200
            cfg.write_text("dashboard:\n  basic_auth:\n    username: visitor\n    password_hash: '" +
                           _make_scrypt_hash("rotated-secret") + "'\n")
            assert (await client.get(base + "/api/auth/me", headers=headers)).status == 401
            cfg.write_text("dashboard:\n  basic_auth:\n    username: visitor\n    password_hash: '" +
                           _make_scrypt_hash("test-only") + "'\n")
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


@pytest.mark.asyncio
async def test_standalone_native_pkce_matches_hermes_phone_sign_in(tmp_path: Path):
    pw_hash = _make_scrypt_hash("correct-horse-battery")
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "dashboard:\n  basic_auth:\n    username: matthew\n    password_hash: '%s'\n" % pw_hash,
        encoding="utf-8",
    )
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
        broker = page.split('value="', 1)[1].split('"', 1)[0]
        done = await client.post("/auth/native/finish", data={"broker": broker, "username": "matthew", "password": "correct-horse-battery"}, allow_redirects=False)
        assert done.status == 302
        location = done.headers["Location"]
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
        assert (await refreshed.json())["access_token"] != body["access_token"]


@pytest.mark.asyncio
async def test_phone_chat_via_jaeger_gateway(tmp_path, monkeypatch):
    import asyncio
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app

    cfg = tmp_path / "phone.yaml"
    cfg.write_text("dashboard:\n  basic_auth:\n    username: visitor\n    password_hash: '" +
                   _make_scrypt_hash("test-only") + "'\n")
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(cfg))
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    calls = []

    def execute(sid, prompt, gen, ev_hub):
        calls.append((sid, prompt))
        return {"ok": True, "content": "fixture reply"}

    async def rpc(ws, n, method, **params):
        await ws.send_json(dict(jsonrpc="2.0", id=n, method=method, params=params))
        while True:
            msg = await ws.receive_json(timeout=5)
            if msg.get("id") == n:
                assert "error" not in msg, msg
                return msg["result"]

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub,
            models_provider=lambda: {"models": [dict(id="omlx:phone-sample", chat_capable=True, is_cloud=False)]},
            skills_provider=lambda: [dict(name="sample", security_verdict="safe", path="/private/data")])
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/api/sessions")).status == 401
            login = await client.post("/auth/password-login", json=dict(
                provider="basic", username="visitor", password="test-only"))
            assert login.status == 200
            headers = {"Authorization": "Bearer " + (await login.json())["access_token"]}
            profile = await (await client.get("/api/profiles", headers=headers)).json()
            assert profile["profiles"][0]["display_name"] == "Jaeger"
            ticket = (await (await client.post("/api/auth/ws-ticket", headers=headers)).json())["ticket"]
            async with client.ws_connect("/api/ws", protocols=("hermes-gateway-v1", "hermes-gateway-ticket." + ticket)) as ws:
                await rpc(ws, 0, "client.capabilities")
                sid = (await rpc(ws, 1, "session.create", title="Phone fixture"))["session_id"]
                await rpc(ws, 2, "prompt.submit", session_id=sid, text="fixture question")
                for _ in range(60):
                    history = await (await client.get(f"/api/sessions/{sid}/messages", headers=headers)).json()
                    if any(m.get("role") == "assistant" for m in history["messages"]):
                        break
                    await asyncio.sleep(0.05)
                assert calls == [(sid, "fixture question")]
                assert "fixture reply" in str(history["messages"]), history
                pr = await client.get("/api/profiles", headers=headers)
                assert pr.status == 200
                pj = await pr.json()
                status = await (await client.get("/api/status")).json()
                assert status.get("install_id") == pj["install_id"]
                hp = pj if isinstance(pj, list) else pj.get("profiles", [])
                hids = {p["name"] if isinstance(p, dict) else p for p in hp}
                pl = await rpc(ws, 50, "profiles.list")
                rp = pl if isinstance(pl, list) else pl.get("profiles", [])
                rids = {p["name"] if isinstance(p, dict) else p for p in rp}
                assert hids == rids and len(hids) == 6
                assert "systems_principal" in hids and "reliability_auditor" in hids
                catalog = await rpc(ws, 85, "model.options")
                assert any("phone-sample" in p["models"] for p in catalog["providers"])
                available = await (await client.get("/api/skills", headers=headers)).json()
                assert [s["name"] for s in available] == ["sample"] and "path" not in available[0]
                jaeger = "default"
                assert jaeger in hids
                c1 = await rpc(ws, 51, "session.create", title="sp", profile="systems_principal", idempotency_key="ik-sp")
                c2 = await rpc(ws, 52, "session.create", title="sp", profile="systems_principal", idempotency_key="ik-sp")
                c3 = await rpc(ws, 53, "session.create", title="sp", profile="reliability_auditor", idempotency_key="ik-sp")
                psid = c1["session_id"] if isinstance(c1, dict) else c1
                assert (c2["session_id"] if isinstance(c2, dict) else c2) == psid
                assert (c3["session_id"] if isinstance(c3, dict) else c3) != psid
                st = store.get_session(psid)
                assert (st.get("metadata") or st).get("bot_id") == "systems_principal"
                await rpc(ws, 54, "prompt.submit", session_id=psid, profile="systems_principal", text="principal ping")
                t0 = asyncio.get_running_loop().time()
                got = None
                while asyncio.get_running_loop().time() - t0 < 3:
                    mr = await client.get(f"/api/sessions/{psid}/messages?profile=systems_principal", headers=headers)
                    mb = await mr.json()
                    msgs = mb if isinstance(mb, list) else mb.get("messages", [])
                    got = next((m.get("content") for m in msgs if m.get("role") == "assistant" and m.get("content")), None)
                    if got:
                        break
                    await asyncio.sleep(0.05)
                assert got == "fixture reply"
                assert (psid, "principal ping") in calls
                info = await rpc(ws, 55, "session.resume", session_id=psid, profile="systems_principal")
                assert (info.get("info") or info).get("profile") == "systems_principal"
                sl = await rpc(ws, 56, "session.list", profile="systems_principal")
                sitems = sl if isinstance(sl, list) else sl.get("sessions", sl.get("items", []))
                sids = {s["id"] if isinstance(s, dict) else s for s in sitems}
                assert psid in sids and sid not in sids
                hr = await client.get("/api/sessions?profile=systems_principal", headers=headers)
                hb = await hr.json()
                hitems = hb if isinstance(hb, list) else hb.get("sessions", hb.get("items", []))
                http_sids = {s["id"] if isinstance(s, dict) else s for s in hitems}
                assert psid in http_sids and sid not in http_sids
                renamed = await rpc(ws, 70, "session.title", session_id=psid, title="Project A")
                assert renamed["title"] == store.get_session(psid)["title"] == "Project A"
                await rpc(ws, 71, "session.archive", session_id=psid)
                assert not (await rpc(ws, 72, "session.list", profile="systems_principal"))["sessions"]
                await rpc(ws, 73, "session.archive", session_key=psid, profile="systems_principal", archived=False)
                await rpc(ws, 74, "config.set", key="model", value="phone-sample --provider omlx", session_id=psid)
                assert store.get_session(psid)["metadata"]["model"] == "omlx:phone-sample"
                assert "model" not in store.get_session(sid)["metadata"]
                described = await rpc(ws, 110, "runtime.describe")
                methods = described["methods"] if isinstance(described, dict) else described
                method_names = [(m.get("name") if isinstance(m, dict) else m) for m in methods]
                assert "config.set" in method_names

                picker = await rpc(ws, 111, "model.options", session_id=sid, picker_usage=True)
                omlx = next(p for p in picker["providers"] if p["slug"] == "omlx")
                assert omlx["authenticated"] is True
                assert "phone-sample" in omlx["capabilities"]
                created = await rpc(ws, 112, "session.create", title="phone-sample handshake", model="phone-sample", provider="omlx")
                assert created["info"]["model"] == "phone-sample"
                new_sid = created["info"].get("sessionId") or created["info"].get("session_id") or created.get("session_id") or created.get("id")

                resumed_new = await rpc(ws, 113, "session.resume", session_id=new_sid)
                assert resumed_new["info"]["model"] == "phone-sample"

                await rpc(ws, 114, "config.set", session_id=sid, key="model", value="phone-sample", scope="session")

                picker_after = await rpc(ws, 115, "model.options", session_id=sid, picker_usage=True)
                got_provider = await rpc(ws, 116, "config.get", session_id=sid, key="provider", scope="session")
                for view in (picker_after, got_provider):
                    assert (view["provider"], view["model"]) == ("omlx", "phone-sample")
                assert any(p["id"] == "omlx" and p["authenticated"] for p in got_provider["providers"])
                resumed_sid = await rpc(ws, 119, "session.resume", session_id=sid)
                assert resumed_sid["info"]["model"] == "phone-sample"
                resumed_new2 = await rpc(ws, 120, "session.resume", session_id=new_sid)
                assert resumed_new2["info"]["model"] == "phone-sample"
                mis = await client.get(f"/api/sessions/{psid}/messages?profile={jaeger}", headers=headers)
                assert mis.status == 404
                unk = await client.get("/api/sessions?profile=no_such_profile", headers=headers)
                assert unk.status in (400, 404)
            listing = await (await client.get("/api/sessions", headers=headers)).json()
            assert sid in [x["id"] for x in listing["sessions"]]
            assert psid not in [x["id"] for x in listing["sessions"]]
            bound_ticket = (await (await client.post("/api/auth/ws-ticket", headers=headers)).json())["ticket"]
            async with client.ws_connect("/api/ws?profile=systems_principal", protocols=(
                    "hermes-gateway-v1", "hermes-gateway-ticket." + bound_ticket)) as bound:
                await rpc(bound, 60, "client.capabilities")
                assert (await rpc(bound, 61, "session.resume", session_id=psid))["info"]["profile"] == "systems_principal"
                reopened = await rpc(bound, 121, "model.options", session_id=psid, picker_usage=True)
                assert (reopened["provider"], reopened["model"]) == ("omlx", "phone-sample")
                first = await rpc(bound, 62, "session.create", title="Bot Chat")
                second = await rpc(bound, 63, "session.create", title="Bot Chat", hidden=True, cols=80)
                assert first["session_id"] == second["session_id"] != psid
                assert first["info"]["profile"] == "systems_principal"
                roster = await rpc(bound, 64, "profiles.list")
                principal = next(p for p in roster["profiles"] if p["name"] == "systems_principal")
                assert principal["canonical_session"]["id"] == first["session_id"]
                for n, method, params in [(65, "session.resume", {"session_id": sid}),
                                           (66, "session.create", {"agent_id": "hermes"}),
                                           (67, "session.list", {"profile": "default"}),
                                           (68, "session.create", {"model": "openai:blocked"}),
                                           (69, "config.set", {"session_id": psid, "key": "model",
                                                               "value": "omlx:phone-sample", "provider": "gguf"})]:
                    await bound.send_json(dict(jsonrpc="2.0", id=n, method=method, params=params))
                    while True:
                        msg = await bound.receive_json(timeout=3)
                        if msg.get("id") == n:
                            if n in (68, 69):
                                assert msg["error"]["code"] == 4003
                                assert store.get_session(psid)["metadata"]["model"] == "omlx:phone-sample"
                            else:
                                assert msg["error"]["code"] in (4004, -32602)
                            break
            cfg.write_text(cfg.read_text() + "\n")
            assert (await client.get("/api/profiles", headers=headers)).status == 200
            cfg.write_text("dashboard:\n  basic_auth:\n    username: matthew\n    password_hash: '" +
                           _make_scrypt_hash("rotated-pw") + "'\n")
            assert (await client.get("/api/profiles", headers=headers)).status == 401
    finally:
        coordinator.close()
