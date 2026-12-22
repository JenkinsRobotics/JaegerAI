"""Hermes-compatible /api/files/* and /api/fs/* endpoints jailed to Jaeger's workspace."""

from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import json_error, no_store_json, read_json_object

_log = logging.getLogger(__name__)

_SENSITIVE_NAMES = frozenset({
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "phone-login.yaml",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
})
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")
_MAX_TEXT_PREVIEW = 512 * 1024
_MAX_FILE_READ = 10 * 1024 * 1024
_LANG_BY_EXT = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".json": "json",
    ".md": "markdown",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sh": "bash",
    ".css": "css",
    ".html": "html",
    ".sql": "sql",
    ".rs": "rust",
    ".go": "go",
    ".swift": "swift",
}


def _is_sensitive_path(path: Path) -> bool:
    for part in path.parts:
        low = part.lower()
        if low in _SENSITIVE_NAMES or low.startswith(".env."):
            return True
        if low in {".ssh", ".gnupg", ".aws"}:
            return True
        if any(token in low for token in ("secret", "token", "keychain", "credential")) and not low.endswith((".py", ".ts", ".md")):
            return True
    name_low = path.name.lower()
    return name_low.endswith(_SENSITIVE_SUFFIXES)


def _resolve_in_root(root: Path, raw_path: str | None) -> Path:
    resolved_root = root.resolve()
    text = str(raw_path or "").strip()
    if not text or text in (".", "/"):
        return resolved_root
    cand = Path(text)
    if not cand.is_absolute():
        cand = resolved_root / cand
    resolved = cand.resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise PermissionError("Path escapes workspace root.")
    return resolved


def _entry_dict(root: Path, entry: Path) -> dict[str, Any] | None:
    try:
        st = entry.stat()
    except OSError as exc:
        _log.debug("Skipping unreadable workspace entry %s: %s", entry, exc)
        return None
    is_dir = entry.is_dir()
    mime = None if is_dir else (mimetypes.guess_type(entry.name)[0] or "application/octet-stream")
    return {
        "name": entry.name,
        "path": str(entry),
        "rel_path": str(entry.relative_to(root)) if entry != root else ".",
        "is_directory": is_dir,
        "isDir": is_dir,
        "size": 0 if is_dir else st.st_size,
        "mtime": st.st_mtime,
        "mtimeMs": st.st_mtime_ns / 1_000_000,
        "mime_type": mime,
    }


def _find_git_root(start: Path, jail: Path) -> str | None:
    cur = start if start.is_dir() else start.parent
    while True:
        if (cur / ".git").exists():
            return str(cur)
        if cur == jail or cur.parent == cur:
            return None
        cur = cur.parent


def _git_branch(cwd: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError) as exc:
        _log.debug("Could not read git branch in %s: %s", cwd, exc)
        return ""


def register_phone_file_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    workspace_root: Path,
) -> None:
    """Register workspace-jailed /api/files/* and /api/fs/* routes."""

    root = Path(workspace_root).resolve()
    tickets: dict[str, tuple[Path, float]] = {}

    def _prune_tickets() -> None:
        now = time.time()
        for k in list(tickets):
            if tickets[k][1] <= now:
                tickets.pop(k, None)

    async def _auth_or_ticket(request: web.Request, expected_path: Path | None = None) -> None:
        _prune_tickets()
        tok = (request.query.get("ticket") or "").strip()
        if tok and tok in tickets:
            t_path, exp = tickets[tok]
            if exp > time.time() and (expected_path is None or t_path == expected_path):
                return
        await require_auth(request)

    def _meta() -> dict[str, Any]:
        return {"root": str(root), "locked_root": str(root), "writable": True}

    async def list_files(request: web.Request) -> web.Response:
        await require_auth(request)
        try:
            target = _resolve_in_root(root, request.query.get("path"))
        except PermissionError as exc:
            return json_error(403, str(exc))
        if not target.exists():
            return json_error(404, "Path not found")
        if not target.is_dir():
            return json_error(400, "Path is not a directory")
        if _is_sensitive_path(target):
            return json_error(403, "Access to sensitive path denied")

        def _scan() -> list[dict[str, Any]]:
            rows = []
            for item in target.iterdir():
                if _is_sensitive_path(item):
                    continue
                meta = _entry_dict(root, item)
                if meta is not None:
                    rows.append(meta)
            rows.sort(key=lambda r: (not r["is_directory"], r["name"].lower()))
            return rows

        entries = await asyncio.to_thread(_scan)
        parent = str(target.parent) if target != root and target.parent != target else None
        return no_store_json({"path": str(target), "parent": parent, "entries": entries, **_meta()})

    async def read_file(request: web.Request) -> web.Response:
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
        if st.st_size > _MAX_FILE_READ:
            return json_error(413, "File exceeds maximum readable size")
        data = await asyncio.to_thread(target.read_bytes)
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        encoded = base64.b64encode(data).decode("ascii")
        return no_store_json({
            "name": target.name,
            "path": str(target),
            "size": st.st_size,
            "mime_type": mime,
            "data_url": f"data:{mime};base64,{encoded}",
            **_meta(),
        })

    async def mkdir_file(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Cannot write to sensitive path")
        if target.exists() and not target.is_dir():
            return json_error(409, "A file already exists at that path")
        await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)
        return no_store_json({"ok": True, "path": str(target), "entry": _entry_dict(root, target), **_meta()})

    async def delete_file(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_path = str(body.get("path") or "").strip()
        recursive = bool(body.get("recursive", False))
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if target == root:
            return json_error(400, "Cannot delete the workspace root")
        if _is_sensitive_path(target):
            return json_error(403, "Cannot delete sensitive path")
        if not target.exists():
            return json_error(404, "Path not found")
        try:
            if target.is_dir():
                if recursive:
                    await asyncio.to_thread(shutil.rmtree, target)
                else:
                    await asyncio.to_thread(target.rmdir)
            else:
                await asyncio.to_thread(target.unlink)
        except OSError as exc:
            status = 409 if target.is_dir() and not recursive else 500
            return json_error(status, f"Could not delete path: {exc}")
        return no_store_json({"ok": True, "path": str(target), **_meta()})

    async def upload_file(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Cannot write to sensitive path")
        if "content_base64" in body:
            try:
                raw = base64.b64decode(str(body["content_base64"]))
            except ValueError:
                return json_error(400, "Invalid base64 content")
        elif "content" in body:
            raw = str(body["content"]).encode("utf-8")
        else:
            return json_error(400, "content or content_base64 is required")
        if len(raw) > _MAX_FILE_READ:
            return json_error(413, "Upload exceeds maximum size")
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, raw)
        return no_store_json({"ok": True, "path": str(target), "size": len(raw), "entry": _entry_dict(root, target), **_meta()})

    async def issue_ticket(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target) or not target.is_file():
            return json_error(404, "File not found")
        _prune_tickets()
        tok = secrets.token_urlsafe(24)
        tickets[tok] = (target, time.time() + 60.0)
        return no_store_json({"ticket": tok, "expires_in": 60, "path": str(target)})

    async def _serve_file(request: web.Request, *, inline: bool) -> web.StreamResponse:
        raw_path = request.query.get("path")
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        await _auth_or_ticket(request, target)
        if _is_sensitive_path(target) or not target.is_file():
            return json_error(404, "File not found")
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        disp = "inline" if inline else f'attachment; filename="{target.name}"'
        return web.FileResponse(target, headers={"Content-Type": mime, "Content-Disposition": disp, "Cache-Control": "no-store"})

    app.router.add_get("/api/files", list_files)
    app.router.add_get("/api/files/read", read_file)
    app.router.add_post("/api/files/mkdir", mkdir_file)
    app.router.add_delete("/api/files", delete_file)
    app.router.add_post("/api/files/upload", upload_file)
    app.router.add_post("/api/files/ticket", issue_ticket)
    async def download_file(request: web.Request) -> web.StreamResponse:
        return await _serve_file(request, inline=False)

    async def stream_file(request: web.Request) -> web.StreamResponse:
        return await _serve_file(request, inline=True)

    app.router.add_get("/api/files/download", download_file)
    app.router.add_get("/api/files/stream", stream_file, allow_head=False)
    app.router.add_head("/api/files/stream", stream_file)
    _register_fs_routes(app, require_auth=require_auth, root=root, download_file=download_file)


def _register_fs_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    root: Path,
    download_file: Callable[[web.Request], Any],
) -> None:
    async def fs_default_cwd(request: web.Request) -> web.Response:
        await require_auth(request)
        branch = await asyncio.to_thread(_git_branch, root)
        return no_store_json({"cwd": str(root), "branch": branch})

    async def fs_git_root(request: web.Request) -> web.Response:
        await require_auth(request)
        try:
            target = _resolve_in_root(root, request.query.get("path"))
        except PermissionError as exc:
            return json_error(403, str(exc))
        found = await asyncio.to_thread(_find_git_root, target, root)
        return no_store_json({"root": found})

    async def fs_list(request: web.Request) -> web.Response:
        await require_auth(request)
        try:
            target = _resolve_in_root(root, request.query.get("path"))
        except PermissionError:
            return no_store_json({"entries": [], "error": "EACCES"})
        if not target.exists():
            return no_store_json({"entries": [], "error": "ENOENT"})
        if not target.is_dir():
            return no_store_json({"entries": [], "error": "ENOTDIR"})

        def _scan() -> list[dict[str, Any]]:
            rows = []
            for item in target.iterdir():
                if _is_sensitive_path(item):
                    continue
                meta = _entry_dict(root, item)
                if meta is not None:
                    rows.append(meta)
            rows.sort(key=lambda r: (not r["is_directory"], r["name"].lower()))
            return rows

        return no_store_json({"entries": await asyncio.to_thread(_scan)})

    async def fs_read_text(request: web.Request) -> web.Response:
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
        limit = _MAX_FILE_READ if request.query.get("full") == "true" else _MAX_TEXT_PREVIEW
        raw = await asyncio.to_thread(lambda: target.read_bytes()[:limit])
        binary = b"\x00" in raw[:4096]
        mime = mimetypes.guess_type(target.name)[0] or "text/plain"
        return no_store_json({
            "binary": binary,
            "byteSize": st.st_size,
            "language": _LANG_BY_EXT.get(target.suffix.lower(), "text"),
            "mimeType": mime,
            "path": str(target),
            "text": "" if binary else raw.decode("utf-8", errors="replace"),
            "truncated": st.st_size > limit,
        })

    async def fs_write_text(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_path = str(body.get("path") or "").strip()
        text = body.get("text")
        if not raw_path or not isinstance(text, str):
            return json_error(400, "path and text are required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Cannot write to sensitive path")
        data = text.encode("utf-8")
        if len(data) > _MAX_FILE_READ:
            return json_error(413, "File exceeds maximum writable size")
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, data)
        return no_store_json({"ok": True, "path": str(target), "byteSize": len(data)})

    async def fs_rename(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        old_raw = str(body.get("path") or body.get("old_path") or "").strip()
        new_raw = str(body.get("new_path") or body.get("target") or "").strip()
        if not old_raw or not new_raw:
            return json_error(400, "path and new_path are required")
        try:
            src = _resolve_in_root(root, old_raw)
            dst = _resolve_in_root(root, new_raw)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if src == root or _is_sensitive_path(src) or _is_sensitive_path(dst):
            return json_error(403, "Operation not permitted")
        if not src.exists():
            return json_error(404, "Source path not found")
        if dst.exists():
            return json_error(409, "Destination already exists")
        dst.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(src.rename, dst)
        return no_store_json({"ok": True, "old_path": str(src), "new_path": str(dst)})

    async def fs_stat(request: web.Request) -> web.Response:
        await require_auth(request)
        raw_path = request.query.get("path")
        if not raw_path:
            return json_error(400, "path is required")
        try:
            target = _resolve_in_root(root, raw_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target) or not target.is_file():
            return json_error(404, "File not found")
        st = target.stat()
        return no_store_json({
            "mtimeMs": st.st_mtime_ns / 1_000_000,
            "path": str(target),
            "size": st.st_size,
            "stamp": f"{st.st_mtime_ns}:{st.st_size}",
        })

    app.router.add_get("/api/fs/default-cwd", fs_default_cwd)
    app.router.add_get("/api/fs/git-root", fs_git_root)
    app.router.add_get("/api/fs/list", fs_list)
    app.router.add_get("/api/fs/read-text", fs_read_text)
    app.router.add_post("/api/fs/write-text", fs_write_text)
    app.router.add_post("/api/fs/rename", fs_rename)
    app.router.add_get("/api/fs/stat", fs_stat)
    app.router.add_get("/api/fs/download", download_file, allow_head=False)
    app.router.add_head("/api/fs/download", download_file)
