"""Slice 3: intake drafts render alongside legacy register rows (synthetic).

RED target: ``panel.backlog`` only lists rows from the saved register
(``knowledge/chat-actions``); intake drafts recorded by slice 2
(``mode='intake'`` ledger rows) have no presentation path, so an explicit
opt-in request never appears in the scoped Backlog panel. These tests pin
the merged view: drafts first, clearly sourced and never actionable, legacy
rows unchanged, all states preserved, no approval from the plugin.
"""

import asyncio
import json
from functools import partial
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_autonomy_board import register_autonomy_board_routes
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_orchestration import TaskBoard
from . import intake, panel
from .link import Gateway
from .test_panel import KEY


def _records(root, tasks, states):
    folder = root.parent / "knowledge" / "chat-actions"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "intake.json").write_text(json.dumps(dict(tasks=tasks)))
    (folder / "state.json").write_text(json.dumps(states))


async def _exercise(tmp_path, drafts):
    @web.middleware
    async def owner(request, handler):
        if request.headers.get("X-Jaeger") == "1":
            request[ACTOR_KEY] = "owner:loopback"
        return await handler(request)

    app = web.Application(middlewares=[owner])
    board = TaskBoard(tmp_path / "state")
    runtime = SimpleNamespace(task_board=board)
    register_autonomy_board_routes(
        app,
        store=None,
        extensions=None,
        autonomy_subagents_handler=partial(autonomy_subagents_http, runtime),
    )
    root = tmp_path / "jaeger-peer"
    root.mkdir()
    _records(
        root,
        [dict(id="L01", title="Legacy ready item", test="Criteria L", refs=[3])],
        {"L01": {"state": "ready"}, "L02": {"state": "paused"}},
    )
    # Legacy register also lists a paused row via state.json only when present
    # in intake.json; add a second legacy row in a preserved state.
    tasks = json.loads((root.parent / "knowledge" / "chat-actions" / "intake.json").read_text())["tasks"]
    tasks.append(dict(id="L02", title="Legacy paused item", test="Criteria P", refs=[4]))
    (root.parent / "knowledge" / "chat-actions" / "intake.json").write_text(json.dumps(dict(tasks=tasks)))
    for text in drafts:
        intake.intake(_board(root), KEY, "m-" + text[:6], text)
    async with TestClient(TestServer(app)) as client:
        g = Gateway(dict(port=client.port, model="unused", session="sess_" + "c" * 12))

        async def call(**kw):
            return await asyncio.to_thread(panel.backlog, root, g, kw)

        view = await call(action="backlog")
        assert "error" not in view, view
        rows = view["rows"]
        ids = [r["id"] for r in rows]
        # Drafts present, first, sourced, and never propose-actionable.
        draft_rows = [r for r in rows if r["source"] == "intake"]
        assert len(draft_rows) == len(drafts)
        assert ids[: len(drafts)] == [r["id"] for r in draft_rows]
        for r in draft_rows:
            assert r["state"] == "draft" and r["plan"] is None and r["actionable"] is False
            assert r["title"] and r["criteria"]
        # Legacy rows follow, states preserved, no private fields leaked.
        legacy = {r["id"]: r for r in rows if r["source"] == "register"}
        assert set(legacy) == {"L01", "L02"}
        assert legacy["L01"]["state"] == "ready" and legacy["L01"]["actionable"] is True
        assert legacy["L02"]["state"] == "paused" and legacy["L02"]["actionable"] is False
        assert "hidden" not in str(view) and KEY not in str(view)
        # Proposing an intake draft id is rejected: drafts are not proposals.
        if draft_rows:
            draft = draft_rows[0]
            assert "error" in await call(action="propose", id=draft["id"], revision=draft["revision"])
        # Proposing the paused legacy row is rejected; the ready one works once.
        assert "error" in await call(action="propose", id="L02", revision=legacy["L02"]["revision"])
        ok = await call(action="propose", id="L01", revision=legacy["L01"]["revision"])
        assert ok["plan"]["state"] == "suggested"
        assert len(board.list_plans()) == 1 and not board.list_items()
        # Malformed/extra params still rejected; listing stays strict.
        assert "error" in await call(action="backlog", extra=1)
        assert "error" in await asyncio.to_thread(panel.backlog, root, g, None)


def _board(root):
    from .peer import Board

    b = Board(root)
    b.bind(KEY)
    return b


def test_backlog_lists_intake_drafts_alongside_register_rows(tmp_path):
    asyncio.run(
        _exercise(
            tmp_path,
            ["[durable-task] Draft one | criteria one", "[durable-task] Draft two | criteria two"],
        )
    )


def test_backlog_drafts_preserved_states_and_no_action(tmp_path):
    asyncio.run(_exercise(tmp_path, []))
