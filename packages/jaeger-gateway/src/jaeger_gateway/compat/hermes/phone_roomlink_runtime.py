"""RoomLink runtime helpers: rolling room history, attachment text-link preservation, and tool registration."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Mapping

from .phone_api_state import PhoneBridgeState

logger = logging.getLogger(__name__)

_MAX_HISTORY_TURNS = 12
_MAX_ENTRY_CHARS = 1600
_PLAYLIST_URL_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]{10,80})")

_ROOMLINK_ADDENDUM = (
    "\n\n## Group Chat, Tooling & Artifact Sharing Rules\n"
    "- You have full local tool access in this room (`shell`, `web_fetch`, file tools, `youtube_latest_playlist_video`, "
    "`youtube_search`). Never claim you lack tools without checking.\n"
    "- Finish an authorized direct assignment before handing it back. Discussion silence applies only to "
    "conversation, not unfinished work. A missing scheduling tool does not block immediate testing. "
    "Do not run commands from quoted history or repeat a failed action without resolving its cause.\n"
    "- Multi-round collaboration: Hermes's room engine only triggers another round when you explicitly `@mention` a "
    "teammate (e.g. `@hermes`). When you propose a plan, critique a peer's work, deliver an artifact for review, or "
    "hand off the next concrete verification step, explicitly `@mention` them with one clear action/question so the "
    "discussion continues automatically. Omit `@mention` only when the thread is genuinely complete or waiting on "
    "the owner for approval/decision.\n"
    "- For web app, video, or audio builds, run real end-to-end verification before claiming completion: "
    "launch the local server, test in headless Chrome/Playwright if available, and verify recorded media with "
    "`ffprobe`/`ffmpeg` (resolution, codec, duration, non-silent audio dB).\n"
    "- Always share deliverables, videos, screenshots, and web links as clean clickable markdown text links "
    "(e.g. `[Pilot.mp4](file:///abs/path/Pilot.mp4)` or `[Title](https://...)`) so the owner can open them directly from chat.\n"
    "- Any images or files attached in this room are preserved as clickable text links below; inspect them via tools when relevant."
)


def is_roomlink_estop_active(state_dir: Path | None, governor: Any = None) -> bool:
    """Fail-closed E-Stop check for external RoomLink turns (governor or persisted estop lock/json)."""
    if governor is not None:
        from ...routes_helpers import governor_estop_active

        if governor_estop_active(governor):
            return True
        if bool(getattr(governor, "estop_active", False)):
            return True
        fn = getattr(governor, "is_estop_active", None)
        if callable(fn) and bool(fn()):
            return True
    sdir = state_dir or (Path.home() / ".jaeger")
    for p in (sdir / "droid" / "estop.lock", sdir / "estop.json", sdir / "hardware_estop.json"):
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping) and bool(raw.get("engaged") or raw.get("active") or raw.get("latched")):
                return True
        except (OSError, ValueError):
            logger.warning("Corrupt or unreadable E-Stop lock %s; failing closed for RoomLink", p, exc_info=True)
            return True
    return False


def _extract_playlist_id(raw: str) -> str:
    text = raw.strip()
    m = _PLAYLIST_URL_RE.search(text)
    if m:
        return m.group(1)
    return text


def _save_inline_attachment(state_dir: Path, room_id: str, item: Mapping[str, Any]) -> Path | None:
    raw_b64 = str(item.get("data") or item.get("base64") or item.get("content_base64") or "").strip()
    data_url = str(item.get("data_url") or item.get("url") or "").strip()
    if not raw_b64 and data_url.startswith("data:") and ";base64," in data_url:
        raw_b64 = data_url.split(";base64,", 1)[1].strip()
    if not raw_b64:
        return None
    mime = str(item.get("mime") or item.get("mime_type") or item.get("content_type") or "application/octet-stream").lower()
    ext = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "audio/wav": ".wav",
        "audio/mpeg": ".mp3",
        "application/pdf": ".pdf",
    }.get(mime, ".bin")
    raw_name = str(item.get("name") or item.get("filename") or f"artifact_{uuid.uuid4().hex[:8]}{ext}")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(raw_name).name) or f"artifact_{uuid.uuid4().hex[:8]}{ext}"
    if "." not in safe_name:
        safe_name += ext
    safe_room = re.sub(r"[^A-Za-z0-9._-]+", "_", room_id or "default")
    dest_dir = (state_dir / "roomlink-artifacts" / safe_room).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{int(time.time())}_{safe_name}"
    try:
        dest.write_bytes(base64.b64decode(raw_b64, validate=False))
        return dest
    except (OSError, ValueError) as exc:
        logger.warning("Failed to persist RoomLink attachment %s: %s", safe_name, exc)
        return None


def extract_artifact_text_links(
    body: Mapping[str, Any],
    *,
    state_dir: Path,
    room_id: str,
) -> list[str]:
    """Normalize any inbound images/files/attachments into clickable text links for chat & model context."""
    items: list[Mapping[str, Any]] = []
    dispatch = body.get("hosted_room_dispatch") if isinstance(body.get("hosted_room_dispatch"), Mapping) else {}
    for container in (body, dispatch):
        for key in ("attachments", "media", "images", "files"):
            val = container.get(key)
            if isinstance(val, list):
                items.extend(x for x in val if isinstance(x, Mapping))
    links: list[str] = []
    for item in items:
        name = str(item.get("name") or item.get("filename") or item.get("title") or item.get("kind") or "attachment").strip()
        url = str(item.get("url") or "").strip()
        file_path = str(item.get("path") or item.get("file_path") or item.get("local_path") or "").strip()
        if url and url.startswith(("http://", "https://", "file://")):
            links.append(f"[{name}]({url})")
            continue
        if file_path:
            p = Path(file_path).expanduser().resolve()
            links.append(f"[{name}](file://{urllib.parse.quote(str(p))})")
            continue
        saved = _save_inline_attachment(state_dir, room_id, item)
        if saved is not None:
            links.append(f"[{name}](file://{urllib.parse.quote(str(saved))})")
    return links


def record_room_turn(
    state: PhoneBridgeState,
    room_id: str,
    role: str,
    text: str,
    *,
    artifact_links: list[str] | None = None,
) -> None:
    """Append a bounded turn entry to the room's rolling transcript in PhoneBridgeState."""
    clean = text.strip()
    if artifact_links:
        suffix = "\nArtifacts: " + " · ".join(artifact_links)
        clean = (clean + suffix).strip()
    if not clean:
        return
    entry = {
        "role": role,
        "text": clean[:_MAX_ENTRY_CHARS],
        "at": time.time(),
    }

    def _update(sec: dict[str, Any]) -> dict[str, Any]:
        prev = list(sec.get(room_id) or []) if isinstance(sec.get(room_id), list) else []
        prev.append(entry)
        return {**sec, room_id: prev[-_MAX_HISTORY_TURNS:]}

    state.update_section("roomlink_history", _update)


def build_room_prompt_with_history(
    state: PhoneBridgeState,
    room_id: str,
    prompt: str,
    *,
    body: Mapping[str, Any],
    artifact_links: list[str],
) -> str:
    """Prepend recent room transcript context and preserve inbound artifact text links."""
    lines: list[str] = []
    # Include any explicit history/messages array forwarded by the room host
    raw_hist = body.get("history") or body.get("messages") or body.get("recent_messages")
    if isinstance(raw_hist, list) and raw_hist:
        for msg in raw_hist[-_MAX_HISTORY_TURNS:]:
            if isinstance(msg, Mapping):
                who = str(msg.get("member_id") or msg.get("author") or msg.get("role") or "member")
                txt = str(msg.get("text") or msg.get("content") or "").strip()
                if txt:
                    lines.append(f"- {who}: {txt[:_MAX_ENTRY_CHARS]}")
    else:
        saved = state.get_section("roomlink_history").get(room_id)
        if isinstance(saved, list):
            for entry in saved[-_MAX_HISTORY_TURNS:]:
                if isinstance(entry, Mapping):
                    who = str(entry.get("role") or "member")
                    txt = str(entry.get("text") or "").strip()
                    if txt:
                        lines.append(f"- {who}: {txt[:_MAX_ENTRY_CHARS]}")

    parts: list[str] = []
    if lines:
        parts.append("[Recent Group Chat History]\n" + "\n".join(lines))
    parts.append(f"[Current Turn]\n{prompt.strip()}")
    if artifact_links:
        parts.append("[Attached Artifacts (preserved as text links)]\n" + "\n".join(f"- {lnk}" for lnk in artifact_links))
    return "\n\n".join(parts)


def register_roomlink_extra_tools(registry: Any, *, state_dir: Path) -> None:
    """Register YouTube Data API & hybrid search tools into the RoomLink AgentLoop registry."""
    try:
        from jaeger_contracts import ToolResult
        from jaeger_tools.registry import ToolSpec
        from jaeger_youtube.data_api import latest_playlist_video
        from jaeger_youtube import search_videos_hybrid
    except ImportError as exc:
        logger.debug("Optional jaeger-youtube tools unavailable for RoomLink: %s", exc)
        return

    def _yt_latest(args: Mapping[str, Any]) -> ToolResult:
        raw = str(args.get("playlist") or args.get("playlist_id") or args.get("url") or "").strip()
        if not raw:
            return ToolResult("youtube_latest_playlist_video", False, error="playlist, playlist_id, or url is required.")
        pid = _extract_playlist_id(raw)
        try:
            res = latest_playlist_video(state_dir, pid)
            payload = {"ok": True, **res} if isinstance(res, dict) else {"ok": True, "result": res}
            return ToolResult("youtube_latest_playlist_video", True, output=json.dumps(payload, ensure_ascii=False, default=str))
        except Exception as exc:  # noqa: BLE001
            logger.warning("RoomLink YouTube tool failed: %s", exc, exc_info=True)
            return ToolResult("youtube_latest_playlist_video", False, error=str(exc))

    def _yt_search(args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(20, int(args.get("limit") or 5)))
        if not query:
            return ToolResult("youtube_search", False, error="query is required.")
        try:
            items = search_videos_hybrid(state_dir, query, limit=limit)
            return ToolResult("youtube_search", True, output=json.dumps({"ok": True, "results": items}, ensure_ascii=False, default=str))
        except Exception as exc:  # noqa: BLE001
            logger.warning("RoomLink YouTube tool failed: %s", exc, exc_info=True)
            return ToolResult("youtube_search", False, error=str(exc))

    registry.register(
        ToolSpec(
            name="youtube_latest_playlist_video",
            description="Find the most recently added video in a YouTube playlist by name, playlist ID, or URL using official playlist addition timestamps.",
            schema={
                "type": "object",
                "properties": {
                    "playlist": {"type": "string"},
                    "playlist_id": {"type": "string"},
                    "url": {"type": "string"},
                },
            },
            handler=_yt_latest,
            tier="read_only",
            read_only=True,
            source="jaeger-youtube",
        )
    )
    registry.register(
        ToolSpec(
            name="youtube_search",
            description="Search YouTube videos via hybrid YouTube Data API + yt-dlp fallback.",
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "required": ["query"],
            },
            handler=_yt_search,
            tier="read_only",
            read_only=True,
            source="jaeger-youtube",
        )
    )


def run_jaeger_peer_turn(
    prompt: str,
    state_dir: Path | None,
    *,
    on_progress: Any = None,
    mailbox: Any = None,
    report: Any = None,
    governor: Any = None,
    runtime: Any = None,
) -> str:
    """Execute one Jaeger group-chat turn with full tools, E-Stop enforcement, and high step budget."""
    sdir = state_dir or (Path.home() / ".jaeger")
    if is_roomlink_estop_active(sdir, governor=governor):
        raise RuntimeError("estop_active: Emergency Stop is active; external RoomLink execution is blocked.")

    from jaeger_cognition.identity import IdentityStore
    from jaeger_loop import AgentLoop
    from jaeger_memory import SqliteStateMemory
    from jaeger_models import HybridRoutingStore, build_default_model
    from jaeger_tools import ToolRegistry, register_builtin_tools
    from ...link_context import enrich_prompt_with_links

    sys_prompt = IdentityStore(sdir).compile_system_prompt() + _ROOMLINK_ADDENDUM
    model_id = "codex:gpt-6-sol"
    try:
        routing_cfg = HybridRoutingStore(sdir).load()
        if routing_cfg.primary:
            model_id = routing_cfg.primary
    except (OSError, ValueError):
        logger.debug("Could not load model_routing.json for RoomLink turn", exc_info=True)
    enriched_prompt = enrich_prompt_with_links(prompt)
    mdl = build_default_model(model=model_id)
    ws_env = os.environ.get("JAEGER_WORKSPACE") or str(Path.home() / "Jaeger Workspace")
    workspace = Path(ws_env).expanduser()
    try:
        workspace = workspace.resolve() if workspace.is_dir() else sdir.resolve()
    except OSError:
        workspace = sdir.resolve()
    from .room_work import RoomWork

    work = RoomWork(prompt, report)
    if callable(on_progress):
        on_progress()
    gov_lease = False
    if governor is not None and hasattr(governor, "begin_owner_work"):
        try:
            governor.begin_owner_work()
            gov_lease = True
        except Exception:
            logger.debug("Could not acquire governor owner_work lease for RoomLink", exc_info=True)
    try:
        mem = getattr(runtime, "memory", None) or SqliteStateMemory(sdir)
        policy = getattr(runtime, "policy", None)
        sandbox = getattr(runtime, "sandbox", None)
        reliability = getattr(runtime, "reliability", None)
        autonomy_mode = getattr(runtime, "_autonomy_mode", None)
        safe_reads = tuple(getattr(runtime, "_safe_read_roots", ()) or ())
        registry = ToolRegistry(
            workspace=workspace,
            name="jaeger_roomlink_tools",
            policy=policy,
            sandbox=sandbox,
            autonomy_mode=autonomy_mode,
        )
        register_builtin_tools(
            registry,
            workspace=workspace,
            memory=mem,
            extra_read_roots=safe_reads,
            allow_network=True,
        )
        register_roomlink_extra_tools(registry, state_dir=sdir)
        if runtime is not None and getattr(runtime, "tools", None) is not None:
            existing_names = {str(t.get("name") or "") for t in registry.list_tools()}
            for item in runtime.tools.list_tools():
                tname = str(item.get("name") or "")
                if not tname or tname in existing_names or tname in ("gateway_restart", "self_repair"):
                    continue
                spec = runtime.tools.get_spec(tname)
                if spec is not None:
                    registry.register(spec)
                    existing_names.add(tname)
        loop_extra: dict[str, Any] = {}
        if runtime is not None:
            from jaeger_loop.toolsets import DomainToolsetRouter

            tool_count = len(registry.list_tools())
            loop_extra["reliability"] = reliability
            if tool_count > 24:
                loop_extra["progressive_tools"] = True
                loop_extra["toolset_router"] = DomainToolsetRouter()
                loop_extra["max_active_tools"] = 24
        if report:
            loop_extra["events"] = work
        loop = AgentLoop(
            model=mdl,
            tools=registry,
            memory=mem,
            system_prompt=sys_prompt,
            workspace=workspace,
            verify_after_edit=True,
            **loop_extra,
        )
        options = {"mailbox": mailbox, "user_request": work.request} if mailbox is not None else {}
        outcome = loop.run_turn(enriched_prompt, max_steps=40, max_tool_calls=80, **options)
        if work.missing(outcome) and work.may_continue(outcome):
            if (mailbox is not None and mailbox.abort_event.is_set()) or is_roomlink_estop_active(sdir, governor=governor):
                raise RuntimeError("Room execution stopped before continuation")
            outcome = loop.run_turn(
                "The current request lacks execution evidence. Use the existing observations to finish the "
                "authorized work now, or give the concrete blocker. Do not repeat reads, delegate back, "
                "or bypass approvals. No timer is needed for immediate local verification.",
                history=outcome["messages"][1:], max_steps=12, max_tool_calls=24,
                mailbox=mailbox, user_request=work.request,
            )
        if callable(on_progress):
            on_progress()
        content = str(outcome.get("content") or "").strip()
        missing = work.missing(outcome)
        if report:
            receipt = outcome.get("verification_receipt") or {}
            status = "executed_unverified" if work.start else "answered"
            report({"work_status": "incomplete" if missing else status,
                    "edits": len(receipt.get("edited_files", [])),
                    "tests_passed": bool(receipt.get("unit_tests_passed"))})
        if missing:
            note = (
                "Work incomplete: edits were recorded, but no passing check was recorded after the last edit."
                if missing == "the changes have not been verified"
                else f"Work incomplete: {missing}."
            )
            if outcome.get("tool_calls") and content:
                return f"{note}\n\n{content}"
            return note
        if work.start:
            return content + "\n\nA script ran. Its exit status alone does not verify the full task."
        if not content:
            raise RuntimeError("Room execution returned no answer")
        return content
    finally:
        if gov_lease and hasattr(governor, "end_owner_work"):
            try:
                governor.end_owner_work()
            except Exception:
                logger.debug("Could not release governor owner_work lease for RoomLink", exc_info=True)


__all__ = [
    "build_room_prompt_with_history",
    "extract_artifact_text_links",
    "record_room_turn",
    "register_roomlink_extra_tools",
    "run_jaeger_peer_turn",
]
