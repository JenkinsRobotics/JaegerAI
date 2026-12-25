"""One chat store for Nexus and the phone. All lookups require an authenticated principal."""

import asyncio
import json
import time
import uuid

from aiohttp import ClientError, web


class Chats:
    def __init__(self, db, complete):
        self.db = db
        self.complete = complete
        self.busy = asyncio.Lock()
        db.execute("""CREATE TABLE IF NOT EXISTS standard_threads(
            id TEXT PRIMARY KEY, name TEXT NOT NULL REFERENCES members(name),
            title TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
            count INTEGER NOT NULL, history TEXT NOT NULL, legacy INTEGER DEFAULT NULL,
            UNIQUE(name, legacy))""")
        db.execute(
            "CREATE INDEX IF NOT EXISTS standard_by_user ON standard_threads(name, updated DESC)"
        )
        # Leave the old single-chat column intact for rollback. Import once per user.
        for name, raw in db.execute(
            "SELECT name, history FROM members WHERE history != '[]'"
        ):
            rows = json.loads(raw)
            now = time.time()
            for item in rows:
                item.setdefault("created_at", now)
            if rows:
                db.execute(
                    """INSERT INTO standard_threads VALUES(?,?,?,?,?,?,?,1)
                              ON CONFLICT(name,legacy) DO NOTHING""",
                    (
                        uuid.uuid4().hex,
                        name,
                        rows[0]["content"][:72],
                        now,
                        now,
                        len(rows),
                        json.dumps(rows),
                    ),
                )

    def threads(self, name):
        rows = self.db.execute(
            """SELECT id,title,updated,created,count FROM standard_threads
                                  WHERE name=? ORDER BY updated DESC""",
            (name,),
        )
        return [
            {"id": i, "title": t, "updated_at": u, "created_at": c, "count": n}
            for i, t, u, c, n in rows
        ]

    def new(self, name):
        if len(self.threads(name)) >= 1000:
            raise web.HTTPConflict(reason="Chat limit reached")
        key, now = uuid.uuid4().hex, time.time()
        self.db.execute(
            "INSERT INTO standard_threads VALUES(?,?,'New chat',?,?,0,'[]',NULL)",
            (key, name, now, now),
        )
        return key

    def history(self, name, key):
        if not isinstance(key, str):
            raise web.HTTPBadRequest()
        row = self.db.execute(
            "SELECT history FROM standard_threads WHERE name=? AND id=?", (name, key)
        ).fetchone()
        if not row:
            raise web.HTTPNotFound()
        return json.loads(row[0])

    async def send(self, name, key, message):
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise web.HTTPBadRequest()
        rows = self.history(name, key)
        if self.busy.locked():
            raise web.HTTPTooManyRequests()
        async with self.busy:
            account = self.db.execute(
                """SELECT CASE WHEN role='guest' THEN '' ELSE memory END, verifier, generation
                   FROM members WHERE name=? AND enabled=1""", (name,)
            ).fetchone()
            if not account:
                raise web.HTTPUnauthorized()
            turn = {"role": "user", "content": message.strip()}
            context = [{"role": r["role"], "content": r["content"]} for r in rows]
            started = time.time()
            try:
                answer = await self.complete(account[0], context, turn)
            except (
                ClientError,
                OSError,
                TimeoutError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
            ):
                raise web.HTTPServiceUnavailable() from None
            now = time.time()
            rows.extend(
                [
                    dict(**turn, created_at=started),
                    {"role": "assistant", "content": answer, "created_at": now},
                ]
            )
            rows = rows[-100:]
            changed = self.db.execute(
                """UPDATE standard_threads SET history=?,count=?,updated=?,
                title=CASE WHEN count=0 THEN ? ELSE title END WHERE name=? AND id=?
                AND EXISTS(SELECT 1 FROM members WHERE name=? AND verifier=? AND generation=? AND enabled=1)""",
                (
                    json.dumps(rows),
                    len(rows),
                    now,
                    message.strip()[:72],
                    name,
                    key,
                    name,
                    account[1],
                    account[2],
                ),
            )
            if not changed.rowcount:
                raise web.HTTPUnauthorized()
            return rows
