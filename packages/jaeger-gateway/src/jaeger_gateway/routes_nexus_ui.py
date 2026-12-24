"""Serve the Nexus web UI (a single-page build) from the Gateway's own listener.

Nexus is the only web UI: when its build is present, ``GET /`` and every
non-API path that accepts HTML return ``index.html`` (single-page-app
fallback) while existing API routes, ``/health``, static assets and WebSocket
upgrades keep working unchanged. When no build is present nothing is
registered and the Gateway behaves exactly as before.

The build directory comes from ``JAEGER_WEBUI_DIR``; without it the default is
``<repo>/frontend/nexus/dist`` (the checkout the Gateway is loaded from) when
that directory exists.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from aiohttp import web

from .runtime_modules.runtime_config_helpers import runtime_source_root
from .web_login import WEB_LOGIN

NEXUS_UI_DIR_ENV = "JAEGER_WEBUI_DIR"
NEXUS_UI_DEFAULT_RELATIVE = Path("frontend") / "nexus" / "dist"
APP_KEY_NEXUS_UI_DIR = web.AppKey("jaeger_nexus_ui_dir", Path)

_API_PREFIXES = ("/v1/", "/api/")
_HEALTH_PATHS = frozenset({"/health"})
_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}
_IMMUTABLE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}
_log = logging.getLogger(__name__)


def _has_index(root: Path) -> bool:
    return root.is_dir() and (root / "index.html").is_file()


def nexus_ui_dir() -> Path | None:
    """Return the Nexus build directory to serve, or ``None`` when there is none.

    ``JAEGER_WEBUI_DIR`` wins when it points at a directory with an ``index.html``.
    Otherwise the default ``<checkout>/frontend/nexus/dist`` is used when it exists.
    """
    override = os.environ.get(NEXUS_UI_DIR_ENV, "").strip()
    if override:
        root = Path(override).expanduser()
        if _has_index(root):
            return root.resolve()
        _log.warning("%s=%s has no index.html; falling back to the default Nexus build path", NEXUS_UI_DIR_ENV, override)
    checkout = runtime_source_root()
    if checkout is not None:
        default = checkout / NEXUS_UI_DEFAULT_RELATIVE
        if _has_index(default):
            return default.resolve()
    return None


def _accepts_html(request: web.Request) -> bool:
    """A browser navigation always asks for text/html; a no-preference client gets the document too."""
    accept = request.headers.get("Accept", "").strip().lower()
    if not accept:
        return True
    for part in accept.split(","):
        media = part.split(";", 1)[0].strip()
        if media in ("text/html", "text/*", "*/*"):
            return True
    return False


def register_nexus_ui_routes(app: web.Application) -> Path | None:
    """Register the Nexus SPA routes on ``app``; return the served directory or ``None``.

    Call this after every other route registration: the SPA catch-all is the last
    match, so API routes, ``/health``, static mounts and WebSocket endpoints that
    were registered earlier always win.
    """
    ui_root = nexus_ui_dir()
    if ui_root is None:
        return None
    app[APP_KEY_NEXUS_UI_DIR] = ui_root
    index = ui_root / "index.html"

    async def serve_nexus_ui(request: web.Request) -> web.StreamResponse:
        path = request.path
        # Unknown API endpoints stay machine-readable 404s, never the SPA shell.
        if path.startswith(_API_PREFIXES) or path in _HEALTH_PATHS:
            return web.json_response({"error": "Endpoint not available."}, status=404)
        # A WebSocket upgrade on an unknown path must not receive HTML.
        if "websocket" in request.headers.get("Upgrade", "").strip().lower():
            raise web.HTTPNotFound()
        # Real files from the build (hashed bundles, icons, fonts) are served as-is.
        rel = path.lstrip("/")
        if rel:
            candidate = (ui_root / rel).resolve()
            if ui_root in candidate.parents and candidate.is_file():
                if candidate.suffix.lower() in (".html", ".htm"):
                    request.app[WEB_LOGIN].require_document(request)
                if rel.startswith("assets/"):
                    headers: dict[str, str] | None = _IMMUTABLE_HEADERS
                elif rel == "index.html":
                    headers = _NO_CACHE_HEADERS
                else:
                    headers = None
                return web.FileResponse(candidate, headers=headers)
        # Single-page-app fallback: any other document request gets the shell.
        if _accepts_html(request) and index.is_file():
            request.app[WEB_LOGIN].require_document(request)
            return web.FileResponse(index, headers=_NO_CACHE_HEADERS)
        raise web.HTTPNotFound()

    app.router.add_get("/", serve_nexus_ui)
    app.router.add_get("/{tail:.*}", serve_nexus_ui)
    return ui_root


__all__ = [
    "APP_KEY_NEXUS_UI_DIR",
    "NEXUS_UI_DIR_ENV",
    "NEXUS_UI_DEFAULT_RELATIVE",
    "nexus_ui_dir",
    "register_nexus_ui_routes",
]
