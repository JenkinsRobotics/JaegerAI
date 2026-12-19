"""Modular aiohttp route registrations for runs, steering, SSE/global event streams, approvals, evidence, and supervised browser grants."""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from aiohttp import web

from .client_controls import ClientControls
from .routes_helpers import (
    ApprovalAudience,
    external_session_guard,
    is_owner_actor,
    optional_json_body,
    owner_local_only,
    strict_json_object,
)
from .store import MAIN_CHAT_SESSION_ID, RequestConflictError
from .stream import format_sse

MAX_RUN_IMAGES = 6
MAX_RUN_IMAGE_BYTES = 4 * 1024 * 1024
MAX_RUN_FILES = 6
MAX_RUN_FILE_BYTES = 25 * 1024 * 1024
MAX_INLINE_TEXT_BYTES = 256 * 1024
MAX_INLINE_TEXT_CHARS = 6000
_TEXT_FILE_EXTS = frozenset({
    ".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".csv", ".tsv", ".log", ".xml", ".html", ".htm", ".css", ".js", ".jsx", ".ts", ".tsx",
    ".py", ".rs", ".go", ".c", ".cc", ".cpp", ".h", ".hpp", ".ino", ".java", ".kt", ".swift",
    ".sh", ".zsh", ".bash", ".sql", ".env", ".gitignore", ".dockerfile", ".gcode", ".scad",
})


def _uploads_root(store: Any) -> Path:
    raw_db = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
    if raw_db and str(raw_db) != ":memory:":
        base = Path(str(raw_db)).expanduser().resolve().parent / "uploads"
    else:
        base = Path(tempfile.gettempdir()) / "jaeger_uploads"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _save_run_files(store: Any, sid: str, raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sid or "session")[:80] or "session"
    session_dir = _uploads_root(store) / safe_sid
    session_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, Any]] = []
    stamp = int(time.time() * 1000)
    for idx, item in enumerate(raw[:MAX_RUN_FILES]):
        if not isinstance(item, dict):
            continue
        orig_name = Path(str(item.get("name") or f"attachment_{idx + 1}")).name
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", orig_name).strip("._") or f"attachment_{idx + 1}"
        raw_data = str(item.get("data") or item.get("dataUrl") or "").strip()
        if not raw_data:
            continue
        b64_payload = (raw_data.split(",", 1)[1] if raw_data.startswith("data:") and "," in raw_data else raw_data).strip()
        if not b64_payload:
            continue
        try:
            file_bytes = base64.b64decode(b64_payload, validate=True)
        except (ValueError, binascii.Error):
            continue
        if not file_bytes or len(file_bytes) > MAX_RUN_FILE_BYTES:
            continue
        dest = session_dir / f"{stamp}_{idx}_{safe_name[:120]}"
        dest.write_bytes(file_bytes)
        excerpt = ""
        ext = Path(safe_name).suffix.lower()
        if len(file_bytes) <= MAX_INLINE_TEXT_BYTES and (ext in _TEXT_FILE_EXTS or b"\x00" not in file_bytes[:4096]):
            try:
                decoded = file_bytes.decode("utf-8")
                if decoded.strip():
                    excerpt = decoded[:MAX_INLINE_TEXT_CHARS]
                    if len(decoded) > MAX_INLINE_TEXT_CHARS:
                        excerpt += "\n... [truncated; full file saved on disk]"
            except UnicodeDecodeError:
                excerpt = ""
        saved.append({"name": orig_name, "size": len(file_bytes), "path": str(dest), "excerpt": excerpt})
    return saved


def _clean_image_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw[:MAX_RUN_IMAGES]:
        if not isinstance(item, str):
            continue
        data = (item.split(",", 1)[1] if item.startswith("data:") and "," in item else item).strip()
        if not data:
            continue
        try:
            raw_bytes = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error):
            continue
        if not raw_bytes or len(raw_bytes) > MAX_RUN_IMAGE_BYTES:
            continue
        if not (raw_bytes[:3] == b"\xff\xd8\xff" or raw_bytes[:8] == b"\x89PNG\r\n\x1a\n"):
            continue
        out.append(base64.b64encode(raw_bytes).decode("ascii"))
    return out


def _save_run_images(store: Any, sid: str, images: list[str]) -> list[dict[str, Any]]:
    if not images:
        return []
    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sid or "session")[:80] or "session"
    session_dir = _uploads_root(store) / safe_sid
    session_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, Any]] = []
    stamp = int(time.time() * 1000)
    for idx, b64 in enumerate(images[:MAX_RUN_IMAGES]):
        try:
            raw_bytes = base64.b64decode(b64, validate=True)
        except (ValueError, binascii.Error):
            continue
        if not raw_bytes:
            continue
        is_png = raw_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        ext = "png" if is_png else "jpg"
        mime = "image/png" if is_png else "image/jpeg"
        fname = f"{stamp}_img_{idx + 1}.{ext}"
        dest = session_dir / fname
        dest.write_bytes(raw_bytes)
        saved.append({"index": idx + 1, "name": fname, "session_id": safe_sid, "size": len(raw_bytes), "mime": mime, "path": str(dest)})
    return saved


def register_runs_ws_routes(
    app: web.Application,
    *,
    store: Any,
    coordinator: Any,
    hub: Any,
    global_bus: Any = None,
    evidence_store: Any = None,
    browser_grant: Callable[[str, str], dict[str, Any]] | None = None,
    browser_stop: Callable[[str], dict[str, Any]] | None = None,
    approval_guard: Callable[[Mapping[str, Any], str], str | None] | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    on_approvals_polled: Callable[[], None] | None = None,
    auto_review_history: Callable[[int], list[dict[str, Any]]] | None = None,
    auto_review_tester: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/sessions/{id}/runs*`, `/events`, `/steer`, `/v1/events/*`, `/v1/approvals*`, and `/v1/evidence*`."""

    async def submit_run(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        images = _clean_image_list(body.get("images"))
        saved_images = _save_run_images(store, sid, images) if images else []
        saved_files = _save_run_files(store, sid, body.get("files"))
        if not prompt and not images and not saved_files:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        if not prompt:
            if saved_files and images:
                prompt = "Please inspect the attached images and files."
            elif saved_files:
                prompt = "Please inspect the attached file(s)."
            else:
                prompt = "Please inspect the attached image(s)."
        if saved_files:
            attachment_blocks: list[str] = []
            for f in saved_files:
                kb = max(1, round(f["size"] / 1024))
                header = f"[Attached file: {f['name']} ({kb} KB) — saved at {f['path']}]"
                attachment_blocks.append(f"{header}\n```\n{f['excerpt']}\n```" if f["excerpt"] else header)
            prompt = f"{prompt}\n\n" + "\n\n".join(attachment_blocks)
        try:
            controls = ClientControls.parse(body.get("client_controls"))
        except ValueError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)
        req_id = body.get("request_id")
        strategy = str(body.get("multitask_strategy") or "enqueue")
        if strategy.strip().lower() == "steer":
            if controls.offline_only:
                return web.json_response({"ok": False, "error": "An offline request must run as its own turn."}, status=409)
            return web.json_response(coordinator.steer(sid, prompt), status=202)
        character_id = str(body["character_id"]).strip() if "character_id" in body and body["character_id"] is not None else None
        agent_id = str(body["agent_id"]).strip() if "agent_id" in body and body["agent_id"] is not None else None
        embodiment = str(body["embodiment"]).strip() if "embodiment" in body and body["embodiment"] is not None else None
        try:
            rid, fut = coordinator.submit(
                sid, prompt, request_id=req_id, multitask_strategy=strategy,
                owner_schedule_proposal_allowed=owner_local_only(request),
                images=images, image_attachments=saved_images,
                character_id=character_id, agent_id=agent_id, embodiment=embodiment,
                client_controls=body.get("client_controls"), voice_mode=bool(body.get("voice_mode")),
            )
        except (RequestConflictError, RuntimeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        if body.get("wait"):
            res = await asyncio.to_thread(fut.result, 180.0)
            return web.json_response({"ok": True, "request_id": rid, "result": res, "images": saved_images})
        q_state = coordinator.queue_state(sid)
        return web.json_response({
            "ok": True, "request_id": rid, "status": "queued", "queue": q_state["queue"],
            "attachments": [{"name": f["name"], "size": f["size"], "path": f["path"]} for f in saved_files]
            + [{"name": img["name"], "size": img["size"], "path": img["path"], "kind": "image"} for img in saved_images],
            "images": saved_images,
        }, status=202)

    async def get_session_run(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        row = store.get_request(request.match_info["request_id"])
        if row is None or row["session_id"] != sid:
            return web.json_response({"error": "Run not found"}, status=404)
        row["result"].pop("acp_continuation", None)
        return web.json_response({"ok": True, **row})

    async def get_session_queue(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, **coordinator.queue_state(sid)})

    async def list_live_tasks(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Work history requires owner access."}, status=403)
        sid = request.query.get("session_id") or MAIN_CHAT_SESSION_ID
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        queue = {item["request_id"]: item for item in coordinator.queue_state(sid)["queue"]}
        running, recent = [], []
        for item in await asyncio.to_thread(store.list_chat_work, sid):
            queued = queue.get(item["request_id"])
            if queued:
                prompt = queued.get("prompt") or ""
                if prompt.startswith("[In character: ") and "]\n\n" in prompt:
                    prompt = prompt.split("]\n\n", 1)[1]
                item["title"] = " ".join(prompt.split())[:160] or item["title"]
            (running if item["status"] in ("running", "queued") else recent).append(item)
        return web.json_response({"ok": True, "running": running, "recent": recent})

    async def steer_session(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Steering requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        try:
            controls = ClientControls.parse(body.get("client_controls"))
        except ValueError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)
        if controls.offline_only:
            return web.json_response({"ok": False, "error": "An offline request must run as its own turn."}, status=409)
        return web.json_response(coordinator.steer(sid, prompt, existing_only=body.get("existing_only") is True), status=202)

    async def cancel_queued_run(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Queue management requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        rid = request.match_info["request_id"]
        if not coordinator.cancel_queued(sid, rid):
            return web.json_response({"ok": False, "error": "queued item not found"}, status=404)
        return web.json_response({"ok": True, "cancelled": rid, **coordinator.queue_state(sid)})

    async def promote_queued_run(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Steering requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        res = coordinator.promote_queued_to_steer(sid, request.match_info["request_id"])
        if res.get("conflict"):
            return web.json_response(res, status=409)
        return web.json_response(res, status=202 if res.get("ok") else 404)

    async def cancel_active_run(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Cancel requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "Stopped by owner")
        return web.json_response(coordinator.cancel_active(sid, reason=reason))

    async def grant_supervised_browser(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser grants are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_grant is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        url = body.get("url")
        if not isinstance(url, str) or not url.strip():
            return web.json_response({"ok": False, "error": "url is required and must be a string"}, status=400)
        interactive = bool(body.get("interactive", False))
        try:
            result = await (asyncio.to_thread(browser_grant, sid, url.strip(), True) if interactive else asyncio.to_thread(browser_grant, sid, url.strip()))
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "browser grant failed"}, status=400)
        return web.json_response({"ok": True, "grant": result})

    async def stop_supervised_browser(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser stop is owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_stop is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            result = await asyncio.to_thread(browser_stop, sid)
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "browser stop failed"}, status=400)
        return web.json_response({"ok": True, "stopped": result})

    async def stream_events(request: web.Request) -> web.StreamResponse:
        audience = ApprovalAudience.from_request(request)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        last_id_raw = (request.headers.get("Last-Event-ID") or request.query.get("after_seq") or "0").strip()
        live_tail = last_id_raw.lower() == "latest"
        try:
            after_seq = 0 if live_tail else max(0, int(last_id_raw))
        except ValueError:
            after_seq = 0
        once = request.query.get("once") in ("1", "true", "yes")
        resp = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )
        await resp.prepare(request)
        items = hub.replay_after(sid, after_seq=after_seq)
        cursor = items[-1]["seq"] if items else after_seq
        if not live_tail:
            for ev in items:
                if not audience.visible(ev):
                    continue
                await resp.write(format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"]).encode("utf-8"))
        if once:
            await resp.write_eof()
            return resp
        try:
            while True:
                nxt = await hub.wait_for_events_async(sid, cursor, timeout=10.0)
                if not nxt:
                    await resp.write(b": keepalive\n\n")
                    continue
                for ev in nxt:
                    cursor = max(cursor, int(ev["seq"]))
                    if audience.visible(ev):
                        await resp.write(format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"]).encode("utf-8"))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    async def stream_global_events(request: web.Request) -> web.StreamResponse:
        audience = ApprovalAudience.from_request(request)
        if global_bus is None:
            return web.json_response({"ok": False, "error": "global event bus unavailable"}, status=501)
        raw_after = request.headers.get("Last-Event-ID") or request.query.get("after_seq") or "0"
        try:
            after_seq = max(0, int(raw_after))
        except ValueError:
            after_seq = 0
        resp = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )
        await resp.prepare(request)
        q, _ = global_bus.subscribe()
        try:
            if after_seq > 0:
                for ev in global_bus.recent(after_seq=after_seq, limit=40):
                    if audience.visible(ev):
                        await resp.write(format_sse(event=str(ev["event"]), data=ev["payload"], seq=int(ev["seq"])).encode("utf-8"))
            else:
                await resp.write(format_sse(event="global.connected", data={"seq": global_bus.latest_seq(), "timestamp": time.time()}, seq=global_bus.latest_seq()).encode("utf-8"))
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    if audience.visible(ev):
                        await resp.write(format_sse(event=str(ev["event"]), data=ev["payload"], seq=int(ev["seq"])).encode("utf-8"))
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError, OSError):
            pass
        finally:
            global_bus.unsubscribe(q)
        return resp

    async def list_recent_global_events(request: web.Request) -> web.Response:
        summary = request.query.get("summary") == "1"
        if summary and (not owner_local_only(request) or request.headers.get("Sec-Fetch-Site") != "same-origin"):
            return web.json_response({"error": "Local owner access required."}, status=403)
        if summary and global_bus is None:
            return web.json_response({"available": False}, headers={"Cache-Control": "no-store"})
        if global_bus is None:
            return web.json_response({"ok": True, "events": [], "latest_seq": 0})
        try:
            after_seq = max(0, int(request.query.get("after_seq") or "0"))
            limit = max(1, min(int(request.query.get("limit") or "40"), 120))
        except ValueError:
            after_seq, limit = 0, 40
        audience = ApprovalAudience.from_request(request)
        events = [ev for ev in global_bus.recent(after_seq=after_seq, limit=limit) if audience.visible(ev)]
        if summary:
            headings = [{key: row[key] for key in ("seq", "timestamp", "event")} for row in events]
            return web.json_response({"available": True, "events": headings}, headers={"Cache-Control": "no-store"})
        return web.json_response({"ok": True, "latest_seq": global_bus.latest_seq(), "events": events})

    async def list_approvals(request: web.Request) -> web.Response:
        audience = ApprovalAudience.from_request(request)
        if not audience.allowed:
            return web.json_response({"ok": False, "error": "Approval authority required."}, status=403)
        if on_approvals_polled is not None:
            try:
                on_approvals_polled()
            except Exception:  # noqa: BLE001
                pass
        approvals = store.list_pending_approvals(session_id=request.query.get("session_id"))
        approvals = [row for row in approvals if audience.accepts(row)
                     and external_session_guard(store, request, str(row["session_id"])) is None]
        return web.json_response({"ok": True, "approvals": approvals})

    async def resolve_approval(request: web.Request) -> web.Response:
        audience = ApprovalAudience.from_request(request)
        if not audience.allowed:
            return web.json_response({"ok": False, "error": "Approval authority required."}, status=403)
        aid = request.match_info["approval_id"]
        existing = store.get_approval(aid)
        if existing is None or existing["status"] != "pending" or not audience.accepts(existing) or external_session_guard(store, request, str(existing["session_id"])) is not None:
            return web.json_response({"ok": False, "error": "approval not found or already resolved"}, status=404)
        schedule_proposal = existing["tool_name"] == "schedule-proposal"
        owner_local = audience.local
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if schedule_proposal:
            if body.get("decision") not in ("approve", "deny") or not set(body) <= {"decision", "note"}:
                return web.json_response({"ok": False, "error": "decision must be approve or deny"}, status=400)
        elif (
            ("session_id" in body and body["session_id"] != existing["session_id"])
            or ("execution_generation" in body and (
                type(body["execution_generation"]) is not int
                or body["execution_generation"] != existing["execution_generation"]
            ))
        ):
            return web.json_response({"ok": False, "error": "stale or unrelated approval"}, status=409)
        if "always" in body and type(body["always"]) is not bool:
            return web.json_response({"ok": False, "error": "always must be a boolean"}, status=400)
        raw_decision = str(body.get("decision") or "deny").strip().lower()
        always = bool(body.get("always", False)) or raw_decision in ("allow_always", "always")
        session_grant = (not always) and raw_decision in ("allow_session", "session")
        if approval_guard is not None:
            problem = approval_guard(existing, "allow_always" if always else raw_decision)
            if problem:
                return web.json_response({"ok": False, "error": problem}, status=409)
        note = str(body.get("note") or ("approved_always" if always else ("approved_session" if session_grant else "")))
        row = store.resolve_approval(aid, decision=raw_decision, note=note, allow_schedule_approval=owner_local)
        if row is None:
            return web.json_response({"ok": False, "error": "approval not found or already resolved"}, status=404)
        approved = row.get("status") == "approved"
        notify_dec = (
            "allow_always" if (always and approved)
            else ("allow_session" if (session_grant and approved) else str(row.get("status") or raw_decision))
        )
        if on_approval_resolved is not None:
            try:
                on_approval_resolved(aid, notify_dec, str(row.get("session_id") or ""))
            except Exception:  # noqa: BLE001
                pass
        return web.json_response({"ok": True, "approval": row, "always": always})

    async def list_evidence_route(request: web.Request) -> web.Response:
        if evidence_store is None:
            return web.json_response({"ok": True, "items": []})
        items = evidence_store.list_recent(limit=int(request.query.get("limit") or "20"))
        return web.json_response({"ok": True, "items": items, "count": len(items)})

    async def inspect_evidence_route(request: web.Request) -> web.Response:
        if evidence_store is None:
            return web.json_response({"ok": False, "error": "evidence store unavailable"}, status=501)
        res = evidence_store.inspect(
            request.match_info["evidence_id"],
            offset=int(request.query.get("offset") or "0"),
            limit=int(request.query.get("limit") or "4000"),
            search=request.query.get("search") or "",
        )
        return web.json_response(res, status=200 if res.get("ok") else 404)

    app.router.add_post("/v1/sessions/{session_id}/runs", submit_run)
    app.router.add_get("/v1/sessions/{session_id}/queue", get_session_queue)
    app.router.add_get("/v1/sessions/{session_id}/runs/{request_id}", get_session_run)
    app.router.add_get("/v1/live/tasks", list_live_tasks)
    app.router.add_delete("/v1/sessions/{session_id}/queue/{request_id}", cancel_queued_run)
    app.router.add_post("/v1/sessions/{session_id}/queue/{request_id}/steer", promote_queued_run)
    app.router.add_post("/v1/sessions/{session_id}/steer", steer_session)
    app.router.add_post("/v1/sessions/{session_id}/cancel", cancel_active_run)
    app.router.add_post("/v1/sessions/{session_id}/browser/grant", grant_supervised_browser)
    app.router.add_post("/v1/sessions/{session_id}/browser/stop", stop_supervised_browser)
    app.router.add_get("/v1/sessions/{session_id}/events", stream_events)
    app.router.add_get("/v1/sessions/{session_id}/stream", stream_events)
    app.router.add_get("/v1/events/global", stream_global_events)
    app.router.add_get("/v1/events/recent", list_recent_global_events)
    async def list_approval_history(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Approval history requires owner-local access."}, status=403)
        try:
            limit = max(1, min(200, int(request.query.get("limit") or "50")))
        except ValueError:
            limit = 50
        raw_status = (request.query.get("status") or "").strip().lower()
        status_filter = raw_status if raw_status in ("approved", "denied") else None
        approvals = store.list_resolved_approvals(status=status_filter, limit=limit)
        decisions = auto_review_history(limit) if auto_review_history is not None else []
        return web.json_response({
            "ok": True,
            "approvals": approvals,
            "auto_review_decisions": decisions,
        })

    async def test_auto_review(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Auto-review test requires owner-local access."}, status=403)
        if auto_review_tester is None:
            return web.json_response({"ok": False, "error": "auto-review tester unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(auto_review_tester, body)
        return web.json_response(res, status=200 if res.get("ok", True) else 400)

    app.router.add_get("/v1/approvals", list_approvals)
    app.router.add_get("/v1/approvals/history", list_approval_history)
    app.router.add_post("/v1/approvals/auto-review/test", test_auto_review)
    app.router.add_post("/v1/approvals/{approval_id}/resolve", resolve_approval)
    app.router.add_get("/v1/evidence", list_evidence_route)
    app.router.add_get("/v1/evidence/{evidence_id}", inspect_evidence_route)


__all__ = ["register_runs_ws_routes"]
