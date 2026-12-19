"""Opt-in task observations. Never subscribe directly to the room microphone."""

import asyncio
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from aiohttp import web

from .routes_helpers import has_owner_access, owner_local_only, strict_json_object


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("Expected a short task or segment identifier")
    return value


class ObservationIndex:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS observations(
            id INTEGER PRIMARY KEY, task TEXT NOT NULL, segment TEXT NOT NULL,
            at REAL NOT NULL, kind TEXT NOT NULL, summary TEXT NOT NULL, evidence TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_task ON observations(task,id)")
        return db

    def add(self, record):
        if set(record) - {"task", "segment", "kind", "summary", "evidence"}:
            raise ValueError("Unexpected field")
        task = identifier(record.get("task"))
        segment = identifier(record.get("segment"))
        kind = identifier(record.get("kind"))
        summary = record.get("summary")
        refs = record.get("evidence", [])
        if not isinstance(summary, str) or not 1 <= len(summary.strip()) <= 500:
            raise ValueError("Short summary required")
        if (
            not isinstance(refs, list)
            or len(refs) > 12
            or any(type(i) is not int or not 0 < i < 2**63 for i in refs)
        ):
            raise ValueError("Invalid evidence")
        if kind not in (
            "gap",
            "observation",
            "title",
            "character",
            "relationship",
            "plot",
            "hypothesis",
        ):
            raise ValueError("Unsupported event kind")
        if bool(refs) == (kind in ("gap", "observation")):
            raise ValueError("Only hypotheses require evidence")
        with closing(self.connect()) as db, db:
            for i in refs:
                if not db.execute(
                    "SELECT 1 FROM observations WHERE id=? AND task=? AND kind='observation'",
                    (i, task),
                ).fetchone():
                    raise ValueError("Missing observation in this task")
            return db.execute(
                "INSERT INTO observations(task,segment,at,kind,summary,evidence) VALUES(?,?,?,?,?,?)",
                (task, segment, time.time(), kind, summary.strip(), json.dumps(refs)),
            ).lastrowid

    def page(self, task, before=2**63 - 1):
        identifier(task)
        if not 0 < before < 2**63:
            raise ValueError("Invalid cursor")
        if not self.path.exists():
            return []
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT * FROM observations WHERE task=? AND id<? ORDER BY id DESC LIMIT 50",
                (task, before),
            )
            return [dict(row, evidence=json.loads(row["evidence"])) for row in rows]


def register_observations(app, path):
    index = ObservationIndex(path)

    async def handle(request):
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        headers = {"Cache-Control": "no-store"}
        try:
            if request.method == "POST":
                if not owner_local_only(request):
                    raise web.HTTPForbidden()
                data = await strict_json_object(request)
                if isinstance(data, web.Response):
                    return data
                key = await asyncio.to_thread(index.add, data)
                return web.json_response(
                    {"ok": True, "id": key}, status=201, headers=headers
                )
            rows = await asyncio.to_thread(
                index.page,
                request.query.get("task", "series"),
                int(request.query.get("before", 2**63 - 1)),
            )
            return web.json_response({"ok": True, "events": rows}, headers=headers)
        except ValueError:
            return web.json_response(
                {"ok": False, "error": "Invalid observation or evidence"},
                status=400,
                headers=headers,
            )

    app.router.add_get("/v1/observations", handle)
    app.router.add_post("/v1/observations", handle)
