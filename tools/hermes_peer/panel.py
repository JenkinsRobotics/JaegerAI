"""Session-authorized RPCs. No arbitrary routing or approval surface."""

import hashlib
import json
import re
import time
from contextlib import closing, contextmanager

from .link import ERRORS, Gateway
from .peer import Board, route, safe


def owner(b, session_id):
    if not session_id or not re.fullmatch("local-[0-9a-f]{64}", session_id):
        raise ValueError("Open the linked chat")
    row = b.db.execute(
        "SELECT origin FROM binding WHERE since>?", (time.time() - 604800,)
    ).fetchone()
    if not row or not row[0].endswith(":" + session_id):
        raise ValueError("Not the linked chat")
    return route(row[0])


def view(b, g, key):
    try:
        health = g.call("/health")
    except ERRORS:
        health = {}
    h = b.db.execute("SELECT value,at FROM health WHERE name='stream'").fetchone()
    rows = b.db.execute(
        "SELECT id,mode,brief,created,state,result,evidence,wake FROM task WHERE origin=? ORDER BY created DESC LIMIT 60",
        (route(key),),
    ).fetchall()
    return {
        "online": health.get("ok") is True,
        "version": health.get("version", ""),
        "model": g.model,
        "stream": h[0] if h and time.time() - h[1] < 100 else "stale",
        "tasks": [dict(row) for row in rows],
    }


def send(b, g, key, payload):
    mode = payload.get("mode")
    if (
        mode not in ("assign", "review", "chat")
        or not isinstance(payload.get("nonce"), str)
        or not isinstance(payload.get("brief"), str)
    ):
        raise ValueError("Invalid request")
    r = b.create(key, mode, payload["brief"], payload["nonce"])
    with b.db:
        b.db.execute("BEGIN IMMEDIATE")
        if b.db.execute(
            "SELECT 1 FROM log WHERE id=? AND event='dispatch'", (r,)
        ).fetchone():
            return r
        b.event(r, "dispatch")
    target = g.chat if mode == "chat" else g
    try:
        g.submit(b.get(key, r))
        b.update(r, *target.run(r))
    except ERRORS:
        with b.db:
            b.event(r, "unconfirmed")
        raise
    return r


def _intake_drafts(b):
    """Passive drafts recorded by the opt-in ``[durable-task]`` intake.

    Profile-scoped via the ledger root; when a chat is bound, only that
    conversation's drafts surface. Drafts are never proposals: they are
    returned sourced and unactionable so the panel shows them beside legacy
    register rows without any path from draft to board.
    """
    binding = b.db.execute("SELECT origin FROM binding WHERE since>?", (time.time() - 604800,)).fetchone()
    rows = b.db.execute(
        "SELECT id,brief,created FROM task WHERE mode='intake' AND state='draft'"
        + (" AND origin=?" if binding else "")
        + " ORDER BY created DESC LIMIT 30",
        (binding[0],) if binding else (),
    ).fetchall()
    out = []
    for row in rows:
        parts = row["brief"].split(" | ", 1)
        title, criteria = (parts + ["", ""])[:2]
        item = {"id": row["id"], "title": title, "criteria": criteria, "refs": [],
                "state": "draft", "source": "intake", "actionable": False, "plan": None}
        item["revision"] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
        out.append(item)
    return out


def backlog(root, g, params, board=None):
    """Explicit intake only: no session DB, private history or automatic dispatch."""
    if not isinstance(params, dict):
        return {"error": "Invalid request."}
    if board is None:
        with closing_board(root) as b:
            return backlog(root, g, params, b)
    folder = root.parent / "knowledge" / "chat-actions"
    scope = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:32]
    endpoint = "/v1/autonomy/board/hermes"
    try:
        tasks = json.loads((folder / "intake.json").read_text())["tasks"]
        states = json.loads((folder / "state.json").read_text())
        rows = {}
        for task in tasks:
            key = task["id"]
            if key in rows or not re.fullmatch(r"[A-Z][A-Z0-9_-]{1,31}", key):
                raise ValueError("Invalid inventory")
            state = states[key]["state"]
            if state in {"verified", "answered", "superseded", "cancelled"}:
                continue
            row = {"id": key, "title": safe(task["title"], minimum=1),
                   "criteria": safe(task["test"], minimum=1), "refs": task["refs"], "state": state,
                   "source": "register", "actionable": state in {"ready", "staged"}}
            row["revision"] = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
            rows[key] = row
    except ERRORS + (AttributeError,):
        return {"error": "Cannot validate the local action register."}
    drafts = _intake_drafts(board)
    try:
        action = params.get("action")
        if action not in ("backlog", "propose"):
            return {"error": "Unknown backlog action."}
        if action == "propose":
            if set(params) != {"action", "id", "revision"}:
                return {"error": "Unexpected fields. Refresh the backlog."}
            row = rows.get(params.get("id"))
            if not row or row["state"] not in {"ready", "staged"} or row["revision"] != params.get("revision"):
                return {"error": "This item changed or is not eligible. Refresh the backlog."}
            body = {k: row[k] for k in ("id", "revision", "title", "criteria", "refs")}
            return g.call(endpoint, {"scope": scope, **body})
        if set(params) != {"action"}:
            return {"error": "Unexpected fields. Refresh the backlog."}
        linked = {p["card"]: p for p in g.call(endpoint, {"scope": scope})["plans"]}
        merged = drafts + [{**row, "plan": linked.get(key)} for key, row in rows.items()]
        return {"rows": merged}
    except ERRORS:
        return {"error": "Board unavailable or changed. Refresh before retrying; no automatic replay."}


def register_panel(ctx, root):
    def handle(params, *, session_id=None, **kw):
        if not session_id:
            return {"error": "Select the linked Hermes chat first."}
        with closing_board(root) as b:
            try:
                key = owner(b, session_id)
            except ValueError:
                from gateway.session_plugin_rpc import _find_live

                live = _find_live(session_id)
                if not live:
                    return {"error": "Reopen the linked Hermes chat."}
                try:
                    key = owner(b, live[1].route.rsplit(":", 1)[-1])
                    if key != live[1].route:
                        raise ValueError("Wrong conversation")
                except ValueError:
                    return {
                        "error": "Open the linked Hermes conversation to see Jaeger."
                    }
            cfg = json.loads((root / "settings.json").read_text())
            g = Gateway(cfg)
            if params.get("action") in ("backlog", "propose"):
                if cfg.get("shared_backlog") is not True:
                    return {"error": "Shared backlog has not been enabled for this profile."}
                return backlog(root, g, params)
            if params.get("action") == "send":
                try:
                    return {"id": send(b, g, key, params)}
                except ValueError as exc:
                    return {
                        "error": str(exc)
                        if type(exc) is ValueError
                        else "Invalid input"
                    }
                except ERRORS:
                    return {
                        "error": "Delivery unconfirmed. Check activity before resending."
                    }
            return {**view(b, g, key), "shared_backlog": cfg.get("shared_backlog") is True}

    ctx.register_rpc("panel", handle)


@contextmanager
def closing_board(root):
    b = Board(root)
    with closing(b.db):
        yield b
