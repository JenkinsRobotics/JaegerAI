"""Exercise stored history through the same JSON-RPC socket used by the workbench."""

from contextlib import asynccontextmanager
from itertools import count

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.contracts import CANONICAL_WS_PATH


@asynccontextmanager
async def _gateway(store):
    hub = SessionEventHub()
    owner = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, coordinator=owner, hub=hub)
    try:
        async with TestClient(TestServer(app)) as client, client.ws_connect(CANONICAL_WS_PATH) as ws:
            await ws.receive_json()
            requests = count()

            async def rpc(method, **params):
                request_id = f"history-{next(requests)}"
                await ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
                reply = await ws.receive_json(timeout=10)
                # A resumed session streams session.updated alongside RPC results.
                while reply.get("id") is None:
                    assert "method" in reply
                    reply = await ws.receive_json(timeout=10)
                assert reply["id"] == request_id
                if "error" in reply:
                    raise ValueError(reply["error"]["message"])
                return reply["result"]

            yield rpc
    finally:
        owner.close()


@pytest.mark.asyncio
async def test_history_pages_and_session_actions_survive_restart(tmp_path):
    db = tmp_path / "gateway.sqlite3"
    store = GatewayStore(db)
    sid = store.create_session(title="Old project", metadata={"bot_id": "coder"})["session_id"]
    ids = [store.append_message(sid, "user", f"unique-search-key {i}") for i in range(503)]
    store.append_message(sid, "tool", "internal")
    others = [store.create_session(title=f"Chat {n}")["session_id"] for n in range(307)]
    with store._lock, store._connect() as conn:
        conn.execute("UPDATE sessions SET updated_at=10 WHERE session_id != ?", (sid,))
        conn.execute("UPDATE sessions SET updated_at=1 WHERE session_id = ?", (sid,))

    async with _gateway(store) as rpc:
        first = await rpc("session.list", limit=300)
        assert len(first["sessions"]) == 300 and first["next_offset"] == 300
        last = await rpc("session.list", limit=300, offset=first["next_offset"])
        rows = first["sessions"] + last["sessions"]
        assert len(rows) == len({row["session_id"] for row in rows}) == len(others) + 1
        assert last["next_offset"] is None and rows[-1]["session_id"] == sid
        matches = await rpc("session.list", search="SEARCH-key")
        assert [s["session_id"] for s in matches["sessions"]] == [sid]
        pages = []
        before = None
        while True:
            page = await rpc("session.history", session_id=sid, order="latest", before_id=before, limit=200)
            pages[:0] = [m["id"] for m in page["messages"]]
            if not page["has_older"]:
                break
            before = page["messages"][0]["id"]
        assert pages == ids
        oldest = await rpc("session.history", session_id=sid, order="oldest", limit=500)
        end = await rpc("session.history", session_id=sid, order="oldest", offset=500, limit=500)
        assert [m["id"] for m in oldest["messages"] + end["messages"]] == ids
        near = await rpc("session.history", session_id=sid, around_id=ids[234], limit=20)
        assert near["offset"] == 224 and near["messages"][10]["id"] == ids[234]
        changed = await rpc("session.mutate", session_id=sid, title="Renamed", pinned=True, expected_revision=1)
        assert changed["pinned"] and changed["revision"] == 2
        with pytest.raises(ValueError, match="revision_conflict"):
            await rpc("session.mutate", session_id=sid, title="Stale", expected_revision=1)

    store = GatewayStore(db)
    async with _gateway(store) as rpc:
        handle = (await rpc("session.resume", session_id=sid))["handle"]
        assert handle["pinned"] and handle["title"] == "Renamed" and handle["agent_id"] == "coder"
        assert handle["revision"] == changed["revision"]
        with pytest.raises(ValueError, match="stale_generation"):
            await rpc("session.mutate", session_id=sid, expected_generation=999, pinned=False)
        await rpc("session.mutate", session_id=sid, archived=True, pinned=False)
        store.set_session_status(sid, "idle")  # A worker finishing does not undo an archive.
        assert store.get_session(sid)["status"] == "archived"
        assert not (await rpc("session.list", search="renamed"))["sessions"]
        archived = (await rpc("session.list", search="renamed", include_archived=True))["sessions"]
        assert len(archived) == 1 and archived[0]["archived"] and not archived[0]["pinned"]

    async with _gateway(GatewayStore(db)) as rpc:
        restored = await rpc("session.mutate", session_id=sid, archived=False)
        assert not restored["archived"]
        with pytest.raises(ValueError, match="revision_conflict"):
            await rpc("session.delete", session_id=sid, expected_revision=restored["revision"] - 1)
        await rpc("session.delete", session_id=sid, expected_revision=restored["revision"])
        with pytest.raises(ValueError, match="not_found"):
            await rpc("session.history", session_id=sid)

    reopened = GatewayStore(db)
    assert reopened.get_session(sid) is None and reopened.get_session(others[0]) is not None
    assert not reopened.list_messages(sid)
    with reopened._lock, reopened._connect() as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
            assert not conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH 'unique'").fetchall()
    assert not reopened.search_messages("unique-search-key", session_id=sid)
    async with _gateway(reopened) as rpc:
        assert not (await rpc("session.list", search="unique-search-key", include_archived=True))["sessions"]
