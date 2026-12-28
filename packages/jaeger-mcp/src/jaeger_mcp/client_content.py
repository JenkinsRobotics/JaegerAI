"""MCP auth-state classification and content/image extraction helpers."""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .policy import redact_secrets
from .registry import sdk_field

logger = logging.getLogger(__name__)

MAX_MCP_PAGES = 50

MAX_MCP_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap per image block
_MIME_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
}


_AUTH_ERROR_MARKERS = (
    "401",
    "403",
    "unauthorized",
    "unauthenticated",
    "needs_auth",
    "needs auth",
    "token expired",
    "invalid_token",
    "oauth",
    "authorization required",
    "sign in",
)


def compute_mcp_auth_state(
    *,
    enabled: bool,
    connected: bool,
    error: str = "",
    oauth: Mapping[str, Any] | None = None,
    pending_oauth: bool = False,
) -> str:
    """Derive a normalized connector health/auth pill state."""
    if not enabled:
        return "disabled"
    if pending_oauth:
        return "pending"
    if connected:
        return "connected"
    err_low = str(error or "").strip().lower()
    if (isinstance(oauth, Mapping) and bool(oauth.get("expired"))) or any(
        marker in err_low for marker in _AUTH_ERROR_MARKERS
    ):
        return "needs_auth"
    if err_low:
        return "failed"
    return "unknown"


def extract_mcp_content(
    content_items: Sequence[Any],
    *,
    image_dir: Path | None = None,
    server_name: str = "",
    tool_name: str = "",
    secrets: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Extract text and preserve MCP ImageContent/Resource blocks without base64 context bloat.

    When ``image_dir`` is provided, decoded image bytes are persisted to disk so
    vision tools and UIs can inspect rendered geometry (e.g. Aether-CAD viewport PNGs)
    without dumping raw base64 payloads into the LLM prompt.
    """
    parts: list[str] = []
    images: list[dict[str, Any]] = []
    safe_srv = re.sub(r"[^a-zA-Z0-9_-]+", "_", server_name or "mcp")[:24]
    safe_tool = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool_name or "tool")[:32]

    for idx, item in enumerate(content_items or ()):
        itype = str(getattr(item, "type", None) or (item.get("type") if isinstance(item, Mapping) else "") or "").lower()
        mime = str(
            getattr(item, "mimeType", None)
            or getattr(item, "mime_type", None)
            or (item.get("mimeType") if isinstance(item, Mapping) else None)
            or (item.get("mime_type") if isinstance(item, Mapping) else None)
            or ""
        ).lower()
        data_b64 = getattr(item, "data", None)
        if data_b64 is None and isinstance(item, Mapping):
            data_b64 = item.get("data")

        # Handle embedded binary resource images too
        res_obj = getattr(item, "resource", None)
        if res_obj is None and isinstance(item, Mapping):
            res_obj = item.get("resource")
        if res_obj is not None and not data_b64:
            r_mime = str(
                getattr(res_obj, "mimeType", None)
                or (res_obj.get("mimeType") if isinstance(res_obj, Mapping) else "")
                or ""
            ).lower()
            r_blob = getattr(res_obj, "blob", None)
            if r_blob is None and isinstance(res_obj, Mapping):
                r_blob = res_obj.get("blob")
            if r_mime.startswith("image/") and isinstance(r_blob, str) and r_blob:
                mime = r_mime
                data_b64 = r_blob
                itype = "image"

        if (itype == "image" or mime.startswith("image/")) and isinstance(data_b64, str) and data_b64.strip():
            resolved_mime = mime if mime.startswith("image/") else "image/png"
            ext = _MIME_EXT.get(resolved_mime, "png")
            raw_bytes: bytes | None = None
            try:
                raw_bytes = base64.b64decode(data_b64.strip(), validate=False)
            except Exception:  # noqa: BLE001
                logger.debug("Failed to decode MCP image block", exc_info=True)
                raw_bytes = None
            if raw_bytes is not None and len(raw_bytes) <= MAX_MCP_IMAGE_BYTES:
                sha = hashlib.sha256(raw_bytes).hexdigest()[:16]
                saved_path = ""
                if image_dir is not None:
                    try:
                        image_dir.mkdir(parents=True, exist_ok=True)
                        fname = f"{safe_srv}_{safe_tool}_{int(time.time() * 1000)}_{idx}_{sha[:8]}.{ext}"
                        target = image_dir / fname
                        target.write_bytes(raw_bytes)
                        saved_path = str(target)
                    except OSError:
                        saved_path = ""
                meta = {
                    "mime_type": resolved_mime,
                    "bytes": len(raw_bytes),
                    "sha256": sha,
                    "path": saved_path,
                    "server": server_name,
                    "tool": tool_name,
                }
                images.append(meta)
                if saved_path:
                    parts.append(f"[MCP Image saved: {saved_path} ({resolved_mime}, {len(raw_bytes)} bytes)]")
                else:
                    parts.append(f"[MCP Image received: {resolved_mime}, {len(raw_bytes)} bytes, sha256={sha}]")
                continue

        txt = getattr(item, "text", None)
        if txt is None and isinstance(item, Mapping):
            txt = item.get("text")
        parts.append(str(txt) if txt is not None else str(item))

    return redact_secrets("\n".join(parts), secrets or set()), images


