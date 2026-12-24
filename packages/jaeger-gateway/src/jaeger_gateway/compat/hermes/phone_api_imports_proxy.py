"""Jaeger-backed import endpoints, streaming file uploads, report export, and SSRF-safe media proxy."""

from __future__ import annotations

import asyncio
import time
import base64
import ipaddress
import json
import logging
import os
import re
import socket
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable

import aiohttp
from aiohttp import web

from .phone_api_files import _entry_dict, _is_sensitive_path, _resolve_in_root
from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_log = logging.getLogger(__name__)

_MEDIA_PROXY_ALLOWED_HOSTS = (
    "fal.media",
    "fal.run",
    "v3.fal.media",
    "storage.googleapis.com",
    "*.fal.media",
    "*.fal.run",
)
_MEDIA_PROXY_MAX_BYTES = 10 * 1024 * 1024
_MEDIA_PROXY_MAX_REDIRECTS = 3
_MEDIA_PROXY_TIMEOUT_S = 15.0
_UPLOAD_STREAM_MAX_BYTES = 20 * 1024 * 1024
_PROFILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def _host_allowed(host: str) -> bool:
    clean = (host or "").strip().lower().rstrip(".")
    if not clean or clean in {"localhost", "localhost.localdomain"} or clean.endswith((".local", ".internal", ".ts.net")):
        return False
    try:
        ipaddress.ip_address(clean)
        return False
    except ValueError:
        _log.debug("Host %s is a domain name, checking allowlist", clean)
    return any(
        clean == rule.lstrip("*.") or (rule.startswith("*.") and clean.endswith(rule[1:]))
        for rule in _MEDIA_PROXY_ALLOWED_HOSTS
    )


def _check_global_dns(host: str, port: int) -> None:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise PermissionError("Could not resolve image host.")
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            not ip.is_global
            or ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            raise PermissionError("Resolved image host address is not globally routable.")


async def _fetch_allowlisted_image(url: str) -> tuple[str, bytes]:
    current = url
    timeout = aiohttp.ClientTimeout(total=_MEDIA_PROXY_TIMEOUT_S)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for _hop in range(_MEDIA_PROXY_MAX_REDIRECTS + 1):
            parsed = urllib.parse.urlparse(current)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("A remote http(s) image URL is required.")
            if not _host_allowed(parsed.hostname):
                raise PermissionError("Image host not allowed.")
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            await asyncio.to_thread(_check_global_dns, parsed.hostname, port)
            async with session.get(current, allow_redirects=False, headers={"Accept-Encoding": "identity"}) as resp:
                if resp.status in {301, 302, 303, 307, 308}:
                    loc = resp.headers.get("Location") or ""
                    if not loc:
                        raise ValueError("Redirect missing Location header.")
                    current = urllib.parse.urljoin(current, loc)
                    continue
                if resp.status != 200:
                    raise RuntimeError(f"Upstream image host returned HTTP {resp.status}.")
                ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if not ctype.startswith("image/"):
                    raise TypeError(f"Unsupported media type: {ctype or 'unknown'}")
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.content.iter_chunked(65536):
                    total += len(chunk)
                    if total > _MEDIA_PROXY_MAX_BYTES:
                        raise OverflowError("Remote image exceeds 10 MB limit.")
                    chunks.append(chunk)
                return ctype, b"".join(chunks)
    raise RuntimeError("Too many redirects while fetching image.")


def register_phone_import_proxy_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    workspace_root: Path,
    store: Any = None,
) -> None:
    """Register /api/sessions/import, /api/profiles/import, /api/files/upload-stream, /api/media/proxy, /api/fs/export-report*."""

    root = Path(workspace_root).resolve()

    async def proxy_remote_media(request: web.Request) -> web.Response:
        await require_auth(request)
        raw_url = str(request.query.get("url") or "").strip()
        if not raw_url:
            return json_error(400, "A remote image URL is required.")
        try:
            parsed = urllib.parse.urlparse(raw_url)
        except ValueError:
            return json_error(400, "Invalid URL.")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return json_error(400, "Only http(s) remote image URLs are allowed.")
        if not _host_allowed(parsed.hostname):
            return json_error(403, "Image host not allowed.")
        try:
            ctype, data = await _fetch_allowlisted_image(raw_url)
        except PermissionError as exc:
            return json_error(403, str(exc))
        except ValueError as exc:
            return json_error(400, str(exc))
        except TypeError as exc:
            return json_error(415, str(exc))
        except OverflowError as exc:
            return json_error(413, str(exc))
        except (aiohttp.ClientError, OSError, RuntimeError) as exc:
            _log.debug("Media proxy fetch failed for %s: %s", parsed.hostname, exc)
            return json_error(502, f"Image fetch failed: {exc}")
        encoded = base64.b64encode(data).decode("ascii")
        return no_store_json({"data_url": f"data:{ctype};base64,{encoded}"})

    async def upload_file_stream(request: web.Request) -> web.Response:
        await require_auth(request)
        if not (request.content_type or "").lower().startswith("multipart/"):
            return json_error(400, "Expected multipart/form-data upload.")
        reader = await request.multipart()
        rel_path = ""
        overwrite = True
        temp_chunks: list[bytes] = []
        total = 0
        part = await reader.next()
        while part is not None:
            if part.name == "path":
                rel_path = (await part.text()).strip()
            elif part.name == "overwrite":
                overwrite = (await part.text()).strip().lower() not in {"false", "0", "no"}
            elif part.name == "file" or part.filename:
                if not rel_path and part.filename:
                    rel_path = Path(part.filename).name
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _UPLOAD_STREAM_MAX_BYTES:
                        return json_error(413, "File exceeds 20 MB upload limit.")
                    temp_chunks.append(chunk)
            part = await reader.next()
        if not rel_path:
            return json_error(400, "path is required.")
        try:
            target = _resolve_in_root(root, rel_path)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Cannot write to sensitive path.")
        if target.exists() and not overwrite:
            return json_error(409, "Destination file already exists.")
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, b"".join(temp_chunks))
        return no_store_json({
            "ok": True,
            "path": str(target),
            "size": total,
            "entry": _entry_dict(root, target),
            "root": str(root),
            "locked_root": str(root),
            "writable": True,
        })

    async def import_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_sessions = body.get("sessions")
        if not isinstance(raw_sessions, list):
            return json_error(400, "sessions must be a list.")
        if store is None or not hasattr(store, "create_session"):
            return json_error(503, "Jaeger session store is unavailable.")
        imported: list[str] = []
        skipped: list[str] = []
        for item in raw_sessions:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "Imported chat").strip()[:200] or "Imported chat"
            req_id = str(item.get("id") or item.get("session_id") or "").strip()
            if req_id and hasattr(store, "get_session") and await asyncio.to_thread(store.get_session, req_id) is not None:
                skipped.append(req_id)
                continue
            sid = req_id if (req_id and req_id.startswith("sess_") and len(req_id) <= 80) else f"sess_import_{uuid.uuid4().hex[:12]}"
            if hasattr(store, "get_session") and await asyncio.to_thread(store.get_session, sid) is not None:
                skipped.append(sid)
                continue
            await asyncio.to_thread(store.create_session, session_id=sid, title=title, metadata={"source": "phone_import"})
            msgs = item.get("messages") or []
            if isinstance(msgs, list) and hasattr(store, "append_message"):
                for msg in msgs:
                    if not isinstance(msg, dict):
                        continue
                    role = str(msg.get("role") or "").strip().lower()
                    content = msg.get("content")
                    if role in {"user", "assistant", "system"} and isinstance(content, str):
                        await asyncio.to_thread(store.append_message, sid, role, content)
            imported.append(sid)
        return no_store_json({"ok": True, "imported": imported, "skipped": skipped, "count": len(imported)})

    async def backfill_session_owners(request: web.Request) -> web.Response:
        await require_auth(request)
        if store is None or not hasattr(store, "list_sessions") or state is None:
            return no_store_json(
                {"detail": "Session store unavailable for owner backfill.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        sessions = await asyncio.to_thread(store.list_sessions)
        owners = dict(state.get_section("session_owners"))
        updated = 0
        for row in (sessions or []):
            if not isinstance(row, dict):
                continue
            sid = str(row.get("session_id") or row.get("id") or "").strip()
            if sid and sid not in owners:
                owners[sid] = {"owner": "local_owner", "backfilled_at": time.time()}
                updated += 1
        if updated:
            state.set_section("session_owners", owners)
        return no_store_json({"ok": True, "updated": updated, "total_sessions": len(sessions or []), "backend": "jaeger"})
    async def import_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        if not name or _PROFILE_NAME.fullmatch(name) is None or ".." in name:
            return json_error(400, "A valid profile name is required.")
        if name == "default":
            return json_error(409, "Cannot overwrite built-in default Jaeger profile.")
        try:
            import jaeger_cognition

            builtin = {
                str((a.to_dict() if hasattr(a, "to_dict") else {}).get("id") or "")
                for a in getattr(jaeger_cognition, "BUILTIN_SPECIALIST_AGENTS", ())
            }
            if name in builtin:
                return json_error(409, f"Cannot overwrite built-in Jaeger profile '{name}'.")
        except ImportError as exc:
            _log.debug("jaeger_cognition unavailable during profile import check: %s", exc)
        existing = state.get_section("custom_profiles")
        if name in existing:
            return json_error(409, f"Profile '{name}' already exists; existing profiles are not overwritten.")
        entry = {
            "id": name,
            "name": name,
            "display_name": str(body.get("display_name") or name).strip()[:80],
            "description": str(body.get("description") or "").strip()[:500],
            "source": "jaeger",
        }
        state.update_section("custom_profiles", lambda sec: {**sec, name: entry})
        if isinstance(body.get("soul"), str):
            state.update_section("profile_souls", lambda sec: {**sec, name: body["soul"]})
        if isinstance(body.get("model"), dict) and body["model"].get("model"):
            state.update_section(
                "model_assignments",
                lambda sec: {**sec, name: {"main": {"provider": str(body["model"].get("provider") or ""), "model": str(body["model"]["model"])}}},
            )
        return no_store_json({"ok": True, "name": name, "profile": entry, "desktop": None}, status=201)

    async def export_report_preflight(request: web.Request) -> web.Response:
        await require_auth(request)
        writable = root.is_dir() and os.access(root, os.W_OK)
        return no_store_json({"ok": writable, "writable": writable, "root": str(root)})

    async def export_report(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        rel = str(body.get("path") or f"jaeger-report-{uuid.uuid4().hex[:8]}.md").strip()
        content = body.get("content")
        if not isinstance(content, str):
            content = json.dumps(body.get("data") or {}, indent=2)
        try:
            target = _resolve_in_root(root, rel)
        except PermissionError as exc:
            return json_error(403, str(exc))
        if _is_sensitive_path(target):
            return json_error(403, "Cannot write report to sensitive path.")
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_text, content, encoding="utf-8")
        return no_store_json({"ok": True, "path": str(target), "size": len(content.encode("utf-8"))})

    app.router.add_get("/api/media/proxy", proxy_remote_media)
    app.router.add_post("/api/files/upload-stream", upload_file_stream)
    app.router.add_post("/api/sessions/import", import_sessions)
    app.router.add_post("/api/sessions/owner-backfill", backfill_session_owners)
    app.router.add_post("/api/profiles/import", import_profile)
    app.router.add_get("/api/fs/export-report/preflight", export_report_preflight)
    app.router.add_post("/api/fs/export-report/preflight", export_report_preflight)
    app.router.add_post("/api/fs/export-report", export_report)
