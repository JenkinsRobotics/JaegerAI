"""Jaeger-backed chat uploads, media data-URLs, dashboard appearance, local-model status, and read-only git routes."""

from __future__ import annotations

import asyncio
import base64
import mimetypes
import os
import platform
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_extras import _git_cmd
from .phone_api_files import _is_sensitive_path, _resolve_in_root
from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
_THEMES = (
    {"id": "dark", "name": "Dark"},
    {"id": "light", "name": "Light"},
    {"id": "system", "name": "System"},
)


def _sanitize_name(raw: str | None, fallback: str) -> str:
    base = Path(str(raw or "")).name.strip()
    cleaned = _SAFE_FILENAME.sub("_", base).strip("._")
    return cleaned[:120] if cleaned else fallback


def register_phone_media_dash_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    workspace_root: Path,
    store: Any = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
) -> None:
    """Register chat uploads, media reads, dashboard theme/font, local-model status, cron blueprints/trigger, and git read-only routes."""

    root = Path(workspace_root).resolve()
    upload_dir = root / ".jaeger-uploads"

    async def _handle_upload(request: web.Request, *, kind: str) -> web.Response:
        await require_auth(request)
        ctype = (request.content_type or "").lower()
        filename = ""
        raw_bytes = b""
        if ctype.startswith("multipart/"):
            reader = await request.multipart()
            part = await reader.next()
            while part is not None:
                if part.filename:
                    filename = part.filename
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > _MAX_UPLOAD_BYTES:
                            return json_error(413, "Upload exceeds 20 MB limit")
                        chunks.append(chunk)
                    raw_bytes = b"".join(chunks)
                    break
                part = await reader.next()
            if not raw_bytes:
                return json_error(400, "No file part provided")
        else:
            body = await read_json_object(request)
            filename = str(body.get("filename") or body.get("name") or "")
            data_url = str(body.get("data_url") or "")
            b64 = str(body.get("content_base64") or body.get("data") or "")
            if data_url.startswith("data:") and "," in data_url:
                b64 = data_url.split(",", 1)[1]
            if not b64:
                return json_error(400, "data_url or content_base64 is required")
            try:
                raw_bytes = base64.b64decode(b64)
            except ValueError:
                return json_error(400, "Invalid base64 payload")
            if len(raw_bytes) > _MAX_UPLOAD_BYTES:
                return json_error(413, "Upload exceeds 20 MB limit")

        safe = _sanitize_name(filename, f"{kind}_{uuid.uuid4().hex[:8]}.bin")
        target = (upload_dir / f"{uuid.uuid4().hex[:8]}_{safe}").resolve()
        if upload_dir.resolve() not in target.parents or _is_sensitive_path(target):
            return json_error(403, "Invalid upload path")
        upload_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, raw_bytes)
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return no_store_json({
            "ok": True,
            "kind": kind,
            "name": target.name,
            "path": str(target),
            "size": len(raw_bytes),
            "mime_type": mime,
        })

    async def upload_chat_file(request: web.Request) -> web.Response:
        return await _handle_upload(request, kind="file")

    async def upload_chat_image(request: web.Request) -> web.Response:
        return await _handle_upload(request, kind="image")

    async def upload_chat_media(request: web.Request) -> web.Response:
        return await _handle_upload(request, kind="media")

    async def read_media_data_url(request: web.Request) -> web.Response:
        await require_auth(request)
        raw_path = request.query.get("path")
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Access to sensitive path denied")
        if not target.is_file():
            return json_error(404, "File not found")
        st = target.stat()
        if st.st_size > _MAX_UPLOAD_BYTES:
            return json_error(413, "File exceeds maximum size")
        data = await asyncio.to_thread(target.read_bytes)
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        enc = base64.b64encode(data).decode("ascii")
        return no_store_json({
            "path": str(target),
            "mime_type": mime,
            "mimeType": mime,
            "size": st.st_size,
            "data_url": f"data:{mime};base64,{enc}",
            "dataUrl": f"data:{mime};base64,{enc}",
        })

    async def get_themes(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"themes": list(_THEMES)})

    async def get_theme(request: web.Request) -> web.Response:
        await require_auth(request)
        prefs = state.get_section("ui_preferences")
        return no_store_json({"theme": str(prefs.get("theme") or "dark")})

    async def put_theme(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        theme = str(body.get("theme") or "").strip()
        if not theme:
            return json_error(400, "theme is required")
        state.update_section("ui_preferences", lambda sec: {**sec, "theme": theme})
        return no_store_json({"ok": True, "theme": theme})

    async def get_font(request: web.Request) -> web.Response:
        await require_auth(request)
        prefs = state.get_section("ui_preferences")
        return no_store_json({"font": str(prefs.get("font") or "system")})

    async def put_font(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        font = str(body.get("font") or "").strip()
        if not font:
            return json_error(400, "font is required")
        state.update_section("ui_preferences", lambda sec: {**sec, "font": font})
        return no_store_json({"ok": True, "font": font})

    app.router.add_post("/api/chat/file-upload", upload_chat_file)
    app.router.add_post("/api/chat/image-upload", upload_chat_image)
    app.router.add_post("/api/chat/media-upload", upload_chat_media)
    app.router.add_get("/api/media", read_media_data_url)
    app.router.add_get("/api/fs/read-data-url", read_media_data_url)
    app.router.add_get("/api/dashboard/themes", get_themes)
    app.router.add_get("/api/dashboard/theme", get_theme)
    app.router.add_put("/api/dashboard/theme", put_theme)
    app.router.add_get("/api/dashboard/font", get_font)
    app.router.add_put("/api/dashboard/font", put_font)
    _register_git_cron_local_routes(app, require_auth=require_auth, state=state, root=root, store=store, models_provider=models_provider)


def _register_git_cron_local_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    root: Path,
    store: Any,
    models_provider: Callable[[], dict[str, Any]] | None,
) -> None:
    async def git_status(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["status", "--porcelain=v1", "-b"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        lines = out.splitlines()
        branch = lines[0][3:].strip() if lines and lines[0].startswith("## ") else ""
        entries = [{"status": ln[:2].strip(), "path": ln[3:]} for ln in lines[1:] if len(ln) >= 4]
        return no_store_json({"branch": branch, "clean": len(entries) == 0, "entries": entries})

    async def git_worktrees(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["worktree", "list", "--porcelain"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        trees: list[dict[str, str]] = []
        cur: dict[str, str] = {}
        for ln in out.splitlines():
            if not ln.strip():
                if cur:
                    trees.append(cur)
                    cur = {}
            elif " " in ln:
                k, v = ln.split(" ", 1)
                cur[k] = v
        if cur:
            trees.append(cur)
        return no_store_json({"worktrees": trees})

    async def git_review_diff(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["diff", "--stat"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        return no_store_json({"diff_stat": out})

    async def git_commit_context(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["log", "-n", "5", "--oneline"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        return no_store_json({"recent_commits": [ln for ln in out.splitlines() if ln.strip()]})

    async def cron_blueprints(request: web.Request) -> web.Response:
        await require_auth(request)
        blueprints = [
            {
                "id": "daily-summary",
                "name": "Daily Summary",
                "description": "Summarize active workspace tasks, open items, and recent session activity once per day.",
                "interval_seconds": 86400,
                "prompt": "Provide a concise daily summary of active tasks and recent updates.",
            },
            {
                "id": "weekly-maintenance",
                "name": "Weekly Maintenance Check",
                "description": "Run a non-destructive weekly workspace health and hygiene check.",
                "interval_seconds": 604800,
                "prompt": "Check repository status, health checks, and open maintenance items.",
            },
        ]
        return no_store_json({"blueprints": blueprints, "count": len(blueprints), "backend": "jaeger"})

    async def cron_trigger(request: web.Request) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        if store is None or not hasattr(store, "get_scheduled_job") or not hasattr(store, "create_scheduled_job"):
            return no_store_json(
                {"detail": "Jaeger scheduler store is unavailable to trigger cron jobs.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        row = await asyncio.to_thread(store.get_scheduled_job, job_id)
        if not isinstance(row, dict):
            return json_error(404, f"Cron job '{job_id}' not found.")
        now = time.time()
        created = await asyncio.to_thread(
            store.create_scheduled_job,
            session_id=str(row.get("session_id") or getattr(store, "dispatch_id", "sess_jaeger_chat")),
            prompt=str(row.get("prompt") or ""),
            due_at=now,
            recurrence=None,
            metadata={"one_shot_trigger": True, "triggered_from": job_id, "source": "phone_cron_trigger"},
        )
        return no_store_json({
            "ok": True,
            "id": job_id,
            "run_job_id": str(created.get("job_id") or created.get("id") or ""),
            "due_at": created.get("due_at", now),
        })

    async def local_models_status(request: web.Request) -> web.Response:
        await require_auth(request)
        data = await asyncio.to_thread(models_provider) if models_provider else {}
        local = [
            m for m in (data.get("models") or ())
            if isinstance(m, dict) and m.get("is_cloud") is False
        ]
        return no_store_json({"ok": True, "backend": "jaeger", "count": len(local), "models": local})

    async def local_models_hardware(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "platform": platform.system(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count() or 1,
            "backend": "jaeger",
        })

    async def memory_provider(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "PUT":
            body = await read_json_object(request)
            selected = str(body.get("provider") or body.get("name") or "jaeger").strip().lower()
            allowed = {"jaeger", "sqlite", "local", "hybrid", "honcho", "hindsight", "mem0", "none"}
            if selected not in allowed:
                return json_error(400, f"Unsupported memory provider '{selected}'.")
            state.update_section("memory_provider", lambda sec: {**sec, "provider": selected, "updated_at": time.time()})
            return no_store_json({"ok": True, "provider": selected, "available": True, "backend": "jaeger"})
        cur = str(state.get_section("memory_provider").get("provider") or "jaeger")
        return no_store_json({"provider": cur, "available": True, "backend": "jaeger"})

    app.router.add_get("/api/git/status", git_status)
    app.router.add_get("/api/git/worktrees", git_worktrees)
    app.router.add_get("/api/git/review/diff", git_review_diff)
    app.router.add_get("/api/git/review/commit-context", git_commit_context)
    app.router.add_get("/api/cron/blueprints", cron_blueprints)
    app.router.add_post("/api/cron/jobs/{job_id}/trigger", cron_trigger)
    app.router.add_get("/api/local-models/status", local_models_status)
    app.router.add_get("/api/local-models/hardware", local_models_hardware)
    app.router.add_get("/api/memory/provider", memory_provider)
    app.router.add_put("/api/memory/provider", memory_provider)
