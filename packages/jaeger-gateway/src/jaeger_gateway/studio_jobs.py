"""Gateway-owned executions shared by extension_call and the native Work editor."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextvars import copy_context
from pathlib import Path
from uuid import uuid4

from jaeger_tools.registry import (
    bind_tool_execution_controls,
    current_tool_session,
    tool_checkpoint,
)

from .studio_schema import validate

_LOG = logging.getLogger(__name__)
_MEDIA = {".mp4", ".webm", ".wav", ".png", ".jpg", ".jpeg", ".webp"}
_ACTIVE = {"running", "stopping"}


def media(root, path):
    """No user-supplied paths, symlink traversal, active documents or arbitrary folders."""
    if not isinstance(path, str) or not path:
        return None
    candidate = Path(path)
    try:
        if (
            candidate.parent in {root / "creator-drafts", root / "generated-images"}
            and candidate.suffix.lower() in _MEDIA
            and candidate.resolve(strict=True) == candidate
            and candidate.is_file()
            and candidate.stat().st_nlink == 1
        ):
            return candidate
    except (ValueError, RuntimeError, OSError):
        _LOG.debug("Studio media candidate could not be validated")
    return None


class StudioJobs:
    def __init__(self, runtime):
        self.runtime = runtime
        self.root = Path(runtime._store.db_path).parent.resolve()
        self.lock = threading.RLock()
        self.active = {}
        self.notify = lambda: None
        self.revision = uuid4().hex
        with runtime._store._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS studio_jobs (id TEXT PRIMARY KEY, created INTEGER NOT NULL, record TEXT NOT NULL, media TEXT NOT NULL, worker INTEGER)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS studio_recent ON studio_jobs(created DESC)"
            )
            for key, raw, pid in db.execute(
                "SELECT id,record,worker FROM studio_jobs WHERE worker IS NOT NULL"
            ).fetchall():
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    job = json.loads(raw)
                    job.update(
                        status="interrupted",
                        message="Gateway stopped during this run. Review inputs before retrying.",
                    )
                    db.execute(
                        "UPDATE studio_jobs SET record=?, worker=NULL WHERE id=?",
                        (json.dumps(job), key),
                    )

    def changed(self):
        self.revision = uuid4().hex
        try:
            self.notify()
        except Exception:
            _LOG.exception("Studio notification failed")

    def snapshot(self, before=""):
        with self.runtime._lifecycle_lock:
            specs = [
                spec
                for loaded in self.runtime._loaded.values()
                for spec in loaded.context.studios.values()
            ]
            with self.lock, self.runtime._store._connect() as db:
                rows = (
                    db.execute(
                        "SELECT record FROM studio_jobs WHERE (created,id)<(SELECT created,id FROM studio_jobs WHERE id=?) ORDER BY created DESC,id DESC LIMIT 51",
                        (before,),
                    ).fetchall()
                    if before
                    else db.execute(
                        "SELECT record FROM studio_jobs ORDER BY created DESC,id DESC LIMIT 51"
                    ).fetchall()
                )
                jobs = {
                    job["id"]: job for job in (json.loads(row[0]) for row in rows[:50])
                }
                cursor = next(reversed(jobs)) if len(rows) > 50 else ""
                if not before:
                    jobs.update({key: dict(job) for key, job in self.active.items()})
                return dict(
                    studios=specs,
                    jobs=list(jobs.values()),
                    revision=self.revision,
                    older=cursor,
                )

    def file(self, key):
        with self.runtime._store._connect() as db:
            row = db.execute(
                "SELECT media FROM studio_jobs WHERE id=?", (key,)
            ).fetchone()
        return media(self.root, row[0]) if row else None

    def _record(self, job, path=None):
        with self.runtime._store._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO studio_jobs VALUES (?,?,?,?,?)",
                (
                    job["id"],
                    job["created"],
                    json.dumps(job),
                    str(path or ""),
                    os.getpid() if job["status"] in _ACTIVE else None,
                ),
            )
        self.changed()

    def _begin(self, ctx, spec, args, session, project):
        with self.runtime._lifecycle_lock, self.lock:
            current = self.runtime._loaded.get(ctx.plugin_id)
            if not current or current.context is not ctx:
                raise RuntimeError("The studio was disabled or reloaded.")
            if len(self.active) >= 8:
                raise RuntimeError("All studio workers are busy.")
            key = uuid4().hex
            if project:
                with self.runtime._store._connect() as db:
                    row = db.execute(
                        "SELECT record FROM studio_jobs WHERE id=?", (project,)
                    ).fetchone()
                if not row or (previous := json.loads(row[0]))["studio"] != spec["id"]:
                    raise ValueError("Unknown project.")
                if previous["project"] != project:
                    raise ValueError("Use the project ID, not a revision ID.")
                session = previous["session"]
                if any(job["project"] == project for job in self.active.values()):
                    raise RuntimeError("This project is already running.")
            inputs = {
                f["name"]: args[f["name"]] for f in spec["fields"] if f["name"] in args
            }
            name = next(
                (
                    v.strip()
                    for v in inputs.values()
                    if isinstance(v, str) and v.strip()
                ),
                spec["title"],
            )
            job = dict(
                id=key,
                project=project or key,
                studio=spec["id"],
                plugin=ctx.plugin_id,
                title=name[:64],
                label=spec["title"],
                session=session,
                inputs=inputs,
                created=time.time_ns() // 1000,
                status="running",
                message="Starting",
                file="",
                result="",
            )
            self._record(job)
            self.active[key] = job
            return job

    def prepare(self, body):
        if not isinstance(body, dict) or set(body) - {
            "studio",
            "session",
            "arguments",
            "project",
        }:
            raise ValueError("Expected a studio request.")
        studio, session, project = (
            body.get(k, "") for k in ("studio", "session", "project")
        )
        if not all(
            isinstance(x, str) and len(x) <= 256 for x in (studio, session, project)
        ):
            raise ValueError("Invalid studio request.")
        pid, _, tool = studio.partition("/")
        args = body.get("arguments", {})
        with self.runtime._lifecycle_lock:
            loaded = self.runtime._loaded.get(pid)
            if not loaded or tool not in loaded.context.studios:
                raise RuntimeError("Enable the studio in Settings → Plugins.")
            ctx = loaded.context
            spec = ctx.studios[tool]
            validate(spec, args)
            job = self._begin(ctx, spec, args, session, project)
            return job, ctx.tool_entries[tool].handler, args

    def invoke(self, ctx, tool, args):
        job = self._begin(
            ctx, ctx.studios[tool], args, current_tool_session() or "", ""
        )
        return self.execute(job, ctx.tool_entries[tool].handler, args)

    def cancel(self, key):
        with self.lock:
            job = self.active.get(key)
            if not job:
                return False
            job.update(status="stopping", message="Stopping at the next checkpoint")
            self.changed()
            return True

    def revoke(self, pid):
        with self.lock:
            for key, job in self.active.items():
                if job["plugin"] == pid:
                    self.cancel(key)
            self.changed()

    def execute(self, job, handler, args):
        parent = copy_context()

        class Stop:
            def is_set(self):
                try:
                    parent.run(tool_checkpoint)
                except InterruptedError:
                    return True
                return job["status"] == "stopping"

        stop = Stop()

        def heartbeat(message):
            parent.run(tool_checkpoint, message)
            with self.lock:
                if job["status"] == "running" and job["message"] != message:
                    job.update(message=str(message)[:180])
                    self.changed()

        path = None
        result = ""
        status = "failed"
        message = "Studio tool failed. Check its settings and retry."
        try:
            with bind_tool_execution_controls(cancel_event=stop, heartbeat=heartbeat):
                tool_checkpoint()
                output = handler(args)
            receipt = output if isinstance(output, dict) else {}
            if receipt.get("ok") is False:
                message = str(receipt.get("hint") or receipt.get("error") or message)[
                    :500
                ]
            else:
                path = media(self.root, receipt.get("path"))
                result = (
                    json.dumps(output, default=str, ensure_ascii=False, indent=2)[
                        :16384
                    ]
                    if not isinstance(output, str)
                    else output[:16384]
                )
                status, message = "completed", "Ready for review"
            return output
        except InterruptedError:
            status, message = "cancelled", "Cancelled"
            return {"ok": False, "error": "cancelled"}
        finally:
            with self.lock:
                if stop.is_set() and not path:
                    status, message, result = "cancelled", "Cancelled", ""
                job.update(
                    status=status,
                    message=message,
                    file=path.name if path else "",
                    result=result,
                )
                self.active.pop(job["id"], None)
                self._record(job, path)

    def background(self, *args):
        try:
            self.execute(*args)
        except Exception:
            _LOG.exception("Studio execution failed")
