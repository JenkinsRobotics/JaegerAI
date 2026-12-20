"""Unit tests for Nexus footer/account compatibility routes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_footer_compat import register_footer_compat_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY


def _make_app(
    tmp_path: Path,
    notifications: list[dict] | None = None,
    *,
    owner: bool = True,
) -> tuple[web.Application, list[str]]:
    acked: list[str] = []
    notif_store = list(notifications or [])

    def handler(action: str, payload: dict) -> dict:
        if action == "board_notifications_list":
            return {"ok": True, "notifications": list(notif_store)}
        if action == "board_notification_ack":
            nid = payload["notification_id"]
            acked.append(nid)
            for n in notif_store:
                if n.get("notification_id") == nid:
                    n["read_at"] = 123456
            return {"ok": True, "notification_id": nid}
        return {"ok": False, "error": "unknown"}

    (tmp_path / "identity.json").write_text(
        json.dumps({"owner_name": "Matthew", "ai_name": "Jaeger"}), encoding="utf-8"
    )

    @web.middleware
    async def auth_mw(request: web.Request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[auth_mw])
    register_footer_compat_routes(app, autonomy_subagents_handler=handler, state_dir=tmp_path)
    return app, acked


@pytest.mark.asyncio
async def test_notifications_list_read_and_dismiss(tmp_path: Path) -> None:
    app, acked = _make_app(
        tmp_path,
        notifications=[
            {"notification_id": "n1", "title": "Build done", "body": "All tests green", "read_at": None},
            {"notification_id": "n2", "title": "Review ready", "body": "PR #42", "read_at": 1700000},
        ],
    )
    async with TestClient(TestServer(app)) as client:
        r = await client.get("/v1/notifications")
        assert r.status == 200
        data = await r.json()
        assert data["ok"] is True
        assert data["items"] == [
            {"id": "n1", "title": "Build done", "body": "All tests green", "unread": True},
            {"id": "n2", "title": "Review ready", "body": "PR #42", "unread": False},
        ]

        r_read = await client.post("/v1/notifications/read", json={"ids": ["n1"]})
        assert r_read.status == 200
        assert (await r_read.json())["ok"] is True
        assert "n1" in acked

        r_dis = await client.post("/v1/notifications/dismiss", json={"id": "n2"})
        assert r_dis.status == 200
        assert (await r_dis.json())["ok"] is True

        r_after = await client.get("/v1/notifications")
        ids_after = [i["id"] for i in (await r_after.json())["items"]]
        assert ids_after == ["n1"]


@pytest.mark.asyncio
async def test_updates_and_account_routes(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        r_upd = await client.get("/v1/updates/jaeger")
        assert r_upd.status == 200
        upd = await r_upd.json()
        assert upd["ok"] is True
        assert upd["available"] is False
        assert isinstance(upd["latest"], str) and upd["latest"]

        r_apply = await client.post("/v1/updates/jaeger/apply", json={"version": upd["latest"]})
        assert r_apply.status == 200
        assert (await r_apply.json())["accepted"] is True

        r_signin = await client.post("/v1/account/sign-in", json={"return_to": "/"})
        assert r_signin.status == 200
        signin = await r_signin.json()
        assert signin["ok"] is True
        assert signin["path"].startswith("/v1/account/")

        r_acc = await client.get(signin["path"])
        assert r_acc.status == 200
        acc = await r_acc.json()
        assert acc["ok"] is True
        assert acc["owner_name"] == "Matthew"
        assert acc["ai_name"] == "Jaeger"


@pytest.mark.asyncio
async def test_non_owner_mutations_forbidden(tmp_path: Path) -> None:
    app, _ = _make_app(tmp_path, owner=False)
    async with TestClient(TestServer(app)) as client:
        assert (await client.post("/v1/notifications/read", json={"ids": ["n1"]})).status == 403
        assert (await client.post("/v1/notifications/dismiss", json={"id": "n1"})).status == 403
        assert (await client.post("/v1/updates/jaeger/apply", json={"version": "0.0.8"})).status == 403
        assert (await client.post("/v1/account/sign-in", json={"return_to": "/"})).status == 403
