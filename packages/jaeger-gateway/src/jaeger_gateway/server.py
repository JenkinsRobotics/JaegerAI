"""Full standalone aiohttp Gateway + WebUI server built 100% on modular jaeger-* packages."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from aiohttp import web
from jaeger_avatar import AvatarError, build_viseme_timeline
from jaeger_cognition import CharacterOverlay
from jaeger_mcp import list_mcp_presets
from jaeger_youtube import export_episode_to_otio, plan_phased_research, probe_youtube_toolchain

from .auth import GatewayAuthPolicy, _is_valid_local_host, _is_valid_ts_net_host
from .coordinator import RunCoordinator
from .droid_voice import detect_voice_intent, transcribe_clip
from .modules import ModuleToggleRegistry
from .store import MAIN_CHAT_SESSION_ID, GatewayStore, RequestConflictError
from .routes_droid_os import register_droid_os_routes
from .routes_mcp_and_bots import register_mcp_and_bot_routes
from .routes_sessions_ext import register_session_ext_routes
from .stream import SessionEventHub, format_sse
from .tool_workspace import SourceConflict, ToolWorkspace
from . import work_review

ACTOR_KEY: Any = web.RequestKey("actor", str) if hasattr(web, "RequestKey") else "actor"
SCOPES_KEY: Any = web.RequestKey("scopes", frozenset) if hasattr(web, "RequestKey") else "scopes"
_ARTIFACT_ATTACHMENT_EXTS = frozenset({".html", ".htm", ".xhtml", ".svg", ".xml", ".js", ".mjs"})
SUPPORTED_EXTERNAL_CHANNELS = frozenset({"telegram", "discord", "slack", "imessage", "webhook"})

_ALWAYS_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "testserver"})


def _is_allowed_host(
    host_only: str,
    *,
    allow_private: bool,
    extra_hosts: frozenset[str] = frozenset(),
) -> bool:
    """Validate HTTP Host header against DNS rebinding while permitting Tailscale & opt-in LAN."""
    host = (host_only or "").strip().lower()
    if not host:
        return False
    if host in _ALWAYS_ALLOWED_HOSTS or host in extra_hosts:
        return True
    if _is_valid_ts_net_host(host):
        return True
    if allow_private:
        if _is_valid_local_host(host):
            return True
        ip_candidate = host[1:-1] if host.startswith("[") and host.endswith("]") else host
        if GatewayAuthPolicy._is_private_or_tailscale(ip_candidate):
            return True
    return False


def create_gateway_app(
    *,
    store: GatewayStore,
    coordinator: RunCoordinator,
    hub: SessionEventHub,
    auth: GatewayAuthPolicy | None = None,
    runtime_info: Callable[[], dict[str, Any]] | None = None,
    tools_provider: Callable[[], list[dict[str, Any]]] | None = None,
    tool_workspace: ToolWorkspace | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    cookbook_provider: Callable[..., dict[str, Any]] | None = None,
    roundtable_runner: Callable[..., dict[str, Any]] | None = None,
    model_telemetry_provider: Callable[..., dict[str, Any]] | None = None,
    model_risk_provider: Callable[..., dict[str, Any]] | None = None,
    model_eval_runner: Callable[..., dict[str, Any]] | None = None,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
    model_provider_updater: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    model_puller: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_tester: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_status: Callable[[], dict[str, Any]] | None = None,
    model_jev_installer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_jev_upstream: Callable[[], dict[str, Any]] | None = None,
    research_runner: Callable[..., dict[str, Any]] | None = None,
    research_lister: Callable[..., list[dict[str, Any]]] | None = None,
    mode_getter: Callable[[], dict[str, Any]] | None = None,
    mode_setter: Callable[[str], dict[str, Any]] | None = None,
    modules_registry: ModuleToggleRegistry | None = None,
    evidence_store: Any = None,
    agent_importer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    kanban_board: Any = None,
    reminder_store: Any = None,
    avatar_packs_provider: Callable[[], dict[str, Any]] | None = None,
    characters_getter: Callable[[], dict[str, Any]] | None = None,
    character_upserter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    character_deleter: Callable[[str], dict[str, Any]] | None = None,
    character_importer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    character_exporter: Callable[[str], dict[str, Any]] | None = None,
    character_activator: Callable[[str | None], dict[str, Any]] | None = None,
    character_promoter: Callable[[str], dict[str, Any]] | None = None,
    character_vrm_attacher: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    character_portrait_attacher: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    avatar_performer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    specialist_agents_getter: Callable[[], dict[str, Any]] | None = None,
    office_agent_upserter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    office_agent_deleter: Callable[[str], dict[str, Any]] | None = None,
    system_monitor_getter: Callable[[], dict[str, Any]] | None = None,
    system_pressure_reliever: Callable[[], dict[str, Any]] | None = None,
    nexus_provider: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    onboarding_provider: Callable[[], dict[str, Any]] | None = None,
    onboarding_completer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    briefing_provider: Callable[[], dict[str, Any]] | None = None,
    workflows_engine: Any = None,
    dry_run_simulator: Any = None,
    governor: Any = None,
    cognition_loop: Any = None,
    initiative_engine: Any = None,
    elevated_toggler: Callable[[bool], dict[str, Any]] | None = None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
    world_model: Any = None,
    identity_store: Any = None,
    owner_forecast_provider: Callable[[], dict[str, Any]] | None = None,
    avatar_store: Any = None,
    business_store: Any = None,
    office_provider: Callable[[], dict[str, Any]] | None = None,
    office_asset_resolver: Callable[[str], Path] | None = None,
    global_bus: Any = None,
    awareness_provider: Callable[[], dict[str, Any]] | None = None,
    youtube_store: Any = None,
    feed_store: Any = None,
    media_archive: Any = None,
    channel_hub: Any = None,
    channel_config: Any = None,
    channel_ingress: Any = None,
    remote_hosts: Any = None,
    authorized_tasks: Any = None,
    minecraft_embodiment: Any = None,
    jp01_embodiment: Any = None,
    droid_embodiment: Any = None,
    droid_actor: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    droid_looker: Callable[[str], dict[str, Any]] | None = None,
    droid_object_identifier: Callable[[], dict[str, Any]] | None = None,
    live_vision_controller: Mapping[str, Callable[..., Any]] | None = None,
    watch_along_controller: Mapping[str, Callable[..., Any]] | None = None,
    people_controller: Mapping[str, Callable[..., Any]] | None = None,
    calibration_controller: Mapping[str, Callable[..., Any]] | None = None,
    voice_presence: Any = None,
    vision_buffer: Any = None,
    memory_store: Any = None,
    learning_store: Any = None,
    on_goal_status_change: Callable[[str, str], dict[str, Any]] | None = None,
    work_reminders_reader: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    wiki_store: Any = None,
    skills_provider: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_provider: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_upsert: Callable[..., list[dict[str, Any]]] | None = None,
    mcp_delete: Callable[[str], list[dict[str, Any]]] | None = None,
    mcp_reload: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_oauth_start: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_status: Callable[..., dict[str, Any]] | None = None,
    mcp_oauth_refresh: Callable[[str], dict[str, Any]] | None = None,
    apple_home_status_getter: Callable[[], dict[str, Any]] | None = None,
    apple_home_setup_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    agent_bus_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    cognition_predictions_getter: Callable[[], dict[str, Any]] | None = None,
    autodream_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    static_ui_dir: Path | None = None,
    browser_grant: Callable[[str, str], dict[str, Any]] | None = None,
    browser_stop: Callable[[str], dict[str, Any]] | None = None,
    session_resetter: Callable[..., dict[str, Any]] | None = None,
    health_auditor: Callable[[], dict[str, Any]] | None = None,
    self_healer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    model_warmer: Callable[..., dict[str, Any]] | None = None,
    soak_reporter: Callable[[], dict[str, Any]] | None = None,
    soak_resetter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    decision_digest_getter: Callable[[], dict[str, Any]] | None = None,
    efficiency_getter: Callable[[], dict[str, Any]] | None = None,
    autonomy_grants_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    board_dispatcher: Any | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    on_approvals_polled: Callable[[], None] | None = None,
    permission_rules_getter: Callable[[], list[dict[str, Any]]] | None = None,
    permission_rule_deleter: Callable[[str], bool] | None = None,
    bots_status_getter: Callable[[], dict[str, Any]] | None = None,
    bot_messages_getter: Callable[..., dict[str, Any]] | None = None,
    bot_dm_sender: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    artifacts_getter: Callable[..., dict[str, Any]] | None = None,
    artifact_file_resolver: Callable[[str], Path | None] | None = None,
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
    droid_os: Mapping[str, Any] | None = None,
) -> web.Application:
    """Create the standalone aiohttp Gateway + optional static WebUI application."""
    policy = auth or GatewayAuthPolicy(allow_loopback_unauthenticated=True)
    started_at = time.time()
    extra_hosts = frozenset(
        h.strip().lower()
        for h in (os.environ.get("JAEGER_ALLOWED_HOSTS") or "").split(",")
        if h.strip()
    )

    @web.middleware
    async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        raw_host = (request.headers.get("Host") or "").strip().lower()
        if raw_host:
            host_only = ""
            if raw_host.startswith("["):
                end_bracket = raw_host.find("]")
                if end_bracket == -1:
                    return web.json_response(
                        {"ok": False, "error": "invalid Host header (DNS rebinding blocked)"},
                        status=403,
                    )
                rest = raw_host[end_bracket + 1 :]
                if rest and not (rest.startswith(":") and rest[1:].isdigit()):
                    return web.json_response(
                        {"ok": False, "error": "invalid Host header (DNS rebinding blocked)"},
                        status=403,
                    )
                host_only = raw_host[: end_bracket + 1]
            elif raw_host.count(":") == 1:
                host_only, _, port_str = raw_host.partition(":")
                if not port_str.isdigit():
                    return web.json_response(
                        {"ok": False, "error": "invalid Host header (DNS rebinding blocked)"},
                        status=403,
                    )
            else:
                host_only = raw_host
            if not _is_allowed_host(
                host_only,
                allow_private=policy.allow_private_network_unauthenticated,
                extra_hosts=extra_hosts,
            ):
                return web.json_response(
                    {"ok": False, "error": "invalid Host header (DNS rebinding blocked)"},
                    status=403,
                )
        if request.path == "/health" or not request.path.startswith("/v1/"):
            return await handler(request)
        if request.path == "/v1/ws" and "websocket" in (request.headers.get("Upgrade") or "").lower():
            ws_headers = dict(request.headers)
            q_tok = (request.query.get("token") or "").strip()
            if q_tok and "authorization" not in {k.lower() for k in ws_headers}:
                ws_headers["Authorization"] = f"Bearer {q_tok}"
            decision = policy.verify_websocket(
                ws_headers,
                remote_addr=request.remote or "",
            )
        else:
            decision = policy.verify_http(request.headers, remote_addr=request.remote or "")
        if not decision.allowed:
            return web.json_response({"ok": False, "error": decision.reason}, status=401)
        request[ACTOR_KEY] = decision.actor
        request[SCOPES_KEY] = decision.scopes
        return await handler(request)

    @web.middleware
    async def error_boundary_middleware(request: web.Request, handler: Callable[..., Any]) -> web.StreamResponse:
        try:
            return await handler(request)
        except json.JSONDecodeError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        except ValueError as exc:
            if "invalid literal for int()" in str(exc):
                return web.json_response({"ok": False, "error": f"Invalid integer parameter: {exc}"}, status=400)
            raise

    app = web.Application(middlewares=[error_boundary_middleware, auth_middleware], client_max_size=40 * 1024 * 1024)

    async def health(_request: web.Request) -> web.Response:
        extra: dict[str, Any] = {}
        if runtime_info is not None:
            try:
                extra = await asyncio.wait_for(asyncio.to_thread(runtime_info), timeout=3.0)
            except asyncio.TimeoutError:
                extra = {"degraded_probe": True}
        return web.json_response({
            "ok": True,
            "status": "ok",
            "service": "jaeger-gateway",
            "studio_contract": 1,
            "architecture": "modular-standalone",
            "all_green": True,
            "uptime_s": round(time.time() - started_at, 1),
            "pid": os.getpid(),
            **extra,
        })

    def _owner_local_only(request: web.Request) -> bool:
        return request[ACTOR_KEY] == "owner:loopback" and request.remote in ("127.0.0.1", "::1")

    def _is_owner_actor(request: web.Request) -> bool:
        return request[ACTOR_KEY].startswith("owner:")

    async def _strict_json_object(request: web.Request) -> dict[str, Any] | web.Response:
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "application/json body required"}, status=400)
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        return body

    def _is_external_channel_session(sid: str) -> bool:
        session = store.get_session(sid)
        if session is None:
            return False
        metadata = session.get("metadata")
        return isinstance(metadata, dict) and metadata.get("source") == "external_channel"

    def _external_session_guard(request: web.Request, sid: str) -> web.Response | None:
        if _owner_local_only(request):
            return None
        if _is_external_channel_session(sid):
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return None

    async def list_sessions(request: web.Request) -> web.Response:
        raw_limit = request.query.get("limit", "50")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "Invalid 'limit' query parameter."}, status=400)
        if limit < 1:
            return web.json_response({"ok": False, "error": "'limit' must be >= 1."}, status=400)
        limit = min(limit, 5000)
        sessions = store.list_sessions(limit=limit)
        if not _owner_local_only(request):
            sessions = [
                s for s in sessions
                if not (isinstance(s.get("metadata"), dict)
                        and s["metadata"].get("source") == "external_channel")
            ]
        return web.json_response({"ok": True, "sessions": sessions})

    async def create_session(request: web.Request) -> web.Response:
        if request.can_read_body:
            raw = await request.text()
            if raw.strip():
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
                if not isinstance(parsed, dict):
                    return web.json_response({"ok": False, "error": "Expected a JSON object body."}, status=400)
                body = parsed
            else:
                body = {}
        else:
            body = {}
        sess = store.create_session(
            title=str(body.get("title") or "New Session"),
            workspace=str(body.get("workspace") or ""),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
        )
        return web.json_response({"ok": True, "session": sess}, status=201)

    async def rename_session(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        title = body.get("title")
        if set(body) != {"title"} or not isinstance(title, str) or not title.strip() or len(title) > 200:
            return web.json_response({"error": "Provide a title between 1 and 200 characters"}, status=400)
        session = store.rename_session(sid, title.strip())
        if session is None:
            return web.json_response({"error": "session not found"}, status=404)
        return web.json_response({"ok": True, "session": session})

    async def delete_session(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        if sid in {"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test"}:
            return web.json_response({"ok": False, "error": "Protected core session cannot be deleted."}, status=400)
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        with store._lock, store._connect() as conn:  # noqa: SLF001
            cur = conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))
        if cur.rowcount == 0:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, "deleted": sid})

    async def reset_session(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session reset requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        reason = str(body.get("reason") or "owner_http_reset")
        try:
            if session_resetter is not None:
                res = await asyncio.to_thread(session_resetter, sid, reason)
            else:
                res = store.reset_session_context(sid, reason=reason)
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    async def chat_topics(request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()
        if len(query) > 200:
            return web.json_response({"ok": False, "error": "Search must be 200 characters or fewer."}, status=400)
        return web.json_response({"ok": True, "topics": store.list_chat_topics(query, include_external=_owner_local_only(request))})

    async def chat_search(request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()
        if not query or len(query) > 200:
            return web.json_response({"ok": False, "error": "Query must be 1-200 characters."}, status=400)
        sid = request.query.get("session_id") or None
        limit = int(request.query.get("limit") or "15")
        hits = store.search_messages(query, session_id=sid, limit=limit, include_external=_owner_local_only(request))
        return web.json_response({"ok": True, "results": hits, "count": len(hits)})

    async def main_chat_session(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "session": store.main_chat_session()})

    from .conversation_archive import ConversationArchive, MAX_ZIP
    from zipfile import BadZipFile

    archive_instance: ConversationArchive | None = None
    archive_upload = asyncio.Lock()

    def _conversation_archive() -> ConversationArchive:
        nonlocal archive_instance
        if archive_instance is None:
            archive_instance = ConversationArchive(store)
        return archive_instance

    def _archive_guard(request: web.Request) -> web.Response | None:
        origin = request.headers.get("Origin")
        if (not _owner_local_only(request) or request.headers.get("X-Jaeger-Import") != "1"
                or request.headers.get("Sec-Fetch-Site") == "cross-site"
                or origin not in (None, f"{request.scheme}://{request.host}")):
            return web.json_response({"ok": False, "error": "Import & Sync requires the local owner."}, status=403)
        return None

    async def conversation_upload(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if request.content_type not in ("application/zip", "application/octet-stream"):
            return web.json_response({"ok": False, "error": "Choose a ChatGPT export or a ZIP of selected Codex rollouts."}, status=415)
        if request.content_length is not None and request.content_length > MAX_ZIP:
            return web.json_response({"ok": False, "error": "ZIP exceeds the 512 MiB upload limit."}, status=413)
        if archive_upload.locked():
            return web.json_response({"ok": False, "error": "Another import is in progress."}, status=409)
        async with archive_upload:
            preview = request.match_info["operation"] == "preview"
            try:
                with tempfile.TemporaryDirectory(prefix="jaeger-chat-import-", dir=store.db_path.parent) as temp:
                    path = Path(temp) / "export.zip"
                    size = 0
                    with path.open("wb") as target:
                        async for chunk in request.content.iter_chunked(256 * 1024):
                            size += len(chunk)
                            if size > MAX_ZIP:
                                return web.json_response({"ok": False, "error": "ZIP exceeds the 512 MiB upload limit."}, status=413)
                            target.write(chunk)
                    worker = asyncio.create_task(asyncio.to_thread(
                        lambda: _conversation_archive().reconcile(path, preview=preview, expected_sha256=request.headers.get("X-Jaeger-Export-SHA256", ""))
                    ))
                    try:
                        result = await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        await asyncio.gather(worker, return_exceptions=True)
                        raise
            except (BadZipFile, ValueError, UnicodeError, RecursionError, NotImplementedError, RuntimeError) as exc:
                message = str(exc) if isinstance(exc, ValueError) and type(exc) is ValueError else "Invalid, encrypted, or unsupported ZIP export."
                return web.json_response({"ok": False, "error": message}, status=400)
        if result["batch"] is not None:
            _emit_global("conversation_archive.imported", {"batch": result["batch"], "provider": result["provider"], "added": result["added"], "revised": result["revised"]})
        return web.json_response(result)

    async def conversation_archive_read(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        action = request.match_info.get("action") or "search"
        def read():
            archive = _conversation_archive()
            if action == "batches":
                return {"batches": archive.batches()}
            if action == "thread":
                return archive.read(int(request.match_info["id"]), after=max(0, int(request.query.get("after", "0"))))
            return {"results": archive.search(request.query.get("q", ""))}
        try:
            result = await asyncio.to_thread(read)
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid archive cursor."}, status=400)
        return web.json_response({"ok": result is not None, **(result or {})}, status=200 if result is not None else 404,
                                 headers={"Cache-Control": "no-store"})

    async def conversation_attachment(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        row = await asyncio.to_thread(lambda: _conversation_archive().attachment(int(request.match_info["id"])))
        if row is None:
            return web.Response(status=404)
        from urllib.parse import quote
        return web.Response(body=row["data"], content_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
        })

    async def conversation_rollback(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if archive_upload.locked():
            return web.json_response({"ok": False, "error": "An import is in progress."}, status=409)
        async with archive_upload:
            batch = int(request.match_info["id"])
            removed = await asyncio.to_thread(lambda: _conversation_archive().rollback(batch))
        if not removed:
            return web.json_response({"ok": False, "error": "Only the latest import can be rolled back."}, status=409)
        _emit_global("conversation_archive.rolled_back", {"batch": batch})
        return web.json_response({"ok": True, "batch": batch})

    async def conversation_remember(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if memory_store is None:
            return web.json_response({"ok": False, "error": "Memory store unavailable."}, status=501)
        length = request.content_length or 0
        if not 0 < length <= 16384:
            return web.json_response({"ok": False, "error": "Invalid fact request size."}, status=413)
        try:
            body = json.loads(await request.content.readexactly(length))
            label, value, category = (body[k].strip() for k in ("label", "value", "category"))
            if body.get("confirmed") is not True or not 1 <= len(label) <= 80 or not 1 <= len(value) <= 2000:
                raise ValueError
            if category not in ("preference", "project_decision", "goal", "personal_context"):
                raise ValueError
        except (TypeError, KeyError, AttributeError, ValueError, asyncio.IncompleteReadError):
            return web.json_response({"ok": False, "error": "Review and confirm a short fact, label, and category."}, status=400)
        message = int(request.match_info["id"])

        def save_fact():
            archive = _conversation_archive()
            with archive.store._lock:
                source = archive.memory_source(message)
                if source is None:
                    return None
                key = f"archive:{source['provider']}:{source['revision']}:{message}:{label}"
                memory_store.remember(key, value, subject="user", category=category)
                return key

        key = await asyncio.to_thread(save_fact)
        if key is None:
            return web.json_response({"ok": False, "error": "The source is not an archived user message."}, status=404)
        _emit_global("conversation_archive.memory_confirmed", {"message": message})
        return web.json_response({"ok": True, "key": key}, status=201, headers={"Cache-Control": "no-store"})

    async def list_messages(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if request.query.get("page") != "latest":
            return web.json_response({"ok": True, "messages": store.list_messages(sid)})
        try:
            before = int(request.query["before_id"]) if "before_id" in request.query else None
            after = int(request.query["after_id"]) if "after_id" in request.query else None
            if before is not None and after is not None:
                raise ValueError("Choose one message cursor")
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid message cursor."}, status=400)
        scope = None if sid == MAIN_CHAT_SESSION_ID else sid
        exclude_internal = sid == MAIN_CHAT_SESSION_ID
        if after is not None:
            rows = store.list_messages(
                scope, limit=60, after_id=after, include_presentation=True, exclude_internal=exclude_internal,
            )
            return web.json_response({"ok": True, "messages": rows, "has_older": False, "after_seq": 0})
        cursor = hub.history_cursor(sid)
        rows = store.list_messages(
            scope, limit=61, latest=True, before_id=before, include_presentation=True, exclude_internal=exclude_internal,
        )
        return web.json_response({"ok": True, "messages": rows[-60:], "has_older": len(rows) > 60, "after_seq": cursor})

    async def get_checkpoints(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        data = store.get_session_checkpoints(sid)
        return web.json_response({"ok": True, **data})

    async def sync_checkpoints(request: web.Request) -> web.Response:
        from .checkpoints import build_heuristic_checkpoints, merge_ai_checkpoints

        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        try:
            body = await request.json()
        except Exception:
            body = {}
        use_ai = bool(body.get("ai", True))
        existing_data = store.get_session_checkpoints(sid)
        existing_cps = list(existing_data.get("checkpoints") or [])
        prev_project = str(existing_data.get("active_project") or "")
        all_msgs = store.list_messages(sid)
        heuristic = build_heuristic_checkpoints(all_msgs, existing=existing_cps)
        result = heuristic
        mode = "heuristic"

        if use_ai and roundtable_runner is not None and len(all_msgs) >= 4:
            # Build a compact transcript digest of user turns for the fast background model
            user_turns = [
                m for m in all_msgs
                if m.get("role") == "user"
                and not str(m.get("content") or "").startswith("[SCHEDULED JOB FIRED NOW")
            ][-80:]
            valid_ids = {int(m["id"]) for m in user_turns if m.get("id")}
            lines = []
            for m in user_turns:
                txt = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:140]
                if txt:
                    lines.append(f"[{m['id']}] {txt}")
            bg_model = ""
            if routing_provider is not None:
                try:
                    routing = (routing_provider() or {}).get("routing") or {}
                    bg_model = str(routing.get("background") or "").strip()
                except Exception:
                    bg_model = ""
            if lines and bg_model:
                prompt = (
                    "Analyze these chronological user messages from a continuous assistant chat and group them "
                    "into 3 to 10 high-level PROJECT / MILESTONE CHECKPOINTS (do NOT create a checkpoint for every message; "
                    "ignore quick follow-ups, clock checks, and noise). Return ONLY valid JSON with this exact shape:\n"
                    '{"active_project":"<current active project name, 2-4 words>","checkpoints":[{"message_id":<int id from list>,"project":"<2-4 word project>","title":"<concise 3-7 word milestone title>","summary":"<1 short sentence>","turns":<int>}]}\n\n'
                    + "\n".join(lines[-60:])
                )
                try:
                    rt = await asyncio.wait_for(
                        asyncio.to_thread(
                            roundtable_runner,
                            prompt=prompt,
                            models=[bg_model],
                            consensus=False,
                        ),
                        timeout=12.0,
                    )
                    first = ((rt or {}).get("responses") or [{}])[0]
                    raw_content = str(first.get("content") or "") if first.get("ok") else ""
                    if raw_content:
                        result = merge_ai_checkpoints(
                            raw_content,
                            valid_message_ids=valid_ids,
                            fallback=heuristic,
                            existing_pinned=[c for c in existing_cps if c.get("pinned")],
                        )
                        mode = "ai"
                except Exception:
                    result = heuristic

        saved = store.save_session_checkpoints(
            sid,
            checkpoints=result["checkpoints"],
            active_project=result["active_project"],
        )
        # If the active project changed, gently flash a brief LED checkpoint banner on Pill-Bot!
        new_proj = saved.get("active_project") or ""
        if new_proj and prev_project and new_proj != prev_project:
            try:
                hub.publish(
                    sid,
                    "avatar.hud",
                    {
                        "kind": "checkpoint",
                        "title": "ACTIVE PROJECT",
                        "value": new_proj[:24],
                        "detail": "Smart checkpoints updated",
                        "duration_ms": 4200,
                        "ts": time.time(),
                    },
                )
            except Exception:
                pass
        return web.json_response({"ok": True, "mode": mode, "total_messages": len(all_msgs), **saved})

    async def pin_checkpoint(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await request.json()
        try:
            mid = int(body.get("message_id") or 0)
        except (TypeError, ValueError):
            mid = 0
        if mid <= 0:
            return web.json_response({"ok": False, "error": "message_id is required"}, status=400)
        saved = store.toggle_checkpoint_pin(
            sid,
            message_id=mid,
            title=str(body.get("title") or ""),
            project=str(body.get("project") or ""),
            summary=str(body.get("summary") or ""),
            pinned=body.get("pinned") if isinstance(body.get("pinned"), bool) else None,
        )
        return web.json_response({"ok": True, **saved})

    MAX_RUN_IMAGES = 6
    MAX_RUN_IMAGE_BYTES = 4 * 1024 * 1024   # per image, after base64 decode
    MAX_RUN_FILES = 6
    MAX_RUN_FILE_BYTES = 25 * 1024 * 1024   # per file, after base64 decode
    MAX_INLINE_TEXT_BYTES = 256 * 1024
    MAX_INLINE_TEXT_CHARS = 6000
    _TEXT_FILE_EXTS = frozenset({
        ".txt", ".md", ".markdown", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
        ".csv", ".tsv", ".log", ".xml", ".html", ".htm", ".css", ".js", ".jsx", ".ts", ".tsx",
        ".py", ".rs", ".go", ".c", ".cc", ".cpp", ".h", ".hpp", ".ino", ".java", ".kt", ".swift",
        ".sh", ".zsh", ".bash", ".sql", ".env", ".gitignore", ".dockerfile", ".gcode", ".scad",
    })

    def _uploads_root() -> Path:
        raw_db = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
        if raw_db and str(raw_db) != ":memory:":
            base = Path(str(raw_db)).expanduser().resolve().parent / "uploads"
        else:
            base = Path(tempfile.gettempdir()) / "jaeger_uploads"
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _save_run_files(sid: str, raw: Any) -> list[dict[str, Any]]:
        """Persist owner-attached chat files safely under uploads/<sid>/ and extract bounded text previews."""
        if not isinstance(raw, list):
            return []
        safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sid or "session")[:80] or "session"
        session_dir = _uploads_root() / safe_sid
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
            b64_payload = raw_data.split(",", 1)[1] if raw_data.startswith("data:") and "," in raw_data else raw_data
            b64_payload = b64_payload.strip()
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
            saved.append({
                "name": orig_name,
                "size": len(file_bytes),
                "path": str(dest),
                "excerpt": excerpt,
            })
        return saved

    def _clean_image_list(raw: Any) -> list[str]:
        """Owner-supplied images for one run: base64 JPEG/PNG payloads, capped in count and size."""
        if not isinstance(raw, list):
            return []
        out: list[str] = []
        for item in raw[:MAX_RUN_IMAGES]:
            if not isinstance(item, str):
                continue
            data = item.split(",", 1)[1] if item.startswith("data:") and "," in item else item
            data = data.strip()
            if not data:
                continue
            try:
                raw_bytes = base64.b64decode(data, validate=True)
            except (ValueError, binascii.Error):
                continue
            if not raw_bytes or len(raw_bytes) > MAX_RUN_IMAGE_BYTES:
                continue
            if not (raw_bytes[:3] == b"\xff\xd8\xff" or raw_bytes[:8] == b"\x89PNG\r\n\x1a\n"):
                continue   # only real JPEG/PNG bytes go to the vision model
            out.append(base64.b64encode(raw_bytes).decode("ascii"))
        return out

    def _save_run_images(sid: str, images: list[str]) -> list[dict[str, Any]]:
        """Persist validated base64 JPEG/PNG chat images under uploads/<sid>/ so they stay inspectable across turns."""
        if not images:
            return []
        safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sid or "session")[:80] or "session"
        session_dir = _uploads_root() / safe_sid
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
            saved.append({
                "index": idx + 1,
                "name": fname,
                "session_id": safe_sid,
                "size": len(raw_bytes),
                "mime": mime,
                "path": str(dest),
            })
        return saved

    async def submit_run(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        images = _clean_image_list(body.get("images"))
        saved_images = _save_run_images(sid, images) if images else []
        saved_files = _save_run_files(sid, body.get("files"))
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
                if f["excerpt"]:
                    attachment_blocks.append(f"{header}\n```\n{f['excerpt']}\n```")
                else:
                    attachment_blocks.append(header)
            prompt = f"{prompt}\n\n" + "\n\n".join(attachment_blocks)
        from .client_controls import ClientControls
        try:
            ClientControls.parse(body.get("client_controls"))
        except ValueError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)
        req_id = body.get("request_id")
        strategy = str(body.get("multitask_strategy") or "enqueue")
        if strategy.strip().lower() == "steer":
            steer_res = coordinator.steer(sid, prompt)
            return web.json_response(steer_res, status=202)
        character_id = str(body["character_id"]).strip() if "character_id" in body and body["character_id"] is not None else None
        agent_id = str(body["agent_id"]).strip() if "agent_id" in body and body["agent_id"] is not None else None
        embodiment = str(body["embodiment"]).strip() if "embodiment" in body and body["embodiment"] is not None else None
        try:
            rid, fut = coordinator.submit(
                sid, prompt, request_id=req_id, multitask_strategy=strategy,
                owner_schedule_proposal_allowed=_owner_local_only(request),
                images=images,
                image_attachments=saved_images,
                character_id=character_id,
                agent_id=agent_id,
                embodiment=embodiment,
                client_controls=body.get("client_controls"),
                voice_mode=bool(body.get("voice_mode")),
            )
        except (RequestConflictError, RuntimeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        if body.get("wait"):
            res = await asyncio.to_thread(fut.result, 180.0)
            return web.json_response({"ok": True, "request_id": rid, "result": res, "images": saved_images})
        q_state = coordinator.queue_state(sid)
        return web.json_response(
            {
                "ok": True,
                "request_id": rid,
                "status": "queued",
                "queue": q_state["queue"],
                "attachments": [
                    {"name": f["name"], "size": f["size"], "path": f["path"]}
                    for f in saved_files
                ] + [
                    {"name": img["name"], "size": img["size"], "path": img["path"], "kind": "image"}
                    for img in saved_images
                ],
                "images": saved_images,
            },
            status=202,
        )

    async def get_session_run(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        row = store.get_request(request.match_info["request_id"])
        if row is None or row["session_id"] != sid:
            return web.json_response({"error": "Run not found"}, status=404)
        return web.json_response({"ok": True, **row})

    async def get_session_queue(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, **coordinator.queue_state(sid)})

    async def list_live_tasks(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Work history requires owner access."}, status=403)
        sid = request.query.get("session_id") or MAIN_CHAT_SESSION_ID
        guard = _external_session_guard(request, sid)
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
            if item["status"] in ("running", "queued"):
                running.append(item)
            else:
                recent.append(item)
        return web.json_response({"ok": True, "running": running, "recent": recent})

    async def steer_session(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Steering requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        res = coordinator.steer(sid, prompt, existing_only=body.get("existing_only") is True)
        return web.json_response(res, status=202)

    async def cancel_queued_run(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Queue management requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        rid = request.match_info["request_id"]
        removed = coordinator.cancel_queued(sid, rid)
        if not removed:
            return web.json_response({"ok": False, "error": "queued item not found"}, status=404)
        return web.json_response({"ok": True, "cancelled": rid, **coordinator.queue_state(sid)})

    async def promote_queued_run(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Steering requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        rid = request.match_info["request_id"]
        res = coordinator.promote_queued_to_steer(sid, rid)
        if not res.get("ok"):
            return web.json_response(res, status=404)
        return web.json_response(res, status=202)

    async def cancel_active_run(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Cancel requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
        if guard is not None:
            return guard
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        reason = str(body.get("reason") or "Stopped by owner")
        return web.json_response(coordinator.cancel_active(sid, reason=reason))

    async def list_scheduled_jobs_route(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        status_filter = (request.query.get("status") or "").strip() or None
        jobs = store.list_scheduled_jobs(sid, status=status_filter)
        return web.json_response({"ok": True, "jobs": jobs, "count": len(jobs)})

    async def create_scheduled_job(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        prompt = body.get("prompt")
        if not isinstance(prompt, str):
            return web.json_response({"ok": False, "error": "prompt must be a string"}, status=400)
        prompt = prompt.strip()
        if not prompt or len(prompt) > 16000:
            return web.json_response({"ok": False, "error": "prompt must be 1-16000 characters"}, status=400)
        recurrence = None
        if "interval_s" in body and "cron_expr" in body:
            return web.json_response({"ok": False, "error": "cannot specify both interval_s and cron_expr"}, status=400)
        if "cron_expr" in body:
            cron_raw = body["cron_expr"]
            if not isinstance(cron_raw, str) or not cron_raw.strip():
                return web.json_response({"ok": False, "error": "cron_expr must be a nonempty 5-field cron string"}, status=400)
            recurrence = {"cron_expr": cron_raw.strip(), "series_id": f"series_{uuid.uuid4().hex}"}
        elif "interval_s" in body:
            interval_raw = body["interval_s"]
            if not isinstance(interval_raw, (int, float)) or isinstance(interval_raw, bool):
                return web.json_response({"ok": False, "error": "interval_s must be a finite number of seconds"}, status=400)
            try:
                interval_s = float(interval_raw)
            except (ValueError, OverflowError):
                return web.json_response({"ok": False, "error": "interval_s must be a finite number of seconds"}, status=400)
            if not math.isfinite(interval_s) or not 1.0 <= interval_s <= 31536000.0:
                return web.json_response({"ok": False, "error": "interval_s must be within 1 to 31536000 seconds"}, status=400)
            recurrence = {"interval_s": interval_s, "series_id": f"series_{uuid.uuid4().hex}"}
        due_at: float | None = None
        if "due_at" in body and body["due_at"] is not None:
            due_at_raw = body["due_at"]
            if not isinstance(due_at_raw, (int, float)) or isinstance(due_at_raw, bool):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
            try:
                due_at = float(due_at_raw)
            except (ValueError, OverflowError):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
            if not math.isfinite(due_at):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
        elif recurrence is None or "cron_expr" not in recurrence:
            return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
        depends_on = None
        if "depends_on" in body:
            depends_raw = body["depends_on"]
            if (
                not isinstance(depends_raw, list)
                or not 1 <= len(depends_raw) <= 16
                or any(
                    not isinstance(pid, str) or not pid.strip() or len(pid) > 128
                    for pid in depends_raw
                )
            ):
                return web.json_response(
                    {"ok": False, "error": "depends_on must be a list of 1-16 nonempty strings of at most 128 characters"},
                    status=400,
                )
            if recurrence is not None:
                return web.json_response(
                    {"ok": False, "error": "depends_on cannot be combined with recurrence"},
                    status=400,
                )
            depends_on = [pid.strip() for pid in depends_raw]
        try:
            job = store.create_scheduled_job(
                session_id=sid, prompt=prompt, due_at=due_at, recurrence=recurrence, depends_on=depends_on,
                metadata={field: body[field] for field in ("completion", "missed_runs") if field in body},
            )
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid scheduled job"}, status=400)
        return web.json_response({"ok": True, "job": job}, status=201)

    async def get_scheduled_job(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        job = store.get_scheduled_job(request.match_info["job_id"])
        if job is None or job.get("session_id") != sid:
            return web.json_response({"ok": False, "error": "job not found"}, status=404)
        return web.json_response({"ok": True, "job": job, "dependencies": store.get_job_dependencies(job["job_id"], sid)})

    async def write_event_routine(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Event routines are owner-local only."}, status=403)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        routine_id = request.match_info["routine_id"]
        try:
            if request.method == "PUT":
                if body.keys() - {"prompt", "enabled", "completion"}:
                    raise ValueError("Unknown routine field")
                await asyncio.to_thread(store.save_event_routine, routine_id, prompt=body.get("prompt", ""),
                                        enabled=body.get("enabled"), completion=body.get("completion"))
                return web.json_response({"ok": True, "routine_id": routine_id, "enabled": body["enabled"]})
            if body.keys() != {"event_id"}:
                raise ValueError("Only an event ID may be supplied")
            job, replay = await asyncio.to_thread(store.admit_routine_event, routine_id, body["event_id"])
            return web.json_response({"ok": True, "job_id": job["job_id"], "duplicate": replay},
                                     status=200 if replay else 201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def cancel_scheduled_job(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        outcome = store.cancel_pending_job(request.match_info["job_id"], sid)
        if outcome.get("error") == "not_found":
            return web.json_response({"ok": False, "error": "job not found"}, status=404)
        if outcome.get("error") == "cannot_cancel":
            return web.json_response({"ok": False, "error": "job cannot be cancelled"}, status=409)
        return web.json_response({"ok": True, "job": outcome})

    async def get_job_series(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        series_id = request.match_info["series_id"]
        fires = store.list_series_jobs(series_id)
        if not fires or any(f.get("session_id") != sid for f in fires):
            return web.json_response({"ok": False, "error": "series not found"}, status=404)
        control = store.get_series_status(series_id, sid)
        return web.json_response({"ok": True, "series_id": series_id, "control": control, "jobs": fires})

    async def update_job_series(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != MAIN_CHAT_SESSION_ID or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        series_id = request.match_info["series_id"]
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        status = body.get("status")
        if status not in ("active", "paused", "cancelled"):
            return web.json_response({"ok": False, "error": "status must be active, paused, or cancelled"}, status=400)
        fires = store.list_series_jobs(series_id)
        if not fires or any(f.get("session_id") != sid for f in fires):
            return web.json_response({"ok": False, "error": "series not found"}, status=404)
        current = store.get_series_status(series_id, sid)
        if current is not None and current.get("status") == "cancelled":
            return web.json_response({"ok": False, "error": "cancelled series cannot be reactivated"}, status=409)
        try:
            control = store.set_series_status(series_id, sid, status)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response({"ok": True, "series_id": series_id, "control": control})

    async def grant_supervised_browser(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser grants are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_grant is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        url = body.get("url")
        if not isinstance(url, str) or not url.strip():
            return web.json_response({"ok": False, "error": "url is required and must be a string"}, status=400)
        interactive = bool(body.get("interactive", False))
        try:
            if interactive:
                result = await asyncio.to_thread(browser_grant, sid, url.strip(), True)
            else:
                result = await asyncio.to_thread(browser_grant, sid, url.strip())
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "browser grant failed"}, status=400)
        return web.json_response({"ok": True, "grant": result})

    async def stop_supervised_browser(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser stop is owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_stop is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            result = await asyncio.to_thread(browser_stop, sid)
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "browser stop failed"}, status=400)
        return web.json_response({"ok": True, "stopped": result})

    async def stream_events(request: web.Request) -> web.StreamResponse:
        sid = request.match_info["session_id"]
        guard = _external_session_guard(request, sid)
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
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await resp.prepare(request)
        items = hub.replay_after(sid, after_seq=after_seq)
        cursor = items[-1]["seq"] if items else after_seq
        if not live_tail:
            for ev in items:
                frame = format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"])
                await resp.write(frame.encode("utf-8"))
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
                    frame = format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"])
                    await resp.write(frame.encode("utf-8"))
                    cursor = max(cursor, int(ev["seq"]))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp

    async def list_approvals(request: web.Request) -> web.Response:
        if on_approvals_polled is not None:
            try:
                on_approvals_polled()
            except Exception:  # noqa: BLE001
                pass
        sid = request.query.get("session_id")
        approvals = store.list_pending_approvals(session_id=sid)
        if not _owner_local_only(request):
            approvals = [row for row in approvals if row["tool_name"] != "schedule-proposal"]
        return web.json_response({"ok": True, "approvals": approvals})

    async def list_permission_rules(_request: web.Request) -> web.Response:
        rules = permission_rules_getter() if permission_rules_getter is not None else []
        return web.json_response({"ok": True, "rules": rules, "count": len(rules)})

    async def delete_permission_rule(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Permission rule removal requires owner access."}, status=403)
        if permission_rule_deleter is None:
            return web.json_response({"ok": False, "error": "permission rules unavailable"}, status=501)
        rid = request.match_info["rule_id"]
        ok = await asyncio.to_thread(permission_rule_deleter, rid)
        return web.json_response({"ok": ok, "rule_id": rid}, status=200 if ok else 404)

    async def list_artifacts_route(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Artifacts require owner access."}, status=403)
        if artifacts_getter is None:
            return web.json_response({"ok": True, "artifacts": [], "count": 0, "counts": {}})
        category = str(request.query.get("category") or "").strip()
        try:
            limit = int(request.query.get("limit") or "120")
        except ValueError:
            limit = 120
        return web.json_response(await asyncio.to_thread(artifacts_getter, category=category, limit=limit))

    async def get_artifact_file_route(request: web.Request) -> web.StreamResponse:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Artifacts require owner access."}, status=403)
        if artifact_file_resolver is None:
            return web.json_response({"ok": False, "error": "artifacts unavailable"}, status=501)
        raw_path = str(request.query.get("path") or "").strip()
        resolved = await asyncio.to_thread(artifact_file_resolver, raw_path)
        if resolved is None:
            return web.json_response({"ok": False, "error": "artifact not found or forbidden"}, status=404)
        headers: dict[str, str] = {"X-Content-Type-Options": "nosniff"}
        if resolved.suffix.lower() in _ARTIFACT_ATTACHMENT_EXTS:
            safe_name = re.sub(r'[^A-Za-z0-9._ -]+', '_', resolved.name).strip() or "artifact"
            headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
            headers["Content-Security-Policy"] = "sandbox"
        return web.FileResponse(resolved, headers=headers)

    async def resolve_approval(request: web.Request) -> web.Response:
        aid = request.match_info["approval_id"]
        existing = store.get_approval(aid)
        schedule_proposal = existing is not None and existing["tool_name"] == "schedule-proposal"
        owner_local = _owner_local_only(request)
        if schedule_proposal:
            if not owner_local:
                return web.json_response({"ok": False, "error": "approval not found or already resolved"}, status=404)
            body = await _strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            if body.get("decision") not in ("approve", "deny") or not set(body) <= {"decision", "note"}:
                return web.json_response({"ok": False, "error": "decision must be approve or deny"}, status=400)
        else:
            body = await request.json()
        raw_decision = str(body.get("decision") or "deny").strip().lower()
        always = bool(body.get("always", False)) or raw_decision in ("allow_always", "always")
        note = str(body.get("note") or ("approved_always" if always else ""))
        row = store.resolve_approval(aid, decision=raw_decision, note=note, allow_schedule_approval=owner_local)
        if row is None:
            return web.json_response({"ok": False, "error": "approval not found or already resolved"}, status=404)
        notify_dec = "allow_always" if (always and row.get("status") == "approved") else str(row.get("status") or raw_decision)
        if on_approval_resolved is not None:
            try:
                on_approval_resolved(aid, notify_dec, str(row.get("session_id") or ""))
            except Exception:  # noqa: BLE001
                pass
        return web.json_response({"ok": True, "approval": row, "always": always})

    async def list_tools(_request: web.Request) -> web.Response:
        items = tools_provider() if tools_provider is not None else []
        return web.json_response({"ok": True, "tools": items, "count": len(items)})

    async def tool_catalog(_request: web.Request) -> web.Response:
        return web.json_response(tool_workspace.catalog() if tool_workspace else {"sources": [], "slash_commands": []})

    async def tool_source(request: web.Request) -> web.Response:
        if tool_workspace is None:
            return web.json_response({"error": "Tool source editor unavailable."}, status=501)
        if request[ACTOR_KEY] != "owner:loopback" or request.remote not in ("127.0.0.1", "::1"):
            return web.json_response({"error": "Tool source editing is available in the owner’s local WebUI."}, status=403)
        if request.headers.get("Sec-Fetch-Site") != "same-origin":
            return web.json_response({"error": "Open the tool editor from the local WebUI."}, status=403)
        try:
            if request.method == "GET":
                return web.json_response(tool_workspace.read(request.query.get("path", "")))
            if request.headers.get("Origin") != f"{request.scheme}://{request.host}" or request.content_type != "application/json":
                return web.json_response({"error": "Source saves require a same-origin JSON request."}, status=403)
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("path"), str) or not isinstance(body.get("source"), str):
                raise ValueError("A source path and Python source are required.")
            revision = body.get("revision")
            if revision is not None and not isinstance(revision, str):
                raise ValueError("Invalid source revision.")
            return web.json_response(tool_workspace.save(body["path"], body["source"], revision))
        except SourceConflict as error:
            return web.json_response({"error": str(error)}, status=409)
        except ValueError as error:
            return web.json_response({"error": str(error)}, status=400)
        except FileNotFoundError:
            return web.json_response({"error": "Source file not found."}, status=404)
        except OSError:
            return web.json_response({"error": "The repository source could not be accessed."}, status=500)

    _models_cache: dict[str, Any] = {"ts": 0.0, "info": None}

    async def list_models(request: web.Request) -> web.Response:
        force_refresh = request.query.get("refresh") in ("1", "true", "yes")
        now = time.monotonic()
        if not force_refresh and _models_cache["info"] is not None and (now - _models_cache["ts"]) < 10.0:
            info = _models_cache["info"]
        else:
            info = await asyncio.to_thread(models_provider) if models_provider is not None else {"active": "", "models": []}
            _models_cache["ts"] = time.monotonic()
            _models_cache["info"] = info
        active = str(info.get("active") or "")
        raw_models = list(info.get("models") or [])
        openai_data: list[dict[str, Any]] = [
            {"id": "jaeger", "object": "model", "owned_by": "jaeger", "default": True}
        ]
        seen_ids = {"jaeger"}
        for m in raw_models:
            mid = str(m.get("id") or "").strip() if isinstance(m, dict) else ""
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                openai_data.append({
                    "id": f"jaeger/{mid}",
                    "object": "model",
                    "owned_by": str(m.get("provider") or "local"),
                    "default": mid == active,
                })
        return web.json_response({"ok": True, "object": "list", "data": openai_data, "default": "jaeger", **info})

    async def openai_chat_completions(request: web.Request) -> web.StreamResponse:
        """OpenAI-compatible /v1/chat/completions endpoint for jaeger-chat (VS Code) & SDKs."""
        body = await request.json()
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return web.json_response({"error": {"message": "messages list is required", "type": "invalid_request_error"}}, status=400)
        prompt = ""
        for msg in reversed(messages):
            if isinstance(msg, dict) and str(msg.get("role") or "") == "user":
                content = msg.get("content")
                if isinstance(content, str):
                    prompt = content.strip()
                elif isinstance(content, list):
                    prompt = " ".join(
                        str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"
                    ).strip()
                if prompt:
                    break
        if not prompt:
            return web.json_response({"error": {"message": "non-empty user message is required", "type": "invalid_request_error"}}, status=400)

        req_sid = (request.headers.get("X-Jaeger-Session-Id") or "").strip()
        if req_sid and store.get_session(req_sid) is not None:
            sid = req_sid
        else:
            sid = store.main_chat_session()["session_id"]

        model_name = str(body.get("model") or "jaeger")
        want_stream = bool(body.get("stream", False))
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        _, fut = coordinator.submit(
            sid,
            prompt,
            owner_schedule_proposal_allowed=_owner_local_only(request),
        )
        outcome = await asyncio.to_thread(fut.result, 180.0)
        reply_text = str(outcome.get("content") or "")

        if not want_stream:
            return web.json_response({
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": model_name,
                "session_id": sid,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply_text},
                        "finish_reason": "stop",
                    }
                ],
            })

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Jaeger-Session-Id": sid,
            },
        )
        await resp.prepare(request)
        chunk1 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_name,
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_text}, "finish_reason": None}],
        }
        chunk2 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_name,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        await resp.write(f"data: {json.dumps(chunk1)}\n\n".encode("utf-8"))
        await resp.write(f"data: {json.dumps(chunk2)}\n\n".encode("utf-8"))
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    async def select_model(request: web.Request) -> web.Response:
        if model_selector is None:
            return web.json_response({"ok": False, "error": "model selection unavailable"}, status=501)
        body = await request.json()
        model_id = str(body.get("model") or "").strip()
        if not model_id:
            return web.json_response({"ok": False, "error": "model is required"}, status=400)
        res = await asyncio.to_thread(model_selector, model_id)
        _models_cache["info"] = None
        _models_cache["ts"] = 0.0
        return web.json_response({"ok": True, **res})

    async def get_model_cookbook(request: web.Request) -> web.Response:
        if cookbook_provider is None:
            return web.json_response({"ok": False, "error": "model cookbook unavailable"}, status=501)
        modality = (request.query.get("modality") or "all").strip().lower()
        ram_raw = (request.query.get("ram_gb") or "").strip()
        host_ram: float | None = None
        if ram_raw:
            try:
                host_ram = float(ram_raw)
            except ValueError:
                return web.json_response({"ok": False, "error": "invalid ram_gb"}, status=400)
        include_unfit = (request.query.get("include_unfit") or "true").strip().lower() not in ("0", "false", "no")
        try:
            payload = await asyncio.to_thread(
                cookbook_provider,
                modality=modality,
                host_ram_gb=host_ram,
                include_unfit=include_unfit,
            )
            return web.json_response(payload)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def run_model_roundtable(request: web.Request) -> web.Response:
        if roundtable_runner is None:
            return web.json_response({"ok": False, "error": "roundtable unavailable"}, status=501)
        body = await request.json()
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        models = body.get("models") if isinstance(body.get("models"), list) else []
        try:
            res = await asyncio.to_thread(
                roundtable_runner,
                prompt=prompt,
                models=[str(m) for m in models],
                blind=bool(body.get("blind", False)),
                critique_round=bool(body.get("critique_round", False)),
                consensus=bool(body.get("consensus", True)),
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_model_telemetry(request: web.Request) -> web.Response:
        if model_telemetry_provider is None:
            return web.json_response({"ok": False, "error": "model telemetry unavailable"}, status=501)
        try:
            window_days = float(request.query.get("window_days") or "7")
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid window_days"}, status=400)
        include_live = (request.query.get("live") or "true").strip().lower() not in ("0", "false", "no")
        include_or = (request.query.get("openrouter_catalog") or "false").strip().lower() in ("1", "true", "yes")
        payload = await asyncio.to_thread(
            model_telemetry_provider,
            window_days=window_days,
            include_live_providers=include_live,
            include_openrouter_catalog=include_or,
        )
        return web.json_response(payload)

    async def get_model_risk_cards(request: web.Request) -> web.Response:
        if model_risk_provider is None:
            return web.json_response({"ok": False, "error": "model risk cards unavailable"}, status=501)
        mid = (request.query.get("model") or "").strip() or None
        payload = await asyncio.to_thread(model_risk_provider, model_id=mid)
        return web.json_response(payload)

    async def run_model_eval(request: web.Request) -> web.Response:
        if model_eval_runner is None:
            return web.json_response({"ok": False, "error": "model eval suite unavailable"}, status=501)
        body = await request.json()
        models = body.get("models") if isinstance(body.get("models"), list) else []
        try:
            res = await asyncio.to_thread(model_eval_runner, models=[str(m) for m in models])
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_model_providers(_request: web.Request) -> web.Response:
        if model_providers_getter is None:
            return web.json_response({"ok": True, "providers": [], "cloud_catalog": []})
        payload = await asyncio.to_thread(model_providers_getter)
        return web.json_response(payload)

    async def put_model_provider(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Provider setup requires owner access."}, status=403)
        if model_provider_updater is None:
            return web.json_response({"ok": False, "error": "provider setup unavailable"}, status=501)
        provider_id = request.match_info["provider_id"]
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(model_provider_updater, provider_id, body)
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_model_pull(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Model pull requires owner access."}, status=403)
        if model_puller is None:
            return web.json_response({"ok": False, "error": "model pull unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(model_puller, body)
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def post_model_decide(request: web.Request) -> web.Response:
        if model_jev_tester is None:
            return web.json_response({"ok": False, "error": "JEV router tester unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(model_jev_tester, body)
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def get_model_jev_status(_request: web.Request) -> web.Response:
        if model_jev_status is None:
            return web.json_response({"ok": False, "error": "JEV engine status unavailable"}, status=501)
        try:
            res = await asyncio.to_thread(model_jev_status)
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def post_model_jev_install(request: web.Request) -> web.Response:
        if model_jev_installer is None:
            return web.json_response({"ok": False, "error": "JEV engine installer unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(model_jev_installer, body)
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def get_model_jev_upstream(_request: web.Request) -> web.Response:
        if model_jev_upstream is None:
            return web.json_response({"ok": False, "error": "Upstream release check unavailable"}, status=501)
        try:
            res = await asyncio.to_thread(model_jev_upstream)
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    async def run_deep_research(request: web.Request) -> web.Response:
        if research_runner is None:
            return web.json_response({"ok": False, "error": "deep research unavailable"}, status=501)
        body = await request.json()
        topic = str(body.get("topic") or "").strip()
        if not topic:
            return web.json_response({"ok": False, "error": "topic is required"}, status=400)
        try:
            res = await asyncio.to_thread(
                research_runner,
                topic=topic,
                max_queries=int(body.get("max_queries") or 3),
                max_sources=int(body.get("max_sources") or 6),
                fetch_pages=bool(body.get("fetch_pages", True)),
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def list_research_reports_route(request: web.Request) -> web.Response:
        if research_lister is None:
            return web.json_response({"ok": True, "reports": []})
        limit = int(request.query.get("limit") or "25")
        rows = await asyncio.to_thread(research_lister, limit)
        return web.json_response({"ok": True, "reports": rows, "count": len(rows)})

    async def get_system_mode(_request: web.Request) -> web.Response:
        if mode_getter is None:
            return web.json_response({"ok": True, "mode": "build"})
        return web.json_response(mode_getter())

    async def set_system_mode(request: web.Request) -> web.Response:
        if mode_setter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        body = await request.json()
        mode = str(body.get("mode") or "").strip()
        try:
            return web.json_response(mode_setter(mode))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    _modules = modules_registry if modules_registry is not None else ModuleToggleRegistry(store.db_path.parent)

    def _modules_estop_active() -> bool:
        if governor is None:
            return False
        if hasattr(governor, "estop_active"):
            return bool(governor.estop_active)
        if hasattr(governor, "_estop_active"):
            return bool(governor._estop_active)
        if hasattr(governor, "snapshot"):
            try:
                return bool(governor.snapshot().get("estop_active"))
            except Exception:  # noqa: BLE001
                return False
        return False

    def _module_runtime_overlay() -> dict[str, dict[str, Any]]:
        overlay: dict[str, dict[str, Any]] = {}
        estop_active = _modules_estop_active()
        if droid_embodiment is not None:
            try:
                st = droid_embodiment.observe() if hasattr(droid_embodiment, "observe") else droid_embodiment.status()
                overlay["camera_gimbal"] = {
                    "available": True,
                    "running": bool(st.get("awake")),
                    "reason": "estop_active" if estop_active else ("parked" if st.get("sleeping") else ""),
                }
            except Exception:  # noqa: BLE001
                overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "probe_error"}
        else:
            overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "not_attached"}

        if live_vision_controller is not None and callable(live_vision_controller.get("status")):
            try:
                lv = live_vision_controller["status"]()
                lv_st = lv.get("status") if isinstance(lv, dict) and isinstance(lv.get("status"), dict) else (lv if isinstance(lv, dict) else {})
                overlay["live_vision"] = {"available": True, "running": bool(lv_st.get("running"))}
            except Exception:  # noqa: BLE001
                overlay["live_vision"] = {"available": False, "running": False}
        else:
            overlay["live_vision"] = {"available": False, "running": False, "reason": "not_attached"}

        overlay["people_recognition"] = {
            "available": people_controller is not None,
            "running": bool(people_controller is not None and _modules.is_enabled("people_recognition")),
        }
        overlay["watch_with_me"] = {"available": watch_along_controller is not None}
        overlay["minecraft"] = {
            "available": minecraft_embodiment is not None,
            "running": bool(minecraft_embodiment is not None and not getattr(minecraft_embodiment, "paused", True)),
        }
        return overlay

    async def _apply_module_side_effects(changed: dict[str, bool]) -> dict[str, Any]:
        effects: dict[str, Any] = {}
        estop_active = _modules_estop_active()
        if "live_vision" in changed and live_vision_controller is not None:
            if not changed["live_vision"] and callable(live_vision_controller.get("stop")):
                try:
                    effects["live_vision"] = await asyncio.to_thread(live_vision_controller["stop"])
                except Exception as exc:  # noqa: BLE001
                    effects["live_vision"] = {"ok": False, "error": str(exc)}
            elif changed["live_vision"] and callable(live_vision_controller.get("start")):
                if estop_active:
                    effects["live_vision"] = {"ok": False, "error": "estop_active"}
                else:
                    try:
                        effects["live_vision"] = await asyncio.to_thread(live_vision_controller["start"])
                    except Exception as exc:  # noqa: BLE001
                        effects["live_vision"] = {"ok": False, "error": str(exc)}
        if "camera_gimbal" in changed and droid_embodiment is not None:
            if not changed["camera_gimbal"]:
                try:
                    effects["camera_gimbal"] = await asyncio.to_thread(
                        droid_embodiment.sleep, reason="module_disabled"
                    )
                except Exception as exc:  # noqa: BLE001
                    effects["camera_gimbal"] = {"ok": False, "error": str(exc)}
            else:
                if estop_active:
                    effects["camera_gimbal"] = {"ok": False, "error": "estop_active"}
                else:
                    try:
                        effects["camera_gimbal"] = await asyncio.to_thread(
                            droid_embodiment.wake, reason="module_enabled"
                        )
                    except Exception as exc:  # noqa: BLE001
                        effects["camera_gimbal"] = {"ok": False, "error": str(exc)}
        return effects

    async def get_system_modules(_request: web.Request) -> web.Response:
        return web.json_response(_modules.snapshot(_module_runtime_overlay()))

    async def post_system_modules(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        try:
            if body.get("cycle_preset"):
                snap, changed = _modules.cycle_preset()
            elif body.get("preset"):
                snap, changed = _modules.apply_preset(str(body["preset"]))
            elif body.get("module"):
                en = body.get("enabled")
                snap, changed = _modules.set_module(str(body["module"]), None if en is None else bool(en))
            elif isinstance(body.get("modules"), dict):
                snap, changed = _modules.update_many(body["modules"])
            else:
                return web.json_response(
                    {"ok": False, "error": "Provide 'preset', 'cycle_preset', 'module', or 'modules'"},
                    status=400,
                )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        side_effects = await _apply_module_side_effects(changed)
        snap = _modules.snapshot(_module_runtime_overlay())
        _emit_global("module.state_changed", {"preset": snap["preset"], "changed": changed, "modules": snap["modules"]})
        return web.json_response({**snap, "changed": changed, "side_effects": side_effects})

    async def post_system_module_one(request: web.Request) -> web.Response:
        module_id = request.match_info["module_id"]
        body = await request.json() if request.can_read_body else {}
        enabled = body.get("enabled") if isinstance(body, dict) and "enabled" in body else None
        try:
            _, changed = _modules.set_module(module_id, None if enabled is None else bool(enabled))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        side_effects = await _apply_module_side_effects(changed)
        snap = _modules.snapshot(_module_runtime_overlay())
        _emit_global("module.state_changed", {"preset": snap["preset"], "changed": changed, "modules": snap["modules"]})
        return web.json_response({**snap, "changed": changed, "side_effects": side_effects})

    async def list_evidence_route(request: web.Request) -> web.Response:
        if evidence_store is None:
            return web.json_response({"ok": True, "items": []})
        limit = int(request.query.get("limit") or "20")
        items = evidence_store.list_recent(limit=limit)
        return web.json_response({"ok": True, "items": items, "count": len(items)})

    async def inspect_evidence_route(request: web.Request) -> web.Response:
        if evidence_store is None:
            return web.json_response({"ok": False, "error": "evidence store unavailable"}, status=501)
        ev_id = request.match_info["evidence_id"]
        offset = int(request.query.get("offset") or "0")
        limit = int(request.query.get("limit") or "4000")
        search = request.query.get("search") or ""
        res = evidence_store.inspect(ev_id, offset=offset, limit=limit, search=search)
        return web.json_response(res, status=200 if res.get("ok") else 404)

    async def list_importers_route(_request: web.Request) -> web.Response:
        if agent_importer is None:
            return web.json_response({"ok": True, "sources": [], "count": 0})
        return web.json_response(await asyncio.to_thread(agent_importer, {"action": "discover"}))

    async def run_importer_route(request: web.Request) -> web.Response:
        if agent_importer is None:
            return web.json_response({"ok": False, "error": "agent importer unavailable"}, status=501)
        body = await request.json()
        try:
            res = await asyncio.to_thread(
                agent_importer,
                {
                    "action": "import",
                    "source": str(body.get("source") or ""),
                    "dry_run": bool(body.get("dry_run", True)),
                },
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_avatar_packs(_request: web.Request) -> web.Response:
        if avatar_packs_provider is None:
            return web.json_response({"ok": True, "packs": [], "count": 0})
        return web.json_response(await asyncio.to_thread(avatar_packs_provider))

    async def get_characters(_request: web.Request) -> web.Response:
        if characters_getter is None:
            return web.json_response({"ok": False, "error": "characters unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(characters_getter))

    async def post_character(request: web.Request) -> web.Response:
        if character_upserter is None:
            return web.json_response({"ok": False, "error": "character creation unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_upserter, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_character(request: web.Request) -> web.Response:
        if character_deleter is None:
            return web.json_response({"ok": False, "error": "character deletion unavailable"}, status=501)
        cid = request.match_info["character_id"]
        return web.json_response(await asyncio.to_thread(character_deleter, cid))

    async def post_character_import(request: web.Request) -> web.Response:
        if character_importer is None:
            return web.json_response({"ok": False, "error": "character import unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_importer, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_character_export(request: web.Request) -> web.Response:
        if character_exporter is None:
            return web.json_response({"ok": False, "error": "character export unavailable"}, status=501)
        cid = request.match_info["character_id"]
        try:
            return web.json_response(await asyncio.to_thread(character_exporter, cid))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)

    async def post_character_activate(request: web.Request) -> web.Response:
        if character_activator is None:
            return web.json_response({"ok": False, "error": "character activation unavailable"}, status=501)
        cid = request.match_info["character_id"]
        try:
            return web.json_response(await asyncio.to_thread(character_activator, cid))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)

    async def post_character_promote_pack(request: web.Request) -> web.Response:
        if character_promoter is None:
            return web.json_response({"ok": False, "error": "character pack promotion unavailable"}, status=501)
        cid = request.match_info["character_id"]
        try:
            return web.json_response(await asyncio.to_thread(character_promoter, cid))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_avatar_perform(request: web.Request) -> web.Response:
        if avatar_performer is None:
            return web.json_response({"ok": False, "error": "avatar perform unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        return web.json_response(await asyncio.to_thread(avatar_performer, body))

    async def get_specialist_agents(_request: web.Request) -> web.Response:
        if specialist_agents_getter is None:
            return web.json_response({"ok": False, "error": "specialist agents unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(specialist_agents_getter))

    async def get_system_monitor(_request: web.Request) -> web.Response:
        if system_monitor_getter is None:
            return web.json_response({"ok": False, "error": "system monitor unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(system_monitor_getter))

    async def post_system_monitor_relieve(_request: web.Request) -> web.Response:
        if system_pressure_reliever is None:
            return web.json_response({"ok": False, "error": "pressure relief unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(system_pressure_reliever))

    async def post_office_agent(request: web.Request) -> web.Response:
        if office_agent_upserter is None:
            return web.json_response({"ok": False, "error": "team editing unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(office_agent_upserter, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_office_agent(request: web.Request) -> web.Response:
        if office_agent_deleter is None:
            return web.json_response({"ok": False, "error": "team deletion unavailable"}, status=501)
        rid = request.match_info["role_id"]
        return web.json_response(await asyncio.to_thread(office_agent_deleter, rid))

    async def post_character_vrm(request: web.Request) -> web.Response:
        if character_vrm_attacher is None:
            return web.json_response({"ok": False, "error": "VRM attachment unavailable"}, status=501)
        cid = request.match_info["character_id"]
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_vrm_attacher, cid, body))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_character_portrait(request: web.Request) -> web.Response:
        if character_portrait_attacher is None:
            return web.json_response({"ok": False, "error": "Portrait attachment unavailable"}, status=501)
        cid = request.match_info["character_id"]
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_portrait_attacher, cid, body))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_nexus_jp01_channels(_request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "jp01_channels"}))

    async def get_nexus_info(request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        url = request.query.get("station_url") or "http://127.0.0.1:8000"
        try:
            return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "info", "station_url": url}))
        except (PermissionError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc), "station_url": url}, status=502)

    async def get_nexus_snapshot(request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        url = request.query.get("station_url") or "http://127.0.0.1:8000"
        try:
            return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "snapshot", "station_url": url}))
        except (PermissionError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc), "station_url": url}, status=502)

    async def get_board(_request: web.Request) -> web.Response:
        if kanban_board is None:
            return web.json_response({"ok": True, "columns": {}, "counts": {}, "total": 0})
        return web.json_response(kanban_board.summary())

    async def create_board_card(request: web.Request) -> web.Response:
        if kanban_board is None:
            return web.json_response({"ok": False, "error": "board unavailable"}, status=501)
        body = await request.json()
        try:
            card = kanban_board.create_card(
                str(body.get("title") or ""),
                column=str(body.get("column") or "todo"),
                priority=int(body.get("priority") or 2),
                tags=body.get("tags") if isinstance(body.get("tags"), list) else (),
                notes=str(body.get("notes") or ""),
            )
            return web.json_response({"ok": True, "card": card.to_dict()}, status=201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def move_board_card(request: web.Request) -> web.Response:
        if kanban_board is None:
            return web.json_response({"ok": False, "error": "board unavailable"}, status=501)
        cid = request.match_info["card_id"]
        body = await request.json()
        try:
            card = kanban_board.move_card(
                cid,
                str(body.get("column") or "in_progress"),
                notes=str(body["notes"]) if body.get("notes") is not None else None,
            )
            return web.json_response({"ok": True, "card": card.to_dict()})
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_board_card(request: web.Request) -> web.Response:
        if kanban_board is None:
            return web.json_response({"ok": False, "error": "board unavailable"}, status=501)
        cid = request.match_info["card_id"]
        ok = kanban_board.delete_card(cid)
        return web.json_response({"ok": ok, "deleted": cid}, status=200 if ok else 404)

    async def list_reminders_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": True, "reminders": [], "count": 0})
        status_filter = request.query.get("status", "pending") or None
        rows = [r.to_dict() for r in reminder_store.list_reminders(status=status_filter)]
        return web.json_response({"ok": True, "reminders": rows, "count": len(rows)})

    async def create_reminder_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": False, "error": "reminders unavailable"}, status=501)
        body = await request.json()
        try:
            rem = reminder_store.schedule(
                str(body.get("message") or ""),
                in_minutes=float(body["in_minutes"]) if body.get("in_minutes") is not None else None,
                at_iso=str(body["at_iso"]) if body.get("at_iso") else None,
            )
            return web.json_response({"ok": True, "reminder": rem.to_dict()}, status=201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def cancel_reminder_route(request: web.Request) -> web.Response:
        if reminder_store is None:
            return web.json_response({"ok": False, "error": "reminders unavailable"}, status=501)
        rid = request.match_info["reminder_id"]
        ok = reminder_store.cancel(rid)
        return web.json_response({"ok": ok, "cancelled": rid}, status=200 if ok else 404)

    async def get_model_routing(_request: web.Request) -> web.Response:
        if routing_provider is None:
            return web.json_response({"ok": True, "active": "", "routing": {}})
        return web.json_response({"ok": True, **routing_provider()})

    async def put_model_routing(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Model routing requires owner access."}, status=403)
        if routing_updater is None:
            return web.json_response({"ok": False, "error": "model routing unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if "reasoning_effort" in body and body["reasoning_effort"] not in ("low", "medium", "high"):
            return web.json_response({"ok": False, "error": "Unsupported thinking effort"}, status=400)
        if "routing_mode" in body and str(body["routing_mode"]).strip().lower() not in ("primary_fallback", "jev"):
            return web.json_response({"ok": False, "error": "Unsupported routing_mode"}, status=400)
        try:
            return web.json_response({"ok": True, **(await asyncio.to_thread(routing_updater, body))})
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_onboarding_status(_request: web.Request) -> web.Response:
        if onboarding_provider is None:
            return web.json_response({"ok": True, "completed": True})
        return web.json_response({"ok": True, **(await asyncio.to_thread(onboarding_provider))})

    async def post_onboarding_complete(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Onboarding requires owner access."}, status=403)
        if onboarding_completer is None:
            return web.json_response({"ok": False, "error": "onboarding unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        return web.json_response({"ok": True, **(await asyncio.to_thread(onboarding_completer, body))})

    async def get_cognition_briefing(_request: web.Request) -> web.Response:
        if briefing_provider is None:
            return web.json_response({"ok": True, "summary": "", "recent_actions": [], "active_goals": []})
        return web.json_response({"ok": True, **(await asyncio.to_thread(briefing_provider))})

    async def list_skills(_request: web.Request) -> web.Response:
        items = (await asyncio.to_thread(skills_provider)) if skills_provider is not None else []
        return web.json_response({"ok": True, "skills": items, "count": len(items)})

    async def get_apple_home_status(_request: web.Request) -> web.Response:
        if apple_home_status_getter is None:
            return web.json_response({"ok": False, "macos": False, "error": "Apple Home integration requires full macOS mode."})
        try:
            data = await asyncio.to_thread(apple_home_status_getter)
            return web.json_response(data)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_apple_home_setup(request: web.Request) -> web.Response:
        if apple_home_setup_runner is None:
            return web.json_response({"ok": False, "error": "Apple Home integration requires full macOS mode."}, status=501)
        body = await request.json()
        try:
            data = await asyncio.to_thread(apple_home_setup_runner, dict(body or {}))
            return web.json_response(data)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def get_agent_messages(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        try:
            limit = max(1, min(int(request.query.get("limit") or "50"), 500))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "Invalid 'limit' query parameter."}, status=400)
        payload = {
            "to": request.query.get("to") or "",
            "from": request.query.get("from") or "",
            "status": request.query.get("status") or "",
            "kind": request.query.get("kind") or "",
            "limit": limit,
        }
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "list", payload))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_agent_message(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        body = await request.json()
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "send", dict(body or {})))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_agent_message_ack(request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        body["message_id"] = request.match_info["message_id"]
        try:
            res = await asyncio.to_thread(agent_bus_handler, "ack", body)
            return web.json_response(res, status=200 if res.get("ok") else 404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def get_agent_restart_status(_request: web.Request) -> web.Response:
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "restart_status", {}))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def post_agent_restart_request(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Restart coordination requires owner access."}, status=403)
        if agent_bus_handler is None:
            return web.json_response({"ok": False, "error": "Agent bus unavailable."}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        try:
            return web.json_response(await asyncio.to_thread(agent_bus_handler, "restart_request", body))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def get_cognition_predictions(_request: web.Request) -> web.Response:
        if cognition_predictions_getter is None:
            return web.json_response({"ok": True, "predictions": []})
        try:
            return web.json_response(await asyncio.to_thread(cognition_predictions_getter))
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def get_autodream_status(_request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autodream_handler, "status", {}))

    async def post_autodream_run(_request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        res = await asyncio.to_thread(autodream_handler, "run", {})
        return web.json_response(res, status=200 if res.get("ok") else 409)

    async def post_autodream_proposal_decision(request: web.Request) -> web.Response:
        if autodream_handler is None:
            return web.json_response({"ok": False, "error": "autodream unavailable"}, status=501)
        pid = request.match_info["proposal_id"]
        decision = request.match_info["decision"]
        if decision not in ("approve", "reject"):
            return web.json_response({"ok": False, "error": "decision must be approve or reject"}, status=400)
        res = await asyncio.to_thread(autodream_handler, decision, {"proposal_id": pid})
        return web.json_response(res, status=200 if res.get("ok") else 404)

    async def list_workflows(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": True, "workflows": []})
        limit = int(request.query.get("limit", "25"))
        runs = [r.to_dict() for r in workflows_engine.list_runs(limit=limit)]
        return web.json_response({"ok": True, "workflows": runs})

    async def create_workflow(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": False, "error": "workflows unavailable"}, status=501)
        body = await request.json()
        run = workflows_engine.create_run(
            name=str(body.get("name") or "Workflow"),
            steps=list(body.get("steps") or []),
            context=dict(body.get("context") or {}),
        )
        return web.json_response({"ok": True, "workflow": run.to_dict()}, status=201)

    async def approve_workflow_step(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": False, "error": "workflows unavailable"}, status=501)
        rid = request.match_info["run_id"]
        body = await request.json()
        step_id = str(body.get("step_id") or "")
        approved = bool(body.get("approved", True))
        note = str(body.get("note") or "")
        run = workflows_engine.approve_step(rid, step_id, approved=approved, note=note)
        return web.json_response({"ok": True, "workflow": run.to_dict()})

    async def dry_run_workflow(request: web.Request) -> web.Response:
        if dry_run_simulator is None:
            return web.json_response({"ok": False, "error": "dry-run simulator unavailable"}, status=501)
        body = await request.json()
        report = dry_run_simulator.simulate_workflow(
            str(body.get("name") or "Workflow"),
            list(body.get("steps") or []),
            initial_context=dict(body.get("context") or {}),
        )
        return web.json_response({"ok": True, "dry_run": report.to_dict()})

    async def system_resources(_request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": True, "resources": {}})
        return web.json_response({"ok": True, "resources": governor.snapshot()})

    async def set_idle_life(request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": False, "error": "governor unavailable"}, status=501)
        body = await request.json()
        governor.set_idle_life_enabled(bool(body.get("enabled", True)))
        return web.json_response({"ok": True, "resources": governor.snapshot()})

    async def set_estop(request: web.Request) -> web.Response:
        if governor is None:
            return web.json_response({"ok": False, "error": "governor unavailable"}, status=501)
        body = await request.json()
        reason = str(body.get("reason") or "operator_api")
        ctx = dict(droid_os or {})
        safety_sup = ctx.get("safety_supervisor")
        headless_voice = ctx.get("headless_voice")
        expr_sync = ctx.get("expression_sync")
        if bool(body.get("active", True)):
            governor.trigger_estop(reason)
            if safety_sup is not None:
                safety_sup.engage_estop(reason, source="operator")
            if minecraft_embodiment is not None:
                minecraft_embodiment.estop(reason)
            if jp01_embodiment is not None:
                jp01_embodiment.estop(reason)
            if droid_embodiment is not None:
                droid_embodiment.estop(reason)
            if live_vision_controller is not None and callable(live_vision_controller.get("stop")):
                try:
                    live_vision_controller["stop"](reason=f"estop:{reason}")
                except Exception:  # noqa: BLE001
                    pass
            if headless_voice is not None:
                try:
                    headless_voice.stop(reason=f"estop:{reason}")
                except Exception:  # noqa: BLE001
                    pass
            if expr_sync is not None:
                try:
                    expr_sync.on_estop(reason=reason)
                except Exception:  # noqa: BLE001
                    pass
        else:
            scopes = request.get(SCOPES_KEY, frozenset())
            if not _is_owner_actor(request) or ("*" not in scopes and "estop:release" not in scopes):
                return web.json_response(
                    {"ok": False, "error": "E-Stop release requires authenticated owner privileges."},
                    status=403,
                )
            governor.release_estop()
            if safety_sup is not None:
                safety_sup.release_estop(source="operator")
            if minecraft_embodiment is not None:
                minecraft_embodiment.release_estop()
            if jp01_embodiment is not None and getattr(jp01_embodiment.latch, "engaged", False):
                jp01_embodiment.latch.release(source="operator")
            if droid_embodiment is not None:
                droid_embodiment.release_estop()
        payload: dict[str, Any] = {"ok": True, "resources": governor.snapshot()}
        if safety_sup is not None:
            payload["safety"] = safety_sup.status()
        return web.json_response(payload)

    async def get_cognition_state(_request: web.Request) -> web.Response:
        if cognition_loop is None:
            return web.json_response({"ok": True, "cognition": {}, "world": {}})
        return web.json_response({
            "ok": True,
            "cognition": cognition_loop.state.to_dict(),
            "autonomy": initiative_engine.status() if initiative_engine is not None else {},
            "world": world_model.snapshot() if world_model is not None else {},
            "perceptions": [p.to_dict() for p in (world_model.recent_perceptions(limit=12) if world_model else [])],
        })

    async def get_cognition_actions(request: web.Request) -> web.Response:
        if initiative_engine is None:
            return web.json_response({"ok": True, "actions": [], "status": {}})
        limit = int(request.query.get("limit", "30"))
        return web.json_response({
            "ok": True,
            "status": initiative_engine.status(),
            "actions": initiative_engine.list_actions(limit=limit),
        })

    async def post_cognition_autonomy(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Autonomy control requires owner access."}, status=403)
        if initiative_engine is None:
            return web.json_response({"ok": False, "error": "initiative engine unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if ("elevated" in body or "autonomy_mode" in body) and not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Execution mode toggle is owner-local only."}, status=403)
        updated = False
        kwargs: dict[str, Any] = {}
        for k in (
            "enabled",
            "cooldown_s",
            "max_actions_per_hour",
            "active_start_hour",
            "active_end_hour",
            "auto_goal_mode",
            "auto_goal_cooldown_s",
            "max_active_goals",
            "maintenance_interval_s",
        ):
            if k in body:
                kwargs[k] = body[k]
                updated = True
        if updated:
            initiative_engine.update_config(**kwargs)
        elevated_res: dict[str, Any] | None = None
        if "autonomy_mode" in body and execution_mode_setter is not None:
            elevated_res = execution_mode_setter(mode=str(body["autonomy_mode"]))
        elif "elevated" in body and elevated_toggler is not None:
            elevated_res = elevated_toggler(bool(body["elevated"]))
        triggered: dict[str, Any] | None = None
        if body.get("trigger_now"):
            if _governor_estop_active():
                return web.json_response({"ok": False, "error": "estop_active"}, status=409)
            ctx = {
                "world": world_model.snapshot() if world_model is not None else {},
                "resources": governor.snapshot() if governor is not None else {},
                "trigger": "owner_manual_step",
            }
            triggered = await initiative_engine.evaluate_tick(ctx, force=True)
        return web.json_response({
            "ok": True,
            "status": initiative_engine.status(),
            **({"execution_mode": elevated_res} if elevated_res is not None else {}),
            **({"triggered": triggered} if triggered is not None else {}),
        })

    async def get_execution_mode(_request: web.Request) -> web.Response:
        if execution_mode_getter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        return web.json_response(execution_mode_getter())

    async def put_execution_mode(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Execution mode change requires owner-local access."}, status=403)
        if execution_mode_setter is None:
            return web.json_response({"ok": False, "error": "execution mode unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        mode_arg = str(body["autonomy_mode"]) if "autonomy_mode" in body else None
        elev_arg = bool(body["elevated"]) if "elevated" in body else None
        res = execution_mode_setter(mode=mode_arg, elevated=elev_arg)
        status = 200 if res.get("ok", True) else 400
        return web.json_response(res, status=status)

    async def post_perception(request: web.Request) -> web.Response:
        if cognition_loop is None:
            return web.json_response({"ok": False, "error": "cognition loop unavailable"}, status=501)
        body = await request.json()
        ev = cognition_loop.ingest_perception(
            modality=str(body.get("modality") or "owner"),
            kind=str(body.get("kind") or "event"),
            payload=dict(body.get("payload") or {}),
            salience=float(body.get("salience", 0.6)),
        )
        return web.json_response({"ok": True, "perception": ev.to_dict()}, status=201)

    async def get_avatar(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        try:
            data = avatar_store.get_agent_avatar(request.match_info["agent_id"])
            return web.json_response({"ok": True, **data})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def put_avatar(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        try:
            data = avatar_store.set_agent_avatar(
                request.match_info["agent_id"],
                asset_sha=body.get("asset_sha"),
                mode=str(body.get("mode") or "2d_character"),
                display_name=str(body.get("display_name") or request.match_info["agent_id"].capitalize()),
                accent_color=str(body.get("accent_color") or "#5B8DEF"),
                preset=str(body.get("preset") or "studio_cel"),
            )
            return web.json_response({"ok": True, **data})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def put_avatar_live(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        try:
            live = avatar_store.set_live_state(
                request.match_info["agent_id"],
                emotion=body.get("emotion"),
                intensity=body.get("intensity"),
                state=body.get("state"),
                amplitude=body.get("amplitude"),
            )
            return web.json_response({"ok": True, "live": live})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def get_avatar_visemes(request: web.Request) -> web.Response:
        text = str(request.query.get("text") or "Hello, Jaeger is online.")
        timeline = build_viseme_timeline(text)
        return web.json_response({"ok": True, **timeline})

    async def list_avatar_assets(_request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": True, "assets": []})
        return web.json_response({"ok": True, "assets": avatar_store.list_assets()})

    async def upload_avatar_asset(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        b64 = str(body.get("data_base64") or "")
        name = str(body.get("name") or "avatar.vrm")
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            raw = base64.b64decode(b64, validate=True)
            rec = avatar_store.add_asset(raw, name)
            return web.json_response({"ok": True, "asset": rec}, status=201)
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def serve_avatar_asset(request: web.Request) -> web.StreamResponse:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        hit = avatar_store.get_asset_file(request.match_info["sha"])
        if hit is None:
            return web.json_response({"ok": False, "error": "asset not found"}, status=404)
        path, mime = hit
        return web.FileResponse(path, headers={"Content-Type": mime})

    def _emit_global(event: str, payload: Mapping[str, Any] | None = None) -> None:
        if global_bus is not None:
            try:
                global_bus.publish(event, dict(payload or {}))
            except Exception:  # noqa: BLE001
                pass

    async def stream_global_events(request: web.Request) -> web.StreamResponse:
        if global_bus is None:
            return web.json_response({"ok": False, "error": "global event bus unavailable"}, status=501)
        raw_after = request.headers.get("Last-Event-ID") or request.query.get("after_seq") or "0"
        try:
            after_seq = max(0, int(raw_after))
        except ValueError:
            after_seq = 0

        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await resp.prepare(request)
        queue, _ = global_bus.subscribe()
        try:
            if after_seq > 0:
                for ev in global_bus.recent(after_seq=after_seq, limit=40):
                    frame = format_sse(event=str(ev["event"]), data=ev["payload"], seq=int(ev["seq"]))
                    await resp.write(frame.encode("utf-8"))
            else:
                hello = format_sse(
                    event="global.connected",
                    data={"seq": global_bus.latest_seq(), "timestamp": time.time()},
                    seq=global_bus.latest_seq(),
                )
                await resp.write(hello.encode("utf-8"))
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    frame = format_sse(event=str(ev["event"]), data=ev["payload"], seq=int(ev["seq"]))
                    await resp.write(frame.encode("utf-8"))
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (ConnectionResetError, asyncio.CancelledError, OSError):
            pass
        finally:
            global_bus.unsubscribe(queue)
        return resp

    async def list_recent_global_events(request: web.Request) -> web.Response:
        if global_bus is None:
            return web.json_response({"ok": True, "events": [], "latest_seq": 0})
        try:
            after_seq = max(0, int(request.query.get("after_seq") or "0"))
            limit = max(1, min(int(request.query.get("limit") or "40"), 120))
        except ValueError:
            after_seq, limit = 0, 40
        return web.json_response({
            "ok": True,
            "latest_seq": global_bus.latest_seq(),
            "events": global_bus.recent(after_seq=after_seq, limit=limit),
        })

    async def get_cognition_awareness(_request: web.Request) -> web.Response:
        if awareness_provider is not None:
            return web.json_response({"ok": True, **awareness_provider()})
        return web.json_response({
            "ok": True,
            "brief": "",
            "recent_reflections": [],
            "droid_reflex": droid_embodiment.reflex.status() if droid_embodiment is not None and hasattr(droid_embodiment, "reflex") else None,
            "world_perceptions": [],
            "global_event_seq": global_bus.latest_seq() if global_bus is not None else 0,
        })

    async def get_office_presets(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, **await asyncio.to_thread(store.office_presets)})

    async def get_office_asset(request: web.Request) -> web.StreamResponse:
        document = await asyncio.to_thread(store.office_preset, request.match_info["preset_id"])
        filename = (document or {}).get("assets", {}).get(request.match_info["asset_id"])
        if not filename or office_asset_resolver is None:
            return web.json_response({"ok": False, "error": "Office asset not found"}, status=404)
        try:
            path = await asyncio.to_thread(office_asset_resolver, filename)
        except (OSError, ValueError, RecursionError):
            return web.json_response({"ok": False, "error": "Office asset unavailable or invalid"}, status=404)
        mime = "image/png" if path.suffix.lower() == ".png" else "model/gltf-binary"
        return web.FileResponse(path, headers={"Content-Type": mime, "X-Content-Type-Options": "nosniff"})

    async def write_office_preset(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Office preset edits require the owner"}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "application/json body required"}, status=400)
        raw = bytearray()
        async for chunk in request.content.iter_chunked(8192):
            raw.extend(chunk)
            if len(raw) > 131072:
                return web.json_response({"ok": False, "error": "Office preset exceeds 128 KiB"}, status=413)
        try:
            body = json.loads(raw)
            if request.method == "POST":
                if request.path.endswith("/undo-activation"):
                    if body != {}:
                        raise ValueError("Undo activation expects an empty object")
                    restored = await asyncio.to_thread(store.undo_office_activation)
                    if restored is None:
                        return web.json_response({"ok": False, "error": "No activation to undo"}, status=409)
                    return web.json_response({"ok": True, **restored})
                if not isinstance(body, dict) or body.keys() != {"id"}:
                    raise ValueError("Expected an id, or null to use the built-in Office")
                if not await asyncio.to_thread(store.select_office_preset, body["id"]):
                    return web.json_response({"ok": False, "error": "Office preset not found"}, status=404)
                return web.json_response({"ok": True, "active_id": body["id"]})
            from .office_presets import parse_preset

            preset = parse_preset(body)
            for filename in set(preset["assets"].values()):
                if office_asset_resolver is None:
                    raise ValueError("Office asset authoring unavailable")
                await asyncio.to_thread(office_asset_resolver, filename)
            preset = await asyncio.to_thread(store.save_office_preset, request.match_info["preset_id"], preset)
            return web.json_response({"ok": True, "preset": preset})
        except OSError:
            return web.json_response({"ok": False, "error": "Office asset not found in workspace/office-assets"}, status=400)
        except (ValueError, RecursionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_office_state(_request: web.Request) -> web.Response:
        preset_id = await asyncio.to_thread(store.active_office_preset_id)
        if office_provider is not None:
            return web.json_response({"ok": True, **office_provider(), "activePresetId": preset_id})
        now = time.time()
        return web.json_response({
            "ok": True,
            "agents": [],
            "activityFeed": [],
            "activePresetId": preset_id,
            "budgets": business_store.budget_summary() if business_store is not None else {},
            "pendingApprovals": len(store.list_pending_approvals()),
            "activeSubagents": 0,
            "estopActive": bool(governor.snapshot().get("estop_active")) if governor is not None else False,
            "autonomyEnabled": bool(initiative_engine.status().get("config", {}).get("enabled", True)) if initiative_engine is not None else False,
            "minecraftConnected": False,
            "droidAwake": False,
            "updatedAt": now,
        })

    async def get_business_team(_request: web.Request) -> web.Response:
        if business_store is None:
            return web.json_response({"ok": True, "team": [], "budgets": {}})
        return web.json_response({
            "ok": True,
            "team": business_store.list_team(),
            "budgets": business_store.budget_summary(),
            "projects": [p.to_dict() for p in business_store.list_projects()],
        })

    async def create_business_project(request: web.Request) -> web.Response:
        if business_store is None:
            return web.json_response({"ok": False, "error": "business store unavailable"}, status=501)
        body = await request.json()
        proj = business_store.create_project(
            name=str(body.get("name") or "New Initiative"),
            kind=str(body.get("kind") or "youtube_channel"),
            stage=str(body.get("stage") or "planning"),
            owner_role=str(body.get("owner_role") or "producer"),
            budget_usd=float(body.get("budget_usd", 50.0)),
            approval_required=bool(body.get("approval_required", True)),
            metadata=dict(body.get("metadata") or {}),
        )
        return web.json_response({"ok": True, "project": proj.to_dict()}, status=201)

    async def record_business_spend(request: web.Request) -> web.Response:
        if business_store is None:
            return web.json_response({"ok": False, "error": "business store unavailable"}, status=501)
        body = await request.json()
        ok, reason = business_store.record_spend(
            project_id=str(body.get("project_id") or ""),
            role_id=str(body.get("role_id") or "ops"),
            amount_usd=float(body.get("amount_usd", 0.0)),
            description=str(body.get("description") or ""),
            approved_by=str(body.get("approved_by") or ""),
        )
        return web.json_response(
            {"ok": ok, "reason": reason, "budgets": business_store.budget_summary()},
            status=200 if ok else 403,
        )

    async def youtube_tools(_request: web.Request) -> web.Response:
        models_info = await asyncio.to_thread(models_provider) if models_provider is not None else {}
        model_ids = [str(m.get("id") or "") for m in (models_info.get("models") or []) if isinstance(m, dict)]
        tools = await asyncio.to_thread(probe_youtube_toolchain, model_ids)
        return web.json_response({"ok": True, "tools": tools})

    async def youtube_list_episodes(_request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": True, "episodes": []})
        return web.json_response({"ok": True, "episodes": [e.to_dict() for e in youtube_store.list_episodes()]})

    async def youtube_create_episode(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        body = await request.json()
        ep = youtube_store.create_episode(
            title=str(body.get("title") or "Untitled Episode"),
            topic=str(body.get("topic") or ""),
            target_duration_s=int(body.get("target_duration_s", 480)),
            hook=str(body.get("hook") or ""),
            script_md=str(body.get("script_md") or ""),
        )
        return web.json_response({"ok": True, "episode": ep.to_dict()}, status=201)

    async def youtube_advance_episode(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        eid = request.match_info["episode_id"]
        body = await request.json()
        ok, reason, ep = youtube_store.advance_stage(
            eid,
            target_stage=str(body.get("stage") or ""),
            owner_approved=body.get("owner_approved"),
            approval_note=str(body.get("approval_note") or ""),
        )
        return web.json_response(
            {"ok": ok, "reason": reason, "episode": ep.to_dict() if ep else None},
            status=200 if ok else (404 if reason == "episode_not_found" else 403),
        )

    async def youtube_plan_research(request: web.Request) -> web.Response:
        body = await request.json()
        plan = plan_phased_research(
            str(body.get("source") or ""),
            video_ids=list(body.get("video_ids") or []),
            llm_model=str(body.get("llm_model") or "gemma4:12b"),
            vlm_model=str(body.get("vlm_model") or "qwen3-vl:8b"),
        )
        return web.json_response({"ok": True, "plan": plan})

    async def feed_get(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": True, "sources": [], "items": [], "unread_count": 0, "saved_count": 0})
        view = str(request.query.get("view") or "all").strip().lower()
        try:
            limit = int(request.query.get("limit") or 80)
        except ValueError:
            limit = 80
        snap = await asyncio.to_thread(feed_store.snapshot, view=view, limit=limit)
        return web.json_response(snap)

    async def feed_add_source(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        body = await request.json()
        raw_url = str(body.get("url") or body.get("handle") or "").strip()
        try:
            res = await asyncio.to_thread(
                feed_store.add_source,
                raw_url,
                title=str(body.get("title") or ""),
                kind=str(body.get("kind") or ""),
                filter_shorts=bool(body.get("filter_shorts", True)),
                fetch_now=bool(body.get("fetch_now", True)),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=201)

    async def feed_delete_source(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        sid = request.match_info["source_id"]
        removed = await asyncio.to_thread(feed_store.remove_source, sid)
        return web.json_response({"ok": removed, "source_id": sid}, status=200 if removed else 404)

    async def feed_refresh(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        try:
            body = await request.json()
        except Exception:
            body = {}
        sid = str(body.get("source_id") or "").strip()
        if sid:
            res = await asyncio.to_thread(feed_store.refresh_source, sid)
        else:
            res = await asyncio.to_thread(feed_store.refresh_all)
        return web.json_response(res)

    async def feed_update_item(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        iid = request.match_info["item_id"]
        body = await request.json()
        item = await asyncio.to_thread(
            feed_store.update_item,
            iid,
            seen=body.get("seen") if "seen" in body else None,
            saved=body.get("saved") if "saved" in body else None,
            ai_digest=body.get("ai_digest") if "ai_digest" in body else None,
        )
        if item is None:
            return web.json_response({"ok": False, "error": "item not found"}, status=404)
        return web.json_response({"ok": True, "item": item.to_dict()})

    async def feed_caught_up(_request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": True, "marked": 0})
        count = await asyncio.to_thread(feed_store.mark_all_caught_up)
        return web.json_response({"ok": True, "marked": count})

    async def feed_promote_item(request: web.Request) -> web.Response:
        if feed_store is None or youtube_store is None:
            return web.json_response({"ok": False, "error": "feed or creator store unavailable"}, status=501)
        iid = request.match_info["item_id"]
        item = await asyncio.to_thread(feed_store.update_item, iid, saved=True)
        if item is None:
            return web.json_response({"ok": False, "error": "item not found"}, status=404)
        ep = youtube_store.create_episode(
            title=item.title,
            topic=f"Inspired by {item.source_title}: {item.url}",
            hook=item.summary[:220] if item.summary else "",
            script_md=f"# Reference\n- Source: {item.source_title}\n- URL: {item.url}\n\n{item.summary}\n",
        )
        return web.json_response({"ok": True, "episode": ep.to_dict(), "item": item.to_dict()}, status=201)

    async def channels_status(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel outbox is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": True, "channels": {}, "outbox": []})
        await asyncio.to_thread(store.stage_notification_emails, channel_hub)
        return web.json_response({
            "ok": True,
            "email_preferences": store.email_preferences(),
            "channels": channel_hub.status(),
            "config": channel_config.public_summary() if channel_config is not None else {},
            "ingress": channel_ingress.status() if channel_ingress is not None else {"pollers": {}},
            "outbox": [m.to_dict() for m in channel_hub.list_outbox(limit=25)],
        })

    async def email_preferences(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"error": "owner-local settings only"}, status=403)
        data = await _strict_json_object(request)
        if isinstance(data, web.Response):
            return data
        if not isinstance(data.get("responses"), bool) or not isinstance(data.get("tasks"), bool):
            return web.json_response({"error": "expected boolean preferences"}, status=400)
        from jaeger_channels.email_transport import mailbox
        try:
            address = mailbox(data["recipient"]) if data.get("recipient") else ""
            if not address and (data["responses"] or data["tasks"]):
                raise ValueError("recipient required")
        except (ValueError, TypeError, AttributeError):
            return web.json_response({"error": "invalid recipient"}, status=400)
        store.save_email_preferences(address, data["responses"], data["tasks"])
        return web.json_response({"ok": True})

    async def channels_send(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel send is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        channel = str(body.get("channel") or "local_log")
        approved = bool(body.get("approved", False)) and channel == "local_log"
        msg = channel_hub.enqueue(
            channel=channel,
            recipient=str(body.get("recipient") or "owner"),
            body=str(body.get("body") or ""),
            approved=approved,
            dry_run=bool(body.get("dry_run", False)),
        )
        return web.json_response({"ok": True, "message": msg.to_dict()}, status=201)

    async def channels_approve(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Message approval is owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        message_id = request.match_info["message_id"]
        retry = body.get("retry", False)
        if type(retry) is not bool:
            return web.json_response({"ok": False, "error": "retry must be a boolean"}, status=400)
        try:
            msg = await asyncio.to_thread(channel_hub.approve_delivery, message_id, retry=retry)
        except KeyError:
            return web.json_response({"ok": False, "error": "message not found"}, status=404)
        return web.json_response({"ok": True, "message": msg.to_dict()})

    async def channels_inbound(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Inbound channel messages are owner-local only."}, status=403)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        expected = {"channel", "external_thread_id", "external_message_id", "sender", "body"}
        if set(body.keys()) != expected:
            return web.json_response(
                {"ok": False, "error": "body must contain exactly channel, external_thread_id, "
                 "external_message_id, sender, body"},
                status=400,
            )
        channel = body["channel"]
        if not isinstance(channel, str) or channel not in SUPPORTED_EXTERNAL_CHANNELS:
            return web.json_response(
                {"ok": False, "error": f"channel must be one of {sorted(SUPPORTED_EXTERNAL_CHANNELS)}"}, status=400
            )
        for field in ("external_thread_id", "external_message_id", "sender", "body"):
            if not isinstance(body[field], str):
                return web.json_response({"ok": False, "error": f"{field} must be a string"}, status=400)
        try:
            result = await asyncio.to_thread(
                store.ingest_channel_message,
                channel,
                body["external_thread_id"],
                body["external_message_id"],
                body["sender"],
                body["body"],
            )
        except RequestConflictError:
            return web.json_response(
                {"ok": False, "error": "conflicting replay of an already-ingested external message"}, status=409
            )
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid inbound channel message"}, status=400)
        return web.json_response(
            {"ok": True, "message": result}, status=200 if result.get("replayed") else 201
        )

    async def channels_reply(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Channel replies are owner-local only."}, status=403)
        if channel_hub is None:
            return web.json_response({"ok": False, "error": "channel hub unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        content = body.get("body")
        if set(body) != {"body"} or not isinstance(content, str) or not content.strip() or len(content) > 20_000:
            return web.json_response({"ok": False, "error": "A nonempty body of up to 20000 characters is required."}, status=400)
        destination = await asyncio.to_thread(store.external_channel_destination, request.match_info["session_id"])
        if destination is None:
            return web.json_response({"ok": False, "error": "External conversation not found."}, status=404)
        channel, recipient = destination
        if channel not in SUPPORTED_EXTERNAL_CHANNELS or channel not in channel_hub.status()["configured_adapters"]:
            return web.json_response({"ok": False, "error": "External channel adapter unavailable."}, status=503)
        message = await asyncio.to_thread(channel_hub.enqueue, channel=channel, recipient=recipient, body=content)
        return web.json_response({"ok": True, "message": message.to_dict()}, status=201)

    async def list_remote_hosts(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": True, "hosts": []})
        return web.json_response({"ok": True, "hosts": remote_hosts.list_public()})

    async def discover_remote_routes_route(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote discovery is owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        from jaeger_tools import discover_remote_routes
        return web.json_response(await asyncio.to_thread(discover_remote_routes, remote_hosts))

    async def connect_remote_host_route(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote connect is owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        target = str(body.get("target") or "").strip()
        if not target:
            return web.json_response({"ok": False, "error": "target is required"}, status=400)
        from jaeger_tools import RemoteExecError, connect_remote_host
        try:
            res = await asyncio.to_thread(
                connect_remote_host,
                remote_hosts,
                target,
                alias=str(body.get("alias") or ""),
                user=str(body.get("user") or ""),
                probe=bool(body.get("probe", True)),
            )
            return web.json_response(res, status=200 if res.get("ok") else 404)
        except RemoteExecError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def authorized_run_route(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized workflows are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        workflow = str(body.get("workflow") or "").strip()
        params = body.get("params") if isinstance(body.get("params"), Mapping) else {}
        origin = str(body.get("origin") or "owner")
        rec = await asyncio.to_thread(authorized_tasks.run_workflow, workflow, params, origin=origin)
        payload = rec.to_dict()
        status = 200 if rec.status in ("verified_success", "ambiguous_selection", "blocked_prerequisite") else (
            403 if rec.status == "denied_grant" else 404
        )
        return web.json_response(payload, status=status)

    async def authorized_grants_get(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        return web.json_response({
            "ok": True,
            "settings": authorized_tasks.grants.get_settings().to_dict(),
            "folder_grants": [g.to_dict() for g in authorized_tasks.grants.list_folder_grants()],
        })

    async def authorized_grants_post(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        root = str(body.get("root") or "").strip()
        ops = body.get("operations") if isinstance(body.get("operations"), list) else ["find_metadata"]
        origin = str(body.get("origin") or "owner")
        try:
            grant = await asyncio.to_thread(
                authorized_tasks.grants.grant_folder,
                root,
                operations=[str(o) for o in ops],
                origin=origin,
            )
            return web.json_response({"ok": True, "grant": grant.to_dict()})
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def authorized_grants_delete(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized grants are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        root = str(body.get("root") or "").strip()
        removed = await asyncio.to_thread(authorized_tasks.grants.revoke_folder, root, origin=str(body.get("origin") or "owner"))
        return web.json_response({"ok": removed, "root": root}, status=200 if removed else 404)

    async def authorized_settings_get(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized settings are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        return web.json_response({"ok": True, "settings": authorized_tasks.grants.get_settings().to_dict()})

    async def authorized_settings_put(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Authorized settings are owner-local only."}, status=403)
        if authorized_tasks is None:
            return web.json_response({"ok": False, "error": "authorized task engine unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            updated = await asyncio.to_thread(
                authorized_tasks.grants.update_settings,
                direct_chat=body.get("direct_chat") if "direct_chat" in body else None,
                owner_autonomy=body.get("owner_autonomy") if "owner_autonomy" in body else None,
                origin=str(body.get("origin") or "owner"),
            )
            return web.json_response({"ok": True, "settings": updated.to_dict()})
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)

    async def upsert_remote_host(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        from jaeger_tools import RemoteExecError, RemoteHostConfig
        alias = request.match_info["alias"]
        try:
            cfg = RemoteHostConfig(
                alias=alias,
                hostname=str(body.get("hostname") or "").strip(),
                user=str(body.get("user") or "").strip(),
                port=int(body.get("port") or 22),
                identity_file=str(body.get("identity_file") or "").strip(),
                strict_host_key=str(body.get("strict_host_key") or "accept-new").strip(),
                allowed_prefixes=tuple(str(p).strip() for p in (body.get("allowed_prefixes") or ()) if str(p).strip()),
                enabled=bool(body.get("enabled", True)),
                notes=str(body.get("notes") or "")[:240],
            )
            saved = remote_hosts.upsert(cfg)
        except (RemoteExecError, ValueError, TypeError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "host": saved.to_public_dict()})

    async def delete_remote_host(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Remote hosts are owner-local only."}, status=403)
        if remote_hosts is None:
            return web.json_response({"ok": False, "error": "remote hosts unavailable"}, status=501)
        alias = request.match_info["alias"]
        if not remote_hosts.remove(alias):
            return web.json_response({"ok": False, "error": "host not found"}, status=404)
        return web.json_response({"ok": True, "deleted": alias})

    async def embodiment_status(_request: web.Request) -> web.Response:
        return web.json_response({
            "ok": True,
            "droid": droid_embodiment.observe() if droid_embodiment is not None else None,
            "minecraft": minecraft_embodiment.observe() if minecraft_embodiment is not None else None,
            "jp01": jp01_embodiment.observe() if jp01_embodiment is not None else None,
            "voice": voice_presence.snapshot() if voice_presence is not None else None,
            "vision": vision_buffer.stats() if vision_buffer is not None else None,
        })

    def _governor_estop_active() -> bool:
        if governor is None:
            return False
        if hasattr(governor, "estop_active"):
            return bool(governor.estop_active)
        if hasattr(governor, "_estop_active"):
            return bool(governor._estop_active)
        if hasattr(governor, "snapshot"):
            return bool(governor.snapshot().get("estop_active"))
        return False

    async def _optional_json_body(request: web.Request) -> dict[str, Any]:
        if not request.can_read_body:
            return {}
        try:
            raw = await request.read()
            if not raw or not raw.strip():
                return {}
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    async def embodiment_act(request: web.Request) -> web.Response:
        target = request.match_info["body"]
        body = await request.json()
        action = str(body.get("action") or "")
        params = dict(body.get("params") or {})
        emb = (
            minecraft_embodiment
            if target == "minecraft"
            else (jp01_embodiment if target == "jp01" else (droid_embodiment if target == "droid" else None))
        )
        if emb is None:
            return web.json_response({"ok": False, "error": f"unknown embodiment:{target}"}, status=404)
        if target == "droid":
            if action == "wake" and _governor_estop_active():
                obs = emb.observe()
                return web.json_response(
                    {
                        "ok": False,
                        "error": "estop_active",
                        "awake": False,
                        "sleeping": bool(obs.get("sleeping", False)),
                    },
                    status=409,
                )
            res = await asyncio.to_thread(emb.act, action, params)
            _emit_global("droid.changed", {"action": action, "ok": bool(res.get("ok"))})
        else:
            res = emb.act(action, params)
            if target == "minecraft":
                _emit_global("minecraft.changed", {"action": action, "ok": bool(res.get("ok"))})
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def minecraft_radar(request: web.Request) -> web.Response:
        if minecraft_embodiment is None:
            return web.json_response({"ok": False, "error": "minecraft embodiment unavailable"}, status=501)
        try:
            radius = max(4, min(int(request.query.get("radius") or "8"), 10))
        except ValueError:
            radius = 8
        data = await asyncio.to_thread(minecraft_embodiment.get_radar, radius=radius)
        return web.json_response(data)

    async def get_droid_reflex(_request: web.Request) -> web.Response:
        if droid_embodiment is None or not hasattr(droid_embodiment, "reflex"):
            return web.json_response({"ok": False, "error": "droid reflex unavailable"}, status=501)
        return web.json_response({"ok": True, "reflex": droid_embodiment.reflex.status()})

    async def post_droid_reflex(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Droid reflex settings require owner access."}, status=403)
        if droid_embodiment is None or not hasattr(droid_embodiment, "reflex"):
            return web.json_response({"ok": False, "error": "droid reflex unavailable"}, status=501)
        body = await _optional_json_body(request)
        if body.get("touch"):
            droid_embodiment.reflex.touch(str(body.get("reason") or "owner_ping"))
        updated = droid_embodiment.reflex.update_config(
            auto_park_enabled=bool(body["auto_park_enabled"]) if "auto_park_enabled" in body else None,
            idle_park_s=float(body["idle_park_s"]) if "idle_park_s" in body else None,
        )
        _emit_global("droid.reflex_updated", updated)
        return web.json_response({"ok": True, "reflex": updated})

    async def get_identity(_request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        return web.json_response({
            "ok": True,
            "identity": identity_store.get().to_dict(),
            "compiled_prompt": identity_store.compile_system_prompt(),
        })

    async def put_identity(request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            prof = identity_store.update(**body)
        except (TypeError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "identity": prof.to_dict()})

    async def owner_profile(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner profile requires local owner access."},
                                     status=403, headers=headers)
        owner_model = getattr(identity_store, "owner_model", None)
        if owner_model is None:
            return web.json_response({"ok": False, "error": "Owner profile unavailable."}, status=501, headers=headers)
        try:
            if request.method == "PUT":
                body = await _strict_json_object(request)
                if isinstance(body, web.Response):
                    return body
                if set(body) == {"learning"}:
                    await asyncio.to_thread(owner_model.set_learning, body["learning"])
                elif {"key", "category", "value"} <= set(body) <= {"key", "category", "value", "use_in_chat"}:
                    await asyncio.to_thread(owner_model.set_entry, **body)
                else:
                    raise ValueError("Send a learning setting or profile entry fields.")
            elif request.method == "DELETE":
                key = request.query.get("key")
                clear = request.query.get("all") == "true"
                if bool(key) == clear:
                    raise ValueError("Specify exactly one profile key or all=true.")
                await asyncio.to_thread(owner_model.forget, key if not clear else None)
            profile = await asyncio.to_thread(owner_model.snapshot)
            forecast = await asyncio.to_thread(owner_forecast_provider) if owner_forecast_provider else None
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)
        return web.json_response({"ok": True, "profile": profile, "forecast": forecast}, headers=headers)

    async def owner_timeline_endpoint(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner timeline requires local owner access."},
                                     status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        try:
            hours = float(request.query.get("hours", "24"))
            date_str = request.query.get("date") or None
            data = await asyncio.to_thread(rl.query_timeline, hours=hours, date_str=date_str)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)
        return web.json_response(data, headers=headers)

    async def owner_routines_endpoint(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner routines require local owner access."},
                                     status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        if request.method == "POST":
            body = await _strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            days = int(body.get("days", 14))
            sync_owner = bool(body.get("sync_owner_model", True))
            data = await asyncio.to_thread(rl.synthesize_routines, days=days, sync_owner_model=sync_owner)
            return web.json_response(data, headers=headers)
        include_sup = request.query.get("include_superseded", "").lower() in {"1", "true", "yes"}
        routines = await asyncio.to_thread(rl.list_routines, include_superseded=include_sup)
        return web.json_response({"ok": True, "routines": routines, "count": len(routines)}, headers=headers)

    async def owner_location_telemetry(request: web.Request) -> web.Response:
        """Accept OwnTracks HTTP POST or Apple Shortcuts geofence arrival/departure webhooks."""
        headers = {"Cache-Control": "no-store"}
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Location telemetry requires owner authorization."},
                                     status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            result = await asyncio.to_thread(rl.ingest_location_event, body)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)
        return web.json_response(result, headers=headers)

    async def post_identity_character(request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        body = await request.json()
        if "activate_only" in body:
            try:
                prof = identity_store.set_active_character(body.get("character_id"))
                return web.json_response({"ok": True, "identity": prof.to_dict()})
            except KeyError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=404)
        cid = str(body.get("character_id") or "").strip()
        if not cid:
            return web.json_response({"ok": False, "error": "character_id is required"}, status=400)
        overlay = CharacterOverlay(
            character_id=cid,
            name=str(body.get("name") or cid.capitalize()),
            style=str(body.get("style") or "Expressive companion"),
            voice_id=str(body.get("voice_id") or ""),
            avatar_preset=str(body.get("avatar_preset") or "studio_cel"),
            notes=str(body.get("notes") or ""),
        )
        prof = identity_store.upsert_character(overlay, activate=bool(body.get("activate", True)))
        return web.json_response({"ok": True, "identity": prof.to_dict()}, status=201)

    async def droid_status(_request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        obs = dict(droid_embodiment.observe())
        estop_active = _governor_estop_active() if governor is not None else bool(obs.get("estop_latched"))
        return web.json_response({"ok": True, **obs, "estop_active": estop_active})

    async def droid_sleep(request: web.Request) -> web.Response:
        """Fail-safe privacy sleep/park route: NEVER blocked by E-Stop."""
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await _optional_json_body(request)
        reason = str(body.get("reason") or "operator")
        res = await asyncio.to_thread(droid_embodiment.sleep, reason=reason)
        _emit_global("droid.changed", {"action": "sleep", "awake": False, "reason": reason})
        if droid_actor is not None:
            try:
                sid = store.main_chat_session()["session_id"]
                hub.publish(sid, "camera.state", {"action": "sleep", "awake": False, "sleeping": True, "camera": "parked", "tracking": False, "scanning": False, "live_vision": False, "pose": dict(res.get("pose") or {}), "ts": time.time()})
            except Exception:
                pass
        return web.json_response(dict(res), status=200)

    async def droid_wake(request: web.Request) -> web.Response:
        """Wake Droid and center gimbal; blocked fail-closed under E-Stop."""
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        obs = droid_embodiment.observe()
        estop_latched = bool(getattr(droid_embodiment, "_estop_latched", False) or obs.get("estop_latched"))
        if _governor_estop_active() or estop_latched:
            return web.json_response(
                {
                    "ok": False,
                    "error": "estop_active",
                    "awake": False,
                    "sleeping": bool(obs.get("sleeping", False)),
                },
                status=409,
            )
        body = await _optional_json_body(request)
        reason = str(body.get("reason") or "operator")
        res = await asyncio.to_thread(droid_embodiment.wake, reason=reason)
        _emit_global("droid.changed", {"action": "wake", "awake": bool(res.get("awake"))})
        if res.get("ok"):
            try:
                sid = store.main_chat_session()["session_id"]
                hub.publish(sid, "camera.state", {"action": "wake", "awake": True, "sleeping": False, "camera": "ready", "tracking": False, "scanning": False, "live_vision": False, "pose": dict(res.get("pose") or {}), "ts": time.time()})
            except Exception:
                pass
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_act_route(request: web.Request) -> web.Response:
        """Control host gimbal camera (wake, sleep, park, look_at, look_around, center, track_person, camera_on/off)."""
        if droid_actor is None and droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await _optional_json_body(request)
        action = str(body.get("action") or "").strip()
        if not action:
            return web.json_response({"ok": False, "error": "action is required"}, status=400)
        if action not in ("sleep", "park", "camera_off") and _governor_estop_active():
            return web.json_response({"ok": False, "error": "estop_active"}, status=409)
        if droid_actor is not None:
            res = await asyncio.to_thread(droid_actor, action, body)
        else:
            res = await asyncio.to_thread(droid_embodiment.act, action, body)
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_look_route(request: web.Request) -> web.Response:
        """Run one-shot local visual identification on the live Droid camera frame."""
        if droid_looker is None:
            return web.json_response({"ok": False, "error": "droid vision unavailable"}, status=501)
        body = await _optional_json_body(request)
        question = str(body.get("question") or "Identify what is visible right now in one or two concise sentences.").strip()
        try:
            res = await asyncio.to_thread(droid_looker, question)
            return web.json_response({"ok": True, **res})
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=503)

    async def droid_live_vision_status(_request: web.Request) -> web.Response:
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        return web.json_response({"ok": True, "status": live_vision_controller["status"]()})

    async def droid_people_list(_request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        return web.json_response({
            "ok": True,
            "people": people_controller["list"](),
            "last_scan": people_controller["last_scan"](),
        })

    async def droid_people_scan(request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(
            people_controller["scan"],
            center_on_primary=bool(body.get("center_on_primary", False)),
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_people_enroll(request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        body = await _optional_json_body(request)
        name = str(body.get("name") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "name is required"}, status=400)
        res = await asyncio.to_thread(
            people_controller["enroll"],
            name=name,
            role=str(body.get("role") or "friend"),
            notes=str(body.get("notes") or ""),
            position=str(body.get("position") or "auto"),
            face_slot=int(body["face_slot"]) if body.get("face_slot") is not None else None,
            enroll_camera=bool(body.get("enroll_camera", True)),
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_people_delete(request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        pid = str(request.match_info.get("person_id") or "").strip()
        removed = bool(await asyncio.to_thread(people_controller["forget"], pid))
        return web.json_response({"ok": removed, "person_id": pid}, status=200 if removed else 404)

    async def droid_detections(_request: web.Request) -> web.Response:
        if droid_embodiment is None or not hasattr(droid_embodiment, "latest_detections"):
            return web.json_response({"ok": False, "faces": [], "objects": []}, status=501)
        det = dict(await asyncio.to_thread(droid_embodiment.latest_detections))
        return web.json_response({"ok": True, **det})

    async def droid_identify_objects(_request: web.Request) -> web.Response:
        if droid_object_identifier is None:
            return web.json_response({"ok": False, "error": "object identification unavailable"}, status=501)
        try:
            res = await asyncio.to_thread(droid_object_identifier)
            return web.json_response(dict(res))
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=503)

    async def record_session_message(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        body = await _optional_json_body(request)
        role = str(body.get("role") or "assistant").strip().lower()
        if role not in ("assistant", "system", "user"):
            return web.json_response({"ok": False, "error": "invalid role"}, status=400)
        content = str(body.get("content") or "").strip()
        if not content:
            return web.json_response({"ok": False, "error": "content required"}, status=400)
        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        if store.get_session(sid) is None:
            store.create_session(session_id=sid)
        msg_id = store.append_message(sid, role, content, metadata=meta)
        return web.json_response({"ok": True, "id": msg_id, "session_id": sid, "role": role})

    async def get_identity_calibration(_request: web.Request) -> web.Response:
        if calibration_controller is None:
            return web.json_response({"ok": False, "error": "calibration unavailable"}, status=501)
        return web.json_response(dict(calibration_controller["get"]()))

    async def post_identity_calibration(request: web.Request) -> web.Response:
        if calibration_controller is None:
            return web.json_response({"ok": False, "error": "calibration unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(calibration_controller["save"], body)
        return web.json_response(dict(res))

    async def droid_live_vision_start(request: web.Request) -> web.Response:
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(
            live_vision_controller["start"],
            device_index=str(body.get("device_index") or "0"),
            poll_interval_s=float(body.get("poll_interval_s") or 1.0),
            min_scene_gap_s=float(body.get("min_scene_gap_s") or 2.5),
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_live_vision_stop(request: web.Request) -> web.Response:
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(
            live_vision_controller["stop"],
            reason=str(body.get("reason") or "owner_request"),
        )
        return web.json_response(dict(res))

    async def watch_status_route(_request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        return web.json_response({"ok": True, **watch_along_controller["status"]()})

    async def watch_media_segment_route(request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(watch_along_controller["ingest_media"], body)
        return web.json_response(dict(res))

    async def watch_room_check_route(request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        body = await _optional_json_body(request)
        res = await asyncio.to_thread(watch_along_controller["room_check"], body)
        return web.json_response(dict(res))

    async def watch_recall_route(request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        body = await _optional_json_body(request)
        q = str(body.get("question") or "").strip()
        top_k = int(body.get("top_k") or 8)
        res = await asyncio.to_thread(watch_along_controller["recall"], q, top_k=top_k)
        return web.json_response({"ok": True, **res})

    async def droid_devices(request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        refresh = request.query.get("refresh", "0").lower() in ("1", "true", "yes")
        devs = droid_embodiment.refresh_devices() if refresh else droid_embodiment.observe()["devices"]
        return web.json_response({"ok": True, "devices": devs})

    async def droid_capture(request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await request.json() if request.can_read_body else {}
        res = await asyncio.to_thread(
            droid_embodiment.capture_frame,
            device_index=str(body.get("device_index") or "0"),
            summary=str(body.get("summary") or ""),
            include_preview=body.get("include_preview") is True,
        )
        return web.json_response(res, status=200 if res.get("ok") else 409)

    voice_lock = asyncio.Lock()

    async def droid_transcribe(request: web.Request) -> web.Response:
        if voice_lock.locked():
            return web.json_response({"error": "A voice clip is already being transcribed."}, status=409)
        async with voice_lock:
            audio = bytearray()
            async for chunk in request.content.iter_chunked(64 * 1024):
                audio.extend(chunk)
                if len(audio) > 2 * 1024 * 1024:
                    return web.json_response({"error": "Voice clip is too large."}, status=413)
            if not audio:
                return web.json_response({"error": "No voice audio received."}, status=400)
            try:
                speaker_gate = request.query.get("speaker_gate", "1") != "0"
                result = await asyncio.to_thread(
                    transcribe_clip,
                    bytes(audio),
                    enroll=request.query.get("enroll") == "1",
                    require_speaker_gate=speaker_gate,
                )
            except RuntimeError as exc:
                return web.json_response({"error": str(exc)}, status=422)
            if isinstance(result, dict) and "intent" not in result:
                intent = detect_voice_intent(str(result.get("transcript") or ""))
                if intent:
                    result = {**result, "intent": intent}
            if droid_embodiment is not None and hasattr(droid_embodiment, "reflex"):
                droid_embodiment.reflex.touch("voice_clip")
            if isinstance(result, dict) and result.get("transcript"):
                _emit_global("droid.voice_heard", {"transcript": str(result.get("transcript") or "")[:120]})
            return web.json_response(result)

    camera_preview_lock = asyncio.Lock()

    async def droid_camera_stream(request: web.Request) -> web.StreamResponse:
        if droid_embodiment is None:
            return web.Response(status=501)
        if camera_preview_lock.locked():
            return web.Response(status=409, text="Camera preview already open")
        async with camera_preview_lock:
            frames = droid_embodiment.stream_camera()
            response = web.StreamResponse(headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-store",
            })
            try:
                async for frame in frames:
                    if request.transport is None or request.transport.is_closing():
                        break
                    if not response.prepared:
                        await response.prepare(request)
                    header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n"
                    await response.write(header.encode("ascii") + frame + b"\r\n")
            except (ConnectionError, asyncio.TimeoutError, RuntimeError):
                if not response.prepared:
                    return web.Response(status=503, text="Camera preview unavailable")
            finally:
                await frames.aclose()
            if not response.prepared:
                return web.Response(status=503, text="Camera preview unavailable")
            return response

    async def youtube_export_otio(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        ep = youtube_store.get_episode(request.match_info["episode_id"])
        if ep is None:
            return web.json_response({"ok": False, "error": "episode not found"}, status=404)
        fps = float(request.query.get("fps") or "24.0")
        return web.json_response({"ok": True, "otio": export_episode_to_otio(ep, fps=fps)})

    async def list_media_archive(request: web.Request) -> web.Response:
        if media_archive is None:
            return web.json_response({"ok": True, "items": []})
        items = media_archive.search(
            query=request.query.get("q") or "",
            project_id=request.query.get("project_id") or None,
            kind=request.query.get("kind") or None,
            limit=int(request.query.get("limit") or "50"),
        )
        return web.json_response({"ok": True, "items": [i.to_dict() for i in items], "count": len(items)})

    async def add_media_archive(request: web.Request) -> web.Response:
        if media_archive is None:
            return web.json_response({"ok": False, "error": "media archive unavailable"}, status=501)
        body = await request.json()
        item = media_archive.add(
            kind=str(body.get("kind") or "camera"),
            source_path=str(body.get("source_path") or ""),
            project_id=str(body.get("project_id") or "general"),
            channel_tag=str(body.get("channel_tag") or ""),
            scene_description=str(body.get("scene_description") or ""),
            transcript=str(body.get("transcript") or ""),
            is_reconstructed=bool(body.get("is_reconstructed", False)),
            tags=list(body.get("tags") or []),
        )
        return web.json_response({"ok": True, "item": item.to_dict()}, status=201)

    async def minecraft_checkpoint(request: web.Request) -> web.Response:
        if minecraft_embodiment is None:
            return web.json_response({"ok": False, "error": "minecraft unavailable"}, status=501)
        body = await request.json() if request.can_read_body else {}
        cp = minecraft_embodiment.checkpoint(reason=str(body.get("reason") or "manual"))
        return web.json_response(dict(cp))

    async def presence_voice_hear(request: web.Request) -> web.Response:
        if voice_presence is None:
            return web.json_response({"ok": False, "error": "voice presence unavailable"}, status=501)
        body = await request.json()
        dec = voice_presence.on_heard_transcript(
            str(body.get("transcript") or ""),
            in_active_dialog=bool(body.get("in_active_dialog", False)),
        )
        return web.json_response({"ok": True, "decision": dec.to_dict(), "voice": voice_presence.snapshot()})

    async def list_learning(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": True, "entries": []})
        q = (request.query.get("q") or "").strip()
        scope = (request.query.get("scope") or "").strip() or None
        limit = int(request.query.get("limit", "50"))
        items = (
            learning_store.recall(q, scopes=[scope] if scope else None, limit=limit)
            if q
            else learning_store.list_entries(scope=scope, limit=limit)
        )
        return web.json_response({"ok": True, "entries": [e.to_dict() for e in items], "count": len(items)})

    async def add_learning(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        content = str(body.get("content") or "").strip()
        if not content:
            return web.json_response({"ok": False, "error": "content is required"}, status=400)
        entry = learning_store.add(
            scope=str(body.get("scope") or "learned_knowledge"),
            subject=str(body.get("subject") or "owner"),
            content=content,
            importance=float(body.get("importance", 0.6)),
            tags=list(body.get("tags") or []),
            parent_ids=list(body.get("parent_ids") or []),
        )
        return web.json_response({"ok": True, "entry": entry.to_dict()}, status=201)

    async def forget_learning(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        eid = request.match_info["entry_id"]
        cascade = request.query.get("cascade", "true").lower() not in ("0", "false", "no")
        removed = learning_store.forget(eid, cascade=cascade)
        return web.json_response({"ok": True, "removed": removed, "count": len(removed)})

    async def list_wiki_pages(request: web.Request) -> web.Response:
        if wiki_store is None:
            return web.json_response({"ok": True, "pages": []})
        path = (request.query.get("path") or "").strip()
        if path:
            try:
                page = wiki_store.read_page(path)
                return web.json_response({"ok": True, "page": page})
            except Exception as exc:  # noqa: BLE001
                return web.json_response({"ok": False, "error": str(exc)}, status=404)
        q = (request.query.get("q") or "").strip()
        if q:
            hits = wiki_store.search(q, limit=int(request.query.get("limit", "15")))
            return web.json_response({"ok": True, "results": hits, "count": len(hits)})
        section = (request.query.get("section") or "").strip() or None
        pages = wiki_store.browse(section=section)
        return web.json_response({"ok": True, "pages": pages, "count": len(pages)})

    async def write_wiki_page(request: web.Request) -> web.Response:
        if wiki_store is None:
            return web.json_response({"ok": False, "error": "wiki store unavailable"}, status=501)
        body = await request.json()
        try:
            saved = wiki_store.write_page(
                section=str(body.get("section") or "notes"),
                name=str(body.get("name") or ""),
                content=str(body.get("content") or ""),
            )
            return web.json_response({"ok": True, "page": saved}, status=201)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def review_work(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Personal Work review requires local owner access."}, status=403)
        if request.method == "GET":
            result = await asyncio.to_thread(work_review.snapshot, store)
        else:
            body = await _strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            try:
                result = await asyncio.to_thread(work_review.change, store, body)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    async def work_reminders(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Apple Reminders requires local owner access."}, status=403)
        if work_reminders_reader is None:
            return web.json_response({"ok": False, "error": "Apple Reminders is unavailable on this Gateway."}, status=501)
        name = request.query.get("list", "").strip()
        if len(name) > 200:
            return web.json_response({"ok": False, "error": "Invalid reminder list name."}, status=400)
        args = {"action": "list", "list_name": name} if name else {"action": "list_lists"}
        result = await asyncio.to_thread(work_reminders_reader, args)
        return web.json_response(result, status=200 if result.get("ok") else 503, headers={"Cache-Control": "no-store"})

    async def list_goals(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": True, "goals": []})
        domain = (request.query.get("domain") or "").strip() or None
        status = (request.query.get("status") or "").strip() or None
        goals = learning_store.list_goals(domain=domain, status=status)
        return web.json_response({"ok": True, "goals": [g.to_dict() for g in goals], "count": len(goals)})

    def goal_response(goal, *, status_changed: bool, status: int) -> web.Response:
        response: dict[str, Any] = {"ok": True, "goal": goal.to_dict()}
        if status_changed and on_goal_status_change is not None and str(goal.status).lower() in ("paused", "completed"):
            try:
                cascade = on_goal_status_change(goal.goal_id, goal.status)
                if cascade:
                    response["cascade_cancelled"] = cascade
            except Exception:  # noqa: BLE001
                pass
        return web.json_response(response, status=status)

    async def upsert_goal(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        title = str(body.get("title") or "").strip()
        if not title:
            return web.json_response({"ok": False, "error": "title is required"}, status=400)
        goal = learning_store.upsert_goal(
            goal_id=body.get("goal_id"),
            domain=str(body.get("domain") or "business"),
            title=title,
            status=str(body.get("status") or "active"),
            priority=int(body.get("priority", 2)),
            checkpoint=dict(body.get("checkpoint") or {}),
            notes=str(body.get("notes") or ""),
        )
        return goal_response(goal, status_changed=True, status=201)

    async def edit_goal(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        if not isinstance(body, dict) or not body or body.keys() - {"title", "status", "notes"}:
            return web.json_response({"ok": False, "error": "Send changes to the goal title, status or notes"}, status=400)
        if any(not isinstance(value, str) for value in body.values()):
            return web.json_response({"ok": False, "error": "Goal changes must be text"}, status=400)
        changes = {field: value.strip() for field, value in body.items()}
        if "title" in changes and not changes["title"]:
            return web.json_response({"ok": False, "error": "title is required"}, status=400)
        if "status" in changes and changes["status"] not in {"planned", "active", "paused", "completed", "abandoned"}:
            return web.json_response({"ok": False, "error": "Unknown goal status"}, status=400)
        goal = learning_store.edit_goal(request.match_info["goal_id"], **changes)
        if goal is None:
            return web.json_response({"ok": False, "error": "Goal not found"}, status=404)
        return goal_response(goal, status_changed="status" in changes, status=200)

    async def list_facts(_request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": True, "facts": []})
        with memory_store._connect() as conn:  # noqa: SLF001
            rows = conn.execute(
                "SELECT subject, key, value, category, updated_at FROM facts ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()
        facts = [
            {"subject": r[0], "key": r[1], "value": r[2], "category": r[3], "updated_at": r[4]}
            for r in rows
        ]
        return web.json_response({"ok": True, "facts": facts})

    async def put_fact(request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": False, "error": "memory store unavailable"}, status=501)
        body = await request.json()
        key = str(body.get("key") or "").strip()
        value = str(body.get("value") or "").strip()
        if not key:
            return web.json_response({"ok": False, "error": "key is required"}, status=400)
        memory_store.remember(
            key,
            value,
            subject=str(body.get("subject") or "user"),
            category=body.get("category"),
        )
        return web.json_response({"ok": True, "key": key, "value": value}, status=201)

    async def delete_fact(request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": False, "error": "memory store unavailable"}, status=501)
        key = request.match_info["key"]
        subject = request.query.get("subject", "user")
        with memory_store._connect() as conn:  # noqa: SLF001
            conn.execute("DELETE FROM facts WHERE subject = ? AND key = ?", (subject, key))
        return web.json_response({"ok": True, "deleted": key})

    async def diagnostics(_request: web.Request) -> web.Response:
        extra = runtime_info() if runtime_info is not None else {}
        return web.json_response({
            "ok": True,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - started_at, 1),
            "sessions_count": len(store.list_sessions(limit=500)),
            "pending_approvals": len(store.list_pending_approvals()),
            **extra,
        })

    async def system_health_audit(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Health audit requires owner access."}, status=403)
        if health_auditor is None:
            return web.json_response({"ok": True, "healthy": True, "storage": {"gateway_db": store.health_check()}, "issues": []})
        report = await asyncio.to_thread(health_auditor)
        return web.json_response(report)

    async def system_self_heal(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Self-heal requires owner access."}, status=403)
        if self_healer is None:
            return web.json_response({"ok": False, "error": "self-heal unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        try:
            res = await asyncio.to_thread(self_healer, body)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(res)

    async def system_restart(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Gateway restart requires owner access."}, status=403)
        if gateway_restarter is None:
            return web.json_response({"ok": False, "error": "gateway restart unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        try:
            res = await asyncio.to_thread(gateway_restarter, body)
        except Exception as exc:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        status = 200 if res.get("ok") else 400
        return web.json_response(res, status=status)

    async def system_soak(request: web.Request) -> web.Response:
        if soak_reporter is None:
            return web.json_response({"ok": False, "error": "soak monitor unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(soak_reporter))

    async def system_soak_reset(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Soak window reset requires owner access."}, status=403)
        if soak_resetter is None:
            return web.json_response({"ok": False, "error": "soak monitor unavailable"}, status=501)
        body: dict[str, Any] = {}
        if request.can_read_body:
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:  # noqa: BLE001
                body = {}
        return web.json_response(await asyncio.to_thread(soak_resetter, body))

    async def autonomy_digest(_request: web.Request) -> web.Response:
        if decision_digest_getter is None:
            return web.json_response({"ok": False, "error": "decision digest unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(decision_digest_getter))

    async def system_efficiency(_request: web.Request) -> web.Response:
        if efficiency_getter is None:
            return web.json_response({"ok": False, "error": "efficiency report unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(efficiency_getter))

    async def autonomy_grants_get(_request: web.Request) -> web.Response:
        if autonomy_grants_handler is None:
            return web.json_response({"ok": False, "error": "standing grants unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autonomy_grants_handler, "list", {}))

    async def autonomy_grants_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Standing grants require owner access."}, status=403)
        if autonomy_grants_handler is None:
            return web.json_response({"ok": False, "error": "standing grants unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        action = str(body.get("action") or "upsert").strip().lower()
        try:
            res = await asyncio.to_thread(autonomy_grants_handler, action, body)
        except (ValueError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def autonomy_subagents_get(_request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autonomy_subagents_handler, "list", {}))

    async def autonomy_dispatch_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Autonomous dispatch requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            res = await asyncio.to_thread(autonomy_subagents_handler, "dispatch", body)
        except (ValueError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def autonomy_subagent_message_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Subagent steering requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "subagents unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        agent_id = request.match_info["agent_id"]
        try:
            res = await asyncio.to_thread(
                autonomy_subagents_handler,
                "message",
                {**body, "agent_id": agent_id},
            )
        except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def autonomy_board_get(_request: web.Request) -> web.Response:
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(autonomy_subagents_handler, "board_list", {}))

    async def autonomy_plans(request: web.Request) -> web.Response:
        if not _owner_local_only(request):
            return web.json_response({"ok": False, "error": "Work plan review requires the local owner."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        if request.method == "GET":
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_list", {})
        else:
            body = await _strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_move", {
                "plan_id": request.match_info["plan_id"], "move": body.get("move"),
            })
        return web.json_response(result, status=200 if result.get("ok") else int(result.get("status") or 400))

    async def autonomy_board_add_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Task board writes require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_add", body)
        return web.json_response(res, status=201 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_board_move_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Task board updates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        item_id = request.match_info["item_id"]
        res = await asyncio.to_thread(autonomy_subagents_handler, "board_move", {**body, "item_id": item_id})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_templates(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Task templates require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        body = {}
        if request.method == "PUT":
            body = await _strict_json_object(request)
            if isinstance(body, web.Response):
                return body
        action = {"GET": "template_list", "PUT": "template_save", "POST": "template_run"}[request.method]
        res = await asyncio.to_thread(autonomy_subagents_handler, action,
                                      {**body, "template_id": request.match_info.get("template_id")})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_workers_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Worker roster edits require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "worker roster unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(autonomy_subagents_handler, "workers_upsert", body)
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_assignment_message_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Assignment messaging requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "assignments unavailable"}, status=501)
        body = await _strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        aid = request.match_info["assignment_id"]
        res = await asyncio.to_thread(autonomy_subagents_handler, "assignment_message", {**body, "assignment_id": aid})
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_check_back_cancel_post(request: web.Request) -> web.Response:
        if not _is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Check-back cancel requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "check-backs unavailable"}, status=501)
        cid = request.match_info["check_id"]
        res = await asyncio.to_thread(autonomy_subagents_handler, "check_back_cancel", {"check_id": cid})
        return web.json_response(res, status=200 if res.get("ok") else 400)

    app.router.add_get("/health", health)
    app.router.add_get("/v1/chat/session", main_chat_session)
    app.router.add_post("/v1/chat/session", main_chat_session)
    app.router.add_get("/v1/chat/topics", chat_topics)
    app.router.add_get("/v1/chat/search", chat_search)
    app.router.add_post(r"/v1/conversation-archive/{operation:preview|import}", conversation_upload)
    app.router.add_get(r"/v1/conversation-archive/{action:search|batches}", conversation_archive_read)
    app.router.add_get(r"/v1/conversation-archive/{action:thread}/{id:\d+}", conversation_archive_read)
    app.router.add_get(r"/v1/conversation-archive/attachment/{id:\d+}", conversation_attachment)
    app.router.add_post(r"/v1/conversation-archive/memory/{id:\d+}", conversation_remember)
    app.router.add_delete(r"/v1/conversation-archive/batches/{id:\d+}", conversation_rollback)
    app.router.add_get("/v1/sessions", list_sessions)
    app.router.add_post("/v1/sessions", create_session)
    app.router.add_delete("/v1/sessions/{session_id}", delete_session)
    app.router.add_post("/v1/sessions/{session_id}/reset", reset_session)
    app.router.add_patch("/v1/sessions/{session_id}", rename_session)
    app.router.add_get("/v1/sessions/{session_id}/messages", list_messages)
    app.router.add_post("/v1/sessions/{session_id}/messages", record_session_message)
    app.router.add_get("/v1/sessions/{session_id}/checkpoints", get_checkpoints)
    app.router.add_post("/v1/sessions/{session_id}/checkpoints/sync", sync_checkpoints)
    app.router.add_post("/v1/sessions/{session_id}/checkpoints/pin", pin_checkpoint)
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
    app.router.add_get("/v1/sessions/{session_id}/jobs", list_scheduled_jobs_route)
    app.router.add_post("/v1/sessions/{session_id}/jobs", create_scheduled_job)
    app.router.add_put("/v1/autonomy/event-routines/{routine_id}", write_event_routine)
    app.router.add_post("/v1/autonomy/event-routines/{routine_id}/events", write_event_routine)
    app.router.add_get("/v1/sessions/{session_id}/jobs/{job_id}", get_scheduled_job)
    app.router.add_post("/v1/sessions/{session_id}/jobs/{job_id}/cancel", cancel_scheduled_job)
    app.router.add_get("/v1/sessions/{session_id}/job-series/{series_id}", get_job_series)
    app.router.add_patch("/v1/sessions/{session_id}/job-series/{series_id}", update_job_series)
    app.router.add_get("/v1/sessions/{session_id}/events", stream_events)
    app.router.add_get("/v1/sessions/{session_id}/stream", stream_events)
    app.router.add_post("/v1/chat/completions", openai_chat_completions)
    app.router.add_get("/v1/approvals", list_approvals)
    app.router.add_post("/v1/approvals/{approval_id}/resolve", resolve_approval)
    app.router.add_get("/v1/permissions/rules", list_permission_rules)
    app.router.add_delete("/v1/permissions/rules/{rule_id}", delete_permission_rule)
    register_mcp_and_bot_routes(
        app,
        is_owner_actor=_is_owner_actor,
        bots_status_getter=bots_status_getter,
        bot_messages_getter=bot_messages_getter,
        bot_dm_sender=bot_dm_sender,
        mcp_provider=mcp_provider,
        mcp_upsert=mcp_upsert,
        mcp_delete=mcp_delete,
        mcp_reload=mcp_reload,
        mcp_oauth_start=mcp_oauth_start,
        mcp_oauth_status=mcp_oauth_status,
        mcp_oauth_refresh=mcp_oauth_refresh,
    )
    register_session_ext_routes(
        app,
        store=store,
        is_owner_actor=_is_owner_actor,
        external_session_guard=_external_session_guard,
        session_diff_getter=session_diff_getter,
        session_rewinder=session_rewinder,
        session_forker=session_forker,
        session_compressor=session_compressor,
        session_mode_getter=session_mode_getter,
        session_mode_setter=session_mode_setter,
        mcp_resources_lister=mcp_resources_lister,
        mcp_resource_reader=mcp_resource_reader,
        mcp_prompts_lister=mcp_prompts_lister,
        mcp_prompt_getter=mcp_prompt_getter,
    )
    register_droid_os_routes(
        app,
        droid_os=droid_os,
        actor_key=ACTOR_KEY,
        scopes_key=SCOPES_KEY,
        is_owner_actor=_is_owner_actor,
        governor=governor,
        droid_embodiment=droid_embodiment,
    )
    app.router.add_get("/v1/artifacts", list_artifacts_route)
    app.router.add_get("/v1/artifacts/file", get_artifact_file_route)
    app.router.add_get("/v1/tools", list_tools)
    app.router.add_get("/v1/tools/catalog", tool_catalog)
    app.router.add_get("/v1/tools/source", tool_source)
    app.router.add_put("/v1/tools/source", tool_source)
    app.router.add_get("/v1/models", list_models)
    app.router.add_post("/v1/models/select", select_model)
    app.router.add_get("/v1/models/cookbook", get_model_cookbook)
    app.router.add_post("/v1/models/roundtable", run_model_roundtable)
    app.router.add_get("/v1/models/telemetry", get_model_telemetry)
    app.router.add_get("/v1/models/risk-cards", get_model_risk_cards)
    app.router.add_post("/v1/models/eval", run_model_eval)
    app.router.add_get("/v1/models/providers", get_model_providers)
    app.router.add_put("/v1/models/providers/{provider_id}", put_model_provider)
    app.router.add_post("/v1/models/pull", post_model_pull)
    app.router.add_post("/v1/models/decide", post_model_decide)
    app.router.add_get("/v1/models/jev/status", get_model_jev_status)
    app.router.add_post("/v1/models/jev/install", post_model_jev_install)
    app.router.add_get("/v1/models/jev/upstream", get_model_jev_upstream)
    app.router.add_post("/v1/research/run", run_deep_research)
    app.router.add_get("/v1/research/reports", list_research_reports_route)
    async def post_system_warm(request: web.Request) -> web.Response:
        if model_warmer is None:
            return web.json_response({"ok": False, "warmed": False, "reason": "warmer_unavailable"}, status=501)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                body = {}
        except Exception:  # noqa: BLE001
            body = {}
        keep_alive = str(body.get("keep_alive") or "15m")
        if body.get("wait"):
            res = await asyncio.to_thread(model_warmer, keep_alive=keep_alive)
            return web.json_response(res)
        asyncio.get_running_loop().run_in_executor(None, lambda: model_warmer(keep_alive=keep_alive))
        return web.json_response({"ok": True, "warming": True, "keep_alive": keep_alive}, status=202)

    app.router.add_get("/v1/system/mode", get_system_mode)
    app.router.add_post("/v1/system/mode", set_system_mode)
    app.router.add_post("/v1/system/warm", post_system_warm)
    app.router.add_get("/v1/system/modules", get_system_modules)
    app.router.add_post("/v1/system/modules", post_system_modules)
    app.router.add_post("/v1/system/modules/{module_id}", post_system_module_one)
    app.router.add_get("/v1/system/monitor", get_system_monitor)
    app.router.add_post("/v1/system/monitor/relieve", post_system_monitor_relieve)
    app.router.add_get("/v1/evidence", list_evidence_route)
    app.router.add_get("/v1/evidence/{evidence_id}", inspect_evidence_route)
    app.router.add_get("/v1/skills/importers", list_importers_route)
    app.router.add_post("/v1/skills/import", run_importer_route)
    app.router.add_get("/v1/avatars/packs", get_avatar_packs)
    app.router.add_post("/v1/avatar/perform", post_avatar_perform)
    app.router.add_get("/v1/characters", get_characters)
    app.router.add_post("/v1/characters", post_character)
    app.router.add_post("/v1/characters/import", post_character_import)
    app.router.add_delete("/v1/characters/{character_id}", delete_character)
    app.router.add_get("/v1/characters/{character_id}/export", get_character_export)
    app.router.add_post("/v1/characters/{character_id}/activate", post_character_activate)
    app.router.add_post("/v1/characters/{character_id}/promote-pack", post_character_promote_pack)
    app.router.add_post("/v1/characters/{character_id}/vrm", post_character_vrm)
    app.router.add_post("/v1/characters/{character_id}/portrait", post_character_portrait)
    app.router.add_get("/v1/agents", get_specialist_agents)
    app.router.add_post("/v1/agents", post_office_agent)
    app.router.add_delete("/v1/agents/{role_id}", delete_office_agent)
    app.router.add_get("/v1/hardware/nexus/jp01-channels", get_nexus_jp01_channels)
    app.router.add_get("/v1/hardware/nexus/info", get_nexus_info)
    app.router.add_get("/v1/hardware/nexus/snapshot", get_nexus_snapshot)
    app.router.add_get("/v1/board", get_board)
    app.router.add_post("/v1/board/cards", create_board_card)
    app.router.add_post("/v1/board/cards/{card_id}/move", move_board_card)
    app.router.add_delete("/v1/board/cards/{card_id}", delete_board_card)
    app.router.add_get("/v1/reminders", list_reminders_route)
    app.router.add_post("/v1/reminders", create_reminder_route)
    app.router.add_delete("/v1/reminders/{reminder_id}", cancel_reminder_route)
    app.router.add_get("/v1/models/routing", get_model_routing)
    app.router.add_put("/v1/models/routing", put_model_routing)
    app.router.add_get("/v1/onboarding/status", get_onboarding_status)
    app.router.add_post("/v1/onboarding/complete", post_onboarding_complete)
    app.router.add_get("/v1/skills", list_skills)
    app.router.add_get("/v1/integrations/apple-home/status", get_apple_home_status)
    app.router.add_post("/v1/integrations/apple-home/setup", post_apple_home_setup)
    app.router.add_get("/v1/agents/messages", get_agent_messages)
    app.router.add_post("/v1/agents/messages", post_agent_message)
    app.router.add_post("/v1/agents/messages/{message_id}/ack", post_agent_message_ack)
    app.router.add_get("/v1/agents/restart-status", get_agent_restart_status)
    app.router.add_post("/v1/agents/restart-request", post_agent_restart_request)
    app.router.add_get("/v1/identity", get_identity)
    app.router.add_put("/v1/identity", put_identity)
    app.router.add_get("/v1/identity/owner-profile", owner_profile)
    app.router.add_put("/v1/identity/owner-profile", owner_profile)
    app.router.add_delete("/v1/identity/owner-profile", owner_profile)
    app.router.add_get("/v1/identity/timeline", owner_timeline_endpoint)
    app.router.add_get("/v1/identity/routines", owner_routines_endpoint)
    app.router.add_post("/v1/identity/routines/synthesize", owner_routines_endpoint)
    app.router.add_post("/v1/identity/telemetry/location", owner_location_telemetry)
    app.router.add_post("/v1/identity/character", post_identity_character)
    app.router.add_get("/v1/workflows", list_workflows)
    app.router.add_post("/v1/workflows", create_workflow)
    app.router.add_post("/v1/workflows/dry-run", dry_run_workflow)
    app.router.add_post("/v1/workflows/{run_id}/approve", approve_workflow_step)
    app.router.add_get("/v1/system/resources", system_resources)
    app.router.add_get("/v1/system/health-audit", system_health_audit)
    app.router.add_post("/v1/system/self-heal", system_self_heal)
    app.router.add_post("/v1/system/restart", system_restart)
    app.router.add_get("/v1/system/soak", system_soak)
    app.router.add_post("/v1/system/soak/reset", system_soak_reset)
    app.router.add_get("/v1/system/efficiency", system_efficiency)
    app.router.add_get("/v1/autonomy/digest", autonomy_digest)
    app.router.add_get("/v1/autonomy/grants", autonomy_grants_get)
    app.router.add_post("/v1/autonomy/grants", autonomy_grants_post)
    app.router.add_get("/v1/autonomy/subagents", autonomy_subagents_get)
    app.router.add_post("/v1/autonomy/dispatch", autonomy_dispatch_post)
    app.router.add_post("/v1/autonomy/subagents/{agent_id}/message", autonomy_subagent_message_post)
    app.router.add_get("/v1/autonomy/board", autonomy_board_get)
    app.router.add_get("/v1/autonomy/board/plans", autonomy_plans)
    app.router.add_post("/v1/autonomy/board/plans/{plan_id}", autonomy_plans)
    app.router.add_post("/v1/autonomy/board/items", autonomy_board_add_post)
    app.router.add_post("/v1/autonomy/board/items/{item_id}/move", autonomy_board_move_post)
    app.router.add_get("/v1/autonomy/board/templates", autonomy_templates)
    app.router.add_put("/v1/autonomy/board/templates/{template_id}", autonomy_templates)
    app.router.add_post("/v1/autonomy/board/templates/{template_id}/run", autonomy_templates)
    app.router.add_post("/v1/autonomy/workers", autonomy_workers_post)
    app.router.add_post("/v1/autonomy/assignments/{assignment_id}/message", autonomy_assignment_message_post)
    app.router.add_post("/v1/autonomy/check-backs/{check_id}/cancel", autonomy_check_back_cancel_post)
    app.router.add_post("/v1/system/idle-life", set_idle_life)
    app.router.add_post("/v1/system/estop", set_estop)
    app.router.add_get("/v1/cognition/state", get_cognition_state)
    app.router.add_get("/v1/cognition/actions", get_cognition_actions)
    app.router.add_get("/v1/cognition/briefing", get_cognition_briefing)
    app.router.add_get("/v1/cognition/predictions", get_cognition_predictions)
    app.router.add_get("/v1/cognition/autodream", get_autodream_status)
    app.router.add_post("/v1/cognition/autodream/run", post_autodream_run)
    app.router.add_post("/v1/cognition/autodream/proposals/{proposal_id}/{decision}", post_autodream_proposal_decision)
    app.router.add_post("/v1/cognition/autonomy", post_cognition_autonomy)
    app.router.add_post("/v1/cognition/perceive", post_perception)
    app.router.add_get("/v1/avatars/assets", list_avatar_assets)
    app.router.add_post("/v1/avatars/assets", upload_avatar_asset)
    app.router.add_get("/v1/avatars/assets/{sha}/file", serve_avatar_asset)
    app.router.add_get("/v1/avatars/{agent_id}", get_avatar)
    app.router.add_put("/v1/avatars/{agent_id}", put_avatar)
    app.router.add_put("/v1/avatars/{agent_id}/live", put_avatar_live)
    app.router.add_get("/v1/avatars/{agent_id}/visemes", get_avatar_visemes)
    app.router.add_get("/v1/events/global", stream_global_events)
    app.router.add_get("/v1/events/recent", list_recent_global_events)
    app.router.add_get("/v1/cognition/awareness", get_cognition_awareness)
    app.router.add_get("/v1/office/state", get_office_state)
    app.router.add_get("/v1/office/presets", get_office_presets)
    app.router.add_get("/v1/office/presets/{preset_id}/assets/{asset_id}", get_office_asset)
    app.router.add_put("/v1/office/presets/{preset_id}", write_office_preset)
    app.router.add_post("/v1/office/presets/activate", write_office_preset)
    app.router.add_post("/v1/office/presets/undo-activation", write_office_preset)
    app.router.add_get("/v1/business/team", get_business_team)
    app.router.add_post("/v1/business/projects", create_business_project)
    app.router.add_post("/v1/business/spend", record_business_spend)
    app.router.add_get("/v1/youtube/tools", youtube_tools)
    app.router.add_get("/v1/youtube/episodes", youtube_list_episodes)
    app.router.add_post("/v1/youtube/episodes", youtube_create_episode)
    app.router.add_post("/v1/youtube/episodes/{episode_id}/advance", youtube_advance_episode)
    app.router.add_get("/v1/youtube/episodes/{episode_id}/otio", youtube_export_otio)
    app.router.add_post("/v1/youtube/research/plan", youtube_plan_research)
    app.router.add_get("/v1/feed", feed_get)
    app.router.add_post("/v1/feed/sources", feed_add_source)
    app.router.add_delete("/v1/feed/sources/{source_id}", feed_delete_source)
    app.router.add_post("/v1/feed/refresh", feed_refresh)
    app.router.add_post("/v1/feed/caught-up", feed_caught_up)
    app.router.add_post("/v1/feed/items/{item_id}", feed_update_item)
    app.router.add_post("/v1/feed/items/{item_id}/promote", feed_promote_item)
    _MEDIA_MIMES: dict[str, str] = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".gif": "image/gif",
        ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".m4v": "video/x-m4v",
        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
    }

    async def serve_chat_media(request: web.Request) -> web.StreamResponse:
        sid = request.match_info["session_id"]
        fname = request.match_info["filename"]
        if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in (sid, fname)):
            return web.json_response({"ok": False, "error": "invalid media path"}, status=400)
        raw_db = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
        media_root = (
            (Path(str(raw_db)).expanduser().resolve().parent / "media").resolve()
            if raw_db and str(raw_db) != ":memory:"
            else (Path(tempfile.gettempdir()) / "jaeger_media").resolve()
        )
        target = (media_root / sid / fname).resolve()
        if media_root not in target.parents or not target.is_file():
            return web.json_response({"ok": False, "error": "media not found"}, status=404)
        mime = _MEDIA_MIMES.get(target.suffix.lower())
        if not mime:
            return web.json_response({"ok": False, "error": "unsupported media type"}, status=403)
        file_size = target.stat().st_size
        range_hdr = (request.headers.get("Range") or "").strip()
        start, end, status = 0, max(0, file_size - 1), 200
        if range_hdr.startswith("bytes=") and file_size > 0:
            spec = range_hdr[6:].split(",", 1)[0].strip()
            if "-" in spec:
                s_raw, e_raw = spec.split("-", 1)
                try:
                    if s_raw == "" and e_raw != "":
                        start = max(0, file_size - int(e_raw))
                        end = file_size - 1
                    else:
                        start = int(s_raw) if s_raw else 0
                        end = int(e_raw) if e_raw else file_size - 1
                except ValueError:
                    start, end = 0, file_size - 1
                if start < 0 or start >= file_size or end < start:
                    return web.Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
                end = min(end, file_size - 1)
                status = 206
        length = max(0, end - start + 1) if file_size > 0 else 0
        headers = {
            "Content-Type": mime,
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "private, max-age=3600",
        }
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        if request.query.get("download") in ("1", "true", "yes"):
            safe_dl = target.name.replace('"', "")
            headers["Content-Disposition"] = f'attachment; filename="{safe_dl}"'
        resp = web.StreamResponse(status=status, headers=headers)
        await resp.prepare(request)
        if request.method != "HEAD" and length > 0:
            with target.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(65536, remaining))
                    if not chunk:
                        break
                    await resp.write(chunk)
                    remaining -= len(chunk)
        await resp.write_eof()
        return resp

    app.router.add_get("/v1/media/archive", list_media_archive)
    app.router.add_post("/v1/media/archive", add_media_archive)
    app.router.add_get("/v1/media/{session_id}/{filename}", serve_chat_media)
    app.router.add_get("/v1/channels/status", channels_status)
    app.router.add_put("/v1/channels/email/preferences", email_preferences)
    app.router.add_post("/v1/channels/send", channels_send)
    app.router.add_post("/v1/channels/messages/{message_id}/approve", channels_approve)
    app.router.add_post("/v1/channels/inbound", channels_inbound)
    app.router.add_post("/v1/sessions/{session_id}/channel-reply", channels_reply)
    app.router.add_get("/v1/remote/hosts", list_remote_hosts)
    app.router.add_get("/v1/remote/discover", discover_remote_routes_route)
    app.router.add_post("/v1/remote/connect", connect_remote_host_route)
    app.router.add_post("/v1/authorized/run", authorized_run_route)
    app.router.add_get("/v1/authorized/grants", authorized_grants_get)
    app.router.add_post("/v1/authorized/grants", authorized_grants_post)
    app.router.add_delete("/v1/authorized/grants", authorized_grants_delete)
    app.router.add_get("/v1/authorized/settings", authorized_settings_get)
    app.router.add_put("/v1/authorized/settings", authorized_settings_put)
    app.router.add_put("/v1/remote/hosts/{alias}", upsert_remote_host)
    app.router.add_delete("/v1/remote/hosts/{alias}", delete_remote_host)
    app.router.add_get("/v1/embodiment/status", embodiment_status)
    app.router.add_post("/v1/embodiment/{body}/act", embodiment_act)
    app.router.add_get("/v1/droid/status", droid_status)
    app.router.add_get("/v1/droid/reflex", get_droid_reflex)
    app.router.add_post("/v1/droid/reflex", post_droid_reflex)
    app.router.add_post("/v1/droid/sleep", droid_sleep)
    app.router.add_post("/v1/droid/wake", droid_wake)
    app.router.add_post("/v1/droid/act", droid_act_route)
    app.router.add_post("/v1/droid/look", droid_look_route)
    app.router.add_get("/v1/droid/people", droid_people_list)
    app.router.add_get("/v1/droid/detections", droid_detections)
    app.router.add_post("/v1/droid/identify-objects", droid_identify_objects)
    app.router.add_post("/v1/droid/people/scan", droid_people_scan)
    app.router.add_post("/v1/droid/people/enroll", droid_people_enroll)
    app.router.add_delete("/v1/droid/people/{person_id}", droid_people_delete)
    app.router.add_get("/v1/identity/calibration", get_identity_calibration)
    app.router.add_post("/v1/identity/calibration", post_identity_calibration)
    app.router.add_get("/v1/droid/live-vision", droid_live_vision_status)
    app.router.add_post("/v1/droid/live-vision/start", droid_live_vision_start)
    app.router.add_post("/v1/droid/live-vision/stop", droid_live_vision_stop)
    app.router.add_get("/v1/watch/status", watch_status_route)
    app.router.add_post("/v1/watch/media-segment", watch_media_segment_route)
    app.router.add_post("/v1/watch/room-check", watch_room_check_route)
    app.router.add_post("/v1/watch/recall", watch_recall_route)
    app.router.add_get("/v1/droid/devices", droid_devices)
    app.router.add_post("/v1/droid/capture", droid_capture)
    app.router.add_post("/v1/droid/transcribe", droid_transcribe)
    app.router.add_get("/v1/droid/camera-stream", droid_camera_stream, allow_head=False)
    app.router.add_get("/v1/embodiment/minecraft/radar", minecraft_radar)
    app.router.add_post("/v1/embodiment/minecraft/checkpoint", minecraft_checkpoint)
    app.router.add_post("/v1/presence/voice/hear", presence_voice_hear)

    if cognition_loop is not None:
        async def _start_cognition(_app: web.Application) -> None:
            cognition_loop.start()

        async def _stop_cognition(_app: web.Application) -> None:
            await cognition_loop.stop()

        app.on_startup.append(_start_cognition)
        app.on_cleanup.append(_stop_cognition)
    if board_dispatcher is not None:
        async def _start_board_dispatcher(_app: web.Application) -> None:
            board_dispatcher.start()

        async def _stop_board_dispatcher(_app: web.Application) -> None:
            await board_dispatcher.stop()

        app.on_startup.append(_start_board_dispatcher)
        app.on_cleanup.append(_stop_board_dispatcher)
    if channel_ingress is not None:
        async def _start_ingress(_app: web.Application) -> None:
            channel_ingress.start()

        async def _stop_ingress(_app: web.Application) -> None:
            await channel_ingress.stop()

        app.on_startup.append(_start_ingress)
        app.on_cleanup.append(_stop_ingress)
    app.router.add_get("/v1/memory/facts", list_facts)
    app.router.add_post("/v1/memory/facts", put_fact)
    app.router.add_delete("/v1/memory/facts/{key}", delete_fact)
    app.router.add_get("/v1/memory/learning", list_learning)
    app.router.add_post("/v1/memory/learning", add_learning)
    app.router.add_delete("/v1/memory/learning/{entry_id}", forget_learning)
    app.router.add_get("/v1/memory/goals", list_goals)
    app.router.add_get("/v1/work/review", review_work)
    app.router.add_post("/v1/work/review", review_work)
    app.router.add_get("/v1/work/apple-reminders", work_reminders)
    app.router.add_post("/v1/memory/goals", upsert_goal)
    app.router.add_patch("/v1/memory/goals/{goal_id}", edit_goal)
    app.router.add_get("/v1/memory/wiki", list_wiki_pages)
    app.router.add_post("/v1/memory/wiki", write_wiki_page)
    app.router.add_get("/v1/execution-mode", get_execution_mode)
    app.router.add_put("/v1/execution-mode", put_execution_mode)
    app.router.add_get("/v1/diagnostics", diagnostics)

    # Optional static WebUI bundle serving (SPA fallback to index.html)
    if static_ui_dir is not None and static_ui_dir.is_dir():
        ui_root = static_ui_dir.resolve()
        assets_dir = ui_root / "assets"
        if assets_dir.is_dir():
            app.router.add_static("/assets", assets_dir, follow_symlinks=False)

        _NO_CACHE_HEADERS = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }

        async def serve_spa(request: web.Request) -> web.StreamResponse:
            rel = request.match_info.get("tail", "").lstrip("/")
            if rel:
                cand = (ui_root / rel).resolve()
                if ui_root in cand.parents and cand.is_file():
                    headers = _NO_CACHE_HEADERS if rel in ("index.html", "sw.js", "manifest.webmanifest") else None
                    return web.FileResponse(cand, headers=headers)
            index = ui_root / "index.html"
            if index.is_file():
                return web.FileResponse(index, headers=_NO_CACHE_HEADERS)
            return web.Response(text="Jaeger UI bundle not built", status=503)

        app.router.add_get("/", serve_spa)
        app.router.add_get("/{tail:.*}", serve_spa)

    return app


__all__ = ["ACTOR_KEY", "create_gateway_app"]
