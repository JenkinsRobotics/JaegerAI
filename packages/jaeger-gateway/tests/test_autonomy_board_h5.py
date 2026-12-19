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
        extensions=None,
        autonomy_subagents_handler=lambda action, payload: autonomy_subagents_http(rt, action, payload),
    )
    return app, bus


def test_h5_review_routes_end_to_end(tmp_path: Path) -> None:
    app, bus = _make_app(tmp_path, owner=True)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # Create parent + dependent child
            r = await client.post("/v1/autonomy/board/items", json={"title": "Build H5", "task_key": "H5-1"})
            assert r.status == 201
            item_id = (await r.json())["items"][0]["item_id"]

            r_child = await client.post(
                "/v1/autonomy/board/items",
                json={"title": "Follow-up UI", "needs": [item_id]},
            )
            assert r_child.status == 201
            child_id = (await r_child.json())["items"][0]["item_id"]

            # Request review
            r = await client.post(
                f"/v1/autonomy/board/items/{item_id}/review/request",
                json={
                    "requested_by": "builder",
                    "reviewer": "owner",
                    "summary": "Backend routes ready",
                    "checklist": ["pytest green"],
                },
            )
            assert r.status == 201
            body = await r.json()
            assert body["ok"] is True
            assert body["item"]["state"] == "for_review"
            assert body["review"]["status"] == "pending"

            # Global review queue lists pending review
            r = await client.get("/v1/autonomy/board/reviews?status=pending&reviewer=owner")
            assert r.status == 200
            q = await r.json()
            assert q["pending_count"] == 1
            assert q["reviews"][0]["item_id"] == item_id
            assert q["reviews"][0]["item_task_key"] == "H5-1"

            # Request changes requires feedback
            r = await client.post(
                f"/v1/autonomy/board/items/{item_id}/review/request-changes",
                json={"feedback": ""},
            )
            assert r.status == 400

            # Request changes with feedback succeeds
            r = await client.post(
                f"/v1/autonomy/board/items/{item_id}/review/request-changes",
                json={"decided_by": "owner", "feedback": "Add error test"},
            )
            assert r.status == 200
            rc = await r.json()
            assert rc["review"]["status"] == "changes_requested"
            assert rc["item"]["state"] == "ready"

            # Re-request review and approve -> unlocks child
            r = await client.post(
                f"/v1/autonomy/board/items/{item_id}/review/request",
                json={"requested_by": "builder", "summary": "Added error test"},
            )
            assert r.status == 201

            r = await client.post(
                f"/v1/autonomy/board/items/{item_id}/review/approve",
                json={"decided_by": "owner", "feedback": "LGTM"},
            )
            assert r.status == 200
            ap = await r.json()
            assert ap["review"]["status"] == "approved"
            assert ap["item"]["state"] == "done"
            assert ap["unlocked"] == [child_id]

            # Per-item review history returns both reviews
            r = await client.get(f"/v1/autonomy/board/items/{item_id}/reviews")
            assert r.status == 200
            hist = await r.json()
            assert len(hist["reviews"]) == 2

    asyncio.run(_run())
    event_names = [e[0] for e in bus.published]
    assert "task_board.review_requested" in event_names
    assert "task_board.review_changes_requested" in event_names
    assert "task_board.review_approved" in event_names


def test_h5_review_routes_require_owner(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path, owner=False)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/v1/autonomy/board/reviews")).status == 403
            assert (await client.get("/v1/autonomy/board/items/x/reviews")).status == 403
            assert (await client.post("/v1/autonomy/board/items/x/review/request", json={})).status == 403
            assert (await client.post("/v1/autonomy/board/items/x/review/approve", json={})).status == 403
            assert (
                await client.post("/v1/autonomy/board/items/x/review/request-changes", json={"feedback": "fix"})
            ).status == 403

    asyncio.run(_run())
