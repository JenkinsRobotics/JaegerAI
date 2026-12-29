"""Shared media/upload path resolution and HTTP byte-range helpers for Nexus compatibility handlers."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
import logging
logger = logging.getLogger(__name__)

_MEDIA_MIMES: dict[str, str] = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".m4v": "video/x-m4v",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
}
_UPLOAD_MIMES: dict[str, str] = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
}


def resolve_compat_state_dir(
    *,
    screen: Any = None,
    store: Any = None,
    allow_temp_fallback: bool = False,
) -> Path:
    """Resolve Jaeger state dir from store.db_path.parent -> screen.state_dir -> env -> ~/.jaeger."""
    candidate_store = store
    if candidate_store is None and screen is not None:
        bridge = getattr(screen, "bridge", None)
        candidate_store = getattr(bridge, "store", None) or getattr(getattr(bridge, "gw", None), "store", None)
    raw_db = getattr(candidate_store, "db_path", None) or getattr(candidate_store, "_db_path", None)
    if raw_db and str(raw_db) != ":memory:":
        return Path(str(raw_db)).expanduser().resolve().parent
    screen_state = getattr(screen, "state_dir", None) if screen is not None else None
    if screen_state:
        return Path(str(screen_state)).expanduser().resolve()
    env_state = (os.environ.get("JAEGER_STATE_DIR") or os.environ.get("JAEGER_HOME") or "").strip()
    if env_state:
        return Path(env_state).expanduser().resolve()
    if allow_temp_fallback:
        return (Path(tempfile.gettempdir()) / "jaeger_state").resolve()
    return (Path.home() / ".jaeger").expanduser().resolve()


def _send_json(handler: SimpleHTTPRequestHandler, data: Any, code: int = 200) -> None:
    body = json.dumps(data).encode()
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        logger.debug("Suppressed exception", exc_info=True)


def serve_range_file(
    handler: SimpleHTTPRequestHandler,
    target: Path,
    mime: str,
    *,
    head_only: bool = False,
    force_download: bool = False,
    cache_control: str = "private, max-age=3600",
) -> None:
    file_size = target.stat().st_size
    range_hdr = (handler.headers.get("Range") or "").strip()
    start, end, status = 0, file_size - 1, 200
    if range_hdr.startswith("bytes=") and file_size > 0:
        spec = range_hdr[6:].split(",", 1)[0].strip()
        if "-" in spec:
            s_raw, e_raw = spec.split("-", 1)
            try:
                start = max(0, file_size - int(e_raw)) if (s_raw == "" and e_raw != "") else (int(s_raw) if s_raw else 0)
                end = file_size - 1 if (s_raw == "" or e_raw == "") else int(e_raw)
            except ValueError:
                start, end = 0, file_size - 1
            if start < 0 or start >= file_size or end < start:
                handler.send_response(416)
                handler.send_header("Content-Range", f"bytes */{file_size}")
                handler.end_headers()
                return
            status = 206
            end = min(end, file_size - 1)
    length = max(0, end - start + 1) if file_size > 0 else 0
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", mime)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Length", str(length))
        if status == 206:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        if force_download:
            handler.send_header("Content-Disposition", f'attachment; filename="{target.name.replace(chr(34), "")}"')
        handler.send_header("Cache-Control", cache_control)
        handler.end_headers()
        if head_only or length == 0:
            return
        with target.open("rb") as fh:
            fh.seek(start)
            rem = length
            while rem > 0:
                chunk = fh.read(min(65536, rem))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                rem -= len(chunk)
    except (BrokenPipeError, ConnectionResetError):
        logger.debug("Suppressed exception", exc_info=True)


def serve_chat_media(handler: SimpleHTTPRequestHandler, screen: Any, *, head_only: bool = False) -> None:
    parsed = urlparse(handler.path)
    parts = parsed.path.removeprefix("/agent/media/").strip("/").split("/")
    if len(parts) != 2 or any(p in ("", ".", "..") or "/" in p or "\\" in p for p in parts):
        return _send_json(handler, {"error": "Invalid media path"}, 400)
    root = (resolve_compat_state_dir(screen=screen) / "media").resolve()
    target = (root / parts[0] / parts[1]).resolve()
    if root not in target.parents or not target.is_file():
        return _send_json(handler, {"error": "Media not found"}, 404)
    mime = _MEDIA_MIMES.get(target.suffix.lower())
    if not mime:
        return _send_json(handler, {"error": "Unsupported media type"}, 403)
    force_dl = (parse_qs(parsed.query).get("download") or [""])[0] in ("1", "true", "yes")
    serve_range_file(handler, target, mime, head_only=head_only, force_download=force_dl)


def serve_chat_upload(handler: SimpleHTTPRequestHandler, screen: Any, path: str) -> None:
    parts = path.removeprefix("/agent/upload/").strip("/").split("/")
    if len(parts) != 2 or any(p in ("", ".", "..") or "/" in p or "\\" in p for p in parts):
        return _send_json(handler, {"error": "Invalid upload path"}, 400)
    root = (resolve_compat_state_dir(screen=screen) / "uploads").resolve()
    target = (root / parts[0] / parts[1]).resolve()
    if root not in target.parents or not target.is_file():
        return _send_json(handler, {"error": "Upload not found"}, 404)
    mime = _UPLOAD_MIMES.get(target.suffix.lower())
    if not mime:
        return _send_json(handler, {"error": "Unsupported upload type"}, 403)
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(target.stat().st_size))
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers()
    with target.open("rb") as fh:
        shutil.copyfileobj(fh, handler.wfile)


__all__ = ["resolve_compat_state_dir", "serve_chat_media", "serve_chat_upload", "serve_range_file"]
