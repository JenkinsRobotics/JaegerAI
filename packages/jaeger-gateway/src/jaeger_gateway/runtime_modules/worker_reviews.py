"""Durable, idempotent handoff from finished workers to the originating planner."""
from __future__ import annotations

from contextlib import contextmanager
import json
import logging
from pathlib import Path
import time
from typing import Any

from ..store import GatewayStore


def stop_children(rt, session, request):
    for aid, meta in rt._subagent_meta.copy().items():
        if meta.get("origin_session") == session and meta.get("spawn_request_id") == request:
            meta["parent_stopped"] = True
            rt.subagents.cancel(aid, reason="Parent request stopped")


def review_anchor(rt, sid):
    row = rt.store.get_session(sid)
    if not row or row.get("status") == "archived":
        return ""
    meta = row.get("metadata") or {}
    if meta.get("archived") or meta.get("restricted"):
        return ""
    workspace = row.get("workspace") or getattr(rt, "workspace", "")
    try:
        stat = Path(workspace).stat() if workspace else None
    except OSError:
        logging.getLogger(__name__).debug("Review workspace unavailable", exc_info=True)
        return ""
    return json.dumps([row["created_at"], str(workspace), stat.st_dev if stat else 0,
                       stat.st_ino if stat else 0, meta.get("model"), meta.get("model_effort"),
                       meta.get("worker_pair"), meta.get("bot_id")], sort_keys=True)


class ReviewJournal:
    def __init__(self, rt):
        self.rt = rt
        self.store: Any = getattr(rt, "store", None)
        self.enabled = isinstance(self.store, GatewayStore)

    @contextmanager
    def db(self):
        with self.store._lock, self.store._db.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS pending_worker_reviews (
                key TEXT PRIMARY KEY, session TEXT NOT NULL, parent TEXT NOT NULL,
                anchor TEXT NOT NULL, model TEXT NOT NULL, note TEXT NOT NULL,
                created REAL NOT NULL, admission TEXT DEFAULT '')""")
            if "depth" not in {row[1] for row in conn.execute("PRAGMA table_info(pending_worker_reviews)")}:
                conn.execute("ALTER TABLE pending_worker_reviews ADD COLUMN depth INTEGER NOT NULL DEFAULT 0")
            yield conn

    def add(self, sid, key, parent, model, note, *, depth=0, anchor=None):
        if not self.enabled:
            return
        with self.db() as db:
            db.execute("""INSERT OR IGNORE INTO pending_worker_reviews
                       (key,session,parent,anchor,model,note,created,depth) VALUES(?,?,?,?,?,?,?,?)""",
                       (key, sid, parent, review_anchor(self.rt, sid) if anchor is None else anchor,
                        model, note, time.time(), depth))

    def drop(self, keys):
        if self.enabled and keys:
            with self.db() as db:
                db.executemany("DELETE FROM pending_worker_reviews WHERE key=?", [(key,) for key in keys])

    def valid(self, row):
        from .restart_resume_service import MAX_RESTART_RESUME_AGE_S
        parent = self.store.get_request(row["parent"])
        meta = getattr(self.rt, "_subagent_meta", {}).get(row["key"].partition(":")[2], {})
        return (not meta.get("parent_stopped") and row["anchor"]
                and review_anchor(self.rt, row["session"]) == row["anchor"]
                and time.time() - row["created"] <= MAX_RESTART_RESUME_AGE_S
                and (not parent or parent["status"] not in ("interrupted", "cancelled"))
                and not (row["admission"] and self.store.get_request(row["admission"])))

    def pending(self):
        if not self.enabled:
            return []
        with self.db() as db:
            rows = list(db.execute("SELECT * FROM pending_worker_reviews ORDER BY created"))
        valid = [row for row in rows if self.valid(row)]
        self.drop([row["key"] for row in rows if row not in valid])
        return valid

    def group(self, batch):
        """Never mix planner destinations or lose healthy sibling reports with a stale one."""
        if not self.enabled or not any(key.startswith("subagent:") for key, _ in batch):
            return [batch]
        groups = {}
        stale = []
        with self.db() as db:
            for key, note in batch:
                model = ""
                if key.startswith("subagent:"):
                    row = db.execute("SELECT * FROM pending_worker_reviews WHERE key=?", (key,)).fetchone()
                    if not row or not self.valid(row):
                        stale.append(key)
                        continue
                    model = row["model"]
                groups.setdefault(model, []).append((key, note))
        self.drop(stale)
        return list(groups.values())

    def prepare(self, keys, rid):
        if not self.enabled or not keys:
            return {}
        with self.db() as db:
            rows = [db.execute("SELECT * FROM pending_worker_reviews WHERE key=?", (key,)).fetchone()
                    for key in keys]
            if not all(row and self.valid(row) for row in rows):
                return None
            db.executemany("UPDATE pending_worker_reviews SET admission=? WHERE key=?", [(rid, k) for k in keys])
        models = {row["model"] for row in rows}
        if len(models) != 1:
            return None
        model = models.pop()
        return {"client_controls": {"model": model}} if model else {}
