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
    def __init__(self) -> None:
        self.pokes = 0

    def poke(self) -> None:
        self.pokes += 1


class _StubStore:
    def agent_session(self) -> None:
        return None

    def list_messages(self, *args, **kwargs):
        return []


def _make_app(tmp_path: Path, *, owner: bool = True) -> web.Application:
    from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

    board = TaskBoard(tmp_path)
    rt = SimpleNamespace(
        task_board=board,
        assignments=_StubList(),
        subagents=_StubList(),
        bot_roster=_StubList(),
        check_backs=_StubList(),
        board_dispatcher=_StubDispatcher(),
        store=_StubStore(),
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
    return app


def test_autonomy_board_g7_routes_end_to_end(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _make_app(tmp_path)
        async with TestClient(TestServer(app)) as client:
            resp = await client.post(
                "/v1/autonomy/board/items",
                json={
                    "title": "Review release notes",
                    "task_key": "rel:0.0.9",
                    "message_links": [
                        {"session_id": "sess_main", "message_id": "m_42", "channel": "web", "label": "Draft"}
                    ],
                },
            )
            assert resp.status == 201
            created = (await resp.json())["items"][0]
            item_id = created["item_id"]
            assert created["task_key"] == "rel:0.0.9"
            assert created["ledger_status"] == "queued"
            assert len(created["message_links"]) == 1

            by_key = await client.get("/v1/autonomy/board/items/by-key/rel:0.0.9")
            assert by_key.status == 200
            assert (await by_key.json())["item"]["item_id"] == item_id

            missing = await client.get("/v1/autonomy/board/items/by-key/does-not-exist")
            assert missing.status == 404

            mv = await client.post(
                f"/v1/autonomy/board/items/{item_id}/move",
                json={"move": "submit_review", "text": "Ready to check"},
            )
            assert mv.status == 200
            moved = (await mv.json())["item"]
            assert moved["state"] == "for_review"
            assert moved["ledger_status"] == "for_review"

            listed = await client.get("/v1/autonomy/board?ledger_status=for-review")
            assert listed.status == 200
            items = (await listed.json())["items"]
            assert [i["item_id"] for i in items] == [item_id]

            bad_filter = await client.get("/v1/autonomy/board?ledger_status=bogus")
            assert bad_filter.status == 400

            lnk = await client.post(
                f"/v1/autonomy/board/items/{item_id}/links",
                json={"session_id": "sess_main", "message_id": "m_99", "label": "Review comment"},
            )
            assert lnk.status == 200
            assert len((await lnk.json())["item"]["message_links"]) == 2

            rc = await client.post(
                f"/v1/autonomy/board/items/{item_id}/move",
                json={"move": "request_changes", "text": "Fix typo"},
            )
            assert rc.status == 200
            rc_item = (await rc.json())["item"]
            assert rc_item["state"] == "ready"
            assert rc_item["ledger_status"] == "queued"
            assert "[Review feedback]: Fix typo" in rc_item["brief"]

    asyncio.run(_run())


def test_autonomy_board_g7_routes_require_owner(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _make_app(tmp_path, owner=False)
        async with TestClient(TestServer(app)) as client:
            r1 = await client.get("/v1/autonomy/board/items/by-key/rel:0.0.9")
            assert r1.status == 403
            r2 = await client.post("/v1/autonomy/board/items/tb_1/links", json={"session_id": "s1"})
            assert r2.status == 403

    asyncio.run(_run())
