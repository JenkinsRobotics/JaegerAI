"""Hermes-compatible Kanban plugin routes (`/api/plugins/kanban/*`) and `/dashboard-plugins/*`.

Persists boards, tasks, comments, attachments, links, workflow, and orchestration
settings atomically under `<state_dir>/kanban_boards.json`. Every route requires
authenticated access via `require_auth`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from aiohttp import WSMsgType, web

logger = logging.getLogger(__name__)


class _KanbanStore:
    """Thread-safe atomic JSON-backed multi-board Kanban store."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._data = self._load()

    def _default(self) -> dict[str, Any]:
        return {
            "active_board": "default",
            "boards": {
                "default": {
                    "slug": "default",
                    "name": "Jaeger Work Board",
                    "columns": ["backlog", "ready", "in_progress", "review", "done"],
                    "tasks": {},
                    "links": [],
                    "attachments": {},
                    "created_at": time.time(),
                }
            },
            "workflow": {"auto_dispatch": False, "max_concurrent_workers": 2},
            "orchestration": {"mode": "supervised", "default_model": ""},
            "profiles": {"jaeger": {"name": "jaeger", "role": "Primary Agent", "description": "Default Jaeger dispatcher"}},
            "runs": {},
        }

    def _load(self) -> dict[str, Any]:
        if self._path is None or not self._path.is_file():
            return self._default()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("boards"), dict):
                return raw
        except (OSError, ValueError):
            logger.debug("Could not read kanban store %s; initializing defaults", self._path, exc_info=True)
        return self._default()

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self._path.parent, delete=False, mode="w", encoding="utf-8") as fp:
            json.dump(self._data, fp, indent=2)
            fp.write("\n")
            tmp = fp.name
        os.replace(tmp, self._path)

    def board(self, slug: str | None = None) -> dict[str, Any]:
        key = slug or str(self._data.get("active_board") or "default")
        boards = self._data.setdefault("boards", {})
        if key not in boards:
            key = next(iter(boards), "default")
            if key not in boards:
                boards[key] = self._default()["boards"]["default"]
        return boards[key]

    def _task_board(self, *, create_if_missing: bool = False) -> Any | None:
        if self._path is None:
            return None
        tb_db = self._path.parent / "task_board.sqlite3"
        if not create_if_missing and not tb_db.is_file():
            return None
        try:
            from jaeger_orchestration import TaskBoard

            return TaskBoard(self._path.parent)
        except Exception:  # noqa: BLE001
            logger.debug("TaskBoard unavailable in _KanbanStore", exc_info=True)
            return None

    @staticmethod
    def _tb_to_kanban_task(it: Any) -> dict[str, Any]:
        state_to_col = {
            "waiting": "backlog",
            "ready": "ready",
            "working": "in_progress",
            "needs_person": "review",
            "for_review": "review",
            "done": "done",
            "failed": "backlog",
            "cancelled": "backlog",
        }
        prio_map = {1: "high", 2: "medium", 3: "low"}
        return {
            "id": it.item_id,
            "title": it.title,
            "description": it.brief,
            "status": state_to_col.get(it.state, "backlog"),
            "state": it.state,
            "human_status": it.human_status(),
            "priority": prio_map.get(it.priority, "medium"),
            "assignee": it.holder or it.for_bot or "jaeger",
            "for_bot": it.for_bot,
            "holder": it.holder,
            "goal_id": it.goal_id,
            "result": it.result,
            "tags": [f"{k}:{v}" for k, v in (it.labels or {}).items()],
            "comments": [],
            "log": [{"ts": it.created_at, "event": it.state}],
            "home_channels": [],
            "estimate": None,
            "created_at": it.created_at,
            "updated_at": it.updated_at,
        }

    def snapshot(self, slug: str | None = None) -> dict[str, Any]:
        with self._lock:
            b = self.board(slug)
            tasks = list(b.get("tasks", {}).values())
            board_slug = str(b.get("slug") or slug or "default")
            tb = self._task_board()
            if tb is not None:
                seen_ids = {str(t.get("id") or "") for t in tasks}
                seen_titles = {str(t.get("title") or "").strip().lower() for t in tasks}
                for it in tb.list_items(limit=120):
                    if it.item_id in seen_ids or it.state == "cancelled":
                        continue
                    item_board = str((it.labels or {}).get("board") or "").strip()
                    if board_slug != "default" and item_board != board_slug and str(it.goal_id or "") != board_slug:
                        continue
                    tasks.append(self._tb_to_kanban_task(it))
                    seen_ids.add(it.item_id)
                    seen_titles.add(it.title.strip().lower())
                if board_slug == "default":
                    try:
                        from jaeger_orchestration import KanbanBoard

                        for c in KanbanBoard(self._path.parent / "task_board.sqlite3").list_cards(limit=80):
                            if c.card_id not in seen_ids and c.title.strip().lower() not in seen_titles:
                                tasks.append({"id": c.card_id, "title": c.title, "description": c.notes, "status": "done" if c.column == "done" else "backlog", "priority": {1: "high", 2: "medium"}.get(c.priority, "low"), "assignee": "jaeger", "tags": list(c.tags), "comments": [], "log": [], "home_channels": [], "estimate": None, "created_at": c.created_at, "updated_at": c.updated_at})
                    except Exception:  # noqa: BLE001
                        logger.debug("Legacy KanbanBoard projection skipped", exc_info=True)
            return {
                "ok": True,
                "active_board": self._data.get("active_board", "default"),
                "board": {**b, "tasks": tasks},
                "boards": [{"slug": k, "name": v.get("name", k)} for k, v in self._data.get("boards", {}).items()],
            }

    def create_task(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            board_slug = str(body.get("board") or "") or self._data.get("active_board", "default")
            b = self.board(board_slug)
            title = str(body.get("title") or "Untitled task").strip()
            description = str(body.get("description") or "")
            status = str(body.get("status") or body.get("column") or "backlog")
            priority = str(body.get("priority") or "medium")
            assignee = str(body.get("assignee") or "jaeger")
            tags = list(body.get("tags") or [])
            explicit_id = str(body.get("id") or "").strip()
            tb = self._task_board(create_if_missing=True) if not explicit_id else None
            if tb is not None:
                try:
                    prio_map = {"high": 1, "urgent": 1, "1": 1, "medium": 2, "2": 2, "low": 3, "3": 3}
                    labels: dict[str, str] = {}
                    if board_slug and board_slug != "default":
                        labels["board"] = board_slug
                    if tags:
                        labels["tags"] = ",".join(str(t) for t in tags)
                    item = tb.add_item(
                        title=title,
                        brief=description or title,
                        for_bot=assignee,
                        priority=prio_map.get(priority.lower(), 2),
                        labels=labels,
                    )
                    out = self._tb_to_kanban_task(item)
                    out["status"] = status
                    return out
                except Exception:  # noqa: BLE001
                    logger.debug("TaskBoard add_item failed; falling back to local kanban JSON", exc_info=True)
            tid = explicit_id or f"task_{uuid.uuid4().hex[:10]}"
            now = time.time()
            task = {
                "id": tid,
                "title": title,
                "description": description,
                "status": status,
                "priority": priority,
                "assignee": assignee,
                "tags": tags,
                "comments": [],
                "log": [{"ts": now, "event": "created"}],
                "home_channels": [],
                "estimate": body.get("estimate"),
                "created_at": now,
                "updated_at": now,
            }
            b.setdefault("tasks", {})[tid] = task
            self._save()
            return dict(task)

    def get_task(self, tid: str) -> dict[str, Any] | None:
        if tid.startswith("tb_"):
            tb = self._task_board()
            if tb is not None:
                it = tb.get(tid)
                if it is not None:
                    out = self._tb_to_kanban_task(it)
                    out["comments"] = tb.list_comments(tid, limit=50)
                    return out
        with self._lock:
            for b in self._data.get("boards", {}).values():
                if tid in b.get("tasks", {}):
                    return dict(b["tasks"][tid])
            return None

    def _update_task_board_item(self, tb: Any, tid: str, patch: Mapping[str, Any]) -> dict[str, Any] | None:
        prio_to_int = {"high": 1, "urgent": 1, "1": 1, "medium": 2, "2": 2, "low": 3, "3": 3}
        raw_prio = patch.get("priority")
        prio_int = prio_to_int.get(str(raw_prio).strip().lower()) if raw_prio is not None else None
        new_bot = str(patch["for_bot"] if "for_bot" in patch else patch["assignee"]) if ("for_bot" in patch or "assignee" in patch) else None
        if new_bot == "jaeger":
            new_bot = ""
        if any(x is not None for x in (new_bot, prio_int)) or "title" in patch or "description" in patch or "spec" in patch:
            tb.reassign_item(
                tid,
                for_bot=new_bot,
                priority=prio_int,
                title=str(patch["title"]) if "title" in patch else None,
                brief=str(patch["description"] if "description" in patch else patch["spec"]) if ("description" in patch or "spec" in patch) else None,
            )
        if "status" in patch:
            st = str(patch["status"] or "").strip().lower()
            cur = tb.get(tid)
            if st == "done" and cur is not None and cur.state != "done":
                tb.move(tid, "done", actor_kind="owner", text="Marked done on Kanban")
            elif st in ("ready", "in_progress") and cur is not None and cur.state in ("failed", "cancelled", "done"):
                tb.move(tid, "reopen", actor_kind="owner")
            elif st == "ready" and cur is not None and cur.state == "working":
                tb.move(tid, "release", actor_kind="dispatcher")
            elif st == "backlog" and cur is not None and cur.state not in ("cancelled", "done"):
                tb.move(tid, "cancel", actor_kind="owner", text="Moved to backlog")
        updated_it = tb.get(tid)
        return self._tb_to_kanban_task(updated_it) if updated_it is not None else None

    def update_task(self, tid: str, patch: Mapping[str, Any]) -> dict[str, Any] | None:
        if tid.startswith("tb_"):
            tb = self._task_board()
            if tb is not None and tb.get(tid) is not None:
                return self._update_task_board_item(tb, tid, patch)
        with self._lock:
            for b in self._data.get("boards", {}).values():
                tasks = b.get("tasks", {})
                if tid in tasks:
                    t = tasks[tid]
                    for field in ("title", "description", "status", "priority", "assignee", "tags", "estimate", "spec"):
                        if field in patch:
                            t[field] = patch[field]
                    t["updated_at"] = time.time()
                    t.setdefault("log", []).append({"ts": t["updated_at"], "event": "updated", "fields": sorted(patch.keys())})
                    self._save()
                    return dict(t)
            return None

    def delete_task(self, tid: str) -> bool:
        if tid.startswith("tb_"):
            tb = self._task_board()
            if tb is not None and tb.get(tid) is not None:
                try:
                    tb.move(tid, "cancel", actor_kind="owner", text="Removed from Kanban")
                except Exception:  # noqa: BLE001
                    logger.debug("TaskBoard cancel skipped for deleted Kanban task %s", tid, exc_info=True)
                return True
        with self._lock:
            for b in self._data.get("boards", {}).values():
                if tid in b.get("tasks", {}):
                    del b["tasks"][tid]
                    self._save()
                    return True
            return False


async def _json_body(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        raw = await request.json()
        return raw if isinstance(raw, dict) else {}
    except ValueError:
        logger.debug("Invalid JSON body on Kanban route", exc_info=True)
        return {}


def _ok(payload: dict[str, Any], status: int = 200) -> web.Response:
    return web.json_response(payload, status=status, headers={"Cache-Control": "no-store"})


def _register_kanban_board_and_task_routes(
    app: web.Application,
    ks: _KanbanStore,
    require_auth: Callable[[web.Request], Awaitable[Any]],
) -> None:
    """Register board, task, comment, attachment, and link CRUD routes."""

    async def get_board(req: web.Request) -> web.Response:
        await require_auth(req)
        return _ok(ks.snapshot(req.query.get("slug") or None))

    async def create_board(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        slug = str(body.get("slug") or body.get("name") or f"board_{uuid.uuid4().hex[:6]}").strip().lower().replace(" ", "-")
        with ks._lock:
            ks._data.setdefault("boards", {})[slug] = {
                "slug": slug, "name": str(body.get("name") or slug),
                "columns": list(body.get("columns") or ["backlog", "ready", "in_progress", "review", "done"]),
                "tasks": {}, "links": [], "attachments": {}, "created_at": time.time(),
            }
            ks._save()
        return _ok({"ok": True, "slug": slug, "board": ks.board(slug)}, status=201)

    async def patch_board(req: web.Request) -> web.Response:
        await require_auth(req)
        slug = req.match_info["slug"]
        body = await _json_body(req)
        with ks._lock:
            b = ks._data.get("boards", {}).get(slug)
            if not b:
                return _ok({"ok": False, "error": "Board not found"}, status=404)
            if "name" in body:
                b["name"] = str(body["name"])
            if isinstance(body.get("columns"), list):
                b["columns"] = [str(c) for c in body["columns"]]
            ks._save()
            return _ok({"ok": True, "board": b})

    async def delete_board(req: web.Request) -> web.Response:
        await require_auth(req)
        slug = req.match_info["slug"]
        if slug == "default":
            return _ok({"ok": False, "error": "Cannot delete default board"}, status=400)
        with ks._lock:
            removed = ks._data.get("boards", {}).pop(slug, None) is not None
            if removed:
                if ks._data.get("active_board") == slug:
                    ks._data["active_board"] = "default"
                ks._save()
            return _ok({"ok": removed, "slug": slug}, status=200 if removed else 404)

    async def switch_board(req: web.Request) -> web.Response:
        await require_auth(req)
        slug = req.match_info["slug"]
        with ks._lock:
            if slug not in ks._data.get("boards", {}):
                return _ok({"ok": False, "error": "Board not found"}, status=404)
            ks._data["active_board"] = slug
            ks._save()
        return _ok(ks.snapshot(slug))

    async def export_board(req: web.Request) -> web.Response:
        await require_auth(req)
        return _ok({"ok": True, "export": ks.snapshot(req.match_info["slug"])})

    async def import_board(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        src = body.get("board") if isinstance(body.get("board"), Mapping) else (
            body.get("export", {}).get("board")
            if isinstance(body.get("export"), Mapping) and isinstance(body["export"].get("board"), Mapping)
            else body
        )
        slug = str(body.get("slug") or src.get("slug") or f"imported_{uuid.uuid4().hex[:6]}").strip()
        raw_tasks = src.get("tasks")
        tasks_map: dict[str, Any] = {}
        if isinstance(raw_tasks, Mapping):
            tasks_map = dict(raw_tasks)
        elif isinstance(raw_tasks, list):
            for idx, item in enumerate(raw_tasks):
                if isinstance(item, Mapping):
                    tid = str(item.get("id") or f"task_{idx}_{uuid.uuid4().hex[:6]}")
                    tasks_map[tid] = {**dict(item), "id": tid}
        with ks._lock:
            ks._data.setdefault("boards", {})[slug] = {
                "slug": slug, "name": str(body.get("name") or src.get("name") or slug),
                "columns": list(src.get("columns") or ["backlog", "ready", "in_progress", "review", "done"]),
                "tasks": tasks_map, "links": list(src.get("links") or []),
                "attachments": {}, "created_at": time.time(),
            }
            ks._save()
        return _ok({"ok": True, "slug": slug})

    def _poke_rt(req: web.Request) -> Any | None:
        from .phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

        rt = req.app.get(PHONE_RUNTIME_KEY)
        if rt is not None and getattr(rt, "board_dispatcher", None) is not None:
            try:
                rt.board_dispatcher.poke()
            except Exception:  # noqa: BLE001
                logger.debug("TaskBoardDispatcher poke skipped on Kanban mutation", exc_info=True)
        return rt

    async def post_task(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        from .phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

        rt = req.app.get(PHONE_RUNTIME_KEY)
        if rt is not None and hasattr(rt, "task_board") and (
            body.get("sync_task_board")
            or body.get("for_bot")
            or (body.get("assignee") and str(body.get("assignee")) not in ("", "jaeger"))
            or str(body.get("status") or "").lower() == "ready"
        ):
            prio_to_int = {"high": 1, "urgent": 1, "1": 1, "medium": 2, "2": 2, "low": 3, "3": 3}
            p_int = prio_to_int.get(str(body.get("priority") or "medium").lower(), 2)
            raw_bot = str(body.get("for_bot") or body.get("assignee") or "").strip()
            if raw_bot == "jaeger":
                raw_bot = ""
            spec: dict[str, Any] = {
                "title": str(body.get("title") or "Untitled task").strip()[:140],
                "brief": str(body.get("description") or body.get("brief") or body.get("title") or "").strip()[:3000],
                "for_bot": raw_bot,
                "priority": p_int,
            }
            if body.get("goal_id"):
                spec["goal_id"] = str(body["goal_id"])
            if isinstance(body.get("needs"), list):
                spec["needs"] = body["needs"]
            if isinstance(body.get("completion"), Mapping):
                spec["completion"] = dict(body["completion"])
            created = rt.task_board.add_batch([spec], created_by="owner")
            _poke_rt(req)
            return _ok({"ok": True, "task": ks._tb_to_kanban_task(created[0])}, status=201)
        return _ok({"ok": True, "task": ks.create_task(body)}, status=201)

    async def get_task(req: web.Request) -> web.Response:
        await require_auth(req)
        t = ks.get_task(req.match_info["task_id"])
        return _ok({"ok": True, "task": t}) if t else _ok({"ok": False, "error": "Task not found"}, status=404)

    async def patch_task(req: web.Request) -> web.Response:
        await require_auth(req)
        try:
            t = ks.update_task(req.match_info["task_id"], await _json_body(req))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Kanban patch_task rejected for %s: %s", req.match_info["task_id"], exc, exc_info=True)
            code = str(getattr(exc, "code", "board_transition_error") or "board_transition_error")
            status = int(getattr(exc, "status", 409) or 409)
            return _ok({"ok": False, "error": str(exc), "code": code}, status=status)
        if t:
            _poke_rt(req)
        return _ok({"ok": True, "task": t}) if t else _ok({"ok": False, "error": "Task not found"}, status=404)

    async def delete_task(req: web.Request) -> web.Response:
        await require_auth(req)
        ok = ks.delete_task(req.match_info["task_id"])
        if ok:
            _poke_rt(req)
        return _ok({"ok": ok}, status=200 if ok else 404)

    async def post_comment(req: web.Request) -> web.Response:
        await require_auth(req)
        tid = req.match_info["task_id"]
        body = await _json_body(req)
        if tid.startswith("tb_"):
            tb = ks._task_board()
            if tb is not None and tb.get(tid) is not None:
                cmt = tb.add_comment(
                    tid,
                    str(body.get("body") or body.get("text") or ""),
                    author=str(body.get("author") or "owner"),
                )
                return _ok({"ok": True, "comment": cmt}, status=201)
        with ks._lock:
            for b in ks._data.get("boards", {}).values():
                if tid in b.get("tasks", {}):
                    c = {"id": f"cmt_{uuid.uuid4().hex[:8]}", "body": str(body.get("body") or body.get("text") or ""), "author": str(body.get("author") or "owner"), "ts": time.time()}
                    b["tasks"][tid].setdefault("comments", []).append(c)
                    ks._save()
                    return _ok({"ok": True, "comment": c}, status=201)
        return _ok({"ok": False, "error": "Task not found"}, status=404)

    app.router.add_get("/api/plugins/kanban/board", get_board)
    app.router.add_post("/api/plugins/kanban/boards", create_board)
    app.router.add_patch("/api/plugins/kanban/boards/{slug}", patch_board)
    app.router.add_delete("/api/plugins/kanban/boards/{slug}", delete_board)
    app.router.add_post("/api/plugins/kanban/boards/{slug}/export", export_board)
    app.router.add_post("/api/plugins/kanban/boards/import", import_board)
    app.router.add_post("/api/plugins/kanban/boards/{slug}/switch", switch_board)
    app.router.add_post("/api/plugins/kanban/tasks", post_task)
    app.router.add_get("/api/plugins/kanban/tasks/{task_id}", get_task)
    app.router.add_patch("/api/plugins/kanban/tasks/{task_id}", patch_task)
    app.router.add_delete("/api/plugins/kanban/tasks/{task_id}", delete_task)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/comments", post_comment)
    _register_kanban_attachment_and_link_routes(app, ks, require_auth)


def _register_kanban_attachment_and_link_routes(
    app: web.Application,
    ks: _KanbanStore,
    require_auth: Callable[[web.Request], Awaitable[Any]],
) -> None:
    async def list_boards(req: web.Request) -> web.Response:
        await require_auth(req)
        with ks._lock:
            boards = [
                {
                    "slug": str(b.get("slug") or slug),
                    "name": str(b.get("name") or slug),
                    "task_count": len(b.get("tasks") or {}),
                    "columns": list(b.get("columns") or []),
                }
                for slug, b in (ks._data.get("boards") or {}).items()
                if isinstance(b, dict)
            ]
            current = str(ks._data.get("active_board") or (boards[0]["slug"] if boards else "default"))
            return _ok({"boards": boards, "current": current})

    async def task_attachments(req: web.Request) -> web.Response:
        await require_auth(req)
        tid = req.match_info["task_id"]
        if req.method == "GET":
            with ks._lock:
                atts = ks.board().setdefault("attachments", {})
                return _ok({"ok": True, "attachments": [a for a in atts.values() if a.get("task_id") == tid]})
        body = await _json_body(req)
        with ks._lock:
            atts = ks.board().setdefault("attachments", {})
            aid = f"att_{uuid.uuid4().hex[:8]}"
            rec = {"id": aid, "task_id": tid, "name": str(body.get("name") or "attachment"), "mime": str(body.get("mime") or "text/plain"), "ts": time.time()}
            atts[aid] = rec
            ks._save()
            return _ok({"ok": True, "attachment": rec}, status=201)

    async def attachment_item(req: web.Request) -> web.Response:
        await require_auth(req)
        aid = req.match_info["attachment_id"]
        with ks._lock:
            atts = ks.board().setdefault("attachments", {})
            if req.method == "DELETE":
                removed = atts.pop(aid, None) is not None
                if removed:
                    ks._save()
                return _ok({"ok": removed}, status=200 if removed else 404)
            rec = atts.get(aid)
            return _ok({"ok": True, "attachment": rec}) if rec else _ok({"ok": False, "error": "Not found"}, status=404)

    async def links_handler(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        with ks._lock:
            links = ks.board().setdefault("links", [])
            if req.method == "POST":
                lnk = {"from": str(body.get("from") or ""), "to": str(body.get("to") or ""), "kind": str(body.get("kind") or "blocks")}
                links.append(lnk)
                ks._save()
                return _ok({"ok": True, "link": lnk}, status=201)
            links[:] = [l for l in links if not (l.get("from") == body.get("from") and l.get("to") == body.get("to"))]
            ks._save()
            return _ok({"ok": True})

    app.router.add_get("/api/plugins/kanban/boards", list_boards)
    app.router.add_get("/api/plugins/kanban/tasks/{task_id}/attachments", task_attachments)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/attachments", task_attachments)
    app.router.add_get("/api/plugins/kanban/attachments/{attachment_id}", attachment_item)
    app.router.add_delete("/api/plugins/kanban/attachments/{attachment_id}", attachment_item)
    app.router.add_post("/api/plugins/kanban/links", links_handler)
    app.router.add_delete("/api/plugins/kanban/links", links_handler)


def _register_kanban_ops_routes(
    app: web.Application,
    ks: _KanbanStore,
    require_auth: Callable[[web.Request], Awaitable[Any]],
    models_provider: Callable[[], dict[str, Any]] | None = None,
    plugins_dir: Path | None = None,
) -> None:
    """Register Kanban workflow, orchestration, dispatch, runs, profiles, WS, and plugin asset routes."""

    async def bulk_tasks(req: web.Request) -> web.Response:
        await require_auth(req)
        body = await _json_body(req)
        ids = [str(x) for x in (body.get("task_ids") or body.get("ids") or [])]
        patch = body.get("patch") if isinstance(body.get("patch"), Mapping) else {k: v for k, v in body.items() if k in ("status", "assignee", "priority")}
        updated = [t for tid in ids if (t := ks.update_task(tid, patch)) is not None]
        return _ok({"ok": True, "updated": len(updated), "tasks": updated})

    async def task_action(req: web.Request) -> web.Response:
        await require_auth(req)
        tid = req.match_info["task_id"]
        body = await _json_body(req)
        action = req.path.rsplit("/", 1)[-1]
        if action == "log":
            t = ks.get_task(tid)
            return _ok({"ok": True, "log": t.get("log", [])}) if t else _ok({"ok": False, "error": "Task not found"}, status=404)
        patch: dict[str, Any] = {}
        if action == "reclaim":
            patch["status"] = "ready"
        elif action == "reassign":
            patch["assignee"] = str(body.get("assignee") or "jaeger")
        elif action == "specify":
            patch["spec"] = str(body.get("spec") or body.get("description") or "")
        elif action == "estimate":
            patch["estimate"] = body.get("estimate") or {"points": 2}
        elif action == "decompose":
            subtasks = [ks.create_task({"title": f"Subtask for {tid}", "status": "backlog"})]
            return _ok({"ok": True, "task_id": tid, "subtasks": subtasks})
        t = ks.update_task(tid, patch)
        if t:
            from .phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

            rt = req.app.get(PHONE_RUNTIME_KEY)
            if rt is not None and getattr(rt, "board_dispatcher", None) is not None:
                rt.board_dispatcher.poke()
        return _ok({"ok": True, "task": t}) if t else _ok({"ok": False, "error": "Task not found"}, status=404)

    async def home_subscribe(req: web.Request) -> web.Response:
        await require_auth(req)
        tid, plat = req.match_info["task_id"], req.match_info["platform"]
        with ks._lock:
            for b in ks._data.get("boards", {}).values():
                if tid in b.get("tasks", {}):
                    chans = b["tasks"][tid].setdefault("home_channels", [])
                    if req.method == "POST" and plat not in chans:
                        chans.append(plat)
                    elif req.method == "DELETE" and plat in chans:
                        chans.remove(plat)
                    ks._save()
                    return _ok({"ok": True, "task_id": tid, "home_channels": chans})
        return _ok({"ok": False, "error": "Task not found"}, status=404)

    async def simple_meta(req: web.Request) -> web.Response:
        await require_auth(req)
        from .phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

        rt = req.app.get(PHONE_RUNTIME_KEY)
        tail = req.path.removeprefix("/api/plugins/kanban/")
        if tail == "stats":
            tasks = list(ks.snapshot()["board"].get("tasks") or [])
            by_status: dict[str, int] = {}
            for t in tasks:
                s = str(t.get("status") or "backlog")
                by_status[s] = by_status.get(s, 0) + 1
            return _ok({"ok": True, "total": len(tasks), "by_status": by_status})
        if tail in ("assignees", "profiles"):
            profs = dict(ks._data.get("profiles", {}))
            if rt is not None:
                from ...runtime_modules.assignment_coordinator import list_dispatchable_specialists

                for b in list_dispatchable_specialists(rt):
                    profs.setdefault(b.bot_id, {"name": b.bot_id, "display_name": b.name, "role": b.specialty, "description": b.specialty})
            key = "assignees" if tail == "assignees" else "profiles"
            return _ok({"ok": True, key: list(profs.values())})
        if tail == "diagnostics":
            return _ok({"ok": True, "healthy": True, "boards": len(ks._data.get("boards", {}))})
        if tail == "workers/active":
            workers = rt.subagents.list_agents(include_completed=False, limit=24) if rt is not None and hasattr(rt, "subagents") else []
            return _ok({"ok": True, "workers": workers})
        if tail == "config":
            return _ok({"ok": True, "config": {"active_board": ks._data.get("active_board", "default"), "workflow": ks._data.get("workflow", {})}})
        if tail == "home-channels":
            return _ok({"ok": True, "channels": ["web", "ios"]})
        if tail == "workflow":
            return _ok({"ok": True, "workflow": ks._data.get("workflow", {})})
        if tail == "orchestration":
            if req.method == "PUT":
                body = await _json_body(req)
                with ks._lock:
                    ks._data.setdefault("orchestration", {}).update(body)
                    ks._save()
            return _ok({"ok": True, "orchestration": ks._data.get("orchestration", {})})
        if tail == "model-options":
            data = await asyncio.to_thread(models_provider) if models_provider else {}
            return _ok({"ok": True, "models": list(data.get("models") or []) if isinstance(data, Mapping) else []})
        if tail == "projects":
            return _ok({"ok": True, "projects": [{"id": "default", "name": "Workspace"}]})
        if tail == "estimate":
            return _ok({"ok": True, "estimate": {"points": 2, "confidence": "medium"}})
        if tail == "dispatch":
            body = await _json_body(req)
            rid = f"run_{uuid.uuid4().hex[:8]}"
            tid = str(body.get("task_id") or "").strip()
            with ks._lock:
                ks._data.setdefault("runs", {})[rid] = {"run_id": rid, "task_id": tid or None, "status": "queued", "ts": time.time()}
                ks._save()
            if rt is not None and getattr(rt, "board_dispatcher", None) is not None:
                if tid and not tid.startswith("tb_"):
                    stored = ks.get_task(tid)
                    if stored is not None:
                        raw_bot = str(body.get("for_bot") or stored.get("assignee") or "").strip()
                        if raw_bot == "jaeger":
                            raw_bot = ""
                        created = rt.task_board.add_batch([{
                            "title": str(stored.get("title") or tid)[:140],
                            "brief": str(stored.get("description") or stored.get("title") or "")[:3000],
                            "for_bot": raw_bot,
                            "priority": 1 if str(stored.get("priority")) == "high" else 2,
                        }], created_by="owner")
                        tid = created[0].item_id
                rt.board_dispatcher.poke()
            return _ok({"ok": True, "run_id": rid, "task_id": tid or body.get("task_id"), "status": "queued"})
        return _ok({"ok": True})

    async def runs_handler(req: web.Request) -> web.Response:
        await require_auth(req)
        rid = req.match_info["run_id"]
        with ks._lock:
            run = ks._data.get("runs", {}).get(rid)
            if not run:
                return _ok({"ok": False, "error": "Run not found"}, status=404)
            if req.path.endswith("/terminate"):
                run["status"] = "terminated"
                ks._save()
            return _ok({"ok": True, "run": run})

    async def profile_handler(req: web.Request) -> web.Response:
        await require_auth(req)
        name = req.match_info["profile_name"]
        body = await _json_body(req)
        with ks._lock:
            prof = ks._data.setdefault("profiles", {}).setdefault(name, {"name": name, "role": "Specialist", "description": ""})
            if req.path.endswith("/describe-auto"):
                prof["description"] = prof.get("description") or f"Jaeger profile {name}"
            else:
                prof.update({k: str(v) for k, v in body.items() if k in ("role", "description")})
            ks._save()
            return _ok({"ok": True, "profile": prof})

    async def kanban_events_ws(req: web.Request) -> web.WebSocketResponse:
        await require_auth(req)
        ws = web.WebSocketResponse(heartbeat=30.0)
        await ws.prepare(req)
        await ws.send_json({"type": "kanban.snapshot", **ks.snapshot()})
        async for msg in ws:
            if msg.type == WSMsgType.TEXT and msg.data.strip() == "ping":
                await ws.send_str("pong")
        return ws

    async def dashboard_plugin_asset(req: web.Request) -> web.Response:
        await require_auth(req)
        plugin_name = str(req.match_info.get("plugin_name") or "").strip()
        rel_path = str(req.match_info.get("file_path") or "").strip().lstrip("/")
        if (
            plugins_dir is None
            or not plugin_name
            or "/" in plugin_name
            or "\\" in plugin_name
            or plugin_name.startswith(".")
            or not rel_path
        ):
            return _ok({"ok": False, "error": "Dashboard plugin asset not found"}, status=404)
        base = (plugins_dir / plugin_name).resolve()
        plugins_root = plugins_dir.resolve()
        target = (base / rel_path).resolve()
        if plugins_root not in base.parents or (target != base and base not in target.parents):
            return _ok({"ok": False, "error": "Invalid plugin asset path"}, status=403)
        if not target.is_file():
            return _ok({"ok": False, "error": "Dashboard plugin asset not installed"}, status=404)
        import mimetypes
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        data = await asyncio.to_thread(target.read_bytes)
        return web.Response(body=data, content_type=ctype, headers={"Cache-Control": "no-store"})

    app.router.add_post("/api/plugins/kanban/tasks/bulk", bulk_tasks)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/reclaim", task_action)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/specify", task_action)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/reassign", task_action)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/estimate", task_action)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/decompose", task_action)
    app.router.add_get("/api/plugins/kanban/tasks/{task_id}/log", task_action)
    app.router.add_post("/api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}", home_subscribe)
    app.router.add_delete("/api/plugins/kanban/tasks/{task_id}/home-subscribe/{platform}", home_subscribe)
    app.router.add_get("/api/plugins/kanban/diagnostics", simple_meta)
    app.router.add_get("/api/plugins/kanban/workers/active", simple_meta)
    app.router.add_get("/api/plugins/kanban/config", simple_meta)
    app.router.add_get("/api/plugins/kanban/home-channels", simple_meta)
    app.router.add_get("/api/plugins/kanban/stats", simple_meta)
    app.router.add_get("/api/plugins/kanban/assignees", simple_meta)
    app.router.add_get("/api/plugins/kanban/model-options", simple_meta)
    app.router.add_get("/api/plugins/kanban/projects", simple_meta)
    app.router.add_get("/api/plugins/kanban/profiles", simple_meta)
    app.router.add_get("/api/plugins/kanban/workflow", simple_meta)
    app.router.add_get("/api/plugins/kanban/orchestration", simple_meta)
    app.router.add_put("/api/plugins/kanban/orchestration", simple_meta)
    app.router.add_post("/api/plugins/kanban/estimate", simple_meta)
    app.router.add_post("/api/plugins/kanban/dispatch", simple_meta)
    app.router.add_get("/api/plugins/kanban/runs/{run_id}", runs_handler)
    app.router.add_get("/api/plugins/kanban/runs/{run_id}/inspect", runs_handler)
    app.router.add_post("/api/plugins/kanban/runs/{run_id}/terminate", runs_handler)
    app.router.add_patch("/api/plugins/kanban/profiles/{profile_name}", profile_handler)
    app.router.add_post("/api/plugins/kanban/profiles/{profile_name}/describe-auto", profile_handler)
    app.router.add_get("/api/plugins/kanban/events", kanban_events_ws)
    app.router.add_get("/dashboard-plugins/@{profile}/{plugin_name}/{file_path:.*}", dashboard_plugin_asset)
    app.router.add_get("/dashboard-plugins/{plugin_name}/{file_path:.*}", dashboard_plugin_asset)


def register_phone_kanban_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Awaitable[Any]],
    state_dir: Path | None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    plugins_dir: Path | None = None,
) -> None:
    """Register all 46 `/api/plugins/kanban/*` routes + `/dashboard-plugins/*` safely."""
    ks = _KanbanStore((state_dir / "kanban_boards.json") if state_dir is not None else None)
    _register_kanban_board_and_task_routes(app, ks, require_auth)
    resolved_plugins = plugins_dir if plugins_dir is not None else ((state_dir / "plugins") if state_dir is not None else None)
    _register_kanban_ops_routes(app, ks, require_auth, models_provider, plugins_dir=resolved_plugins)
