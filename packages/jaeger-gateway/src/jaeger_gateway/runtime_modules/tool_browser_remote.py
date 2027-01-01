"""Supervised browser, YouTube browse session, inline chat media, browser open, and remote SSH exec."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
import threading
import uuid
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION
from ..store import MAIN_CHAT_SESSION_ID
from ..supervised_browser import SupervisedBrowser
import logging

logger = logging.getLogger(__name__)

CHAT_MEDIA_TYPES: dict[str, tuple[str, str]] = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".gif": ("image", "image/gif"),
    ".mp4": ("video", "video/mp4"),
    ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"),
    ".m4v": ("video", "video/x-m4v"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".m4a": ("audio", "audio/mp4"),
    ".ogg": ("audio", "audio/ogg"),
}
MAX_CHAT_MEDIA_BYTES = 250 * 1024 * 1024


_BROWSER_INIT = threading.Lock()


def supervised_browser(rt: Any) -> SupervisedBrowser:
    """Lazily create the supervised browser policy over the auto-managed or env-configured worker."""
    with _BROWSER_INIT:
        if rt._supervised_browser_instance is not None:
            return rt._supervised_browser_instance
        client = rt.browser_manager.ensure_client()
        rt._supervised_browser_instance = SupervisedBrowser(
            client,
            estop_active=lambda: bool(rt.governor.snapshot().get("estop_active")),
        )
        return rt._supervised_browser_instance


def grant_supervised_browser(rt: Any, session_id: str, url: str, interactive: bool = False) -> dict[str, Any]:
    return supervised_browser(rt).grant(session_id, url, interactive=bool(interactive))


def stop_supervised_browser(rt: Any, session_id: str) -> dict[str, Any]:
    return supervised_browser(rt).stop(session_id)


def supervised_browser_status(rt: Any, session_id: str | None = None) -> dict[str, Any]:
    """Return local Chromium worker status and (optionally) session supervision state without launching Chromium."""
    worker = rt.browser_manager.status()
    if session_id is None:
        return {"worker": worker}
    inst = getattr(rt, "_supervised_browser_instance", None)
    if inst is None:
        return {
            "worker": worker,
            "session": {
                "session_id": session_id,
                "stopped": False,
                "in_flight": 0,
                "total_grants_used": 0,
                "max_total_grants": 12,
                "max_active_grants": 3,
                "grant_ttl_s": 600.0,
                "active_grants": [],
            },
        }
    return {"worker": worker, "session": inst.session_status(session_id)}


def execute_supervised_browser_action(
    rt: Any,
    session_id: str,
    action: str,
    direction: str = "down",
    *,
    selector: str = "",
    element: int | None = None,
    text: str = "",
    page_id: str = "",
) -> dict[str, Any]:
    return supervised_browser(rt).execute(
        session_id,
        owner=True,
        page_id=page_id,
        action=action,
        direction=direction,
        selector=selector,
        element=element,
        text=text,
    )


def revoke_supervised_browser_grant(rt: Any, session_id: str, page_id: str) -> dict[str, Any]:
    return supervised_browser(rt).revoke(session_id, page_id)


def supervised_browser_tool(
    rt: Any,
    action: str,
    direction: str = "down",
    *,
    selector: str = "",
    element: int | None = None,
    text: str = "",
) -> Any:
    session_id = _TRUSTED_SUPERVISED_SESSION.get()
    if not session_id:
        raise RuntimeError("supervised_browser requires a trusted owner session binding")
    return supervised_browser(rt).execute(
        session_id,
        action=action,
        direction=direction,
        selector=selector,
        element=element,
        text=text,
    )


def youtube_browse_session(rt: Any) -> Any:
    from ..director_bridge import require_director

    studio = require_director(rt)
    from jaeger_youtube.browse import YouTubeBrowserSession

    if studio.browser_session is not None:
        return studio.browser_session
    client = getattr(rt, "youtube_browser_manager", rt.browser_manager).ensure_client()
    studio.browser_session = YouTubeBrowserSession(
        client,
        estop_active=lambda: bool(rt.governor.snapshot().get("estop_active")),
    )
    return studio.browser_session


def emit_sidebar_browser_open(rt: Any, url: str, *, title: str = "", autoplay: bool = True) -> dict[str, Any]:
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = str(run_ctx.get("session_id") or "")
    hub = run_ctx.get("hub") or getattr(rt, "hub", None)
    if not sid or hub is None:
        return {"queued": False, "error": "No active chat session."}
    payload = {"url": url, "title": title, "autoplay": bool(autoplay), "ts": time.time(),
               "action_id": uuid.uuid4().hex, "request_id": str(run_ctx.get("request_id") or "")}
    gen = int(run_ctx.get("generation") or 0)
    try:
        hub.publish(sid, "browser.open", payload, **({"generation": gen} if gen else {}))
    except Exception:
        logger.warning("Could not request a session browser view", exc_info=True)
        return {"queued": False, "error": "Browser view request failed."}
    return {"queued": True, **payload}


def youtube_browse(rt: Any, action: str, *, url: str, direction: str, approval: str | None) -> Any:
    session = youtube_browse_session(rt)
    if action == "approve":
        return {"approval": session.approve("owner_authorized_youtube_browse")}
    if action == "stop":
        from ..director_bridge import require_director

        require_director(rt).close()
        return {"stopped": True}
    if action == "open":
        res = session.open(url, approval=approval or "")
        emit_sidebar_browser_open(rt, url, title="YouTube", autoplay=True)
        return res
    if action == "scroll_once":
        return session.scroll_once(direction, approval=approval or "")
    if action == "observe":
        return session.observe()
    raise ValueError(f"unknown youtube_browse action: {action!r}")


def send_chat_media_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    raw_path = str(args.get("path") or "").strip()
    if not raw_path:
        return {"ok": False, "error": "path is required"}
    cand = Path(raw_path).expanduser()
    src = cand.resolve() if cand.is_absolute() else (rt.workspace / cand).resolve()
    low_parts = {p.lower() for p in src.parts}
    if low_parts & {".ssh", ".aws", ".gnupg"} or (
        ".jaeger" in low_parts and any(k in str(src).lower() for k in ("secrets", "token", "keychain", ".env"))
    ):
        return {"ok": False, "error": "Refused: protected secret path cannot be attached to chat."}
    if not src.is_file():
        return {"ok": False, "error": f"File not found: {src}"}
    ext = src.suffix.lower()
    kind_mime = CHAT_MEDIA_TYPES.get(ext)
    if kind_mime is None:
        supported = ", ".join(sorted(CHAT_MEDIA_TYPES))
        return {"ok": False, "error": f"Unsupported media type {ext!r}. Supported: {supported}"}
    size_bytes = src.stat().st_size
    if size_bytes <= 0:
        return {"ok": False, "error": f"File is empty: {src}"}
    if size_bytes > MAX_CHAT_MEDIA_BYTES:
        return {
            "ok": False,
            "error": f"File is too large for inline chat ({size_bytes // (1024 * 1024)} MB > 250 MB limit).",
        }

    kind, mime = kind_mime
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = str(run_ctx.get("session_id") or MAIN_CHAT_SESSION_ID)
    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sid)[:80] or MAIN_CHAT_SESSION_ID
    media_dir = (rt.state_dir / "media" / safe_sid).resolve()
    media_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", src.stem).strip("._")[:48] or kind
    dest = media_dir / f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}_{safe_stem}{ext}"
    shutil.copy2(src, dest)

    title = str(args.get("title") or "").strip()[:160] or src.name
    caption = str(args.get("caption") or "").strip()[:500]
    item = {
        "kind": kind,
        "session_id": safe_sid,
        "name": dest.name,
        "url": f"/agent/media/{safe_sid}/{dest.name}",
        "gateway_url": f"/v1/media/{safe_sid}/{dest.name}",
        "mime": mime,
        "size_bytes": size_bytes,
        "title": title,
        "caption": caption,
        "source_path": str(src),
    }
    outbound = run_ctx.get("outbound_media")
    if isinstance(outbound, list):
        outbound.append(dict(item))
    hub = run_ctx.get("hub") or rt.hub
    gen = run_ctx.get("generation")
    try:
        hub.publish(
            sid,
            "media.attached",
            {"request_id": run_ctx.get("request_id"), "media": item},
            generation=gen,
        )
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return {"ok": True, **item}


def open_in_browser_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    raw = str(args.get("url") or "").strip()
    if not raw:
        return {"ok": False, "error": "url is required"}
    if "://" not in raw:
        low = raw.lower()
        if low.startswith(("localhost", "127.0.0.1", "[::1]")):
            raw = "http://" + raw
        else:
            raw = "https://" + raw
    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": "Only valid http:// or https:// URLs can be opened."}
    if parsed.username or parsed.password:
        return {"ok": False, "error": "URLs with embedded credentials are not allowed."}
    target = str(args.get("target") or "sidebar").strip().lower()
    title = str(args.get("title") or "").strip()
    autoplay = bool(args.get("autoplay", True))

    if target in ("safari", "system"):
        cmd = ["/usr/bin/open", "-a", "Safari", raw] if target == "safari" else ["/usr/bin/open", raw]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            if proc.returncode != 0 and target == "safari":
                proc = subprocess.run(["/usr/bin/open", raw], capture_output=True, text=True, timeout=8)
            if proc.returncode != 0:
                return {
                    "ok": False,
                    "opened_in": target,
                    "url": raw,
                    "error": (proc.stderr or proc.stdout or f"open exited with {proc.returncode}").strip(),
                }
            if target == "safari":
                try:
                    subprocess.run(
                        ["/usr/bin/osascript", "-e", 'tell application "Safari" to activate'],
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            return {
                "ok": True,
                "opened_in": target,
                "url": raw,
                "title": title,
                "message": f"Opened directly in macOS {'Safari' if target == 'safari' else 'default browser'}.",
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return {"ok": False, "opened_in": target, "url": raw, "error": str(exc)}

    request = emit_sidebar_browser_open(rt, raw, title=title, autoplay=autoplay)
    return {
        "ok": False, "opened_in_sidebar": False, "url": raw,
        "action_id": request.get("action_id"),
        "status": "awaiting_owner" if request["queued"] else "failed",
        "message": request.get("error") or (
            "Browser view requested. Navigation is unconfirmed. Wait for the owner's grant. "
            "Use supervised_browser observe to verify the page. Do not retry or report that it opened."
        ),
    }


def remote_exec(
    rt: Any,
    *,
    host: str,
    command: str,
    timeout_s: float = 30.0,
    background: bool = False,
    log_file: str = "",
    shell: str = "auto",
) -> dict[str, Any]:
    if rt.governor.snapshot().get("estop_active"):
        raise RuntimeError("Remote SSH execution is blocked while E-Stop is active.")
    clean_host = (host or "").strip()
    clean_cmd = (command or "").strip()
    if not clean_host:
        raise ValueError("host (or alias/target) is required for remote_exec — call remote_discover to list available hosts.")
    if not clean_cmd:
        raise ValueError("command is required for remote_exec.")
    if background or log_file or (shell and shell != "auto"):
        return rt.ssh_backend.run(
            clean_cmd,
            host_alias=clean_host,
            timeout_s=timeout_s,
            background=background,
            log_file=log_file,
            shell=shell,
        )
    return rt.ssh_backend.run(clean_cmd, host_alias=clean_host, timeout_s=timeout_s)
