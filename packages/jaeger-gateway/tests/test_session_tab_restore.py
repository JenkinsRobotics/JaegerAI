"""Browser reload must never create, resurrect or expose a teammate session."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_nexus_v1 import register_nexus_v1_routes
from jaeger_gateway.store import GatewayStore


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", [False, True])
async def test_restore_owner_tabs_without_creating_chats(tmp_path: Path, owner: bool) -> None:
    @web.middleware
    async def authentication(request, handler):
        request[ACTOR_KEY] = "owner:loopback" if owner else "guest"
        request[SCOPES_KEY] = frozenset({"*"}) if owner else frozenset()
        return await handler(request)

    app = web.Application(middlewares=[authentication])
    store = GatewayStore(tmp_path / "gateway.db")
    bot = SimpleNamespace(name="Reviewer", bot_id="reviewer", created_at=1, enabled=True)
    roster = {"reviewer": bot}
    register_nexus_v1_routes(app, store=store, state_dir=tmp_path, bot_roster=roster)
    path = "/v1/sessions/with-agent"
    sid = "sess_bot_reviewer"
    meta = {"kind": "bot_dm", "internal": True, "bot_id": "reviewer", "bot_created_at": 1}
    store.create_session(session_id=sid, title="Desk", metadata=meta)
    store.create_session(session_id="sess_bot_stale", title="Hidden", metadata=meta)
    async with TestClient(TestServer(app)) as client:
        response = await client.get(path, params={"id": [sid, "sess_bot_missing", "sess_bot_stale", "other", sid]})
        assert response.status == (200 if owner else 403)
        assert store.get_session("sess_bot_missing") is None
        if not owner:
            return
        rows = (await response.json())["sessions"]
        assert [row["session_id"] for row in rows] == [sid]
        assert rows[0]["canonical_session_id"] == sid
        assert "metadata" not in rows[0]
        assert response.headers["Cache-Control"] == "no-store"
        bot.enabled = False
        assert (await (await client.get(path, params={"id": sid})).json())["sessions"] == []
        bot.enabled = True
        bot.created_at = 2
        assert (await (await client.get(path, params={"id": sid})).json())["sessions"] == []
        bot.created_at = 1
        store.set_session_status(sid, "archived")
        assert (await (await client.get(path, params={"id": sid})).json())["sessions"] == []
        assert (await client.get(path)).status == 400
