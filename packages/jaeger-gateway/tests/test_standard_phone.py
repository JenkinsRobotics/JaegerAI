"""Native phone contracts over a disposable Unix socket; no TCP or runtime."""

import asyncio
import tempfile
import unittest
from pathlib import Path

from aiohttp import ClientSession, UnixConnector, WSMsgType, WSServerHandshakeError, web

from jaeger_gateway.standard_phone import register


class Chats:
    def __init__(self):
        self.release = asyncio.Event()
        self.rows = {
            ("ann", "first"): [
                {"role": "user", "content": "hello", "created_at": 1},
                {"role": "assistant", "content": "hi", "created_at": 2},
            ],
            ("bob", "private"): [{"role": "assistant", "content": "secret", "created_at": 3}],
        }

    def threads(self, name):
        return [
            {"id": sid, "title": sid, "updated_at": 10 + i, "created_at": i + 1, "count": len(rows)}
            for i, ((owner, sid), rows) in enumerate(self.rows.items())
            if owner == name
        ]

    def new(self, name):
        sid = f"thread-{len(self.rows)}"
        self.rows[name, sid] = []
        return sid

    def history(self, name, sid):
        if (name, sid) not in self.rows:
            raise web.HTTPNotFound()
        return self.rows[name, sid]

    async def send(self, name, sid, message):
        rows = self.history(name, sid)
        if message == "fail":
            raise RuntimeError("sensitive path")
        if message == "pause":
            await self.release.wait()
        rows.extend(
            [
                {"role": "user", "content": message, "created_at": 10},
                {"role": "assistant", "content": "reply:" + message, "created_at": 11},
            ]
        )
        return rows


class Phone(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):

        self.sessions = {"a": "ann", "b": "bob"}
        self.chats = Chats()
        self.headers = {"Authorization": "Bearer a"}

        def auth(request):
            key = request.headers.get("Authorization", "").removeprefix("Bearer ") or request.cookies.get("login")
            if key not in self.sessions:
                raise web.HTTPUnauthorized()
            return self.sessions[key]

        app = web.Application()
        register(app, auth, self.chats)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        directory = self.enterContext(tempfile.TemporaryDirectory(dir="."))
        path = Path(directory).name + "/sock"
        self.addAsyncCleanup(runner.cleanup)
        await web.UnixSite(runner, path).start()
        self.client = await self.enterAsyncContext(
            ClientSession(base_url="http://phone.invalid", connector=UnixConnector(path=path))
        )

    async def get(self, path):
        async with self.client.get(path, headers=self.headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            return await response.json()

    async def test_profile_and_sessions_are_member_only_and_swift_decodable(self):
        for path in (
            "/api/profiles",
            "/api/profiles/active",
            "/api/sessions",
            "/api/profiles/sessions",
            "/api/profiles/sessions/sidebar",
            "/api/sessions/first",
        ):
            self.assertEqual((await self.client.get(path)).status, 401)
        profiles = await self.get("/api/profiles?username=bob")
        (profile,) = profiles["profiles"]
        self.assertEqual(profile["name"], "default")
        self.assertEqual(profile["path"], "")
        self.assertEqual(profile["canonical_session"]["id"], "first")
        self.assertEqual((await self.get("/api/profiles/active"))["active"], "default")
        listing = await self.get("/api/sessions?profile=all&username=bob")
        self.assertEqual(listing["total"], 1)
        (row,) = listing["sessions"]
        self.assertEqual((row["session_id"], row["message_count"], row["last_active"]), ("first", 2, 10))
        self.assertIsInstance(row["actual_cost_usd"], float)
        self.assertEqual(row["billing_base_url"], "")
        self.assertEqual(row, await self.get("/api/sessions/first"))
        self.assertEqual([row], (await self.get("/api/profiles/sessions/sidebar"))["recents"]["sessions"])
        self.assertEqual([], (await self.get("/api/profiles/sessions?offset=1"))["sessions"])
        for path in ("/api/sessions/private", "/api/profiles?profile=owner", "/api/tools", "/api/files"):
            self.assertEqual((await self.client.get(path, headers=self.headers)).status, 404)

    async def test_history_cursor_is_chronological_and_private(self):
        url = "/api/sessions/first/messages"
        self.assertEqual((await self.client.get(url)).status, 401)
        self.chats.rows["ann", "first"][1].update(reasoning="internal", debug="hidden")
        page = await self.get(url + "?order=latest&limit=1")
        (msg,) = page["messages"]
        self.assertEqual((msg["id"], msg["text"], msg["timestamp"]), (2, "hi", 2))
        self.assertIsNone(msg["reasoning"])
        self.assertNotIn("debug", msg)
        cursor = page["pagination"]["next_cursor"]
        self.assertEqual(cursor, "b:2")
        older = await self.get(url + "?before_cursor=" + cursor)
        self.assertEqual([m["content"] for m in older["messages"]], ["hello"])
        self.assertFalse(older["pagination"]["has_more"])
        self.assertTrue((await self.get("/api/sessions/first/mutation-snapshot"))["exists"])
        self.assertFalse((await self.get("/api/sessions/private/mutation-snapshot"))["exists"])
        for path, status in (
            (url + "?before_cursor=b:0", 400),
            (url + "?limit=x", 400),
            ("/api/sessions/private/messages?name=bob", 404),
        ):
            self.assertEqual((await self.client.get(path, headers=self.headers)).status, status)

    async def ticket(self, headers=None):
        async with self.client.post("/api/auth/ws-ticket", headers=headers or self.headers) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            data = await response.json()
            self.assertEqual(data["ttl_seconds"], 30)
            return data["ticket"]

    async def denied(self, url, **kwargs):
        with self.assertRaises(WSServerHandshakeError) as error:
            await self.client.ws_connect(url, **kwargs)
        self.assertEqual(error.exception.status, 401)

    async def connect(self, ticket=None):
        key = ticket or await self.ticket()
        ws = await self.enterAsyncContext(
            self.client.ws_connect("/api/ws", protocols=("hermes-gateway-ticket." + key, "hermes-gateway-v1"))
        )
        self.assertEqual(ws.protocol, "hermes-gateway-v1")
        ready = await ws.receive_json(timeout=2)
        self.assertEqual((ready["method"], ready["params"]["type"]), ("event", "gateway.ready"))
        self.assertFalse(ready["params"]["payload"]["session_authority"])
        return ws

    async def test_ticket_one_use_bound_to_original_login_and_rechecked(self):
        self.assertEqual((await self.client.post("/api/auth/ws-ticket")).status, 401)
        await self.denied("/api/ws?username=ann", headers={"Cookie": "login=a"})
        await self.denied("/api/ws", headers=dict(self.headers, Origin="https://other.invalid"))
        key = await self.ticket({"Cookie": "login=a"})
        ws = await self.connect(key)
        await self.denied("/api/ws?ticket=" + key, headers=self.headers)
        key = await self.ticket()
        self.sessions["a"] = "bob"
        await self.denied("/api/ws?ticket=" + key, headers={"Authorization": "Bearer b"})
        await ws.send_json({"id": 1, "method": "session.list"})
        closed = await ws.receive(timeout=2)
        self.assertEqual((closed.type, closed.data), (WSMsgType.CLOSE, 1008))

    async def test_ticket_query_and_bearer_handshake(self):
        for url, headers in (("/api/ws?ticket=" + await self.ticket(), {}), ("/api/ws", self.headers)):
            async with self.client.ws_connect(url, headers=headers) as ws:
                self.assertEqual((await ws.receive_json(timeout=2))["params"]["event"], "gateway.ready")

    async def rpc(self, ws, method, params=None, request_id=0):
        await ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        reply = await ws.receive_json(timeout=2)
        self.assertEqual((reply["jsonrpc"], reply["id"]), ("2.0", request_id))
        return reply

    async def test_native_discovery_create_resume_and_history(self):
        key = await self.ticket()
        async with self.client.ws_connect("/api/ws?ticket=" + key, headers={"Authorization": "Bearer b"}) as ws:
            await ws.receive_json(timeout=2)
            caps = (await self.rpc(ws, "client.capabilities", {"owner": True}))["result"]
            self.assertEqual(caps["server_requests"], [])
            info = (await self.rpc(ws, "runtime.describe"))["result"]
            self.assertNotIn("tools.show", info["methods"])
            self.assertEqual((await self.rpc(ws, "profiles.list"))["result"], await self.get("/api/profiles"))
            created = (await self.rpc(ws, "session.create", {"profile": "default", "username": "bob"}, "abc"))["result"]
            sid = created["session_id"]
            self.assertEqual(created["info"]["stored_session_id"], sid)
            self.assertEqual(created["messages"], [])
            listing = (await self.rpc(ws, "session.list", {"limit": 1}))["result"]
            self.assertEqual(listing["sessions"][0]["id"], sid)
            older = (await self.rpc(ws, "session.list", {"cursor": listing["next_cursor"]}))["result"]
            self.assertEqual([r["id"] for r in older["sessions"]], ["first"])
            p = {"session_id": "first"}
            snapshot = (await self.rpc(ws, "session.resume", dict(p, lazy=True)))["result"]
            self.assertEqual(
                (snapshot["message_count"], snapshot["messages"], snapshot["messages_omitted"]), (2, [], True)
            )
            messages = (await self.get("/api/sessions/first/messages"))["messages"]
            for method in ("session.resume", "session.history"):
                self.assertEqual((await self.rpc(ws, method, p))["result"]["messages"], messages)
            transcript = (await self.rpc(ws, "session.transcript", p))["result"]
            self.assertEqual(transcript["rows"], [dict(m, row_kind="message") for m in messages])
            self.assertTrue((await self.rpc(ws, "session.close", p))["result"]["closed"])
            self.assertEqual((await self.get("/api/sessions/first"))["id"], "first")

    async def test_refuses_owner_methods_other_profiles_and_foreign_threads(self):
        ws = await self.connect()
        await ws.send_str("{")
        self.assertEqual((await ws.receive_json(timeout=2))["error"]["code"], -32700)
        for method in (
            "tools.show",
            "file.attach",
            "model.set",
            "command.dispatch",
            "approval.respond",
            "groups.send",
            "session.foreign.list",
            "session.cwd.set",
            "credentials.list",
        ):
            self.assertEqual((await self.rpc(ws, method))["error"]["code"], 4003)
        for method in (
            "session.resume",
            "session.history",
            "session.activate",
            "session.transcript",
            "session.events.since",
            "prompt.submit",
        ):
            params = {"username": "bob", "session_id": "private", "text": "test"}
            self.assertEqual((await self.rpc(ws, method, params))["error"]["code"], 4004)
        for params in ({"profile": "admin"}, {"session_id": "private"}, {"messages": ["inject"]}):
            self.assertIn("error", await self.rpc(ws, "session.create", params))
        self.assertEqual((await self.rpc(ws, "ping"))["result"], {"pong": True})

    async def test_submit_ack_before_completion_and_scoped_replay(self):
        ws = await self.connect()
        p = {"session_id": "first", "profile": "default", "text": "pause", "username": "bob", "input_id": "test"}
        ack = await self.rpc(ws, "prompt.submit", p)
        self.assertEqual(ack.get("result"), {"status": "streaming"})
        start = (await ws.receive_json(timeout=2))["params"]
        self.assertEqual((start["type"], start["session_id"]), ("message.start", "first"))
        self.assertEqual((await self.rpc(ws, "ping"))["result"], {"pong": True})
        self.assertIn("error", await self.rpc(ws, "prompt.submit", p))
        self.chats.release.set()
        delta = (await ws.receive_json(timeout=2))["params"]
        done = (await ws.receive_json(timeout=2))["params"]
        self.assertEqual((delta["type"], delta["payload"]), ("message.delta", {"text": "reply:pause"}))
        self.assertEqual(done["type"], "message.complete")
        self.assertEqual(done["execution_generation"], 0)
        self.assertEqual(done["payload"], {"text": "reply:pause", "status": "complete"})
        page = (await self.rpc(ws, "session.events.since", {"session_id": "first", "last_seen": start["seq"]}))[
            "result"
        ]
        self.assertEqual(page["events"], [delta, done])
        self.assertEqual(page["latest_seq"], done["seq"])
        history = (await self.get("/api/sessions/first/messages"))["messages"]
        self.assertEqual([m["content"] for m in history], ["hello", "hi", "pause", "reply:pause"])

    async def test_invalid_prompt_and_redacted_failure(self):
        ws = await self.connect()
        for extra in (
            {"text": " "},
            {"text": []},
            {"text": "x" * 20000},
            {"text": "retry", "truncate_before_row_id": 1},
            {"text": "x", "images": ["x"]},
        ):
            self.assertIn("error", await self.rpc(ws, "prompt.submit", dict(session_id="first", **extra)))
        ack = await self.rpc(ws, "prompt.submit", {"session_id": "first", "prompt": "fail"})
        self.assertIn("result", ack)
        await ws.receive_json(timeout=2)
        error = await ws.receive_json(timeout=2)
        self.assertEqual(error["params"]["payload"]["status"], "error")
        self.assertNotIn("sensitive", str(error))

    async def test_revocation_during_send_drops_reply(self):
        ws = await self.connect()
        ack = await self.rpc(ws, "prompt.submit", {"session_id": "first", "text": "pause"})
        self.assertIn("result", ack)
        await ws.receive_json(timeout=2)
        del self.sessions["a"]
        self.chats.release.set()
        closed = await ws.receive(timeout=3)
        self.assertEqual((closed.type, closed.data), (WSMsgType.CLOSE, 1008))

    async def test_no_project_or_workspace_access_and_no_hidden_history(self):
        self.assertEqual((await self.get("/api/chat/workspaces"))["workspaces"], [])
        self.assertEqual((await self.get("/api/profiles/projects/tree"))["projects"], [])
        self.chats.rows["ann", "first"].append({"role": "system", "content": "hidden", "created_at": 5})
        page = await self.get("/api/sessions/first/messages")
        self.assertEqual([m["role"] for m in page["messages"]], ["user", "assistant"])

    async def test_expired_ticket_and_stale_replay_epoch(self):
        from unittest.mock import patch

        key = await self.ticket()
        with patch("jaeger_gateway.standard_phone.monotonic", return_value=float("inf")):
            await self.denied("/api/ws?ticket=" + key)
        ws = await self.connect()
        p = {"session_id": "first", "replay_epoch": "old"}
        page = (await self.rpc(ws, "session.events.since", p))["result"]
        self.assertTrue(page["snapshot_required"])
        self.assertEqual(page["events"], [])

    async def test_portal_length_boundary_before_admission(self):
        ws = await self.connect()
        reply = await self.rpc(ws, "prompt.submit", {"session_id": "first", "text": "x" * 4001})
        self.assertIn("error", reply)

    async def test_bad_create_has_no_side_effect(self):
        ws = await self.connect()
        self.assertIn("error", await self.rpc(ws, "session.create", {"message_limit": "bad"}))
        self.assertEqual((await self.get("/api/sessions"))["total"], 1)

    async def test_active_list_tracks_turn(self):
        ws = await self.connect()
        await self.rpc(ws, "prompt.submit", {"session_id": "first", "text": "pause"})
        await ws.receive_json(timeout=2)
        active = (await self.rpc(ws, "session.active_list"))["result"]["sessions"]
        self.assertEqual([(r["id"], r["status"]) for r in active], [("first", "working")])
