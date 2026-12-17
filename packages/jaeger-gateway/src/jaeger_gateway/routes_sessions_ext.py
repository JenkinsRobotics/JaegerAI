"""Modular aiohttp route registrations for session diff/rewind/fork/compress/export, per-session mode, MCP resources/prompts, and AG-UI/A2UI/ACP interop."""

from __future__ import annotations

import asyncio
import html
import json
from typing import Any, Callable, Mapping

from aiohttp import web
from jaeger_authority import redact_text
from jaeger_loop.modes import LEGACY_MODE_ALIASES
from jaeger_protocols import build_a2ui_surface, to_acp_jsonrpc, to_agui_event


def _render_markdown_export(session: Mapping[str, Any], messages: list[dict[str, Any]], *, redact: bool) -> str:
    title = str(session.get("title") or session.get("session_id") or "Jaeger Session")
    lines = [
        f"# {title}",
        "",
        f"- **Session ID:** `{session.get('session_id', '')}`",
        f"- **Workspace:** `{session.get('workspace', '')}`",
        f"- **Messages:** {len(messages)}",
        "",
        "---",
        "",
    ]
    for m in messages:
        role = str(m.get("role") or "unknown").upper()
        content = str(m.get("content") or "")
        if redact:
            content = redact_text(content)
        lines.append(f"## {role}")
        lines.append("")
        lines.append(content)
        lines.append("")
    out = "\n".join(lines)
    return redact_text(out) if redact else out


def _render_html_export(session: Mapping[str, Any], messages: list[dict[str, Any]], *, redact: bool) -> str:
    title = html.escape(str(session.get("title") or session.get("session_id") or "Jaeger Session"))
    sid = html.escape(str(session.get("session_id") or ""))
    blocks: list[str] = []
    for m in messages:
        role = str(m.get("role") or "unknown").lower()
        content = str(m.get("content") or "")
        if redact:
            content = redact_text(content)
        blocks.append(
            f"<article class='msg msg-{html.escape(role)}'>"
            f"<header>{html.escape(role.upper())}</header>"
            f"<pre>{html.escape(content)}</pre>"
            f"</article>"
        )
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;max-width:860px;margin:32px auto;padding:0 16px;"
        "background:#0f172a;color:#e2e8f0;line-height:1.55;}"
        "h1{margin:0 0 6px;font-size:22px;} .meta{color:#94a3b8;font-size:13px;margin-bottom:24px;}"
        ".msg{margin:16px 0;padding:14px 16px;border-radius:12px;border:1px solid #334155;background:#1e293b;}"
        ".msg-user{border-color:#38bdf8;} header{font-size:11px;font-weight:700;letter-spacing:.08em;color:#94a3b8;margin-bottom:8px;}"
        "pre{white-space:pre-wrap;word-wrap:break-word;margin:0;font-family:inherit;}"
        "</style></head><body>"
        f"<h1>{title}</h1><div class='meta'>Session: {sid} &middot; {len(messages)} message(s)</div>"
        + "".join(blocks)
        + "</body></html>"
    )


def register_session_ext_routes(
    app: web.Application,
    *,
    store: Any,
    is_owner_actor: Callable[[web.Request], bool],
    external_session_guard: Callable[[web.Request, str], web.Response | None],
    session_diff_getter: Callable[[str, str | None], dict[str, Any]] | None = None,
    session_rewinder: Callable[..., dict[str, Any]] | None = None,
    session_forker: Callable[..., dict[str, Any]] | None = None,
    session_compressor: Callable[[str], dict[str, Any]] | None = None,
    session_mode_getter: Callable[[str], dict[str, Any]] | None = None,
    session_mode_setter: Callable[[str, str], dict[str, Any]] | None = None,
    mcp_resources_lister: Callable[[str], dict[str, Any]] | None = None,
    mcp_resource_reader: Callable[[str, str], dict[str, Any]] | None = None,
    mcp_prompts_lister: Callable[[str], dict[str, Any]] | None = None,
    mcp_prompt_getter: Callable[[str, str, Mapping[str, str] | None], dict[str, Any]] | None = None,
) -> None:
    """Register session diff/rewind/fork/compress/export/mode, MCP resources/prompts, and protocol interop routes."""

    async def get_session_diff(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if session_diff_getter is None:
            return web.json_response({"ok": True, "session_id": sid, "changed_files": [], "unified_diff": "", "checkpoints": []})
        checkpoint_id = (request.query.get("checkpoint_id") or "").strip() or None
        res = await asyncio.to_thread(session_diff_getter, sid, checkpoint_id)
        return web.json_response(res)

    async def post_session_rewind(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session rewind requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if session_rewinder is None:
            return web.json_response({"ok": False, "error": "session rewind unavailable"}, status=501)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        if not isinstance(body, Mapping):
            body = {}
        try:
            res = await asyncio.to_thread(
                session_rewinder,
                sid,
                checkpoint_id=str(body.get("checkpoint_id") or "").strip() or None,
                message_id=int(body["message_id"]) if body.get("message_id") is not None else None,
            )
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_session_fork(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session fork requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        if not isinstance(body, Mapping):
            body = {}
        message_id = int(body["message_id"]) if body.get("message_id") is not None else None
        title = str(body.get("title") or "").strip()
        if session_forker is not None:
            res = await asyncio.to_thread(session_forker, sid, message_id=message_id, title=title)
            return web.json_response(res, status=201 if res.get("ok") else 400)
        # Fallback pure-store fork when runtime hook isn't provided
        orig = store.get_session(sid) or {}
        msgs = store.list_messages(sid)
        if message_id is not None:
            msgs = [m for m in msgs if int(m.get("id") or 0) <= message_id]
        fork_title = title or f"Fork of {orig.get('title') or sid}"
        meta = dict(orig.get("metadata") or {}) if isinstance(orig.get("metadata"), dict) else {}
        meta["forked_from"] = sid
        if message_id is not None:
            meta["forked_at_message_id"] = message_id
        new_sess = store.create_session(title=fork_title[:160], workspace=str(orig.get("workspace") or ""), metadata=meta)
        new_sid = new_sess["session_id"]
        for m in msgs:
            store.append_message(
                new_sid,
                str(m.get("role") or "user"),
                str(m.get("content") or ""),
                metadata=m.get("metadata") if isinstance(m.get("metadata"), dict) else None,
            )
        return web.json_response({"ok": True, "session": new_sess, "copied_messages": len(msgs)}, status=201)

    async def post_session_compress(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session compression requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if session_compressor is None:
            return web.json_response({"ok": False, "error": "session compressor unavailable"}, status=501)
        try:
            res = await asyncio.to_thread(session_compressor, sid)
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_session_export(request: web.Request) -> web.StreamResponse:
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        session = store.get_session(sid)
        if session is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        fmt = str(request.query.get("format") or "md").strip().lower()
        redact = str(request.query.get("redact") or "1").strip().lower() not in ("0", "false", "no")
        messages = store.list_messages(sid)
        if fmt == "json":
            cleaned_msgs = []
            for m in messages:
                row = dict(m)
                if redact and isinstance(row.get("content"), str):
                    row["content"] = redact_text(row["content"])
                cleaned_msgs.append(row)
            return web.json_response({"ok": True, "session": session, "redacted": redact, "messages": cleaned_msgs})
        if fmt == "html":
            body = _render_html_export(session, messages, redact=redact)
            return web.Response(
                text=body,
                content_type="text/html",
                charset="utf-8",
                headers={"Content-Disposition": f'inline; filename="{sid}.html"'},
            )
        body = _render_markdown_export(session, messages, redact=redact)
        return web.Response(
            text=body,
            content_type="text/markdown",
            charset="utf-8",
            headers={"Content-Disposition": f'inline; filename="{sid}.md"'},
        )

    async def get_session_mode(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if session_mode_getter is None:
            return web.json_response({"ok": True, "session_id": sid, "mode": "agent", "override": False})
        res = await asyncio.to_thread(session_mode_getter, sid)
        return web.json_response(res)

    async def post_session_mode(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Changing session mode requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if session_mode_setter is None:
            return web.json_response({"ok": False, "error": "per-session mode unavailable"}, status=501)
        body = await request.json()
        mode = str((body if isinstance(body, Mapping) else {}).get("mode") or "").strip().lower()
        if mode not in ("chat", "agent", "plan", "default", "") and mode not in LEGACY_MODE_ALIASES:
            return web.json_response({"ok": False, "error": "mode must be 'chat', 'agent', 'plan', or 'default'"}, status=400)
        res = await asyncio.to_thread(session_mode_setter, sid, mode)
        return web.json_response(res)

    async def mcp_list_resources(request: web.Request) -> web.Response:
        if mcp_resources_lister is None:
            return web.json_response({"ok": False, "error": "mcp resources unavailable"}, status=501)
        name = request.match_info["name"]
        res = await asyncio.to_thread(mcp_resources_lister, name)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def mcp_read_resource(request: web.Request) -> web.Response:
        if mcp_resource_reader is None:
            return web.json_response({"ok": False, "error": "mcp resources unavailable"}, status=501)
        name = request.match_info["name"]
        body = await request.json()
        uri = str((body if isinstance(body, Mapping) else {}).get("uri") or "").strip()
        if not uri:
            return web.json_response({"ok": False, "error": "uri is required"}, status=400)
        res = await asyncio.to_thread(mcp_resource_reader, name, uri)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def mcp_list_prompts(request: web.Request) -> web.Response:
        if mcp_prompts_lister is None:
            return web.json_response({"ok": False, "error": "mcp prompts unavailable"}, status=501)
        name = request.match_info["name"]
        res = await asyncio.to_thread(mcp_prompts_lister, name)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def mcp_get_prompt(request: web.Request) -> web.Response:
        if mcp_prompt_getter is None:
            return web.json_response({"ok": False, "error": "mcp prompts unavailable"}, status=501)
        name = request.match_info["name"]
        body = await request.json()
        prompt_name = str((body if isinstance(body, Mapping) else {}).get("name") or "").strip()
        arguments = (body if isinstance(body, Mapping) else {}).get("arguments")
        if not prompt_name:
            return web.json_response({"ok": False, "error": "name is required"}, status=400)
        res = await asyncio.to_thread(
            mcp_prompt_getter,
            name,
            prompt_name,
            arguments if isinstance(arguments, Mapping) else None,
        )
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def protocol_agui(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        event_name = str(body.get("event") or "custom").strip()
        payload = body.get("payload") if isinstance(body.get("payload"), Mapping) else {}
        run_id = str(body.get("run_id") or "")
        return web.json_response({"ok": True, "frame": to_agui_event(event_name, payload, run_id=run_id)})

    async def protocol_a2ui(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        surface_id = str(body.get("surface_id") or "")
        title = str(body.get("title") or "Jaeger Surface")
        components = body.get("components") if isinstance(body.get("components"), list) else []
        return web.json_response({"ok": True, "surface": build_a2ui_surface(surface_id, title, components)})

    async def protocol_acp(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        method = str(body.get("method") or "").strip()
        if not method:
            return web.json_response({"ok": False, "error": "method is required"}, status=400)
        params = body.get("params") if isinstance(body.get("params"), Mapping) else {}
        req_id = body.get("id")
        return web.json_response({"ok": True, "rpc": to_acp_jsonrpc(method, params, req_id=req_id)})

    app.router.add_get("/v1/sessions/{session_id}/diff", get_session_diff)
    app.router.add_post("/v1/sessions/{session_id}/rewind", post_session_rewind)
    app.router.add_post("/v1/sessions/{session_id}/fork", post_session_fork)
    app.router.add_post("/v1/sessions/{session_id}/compress", post_session_compress)
    app.router.add_get("/v1/sessions/{session_id}/export", get_session_export)
    app.router.add_get("/v1/sessions/{session_id}/mode", get_session_mode)
    app.router.add_post("/v1/sessions/{session_id}/mode", post_session_mode)
    app.router.add_get("/v1/mcp/servers/{name}/resources", mcp_list_resources)
    app.router.add_post("/v1/mcp/servers/{name}/resources/read", mcp_read_resource)
    app.router.add_get("/v1/mcp/servers/{name}/prompts", mcp_list_prompts)
    app.router.add_post("/v1/mcp/servers/{name}/prompts/get", mcp_get_prompt)
    app.router.add_post("/v1/protocols/agui", protocol_agui)
    app.router.add_post("/v1/protocols/a2ui", protocol_a2ui)
    app.router.add_post("/v1/protocols/acp", protocol_acp)


__all__ = ["register_session_ext_routes"]
