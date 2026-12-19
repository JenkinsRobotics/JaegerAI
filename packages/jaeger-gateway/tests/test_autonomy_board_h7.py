from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_autonomy_board import register_autonomy_board_routes
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_orchestration.task_board import TaskBoard


class _StubList:
    def list_assignments(self, **kwargs):
        return []

    def list_agents(self, **kwargs):
        return []

    def list_bots(self):
        return []

    def list_items(self, **kwargs):
        return []


class _StubDispatcher:
    def poke(self) -> None:
        pass


class _StubStore:
    def agent_session(self) -> None:
        return None

    def list_messages(self, *args, **kwargs):
        return []


class _StubBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []

    def publish(self, event_type: str, payload: dict) -> None:
        self.published.append((event_type, payload))


def _make_app(tmp_path: Path, *, owner: bool = True) -> tuple[web.Application, _StubBus]:
    from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

    bus = _StubBus()
    rt = SimpleNamespace(
        task_board=TaskBoard(tmp_path),
        assignments=_StubList(),
        subagents=_StubList(),
        bot_roster=_StubList(),
        check_backs=_StubList(),
        board_dispatcher=_StubDispatcher(),
        store=_StubStore(),
        global_bus=bus,
    )

    @web.middleware
    async def auth_mw(request: web.Request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[auth_mw])
    register_autonomy_board_routes(
        app,
        store=rt.store,
        extensions=SimpleNamespace(is_enabled=lambda *a, **k: True),
        autonomy_subagents_handler=lambda action, payload: autonomy_subagents_http(rt, action, payload),
    )
    return app, bus


def test_autonomy_board_h7_routes_end_to_end(tmp_path: Path) -> None:
    async def _run() -> None:
        app, bus = _make_app(tmp_path)
        async with TestClient(TestServer(app)) as client:
            created = await client.post("/v1/autonomy/board/items", json={"title": "H7 route test"})
            assert created.status == 201
            item_id = (await created.json())["items"][0]["item_id"]

            c_post = await client.post(
                f"/v1/autonomy/board/items/{item_id}/comments",
                json={"body": "Please verify edge cases", "author": "bot:qa", "kind": "review"},
            )
            assert c_post.status == 201
            c_data = await c_post.json()
            assert c_data["comment"]["kind"] == "review"

            c_get = await client.get(f"/v1/autonomy/board/items/{item_id}/comments")
            assert c_get.status == 200
            assert len((await c_get.json())["comments"]) == 1

            a_post = await client.post(
                f"/v1/autonomy/board/items/{item_id}/attachments",
                json={"name": "trace.log", "url": "https://example.local/trace.log", "size_bytes": 512},
            )
            assert a_post.status == 201
            att_id = (await a_post.json())["attachment"]["attachment_id"]

            a_get = await client.get(f"/v1/autonomy/board/items/{item_id}/attachments")
            assert a_get.status == 200
            assert len((await a_get.json())["attachments"]) == 1

            a_del = await client.delete(f"/v1/autonomy/board/items/{item_id}/attachments/{att_id}")
            assert a_del.status == 200
            assert (await a_del.json())["deleted"] is True

            ev_item = await client.get(f"/v1/autonomy/board/items/{item_id}/events")
            assert ev_item.status == 200
            types = [e["event_type"] for e in (await ev_item.json())["events"]]
            assert {"created", "comment_added", "attachment_added", "attachment_deleted"}.issubset(set(types))

            ev_all = await client.get("/v1/autonomy/board/events?event_type=comment_added")
            assert ev_all.status == 200
            assert len((await ev_all.json())["events"]) == 1

            n_get = await client.get("/v1/autonomy/board/notifications?unread_only=1")
            assert n_get.status == 200
            n_json = await n_get.json()
            assert n_json["unread_count"] == 1
            nid = n_json["notifications"][0]["notification_id"]

            n_ack = await client.post(f"/v1/autonomy/board/notifications/{nid}/ack")
            assert n_ack.status == 200
            assert (await n_ack.json())["notification"]["read"] is True

            mv = await client.post(f"/v1/autonomy/board/items/{item_id}/move", json={"move": "submit_review"})
            assert mv.status == 200
            ack_all = await client.post("/v1/autonomy/board/notifications/ack-all")
            assert ack_all.status == 200
            assert (await ack_all.json())["acked"] == 1

            emitted = [e[0] for e in bus.published]
            assert "task_board.comment_added" in emitted
            assert "task_board.attachment_added" in emitted
            assert "task_board.attachment_deleted" in emitted

    asyncio.run(_run())


def test_autonomy_board_h7_routes_require_owner(tmp_path: Path) -> None:
    async def _run() -> None:
        app, _ = _make_app(tmp_path, owner=False)
        async with TestClient(TestServer(app)) as client:
            for method, path in (
                ("GET", "/v1/autonomy/board/items/tb_1/comments"),
                ("POST", "/v1/autonomy/board/items/tb_1/comments"),
                ("GET", "/v1/autonomy/board/items/tb_1/attachments"),
                ("POST", "/v1/autonomy/board/items/tb_1/attachments"),
                ("DELETE", "/v1/autonomy/board/items/tb_1/attachments/att_1"),
                ("GET", "/v1/autonomy/board/items/tb_1/events"),
                ("GET", "/v1/autonomy/board/events"),
                ("GET", "/v1/autonomy/board/notifications"),
                ("POST", "/v1/autonomy/board/notifications/ntf_1/ack"),
                ("POST", "/v1/autonomy/board/notifications/ack-all"),
            ):
                resp = await client.request(method, path, json={"body": "x", "name": "a", "url": "https://x"})
                assert resp.status == 403, f"{method} {path} returned {resp.status}"

    asyncio.run(_run())
