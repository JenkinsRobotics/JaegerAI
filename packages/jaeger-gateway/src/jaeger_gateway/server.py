"""Standalone aiohttp Gateway + WebUI composition root built on modular jaeger-* packages."""
from __future__ import annotations
import asyncio
import inspect
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from aiohttp import web

from .web_login import WebLogin
from .unified_access import UnifiedAccess
from .auth import GatewayAuthPolicy, _is_valid_local_host, _is_valid_ts_net_host
from .diagnostics_token import (
    DIAGNOSTICS_ACTOR,
    DIAGNOSTICS_SCOPE,
    ensure_diagnostics_token,
)
from .contracts import CANONICAL_WS_PATH
from .coordinator import RunCoordinator
from .droid_voice import transcribe_clip
from .modules import ModuleToggleRegistry
from .extensions import ExtensionRegistry, ExtensionUnavailable, register_extension_routes
from .plugin_runtime import PluginRuntime, register_plugin_routes
from .routes_extension_slots import register_extension_slot_routes
from .routes_awake import register_awake_routes
from .observation_index import register_observations
from .routes_business import register_business_routes
from .routes_autonomy_board import register_autonomy_board_routes
from .routes_footer_compat import register_footer_compat_routes
from .compat.hermes import (
    dispatch_roomlink_request,
    register_hermes_compat_adapter,
)
from .compat.hermes.adapter import is_roomlink_passthrough
from .routes_intelligence import register_intelligence_routes
from .routes_session_context import register_session_context_routes
from .routes_perception_controls import register_perception_control_routes
from .routes_presence_workout import register_presence_workout_routes
from .routes_paperclip_adapters import register_paperclip_adapter_routes
from .routes_canonical_ws import register_canonical_ws_routes
from .routes_chat_audio import register_chat_audio_routes
from .routes_channels_remote import register_channels_remote_routes
from .routes_droid_os import register_droid_os_routes
from .routes_document_uploads import register_document_upload_routes
from .routes_embodiment import register_embodiment_routes
from .routes_feed_youtube import register_feed_youtube_routes
from .routes_grokbot import register_grokbot_routes
from .routes_groups_core import register_core_groups_routes
from .routes_helpers import ACTOR_KEY, SCOPES_KEY, STATE_DIR_KEY, external_session_guard, is_owner_actor
from .routes_identity import register_identity_routes
from .routes_intake import register_intake_routes
from .routes_jobs_routines import register_jobs_routines_routes
from .routes_mcp_and_bots import register_mcp_and_bot_routes
from .routes_memory_research import register_memory_research_routes
from .routes_models import register_models_routes
from .routes_nexus_compat import register_nexus_compat_routes
from .routes_nexus_v1 import register_nexus_v1_routes
from .routes_nexus_ui import register_nexus_ui_routes
from .routes_office_avatar import register_office_avatar_routes
from .routes_personal_life import register_personal_life_routes
from .routes_rooms_acp import register_rooms_acp_routes
from .routes_browser import register_browser_routes
from .routes_runs_ws import register_runs_ws_routes
from .routes_sessions import register_session_routes
from .routes_openai_api import register_openai_api_routes
from .routes_web_push import WEB_PUSH_KEY, register_web_push_routes
from .web_push import WebPushService
from .routes_peers import PEER_LINKS_KEY, register_peer_routes
from .peer_links import PeerLinkService
from .delivery_ledger import DeliveryLedger
from .idle_restart import IdleRestartController
from .routes_reliability import register_reliability_routes
from jaeger_tools.worktree_pool import WorktreePool
from .routes_worktree_pool import register_worktree_pool_routes
from jaeger_memory.backup import SqliteBackupManager
from .routes_backup import register_backup_routes
from jaeger_orchestration import AssignmentRuntime, SubagentResumeController
from .routes_subagent_resume import register_subagent_resume_routes
from .routes_vault import VAULT_KEY, register_vault_routes
from .vault import VaultService
from .routes_settings import register_settings_routes
from .routes_projects import register_projects_routes
from .mail_steward_auth import MailStewardNativeAuth
from .routes_mail_steward import register_mail_steward_routes
from .routes_navigation import register_navigation_routes
from .routes_market_sidebar import register_market_sidebar_routes
from .routes_mcp_server import register_mcp_server_routes
from .routes_sessions_ext import register_session_ext_routes
from .routes_system_admin import register_system_admin_routes
from .routes_terminal import TERMINAL_PATH, register_terminal_routes
from .routes_tools_skills import register_tools_skills_routes
from .routes_worldview import register_worldview_routes
from .store import GatewayStore
from .stream import SessionEventHub
from .tool_workspace import ToolWorkspace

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
    tool_executor: Callable[..., Any] | None = None,
    mcp_approval_policy: Any = None,
    mcp_budget: Any = None,
    tool_workspace: ToolWorkspace | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    cookbook_provider: Callable[..., dict[str, Any]] | None = None,
    roundtable_runner: Callable[..., dict[str, Any]] | None = None,
    model_telemetry_provider: Callable[..., dict[str, Any]] | None = None,
    model_ledger: Any = None,
    module_status_port: Any = None,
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
    kanban_board_provider: Callable[[], Any] | None = None,
    extension_registry: ExtensionRegistry | None = None,
    worldview_provider: Callable[[], Any] | None = None,
    plugin_runtime: PluginRuntime | None = None,
    web_push_service: WebPushService | None = None,
    peer_link_service: PeerLinkService | None = None,
    vault_service: VaultService | None = None,
    reminder_store: Any = None,
    character_asset: Callable[[str], tuple[Path, str] | None] | None = None,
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
    navigation_runtime: Any = None,
    specialist_agents_getter: Callable[[], dict[str, Any]] | None = None,
    office_agent_upserter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    office_agent_deleter: Callable[[str], dict[str, Any]] | None = None,
    system_monitor_getter: Callable[[], dict[str, Any]] | None = None,
    system_pressure_reliever: Callable[[], dict[str, Any]] | None = None,
    nexus_provider: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    routing_checker: Callable[..., dict[str, Any]] | None = None,
    onboarding_provider: Callable[[], dict[str, Any]] | None = None,
    onboarding_completer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    briefing_provider: Callable[[], dict[str, Any]] | None = None,
    workflows_engine: Any = None,
    dry_run_simulator: Any = None,
    governor: Any = None,
    cognition_loop: Any = None,
    initiative_engine: Any = None,
    elevated_toggler: Callable[[bool], dict[str, Any]] | None = None,
    terminal_manager: Any = None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
    world_model: Any = None,
    identity_store: Any = None,
    owner_forecast_provider: Callable[[], dict[str, Any]] | None = None,
    avatar_store: Any = None,
    business_store: Any = None,
    business_store_provider: Callable[[], Any] | None = None,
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
    intake_store: Any = None,
    on_goal_status_change: Callable[[str, str], dict[str, Any]] | None = None,
    work_reminders_reader: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    wiki_store: Any = None,
    skills_provider: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_provider: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_upsert: Callable[..., list[dict[str, Any]]] | None = None,
    mcp_patch: Callable[..., list[dict[str, Any]]] | None = None,
    mcp_delete: Callable[[str], list[dict[str, Any]]] | None = None,
    mcp_reload: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_oauth_start: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_status: Callable[..., dict[str, Any]] | None = None,
    mcp_oauth_refresh: Callable[[str], dict[str, Any]] | None = None,
    mcp_oauth_complete: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_clear: Callable[[str], dict[str, Any]] | None = None,
    mcp_server_tools: Callable[[str], dict[str, Any]] | None = None,
    mcp_tool_policy_patch: Callable[..., dict[str, Any]] | None = None,
    apple_home_status_getter: Callable[[], dict[str, Any]] | None = None,
    apple_home_setup_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    agent_bus_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    cognition_predictions_getter: Callable[[], dict[str, Any]] | None = None,
    autodream_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    static_ui_dir: Path | None = None,
    browser_status: Callable[[str | None], dict[str, Any]] | None = None,
    browser_grant: Callable[..., dict[str, Any]] | None = None,
    browser_action: Callable[..., dict[str, Any]] | None = None,
    browser_revoke: Callable[[str, str], dict[str, Any]] | None = None,
    browser_stop: Callable[[str], dict[str, Any]] | None = None,
    session_resetter: Callable[..., dict[str, Any]] | None = None,
    health_auditor: Callable[[], dict[str, Any]] | None = None,
    self_healer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    idle_restart: IdleRestartController | None = None,
    delivery_ledger: DeliveryLedger | None = None,
    worktree_pool: WorktreePool | None = None,
    backup_manager: SqliteBackupManager | None = None,
    mail_steward_service: Any = None,
    mail_steward_auth: MailStewardNativeAuth | None = None,
    subagent_resume: SubagentResumeController | None = None,
    on_subagent_continue: Callable[[str], Any] | None = None,
    model_warmer: Callable[..., dict[str, Any]] | None = None,
    soak_reporter: Callable[[], dict[str, Any]] | None = None,
    soak_resetter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    decision_digest_getter: Callable[[], dict[str, Any]] | None = None,
    efficiency_getter: Callable[[], dict[str, Any]] | None = None,
    autonomy_grants_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    board_dispatcher: Any | None = None,
    approval_guard: Callable[[Mapping[str, Any], str], str | None] | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    on_approvals_polled: Callable[[], None] | None = None,
    auto_review_history: Callable[[int], list[dict[str, Any]]] | None = None,
    auto_review_tester: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    permission_rules_getter: Callable[[], list[dict[str, Any]]] | None = None,
    permission_rule_deleter: Callable[[str], bool] | None = None,
    permission_rule_creator: Callable[..., dict[str, Any]] | None = None,
    permission_rule_updater: Callable[..., dict[str, Any] | None] | None = None,
    permission_rule_suggestions_getter: Callable[..., list[dict[str, Any]]] | None = None,
    agent_available: Callable[[str], bool] | None = None,
    bots_status_getter: Callable[..., dict[str, Any]] | None = None,
    bot_upserter: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    bot_deleter: Callable[[str], dict[str, Any]] | None = None,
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
    grokbot_team: Mapping[str, Any] | None = None,
    subsystem_supervisor: Any = None,
) -> web.Application:
    """Create the standalone aiohttp Gateway + optional static WebUI application."""
    policy = auth or GatewayAuthPolicy(allow_loopback_unauthenticated=True)
    ensure_diagnostics_token(store.db_path.parent)
    login = WebLogin(store.db_path.parent, policy)
    started_at = time.time()
    extra_hosts = frozenset(h.strip().lower() for h in (os.environ.get("JAEGER_ALLOWED_HOSTS") or "").split(",") if h.strip())

    @web.middleware
    async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        raw_host = (request.headers.get("Host") or "").strip().lower()
        if raw_host:
            host_only = ""
            if raw_host.startswith("["):
                end_bracket = raw_host.find("]")
                rest = raw_host[end_bracket + 1:] if end_bracket != -1 else ""
                if end_bracket == -1 or (rest and not (rest.startswith(":") and rest[1:].isdigit())):
                    return web.json_response({"ok": False, "error": "invalid Host header (DNS rebinding blocked)"}, status=403)
                host_only = raw_host[:end_bracket + 1]
            elif raw_host.count(":") == 1:
                host_only, _, port_str = raw_host.partition(":")
                if not port_str.isdigit():
                    return web.json_response({"ok": False, "error": "invalid Host header (DNS rebinding blocked)"}, status=403)
            else:
                host_only = raw_host
            if not _is_allowed_host(host_only, allow_private=policy.allow_private_network_unauthenticated, extra_hosts=extra_hosts):
                return web.json_response({"ok": False, "error": "invalid Host header (DNS rebinding blocked)"}, status=403)
        restricted = await access.dispatch(request)
        if restricted is not None:
            return restricted
        if request.path in {"/agent", "/events", "/api/modules", "/ui/config"} or request.path.startswith(
            ("/agent/", "/shell/", "/deck/", "/composer/", "/avatars/", "/api/audio/")
        ):
            login.guard_api(request)
        if request.path == "/health" or not request.path.startswith("/v1/"):
            return await handler(request)
        if request.path == "/v1/peers/inbound" and request.method == "POST":
            return await handler(request)
        if is_roomlink_passthrough(request):
            rl_resp = await dispatch_roomlink_request(request)
            if rl_resp is not None:
                return rl_resp
            return await handler(request)
        if login.is_diagnostics_reader(request):
            request[ACTOR_KEY] = DIAGNOSTICS_ACTOR
            request[SCOPES_KEY] = frozenset({DIAGNOSTICS_SCOPE})
            return await handler(request)
        if request.path in ("/v1/ws", CANONICAL_WS_PATH, TERMINAL_PATH) and "websocket" in (request.headers.get("Upgrade") or "").lower():
            ws_headers = dict(request.headers)
            q_tok = (request.query.get("token") or "").strip()
            if q_tok and "authorization" not in {k.lower() for k in ws_headers}:
                ws_headers["Authorization"] = f"Bearer {q_tok}"
            if not q_tok or policy._extract_token(ws_headers) in ("", policy.local_client_token):
                login.guard_api(request)
            decision = policy.verify_websocket(ws_headers, remote_addr=request.remote or "")
        else:
            login.guard_api(request)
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
        except ExtensionUnavailable as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=503)
        except ValueError as exc:
            if "invalid literal for int()" in str(exc):
                return web.json_response({"ok": False, "error": f"Invalid integer parameter: {exc}"}, status=400)
            raise

    app = web.Application(middlewares=[error_boundary_middleware, auth_middleware], client_max_size=40 * 1024 * 1024)
    login.register(app)
    if kanban_board_provider is None and kanban_board is not None:
        kanban_board_provider = lambda: kanban_board
    board_probe = (lambda: kanban_board_provider().summary()) if kanban_board_provider is not None else None
    extensions = extension_registry or ExtensionRegistry(store, probes={"kanban": board_probe} if board_probe else {})
    if business_store_provider is None:
        business_store_provider = lambda: business_store
    plugins = plugin_runtime or PluginRuntime(store, governor=governor)
    from .director_bridge import StoreView, director_middleware
    from .workflow_catalog import bind_switches, wire_workflows

    app.middlewares.append(director_middleware(plugins))
    wire_workflows(app, plugins, extensions, mail_steward_auth)
    youtube_store = StoreView(plugins, "episodes")
    media_archive = StoreView(plugins, "archive")
    register_extension_routes(app, extensions)
    register_plugin_routes(app, plugins, global_bus=global_bus)
    register_extension_slot_routes(app, plugins.slot_registry)
    register_settings_routes(
        app,
        store,
        model_ledger=model_ledger,
        plugin_runtime=plugins,
        model_providers_getter=model_providers_getter,
    )
    register_projects_routes(app, store)
    register_mail_steward_routes(
        app,
        service=mail_steward_service,
        auth_policy=policy,
        mail_steward_auth=mail_steward_auth,
    )
    if mail_steward_auth is not None:
        if mail_steward_service is not None:
            mail_steward_auth.attach_service(mail_steward_service)
        if mail_steward_auth.enabled:
            async def _start_mail_steward_unix_proxy(_app: web.Application) -> None:
                await mail_steward_auth.start_unix_proxy()

            async def _stop_mail_steward_unix_proxy(_app: web.Application) -> None:
                await mail_steward_auth.stop_unix_proxy()

            app.on_startup.append(_start_mail_steward_unix_proxy)
            app.on_cleanup.append(_stop_mail_steward_unix_proxy)
    from functools import partial
    from .inbox_delivery import inbox_for
    from .navigation_agents import read_agents
    from .navigation_connections import read_connections
    from .navigation_routines import read_routines
    from .routes_agent_profiles import register_agent_profile_routes
    inbox = inbox_for(store) if navigation_runtime is not None else None
    if inbox is not None:
        inbox.initialize()
    register_agent_profile_routes(app, store)
    from .navigation_market import read_market
    register_navigation_routes(app, store, inbox=inbox, plugin_runtime=plugins, readers={
        'market': partial(read_market, extensions=extensions, plugin_runtime=plugins, runtime=navigation_runtime),
        'agents': partial(read_agents, runtime=navigation_runtime),
        'connections': partial(read_connections, runtime=navigation_runtime),
        'routines': partial(read_routines, runtime=navigation_runtime),
    })
    register_market_sidebar_routes(app, store)
    register_awake_routes(app, store.awake, coordinator, routing_provider, governor, cognition_loop)
    register_observations(app, store.db_path.with_suffix('.observations.sqlite3'))
    ext_guard = lambda req, sid: external_session_guard(store, req, sid)
    transcribe_fn = lambda *a, **kw: transcribe_clip(*a, **kw)

    register_session_routes(
        app, store=store, coordinator=coordinator, hub=hub, roundtable_runner=roundtable_runner,
        routing_provider=routing_provider, session_resetter=session_resetter,
        artifacts_getter=artifacts_getter, artifact_file_resolver=artifact_file_resolver, media_archive=media_archive,
    )
    register_document_upload_routes(app, store=store, state_dir=store.db_path.parent)
    register_openai_api_routes(app, store=store, coordinator=coordinator)
    web_push = web_push_service or WebPushService(store.db_path.parent / "web_push.db")
    app[WEB_PUSH_KEY] = web_push
    register_web_push_routes(app, web_push=web_push, store=store, coordinator=coordinator, global_bus=global_bus)
    peer_links = peer_link_service or PeerLinkService(store.db_path.parent / "peer_links.db")
    app[PEER_LINKS_KEY] = peer_links
    register_peer_routes(app, peer_links=peer_links, store=store, coordinator=coordinator, global_bus=global_bus, governor=governor)
    vault = vault_service or VaultService(store.db_path.parent / "vault.db")
    app[VAULT_KEY] = vault
    register_vault_routes(app, vault=vault, global_bus=global_bus)
    active_idle_restart = idle_restart or (coordinator.idle_restart if coordinator is not None else None) or IdleRestartController()
    owned_ledger = delivery_ledger is None
    active_delivery_ledger = delivery_ledger or DeliveryLedger(store.db_path.parent / "delivery_ledger.sqlite3")
    register_reliability_routes(
        app,
        state_dir=store.db_path.parent,
        idle_restart=active_idle_restart,
        delivery_ledger=active_delivery_ledger,
        global_bus=global_bus,
        store=store,
        hub=hub,
    )
    if owned_ledger:
        async def _close_owned_ledger(_app: web.Application) -> None:
            active_delivery_ledger.close()
        app.on_cleanup.append(_close_owned_ledger)
    active_worktree_pool = worktree_pool or WorktreePool(base_dir=store.db_path.parent / "worktree-pool")
    register_worktree_pool_routes(app, worktree_pool=active_worktree_pool, global_bus=global_bus)
    active_backup_manager = backup_manager or SqliteBackupManager(store.db_path.parent)
    register_backup_routes(app, backup_manager=active_backup_manager, global_bus=global_bus)
    active_subagent_resume = subagent_resume or SubagentResumeController(AssignmentRuntime(store.db_path.parent))
    register_subagent_resume_routes(app, controller=active_subagent_resume, global_bus=global_bus, on_continue=on_subagent_continue)
    register_browser_routes(
        app, store=store, global_bus=global_bus,
        browser_status=browser_status, browser_grant=browser_grant,
        browser_action=browser_action, browser_revoke=browser_revoke,
        browser_stop=browser_stop,
    )
    register_runs_ws_routes(
        app, store=store, coordinator=coordinator, hub=hub, global_bus=global_bus, evidence_store=evidence_store,
        approval_guard=approval_guard,
        on_approval_resolved=on_approval_resolved, on_approvals_polled=on_approvals_polled,
        auto_review_history=auto_review_history,
        auto_review_tester=auto_review_tester,
    )
    active_supervisor = subsystem_supervisor
    if active_supervisor is None and any(s is not None for s in (cognition_loop, board_dispatcher, channel_ingress)):
        from .runtime_modules.subsystem_supervisor import SubsystemSpec, SubsystemSupervisor

        active_supervisor = SubsystemSupervisor()
        if cognition_loop is not None or board_dispatcher is not None:
            def _start_autonomy_inline() -> None:
                if cognition_loop is not None:
                    cognition_loop.start()
                if board_dispatcher is not None:
                    board_dispatcher.start()

            async def _stop_autonomy_inline() -> None:
                for svc in (cognition_loop, board_dispatcher):
                    if svc is not None:
                        res = svc.stop()
                        if inspect.isawaitable(res):
                            await res

            active_supervisor.register(
                SubsystemSpec(name="autonomy", start_fn=_start_autonomy_inline, stop_fn=_stop_autonomy_inline)
            )
        if channel_ingress is not None:
            active_supervisor.register(
                SubsystemSpec(name="integrations", start_fn=channel_ingress.start, stop_fn=channel_ingress.stop)
            )

    if isinstance(grokbot_team, Mapping) and grokbot_team.get("agent_runtime") is not None:
        from .compat.hermes.phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

        app[PHONE_RUNTIME_KEY] = grokbot_team["agent_runtime"]
    register_canonical_ws_routes(
        app,
        store=store,
        coordinator=coordinator,
        hub=hub,
        runtime_info=runtime_info,
        approval_guard=approval_guard,
        on_approval_resolved=on_approval_resolved,
        subsystem_supervisor=active_supervisor,
        extensions_provider=extensions.snapshot,
        agent_available=agent_available,
        tool_workspace=tool_workspace,
        routing_provider=routing_provider,
        routing_updater=routing_updater,
        model_selector=model_selector,
        execution_mode_getter=execution_mode_getter,
        execution_mode_setter=execution_mode_setter,
    )
    register_jobs_routines_routes(app, store=store, workspace=str(tool_workspace.root) if tool_workspace else "")
    register_grokbot_routes(app, grokbot_team=grokbot_team, global_bus=global_bus, governor=governor)
    register_rooms_acp_routes(app, grokbot_team=grokbot_team, global_bus=global_bus, store=store)
    register_mcp_and_bot_routes(
        app, is_owner_actor=is_owner_actor, bots_status_getter=bots_status_getter,
        bot_upserter=bot_upserter, bot_deleter=bot_deleter, bot_messages_getter=bot_messages_getter,
        bot_dm_sender=bot_dm_sender, mcp_provider=mcp_provider, mcp_upsert=mcp_upsert, mcp_patch=mcp_patch, mcp_delete=mcp_delete,
        mcp_reload=mcp_reload, mcp_oauth_start=mcp_oauth_start, mcp_oauth_status=mcp_oauth_status, mcp_oauth_refresh=mcp_oauth_refresh, mcp_oauth_complete=mcp_oauth_complete, mcp_oauth_clear=mcp_oauth_clear, mcp_server_tools=mcp_server_tools, mcp_tool_policy_patch=mcp_tool_policy_patch,
    )
    register_session_ext_routes(
        app, store=store, is_owner_actor=is_owner_actor, external_session_guard=ext_guard,
        session_diff_getter=session_diff_getter, session_rewinder=session_rewinder, session_forker=session_forker,
        session_compressor=session_compressor, session_mode_getter=session_mode_getter, session_mode_setter=session_mode_setter,
        mcp_resources_lister=mcp_resources_lister, mcp_resource_reader=mcp_resource_reader,
        mcp_prompts_lister=mcp_prompts_lister, mcp_prompt_getter=mcp_prompt_getter,
    )
    register_droid_os_routes(
        app, droid_os=droid_os, actor_key=ACTOR_KEY, scopes_key=SCOPES_KEY,
        is_owner_actor=is_owner_actor, governor=governor, droid_embodiment=droid_embodiment,
    )
    register_terminal_routes(
        app, store=store, workspace=tool_workspace, manager=terminal_manager, governor=governor,
        execution_mode_getter=execution_mode_getter, session_mode_getter=session_mode_getter,
        authorized_tasks=authorized_tasks,
    )
    register_tools_skills_routes(
        app, tools_provider=tools_provider, tool_workspace=tool_workspace, skills_provider=skills_provider, store=store,
        agent_importer=agent_importer, permission_rules_getter=permission_rules_getter,
        permission_rule_deleter=permission_rule_deleter, permission_rule_creator=permission_rule_creator,
        permission_rule_updater=permission_rule_updater,
        permission_rule_suggestions_getter=permission_rule_suggestions_getter, authorized_tasks=authorized_tasks,
        execution_mode_getter=execution_mode_getter, execution_mode_setter=execution_mode_setter,
    )
    register_mcp_server_routes(
        app,
        tools_provider=tools_provider,
        tool_executor=tool_executor,
        approval_policy=mcp_approval_policy,
        budget=mcp_budget,
    )
    register_channels_remote_routes(
        app, store=store, channel_hub=channel_hub, channel_config=channel_config, channel_ingress=channel_ingress,
        remote_hosts=remote_hosts, apple_home_status_getter=apple_home_status_getter, apple_home_setup_runner=apple_home_setup_runner,
    )
    register_models_routes(
        app, models_provider=models_provider, model_selector=model_selector, cookbook_provider=cookbook_provider,
        roundtable_runner=roundtable_runner, model_telemetry_provider=model_telemetry_provider,
        model_risk_provider=model_risk_provider, model_eval_runner=model_eval_runner,
        model_providers_getter=model_providers_getter, model_provider_updater=model_provider_updater,
        model_puller=model_puller, model_jev_tester=model_jev_tester, model_jev_status=model_jev_status,
        model_jev_installer=model_jev_installer, model_jev_upstream=model_jev_upstream,
        routing_provider=routing_provider, routing_updater=routing_updater, routing_checker=routing_checker, store=store,
        state_dir=Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None,
    )
    register_nexus_v1_routes(
        app,
        store=store,
        model_selector=model_selector,
        routing_provider=routing_provider,
        routing_updater=routing_updater,
        execution_mode_getter=execution_mode_getter,
        execution_mode_setter=execution_mode_setter,
        state_dir=Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None,
    )
    register_memory_research_routes(
        app, store=store, global_bus=global_bus, memory_store=memory_store, learning_store=learning_store,
        wiki_store=wiki_store, on_goal_status_change=on_goal_status_change,
        research_runner=research_runner, research_lister=research_lister,
    )
    register_intake_routes(app, intake_store=intake_store, governor=governor, runtime=navigation_runtime)
    register_feed_youtube_routes(
        app, feed_store=feed_store, youtube_store=youtube_store, models_provider=models_provider, state_dir=Path(store.db_path).parent,
        workflows_engine=workflows_engine, dry_run_simulator=dry_run_simulator,
    )
    register_business_routes(app, extensions=extensions, store_provider=business_store_provider)
    active_modules = register_system_admin_routes(
        app, store=store, started_at=started_at, runtime_info=runtime_info, mode_getter=mode_getter,
        mode_setter=mode_setter, modules_registry=modules_registry, governor=governor, global_bus=global_bus,
        droid_embodiment=droid_embodiment, droid_os=droid_os, minecraft_embodiment=minecraft_embodiment,
        jp01_embodiment=jp01_embodiment, live_vision_controller=live_vision_controller,
        watch_along_controller=watch_along_controller, people_controller=people_controller,
        system_monitor_getter=system_monitor_getter, system_pressure_reliever=system_pressure_reliever,
        model_warmer=model_warmer, health_auditor=health_auditor, self_healer=self_healer,
        gateway_restarter=gateway_restarter, soak_reporter=soak_reporter, soak_resetter=soak_resetter,
        efficiency_getter=efficiency_getter, onboarding_provider=onboarding_provider, onboarding_completer=onboarding_completer,
        subsystem_supervisor=active_supervisor,
        model_ledger=model_ledger,
        models_provider=models_provider,
        status_port=module_status_port,
    )
    if isinstance(active_modules, ModuleToggleRegistry):
        bind_switches(active_modules, plugins)
    register_identity_routes(
        app, identity_store=identity_store, owner_forecast_provider=owner_forecast_provider,
        calibration_controller=calibration_controller,
    )
    register_office_avatar_routes(
        app, store=store, avatar_store=avatar_store, avatar_packs_provider=avatar_packs_provider,
        avatar_performer=avatar_performer, characters_getter=characters_getter, character_upserter=character_upserter,
        character_deleter=character_deleter, character_importer=character_importer, character_exporter=character_exporter,
        character_activator=character_activator, character_promoter=character_promoter,
        character_vrm_attacher=character_vrm_attacher, character_portrait_attacher=character_portrait_attacher,
        specialist_agents_getter=specialist_agents_getter, office_agent_upserter=office_agent_upserter,
        office_agent_deleter=office_agent_deleter, office_provider=office_provider,
        office_asset_resolver=office_asset_resolver, business_store_provider=business_store_provider,
        governor=governor, initiative_engine=initiative_engine,
    )
    register_autonomy_board_routes(
        app, store=store, governor=governor, cognition_loop=cognition_loop, initiative_engine=initiative_engine,
        world_model=world_model, global_bus=global_bus, droid_embodiment=droid_embodiment,
        awareness_provider=awareness_provider, briefing_provider=briefing_provider,
        cognition_predictions_getter=cognition_predictions_getter, autodream_handler=autodream_handler,
        elevated_toggler=elevated_toggler, execution_mode_setter=execution_mode_setter,
        decision_digest_getter=decision_digest_getter, autonomy_grants_handler=autonomy_grants_handler,
        autonomy_subagents_handler=autonomy_subagents_handler, kanban_board_provider=kanban_board_provider,
        reminder_store=reminder_store, work_reminders_reader=work_reminders_reader, agent_bus_handler=agent_bus_handler,
        extensions=extensions,
    )
    register_footer_compat_routes(
        app,
        autonomy_subagents_handler=autonomy_subagents_handler,
        state_dir=store.db_path.parent if getattr(store, "db_path", None) is not None else None,
    )
    register_paperclip_adapter_routes(app)
    from .routes_work_live import register_work_live_route
    register_work_live_route(app)
    from .routes_assignments import register_assignment_routes
    register_assignment_routes(app, runtime=navigation_runtime, assignments=active_subagent_resume.runtime if active_subagent_resume is not None else None, subagent_resume=active_subagent_resume, global_bus=global_bus)
    register_worldview_routes(app, store=store, hub=hub, worldview_provider=worldview_provider)
    _parity_state_dir = store.db_path.parent if getattr(store, "db_path", None) is not None else (Path.home() / ".jaeger")
    app[STATE_DIR_KEY] = _parity_state_dir
    if navigation_runtime is not None:
        from .compat.hermes.routes_hermes_parity import STABILITY_RUNTIME_KEY
        app[STABILITY_RUNTIME_KEY] = navigation_runtime
    if global_bus is not None and hasattr(global_bus, "on_event"):
        from .routes_nexus_v1 import sync_approval_mode_from_autonomy

        def _on_policy_changed(ev: Any) -> None:
            pl = ev.get("payload") if isinstance(ev, Mapping) and "payload" in ev else getattr(ev, "payload", ev)
            if isinstance(pl, Mapping) and pl.get("autonomy_mode"):
                sync_approval_mode_from_autonomy(app, _parity_state_dir, str(pl["autonomy_mode"]))

        global_bus.on_event("approval.policy_changed", _on_policy_changed)
    from .runtime_modules.group_turn_runner import build_core_group_relay_dispatcher

    register_core_groups_routes(
        app, store, governor=governor, state_dir=_parity_state_dir, global_bus=global_bus,
        relay_dispatcher=build_core_group_relay_dispatcher(store, coordinator),
        coordinator=coordinator, hub=hub,
    )
    register_personal_life_routes(app, state_dir=_parity_state_dir)
    register_intelligence_routes(
        app, state_dir=_parity_state_dir, access=getattr(navigation_runtime, "plan_access", None),
        xai_access=getattr(navigation_runtime, "xai_access", None), routing_updater=routing_updater,
    )
    register_session_context_routes(
        app, state_dir=_parity_state_dir, workspace=getattr(navigation_runtime, "workspace", None),
        store=store, runtime=navigation_runtime,
    )
    register_perception_control_routes(app, state_dir=_parity_state_dir, vision=live_vision_controller, voice=(droid_os or {}).get("headless_voice"))
    register_presence_workout_routes(app, store)
    register_embodiment_routes(
        app, store=store, hub=hub, global_bus=global_bus, governor=governor, droid_embodiment=droid_embodiment,
        droid_actor=droid_actor, droid_looker=droid_looker, droid_object_identifier=droid_object_identifier,
        live_vision_controller=live_vision_controller, watch_along_controller=watch_along_controller,
        people_controller=people_controller, minecraft_embodiment=minecraft_embodiment, jp01_embodiment=jp01_embodiment,
        voice_presence=voice_presence, vision_buffer=vision_buffer, nexus_provider=nexus_provider,
        transcribe_clip_fn=transcribe_fn,
    )
    register_nexus_compat_routes(
        app, store=store, coordinator=coordinator, hub=hub, policy=policy, modules_registry=active_modules,
        models_provider=models_provider, model_selector=model_selector, routing_provider=routing_provider,
        routing_updater=routing_updater, roundtable_runner=roundtable_runner,
        execution_mode_getter=execution_mode_getter, execution_mode_setter=execution_mode_setter,
        identity_store=identity_store, character_activator=character_activator,
        avatar_packs_provider=avatar_packs_provider, avatar_store=avatar_store, session_resetter=session_resetter, character_asset=character_asset,
        governor=governor, droid_embodiment=droid_embodiment, global_bus=global_bus,
        transcribe_clip_fn=transcribe_fn, system_monitor_getter=system_monitor_getter, droid_actor=droid_actor,
        live_vision_controller=live_vision_controller, watch_along_controller=watch_along_controller,
        people_controller=people_controller, minecraft_embodiment=minecraft_embodiment,
        headlights=(droid_os or {}).get("headlights") if isinstance(droid_os, Mapping) else None,
        headless_voice=(droid_os or {}).get("headless_voice") if isinstance(droid_os, Mapping) else None,
    )
    register_chat_audio_routes(
        app, policy=policy, transcribe_clip_fn=transcribe_fn, global_bus=global_bus,
        initiative_engine=initiative_engine,
    )
    register_hermes_compat_adapter(
        app, state_dir=_parity_state_dir, autonomy_subagents_handler=autonomy_subagents_handler, store=store,
        models_provider=models_provider, model_selector=model_selector, skills_provider=skills_provider,
        tools_provider=tools_provider, tool_workspace=tool_workspace, mcp_provider=mcp_provider,
        memory_store=memory_store, channel_hub=channel_hub, cookbook_provider=cookbook_provider,
        model_puller=model_puller, governor=governor, transcribe_clip_fn=transcribe_fn,
        gateway_restarter=gateway_restarter, terminal_manager=terminal_manager,
    )

    if active_supervisor is not None:
        async def _start_subsystems(_app: web.Application) -> None:
            active_supervisor.start_all_nonblocking()

        async def _stop_subsystems(_app: web.Application) -> None:
            await asyncio.to_thread(active_supervisor.stop_all, timeout_s=1.5)

        app.on_startup.append(_start_subsystems)
        app.on_cleanup.append(_stop_subsystems)

    # Nexus is the only web UI: when its build exists it owns "/" and the SPA fallback
    # (last registered, so API routes, /health, assets and WebSocket endpoints keep winning).
    if static_ui_dir is not None and (static_ui_dir / "index.html").is_file():
        login.serves_ui = True
    if register_nexus_ui_routes(app) is None and static_ui_dir is not None and static_ui_dir.is_dir():
        ui_root = static_ui_dir.resolve()
        assets_dir = ui_root / "assets"
        if assets_dir.is_dir():
            app.router.add_static("/assets", assets_dir, follow_symlinks=False)
        no_cache = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache", "Expires": "0"}

        async def serve_spa(request: web.Request) -> web.StreamResponse:
            if request.path.startswith(("/v1/", "/api/")):
                return web.json_response({"error": "Endpoint not available."}, status=404)
            rel = request.match_info.get("tail", "").lstrip("/")
            if rel:
                cand = (ui_root / rel).resolve()
                if ui_root in cand.parents and cand.is_file():
                    if cand.suffix.lower() in (".html", ".htm"):
                        login.require_document(request)
                    return web.FileResponse(cand, headers=no_cache if rel in ("index.html", "sw.js", "manifest.webmanifest") else None)
            index = ui_root / "index.html"
            if index.is_file():
                login.require_document(request)
                return web.FileResponse(index, headers=no_cache)
            return web.Response(text="Jaeger UI bundle not built", status=503)

        app.router.add_get("/", serve_spa)
        app.router.add_get("/{tail:.*}", serve_spa)

    access = UnifiedAccess(app, login, static_ui_dir, store)
    return app


__all__ = ["ACTOR_KEY", "SCOPES_KEY", "create_gateway_app", "transcribe_clip"]
