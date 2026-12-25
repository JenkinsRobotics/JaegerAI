"""The phone and Nexus must use the same private chat records, not the owner gateway."""

import asyncio
import json
import os
import secrets
from contextlib import closing

from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import standard_portal as portal


def test_existing_chat_survives_reopen(tmp_path):
    portal.add(tmp_path, "member", secrets.token_urlsafe(20))
    with closing(portal.database(tmp_path)) as db:
        history = [{"role": "user", "content": "Previous message"}]
        db.execute("UPDATE members SET history=?", (json.dumps(history),))

    async def check():
        for _ in range(2):
            async with TestClient(
                TestServer(portal.app(tmp_path, "https://example.test"))
            ):
                with closing(portal.database(tmp_path)) as db:
                    records = db.execute(
                        "SELECT history FROM standard_threads"
                    ).fetchall()
                    assert len(records) == 1
                    assert json.loads(records[0][0])[0]["content"] == "Previous message"

    asyncio.run(check())


def test_hermes_to_nexus(tmp_path):
    origin = "https://example.test:8446"
    secret = secrets.token_urlsafe(20)
    portal.add(tmp_path, "member", secret)
    portal.add(tmp_path, "another", secrets.token_urlsafe(20))

    async def rpc(ws, n, method, **params):
        await ws.send_json(
            {"jsonrpc": "2.0", "id": n, "method": method, "params": params}
        )
        while True:
            msg = await ws.receive_json(timeout=155)
            if msg.get("id") == n:
                assert "error" not in msg
                return msg["result"]

    async def check():
        async with TestClient(TestServer(portal.app(tmp_path, origin))) as c:
            r = await c.get("/api/status", allow_redirects=False)
            assert r.status == 200
            status = await r.json()
            assert "native_pkce" in status["auth_flows"]
            assert (await c.get("/api/profiles")).status == 401
            creds = {"username": "member", "password": secret}
            login = await c.post(
                "/auth/password-login", json=creds, allow_redirects=False
            )
            assert login.status == 200
            headers = {
                "Authorization": "Bearer " + (await login.json())["access_token"]
            }
            profile = await (await c.get("/api/profiles", headers=headers)).json()
            assert profile["install_id"] == status["install_id"]
            assert len(profile["profiles"]) == 1
            ticket = await c.post("/api/auth/ws-ticket", headers=headers)
            protocols = (
                "hermes-gateway-v1",
                "hermes-gateway-ticket." + (await ticket.json())["ticket"],
            )
            async with c.ws_connect("/api/ws", protocols=protocols) as ws:
                await rpc(ws, 1, "client.capabilities")
                roster = await rpc(ws, 2, "profiles.list")
                assert profile["profiles"][0]["name"] in str(roster)
                sid = (await rpc(ws, 3, "session.create", title="Private chat"))[
                    "session_id"
                ]
                if os.environ.get("STANDARD_TEST_LOCAL_MODEL") == "1":
                    await rpc(
                        ws, 4, "prompt.submit", session_id=sid, text="Say hello briefly"
                    )
                    async with asyncio.timeout(155):
                        while True:
                            r = await c.get(
                                f"/api/sessions/{sid}/messages", headers=headers
                            )
                            if any(
                                m["role"] == "assistant"
                                for m in (await r.json())["messages"]
                            ):
                                break
                            await asyncio.sleep(0.25)
            browser = await c.post("/login", json=creds, headers={"Origin": origin})
            web_headers = {
                "Origin": origin,
                "Authorization": "Bearer " + (await browser.json())["token"],
            }
            state = await c.post("/state", json={"id": sid}, headers=web_headers)
            assert state.status == 200
            if os.environ.get("STANDARD_TEST_LOCAL_MODEL") == "1":
                assert (await state.json())["history"][-1]["role"] == "assistant"
            rotated = await c.post(
                "/password",
                json={"password": secrets.token_urlsafe(22)},
                headers=web_headers,
            )
            assert rotated.status == 200
            assert (await c.get("/api/profiles", headers=headers)).status == 401

    asyncio.run(check())
