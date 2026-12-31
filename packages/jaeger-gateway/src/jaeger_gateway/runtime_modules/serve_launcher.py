"""Gateway aiohttp application builder and standalone async server launcher."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any

from aiohttp import web

from jaeger_models import discover_jev_gguf, get_cached_llamacpp_scorer, llamacpp_available

from ..auth import GatewayAuthPolicy
from ..capture_indicator import HeadlightsController
from ..extensions import ExtensionRegistry
from ..native_deck import NATIVE_DECK
from ..plugin_runtime import PluginRuntime
from ..server import create_gateway_app
from .approval_coordinator import approval_problem, dry_run_auto_review, note_ui_approval_poll, notify_approval_resolved
from .artifacts_research_service import list_artifacts, list_reports, resolve_artifact_file, run_deep_research
from .assignment_coordinator import on_goal_status_changed
from .autodream_coordinator import autodream_http
from .autonomy_http_service import autonomy_grants_http, autonomy_subagents_http, build_decision_digest
from .avatar_expression_bridge import avatar_packs_info, avatar_perform_tool
from .awareness_onboarding_service import awareness_state, complete_onboarding, onboarding_status, return_briefing
from .bot_dm_service import delete_bot_profile, get_bot_messages, list_bots_status, send_bot_dm, upsert_bot_profile
from .channel_bridge_service import agent_bus_http
from .character_catalog_service import (
    activate_character_card,
    attach_character_portrait,
    attach_character_vrm,
    delete_character_card,
    delete_office_agent,
    export_character_card,
    import_character_card,
    list_characters_info,
    list_specialist_agents,
    office_state,
    resolve_office_asset,
    upsert_character_card,
    upsert_office_agent,
)
from .droid_embodiment_bridge import droid_act, nexus_telemetry_tool
from .execution_mode_service import (
    get_agent_mode,
    get_execution_mode,
    get_session_mode,
    set_agent_mode,
    set_elevated_mode,
    set_execution_mode,
    set_session_mode,
)
from .health_restart_service import gateway_restart, self_health
from .instance_lock import GatewayInstanceLock, resolve_effective_state_dir
from .startup_watchdog import arm_startup_watchdog
from .grokbot_rooms_service import export_team_pack_markdown, import_team_pack_markdown, post_room_message
from .grokbot_team_service import (
    activate_event_routines,
    rotate_routine_webhook_token,
    run_routine_now,
    send_async_bot_message,
    trigger_routine_webhook,
)
from .mcp_registry_service import (
    delete_mcp_server,
    list_mcp_server_tools,
    mcp_oauth_clear,
    mcp_oauth_complete,
    mcp_oauth_refresh,
    mcp_oauth_start,
    mcp_oauth_status,
    patch_mcp_server,
    patch_mcp_tool_policy,
    reload_mcp_servers,
    upsert_mcp_server,
)
from .memory_wiki_service import discover_skills
from .model_catalog_service import (
    check_routing,
    configure_provider,
    cookbook_info,
    get_routing,
    model_risk_cards,
    model_telemetry_info,
    models_info,
    providers_info,
    pull_model,
    run_model_eval,
    run_roundtable,
    runtime_info,
    select_model,
    update_routing,
)
from .people_watch_service import (
    get_operator_calibration,
    identify_room_people,
    remember_person,
    save_operator_calibration,
    watch_along_recall,
    watch_along_status,
    watch_ingest_media,
    watch_room_check,
)
from .predictive_synthesis import owner_plan_forecast, predictive_synthesis_context
from .runtime_config_helpers import _env_truthy, refresh_device_registry
from .session_lifecycle import reset_session_context, session_compress, session_diff, session_fork, session_rewind
from .system_soak_service import relieve_system_pressure, soak_report, soak_reset, system_monitor_info
from .tool_apple_integration import apple_home_status, apple_home_setup, apple_reminders_tool
from .tool_browser_remote import (
    execute_supervised_browser_action,
    grant_supervised_browser,
    revoke_supervised_browser_grant,
    stop_supervised_browser,
    supervised_browser_status,
)
from .tool_dispatcher import import_external_agent_tool
from .turn_model_router import (
    check_jev_upstream,
    install_jev_engine,
    jev_engine_status,
    test_jev_route,
    warm_primary_model,
)
from .vision_camera_service import identify_droid_objects, live_vision_start, live_vision_stop, look_at_droid
import logging

logger = logging.getLogger(__name__)


def _ensure_runtime_registries(rt: Any) -> None:
    if not hasattr(rt, "extensions"):
        probes: dict[str, Any] = {"kanban": lambda: rt.board.summary()}
        if getattr(rt, "worldview", None) is not None:
            probes["worldview"] = lambda: rt.worldview.health()
        rt.extensions = ExtensionRegistry(rt.store, probes=probes)
    if "plugin_runtime" not in getattr(rt, "__dict__", {}):
        rt.plugin_runtime = PluginRuntime(rt.store)


def build_runtime_app(
    rt: Any,
    *,
    serve_ui: bool = False,
    auth: GatewayAuthPolicy | None = None,
) -> web.Application:
    _ensure_runtime_registries(rt)
    return create_gateway_app(
        store=rt.store,
        navigation_runtime=rt,
        coordinator=rt.coordinator,
        hub=rt.hub,
        worldview_provider=lambda: getattr(rt, "worldview", None),
        auth=auth or rt.auth,
        runtime_info=lambda: runtime_info(rt),
        tools_provider=lambda: list(rt.tools.list_tools(limit=sys.maxsize)),
        tool_executor=rt.tools.execute,
        tool_workspace=rt.tool_workspace,
        models_provider=lambda: models_info(rt),
        model_selector=lambda mid: select_model(rt, mid),
        cookbook_provider=lambda **kw: cookbook_info(rt, **kw),
        roundtable_runner=lambda **kw: run_roundtable(rt, **kw),
        model_telemetry_provider=lambda **kw: model_telemetry_info(rt, **kw),
        model_ledger=getattr(rt, "model_ledger", None),
        module_status_port=getattr(getattr(rt, "module_status", None), "service", None),
        model_risk_provider=lambda **kw: model_risk_cards(rt, **kw),
        model_eval_runner=lambda **kw: run_model_eval(rt, **kw),
        model_providers_getter=lambda: providers_info(rt),
        model_provider_updater=lambda pid, pl: configure_provider(rt, pid, pl),
        model_puller=lambda pl: pull_model(rt, pl),
        model_jev_tester=lambda pl: test_jev_route(rt, pl),
        model_jev_status=lambda: jev_engine_status(rt),
        model_jev_installer=lambda pl: install_jev_engine(rt, pl),
        model_jev_upstream=check_jev_upstream,
        research_runner=lambda **kw: run_deep_research(rt, **kw),
        research_lister=lambda limit=25: list_reports(rt, limit=limit),
        mode_getter=lambda: get_agent_mode(rt),
        mode_setter=lambda mode: set_agent_mode(rt, mode),
        modules_registry=rt.modules,
        evidence_store=rt.evidence,
        agent_importer=lambda args: import_external_agent_tool(rt, args),
        kanban_board_provider=lambda: rt.board,
        extension_registry=rt.extensions,
        plugin_runtime=rt.plugin_runtime,
        reminder_store=rt.reminders,
        character_asset=rt.characters.resolve_avatar_file,
        avatar_packs_provider=lambda: avatar_packs_info(rt),
        characters_getter=lambda: list_characters_info(rt),
        character_upserter=lambda pl: upsert_character_card(rt, pl),
        character_deleter=lambda cid: delete_character_card(rt, cid),
        character_importer=lambda pl: import_character_card(rt, pl),
        character_exporter=lambda cid: export_character_card(rt, cid),
        character_activator=lambda cid: activate_character_card(rt, cid),
        character_promoter=lambda cid: rt.characters.promote_to_avatar_pack(cid),
        character_vrm_attacher=lambda cid, pl: attach_character_vrm(rt, cid, pl),
        character_portrait_attacher=lambda cid, pl: attach_character_portrait(rt, cid, pl),
        avatar_performer=lambda args: avatar_perform_tool(rt, args),
        specialist_agents_getter=lambda: list_specialist_agents(rt),
        office_agent_upserter=lambda pl: upsert_office_agent(rt, pl),
        office_agent_deleter=lambda rid: delete_office_agent(rt, rid),
        system_monitor_getter=lambda: system_monitor_info(rt),
        system_pressure_reliever=lambda: relieve_system_pressure(rt),
        nexus_provider=None if rt.portable_core else (lambda args: nexus_telemetry_tool(rt, args)),
        routing_provider=lambda: get_routing(rt),
        routing_checker=lambda *, live, candidate=None: check_routing(rt, live=live, candidate=candidate),
        routing_updater=lambda pl: update_routing(rt, pl),
        onboarding_provider=lambda: onboarding_status(rt),
        onboarding_completer=lambda pl: complete_onboarding(rt, pl),
        briefing_provider=lambda: return_briefing(rt),
        workflows_engine=rt.workflows,
        dry_run_simulator=rt.dry_run,
        governor=rt.governor,
        cognition_loop=rt.cognition,
        initiative_engine=rt.initiative,
        elevated_toggler=lambda en: set_elevated_mode(rt, en),
        terminal_manager=rt.pty,
        execution_mode_getter=lambda: get_execution_mode(rt),
        execution_mode_setter=lambda *a, **kw: set_execution_mode(rt, *a, **kw),
        world_model=rt.world,
        identity_store=rt.identity,
        owner_forecast_provider=lambda: owner_plan_forecast(rt),
        avatar_store=rt.avatars,
        business_store_provider=lambda: rt.business,
        office_provider=lambda: office_state(rt),
        office_asset_resolver=lambda fn: resolve_office_asset(rt, fn),
        global_bus=rt.global_bus,
        awareness_provider=lambda: awareness_state(rt),
        youtube_store=rt.youtube,
        feed_store=rt.feed,
        media_archive=rt.media_archive,
        channel_hub=rt.channels,
        channel_config=rt.channel_config,
        channel_ingress=rt.channel_ingress,
        remote_hosts=rt.remote_hosts,
        authorized_tasks=rt.authorized_tasks,
        minecraft_embodiment=rt.minecraft,
        jp01_embodiment=None if rt.portable_core else rt.jp01,
        droid_embodiment=None if rt.portable_core else rt.droid,
        droid_actor=None if rt.portable_core else (lambda act, args: droid_act(rt, act, args)),
        droid_looker=None if rt.portable_core else (lambda q: look_at_droid(rt, q)),
        droid_object_identifier=None if rt.portable_core else (lambda: identify_droid_objects(rt)),
        live_vision_controller=None if rt.portable_core else {
            "status": rt.live_vision.status,
            "start": lambda **kw: live_vision_start(rt, **kw),
            "stop": lambda **kw: live_vision_stop(rt, **kw),
        },
        watch_along_controller=None if rt.portable_core else {
            "status": lambda: watch_along_status(rt),
            "ingest_media": lambda body: watch_ingest_media(rt, body),
            "room_check": lambda body: watch_room_check(rt, body),
            "recall": lambda q, **kw: watch_along_recall(rt, q, **kw),
        },
        people_controller=None if rt.portable_core else {
            "list": rt.people.list_people,
            "last_scan": lambda: rt.people.last_scan.to_dict() if rt.people.last_scan else None,
            "scan": lambda **kw: identify_room_people(rt, **kw),
            "enroll": lambda **kw: remember_person(rt, **kw),
            "forget": rt.people.forget_person,
        },
        calibration_controller={
            "get": lambda: get_operator_calibration(rt),
            "save": lambda pl: save_operator_calibration(rt, pl),
        },
        voice_presence=rt.voice_presence,
        vision_buffer=rt.vision,
        memory_store=rt.memory,
        learning_store=rt.learning,
        on_goal_status_change=lambda gid, st: on_goal_status_changed(rt, gid, st),
        work_reminders_reader=(lambda args: apple_reminders_tool(rt, args)) if sys.platform == "darwin" and not rt.portable_core else None,
        wiki_store=rt.wiki,
        skills_provider=lambda: discover_skills(rt),
        mcp_provider=rt.mcp.list_servers_health,
        mcp_upsert=lambda spec, **kw: upsert_mcp_server(rt, spec, **kw),
        mcp_patch=lambda name, spec, **kw: patch_mcp_server(rt, name, spec, **kw),
        mcp_delete=lambda name: delete_mcp_server(rt, name),
        mcp_reload=lambda: reload_mcp_servers(rt),
        mcp_oauth_start=lambda body: mcp_oauth_start(rt, body),
        mcp_oauth_status=lambda **kw: mcp_oauth_status(rt, **kw),
        mcp_oauth_refresh=lambda name: mcp_oauth_refresh(rt, name),
        mcp_oauth_complete=lambda body: mcp_oauth_complete(rt, body),
        mcp_oauth_clear=lambda name: mcp_oauth_clear(rt, name),
        mcp_server_tools=lambda name: list_mcp_server_tools(rt, name),
        mcp_tool_policy_patch=lambda name, body, **kw: patch_mcp_tool_policy(rt, name, body, **kw),
        apple_home_status_getter=None if rt.portable_core else (lambda: apple_home_status(rt)),
        apple_home_setup_runner=None if rt.portable_core else (lambda pl: apple_home_setup(rt, pl)),
        agent_bus_handler=lambda op, pl: agent_bus_http(rt, op, pl),
        cognition_predictions_getter=lambda: {
            "ok": True,
            "predictions": rt.cognition_graph.synthesize_predictions(context=predictive_synthesis_context(rt)),
        },
        autodream_handler=lambda act, body: autodream_http(rt, act, body),
        static_ui_dir=rt.static_ui_dir if serve_ui else None,
        browser_status=lambda sid=None: supervised_browser_status(rt, sid),
        browser_grant=lambda sid, url, interactive=False: grant_supervised_browser(rt, sid, url, interactive),
        browser_action=lambda sid, act, direction="down", **kw: execute_supervised_browser_action(rt, sid, act, direction, **kw),
        browser_revoke=lambda sid, pid: revoke_supervised_browser_grant(rt, sid, pid),
        browser_stop=lambda sid: stop_supervised_browser(rt, sid),
        session_resetter=lambda sid, reason="owner_requested": reset_session_context(rt, sid, reason=reason),
        health_auditor=lambda: self_health(rt, action="diagnose"),
        self_healer=lambda body: self_health(
            rt,
            action=str(body.get("action") or "repair"),
            restart_if_stale=bool(body.get("restart_if_stale", False)),
            reset_chat=bool(body.get("reset_chat", False)),
            session_id=str(body.get("session_id") or "") or None,
        ),
        gateway_restarter=lambda body: gateway_restart(
            rt,
            reason=str(body.get("reason") or "owner_http_restart"),
            dry_run=bool(body.get("dry_run", False)),
            delay_s=float(body.get("delay_s") or 1.2),
        ),
        idle_restart=rt.idle_restart,
        delivery_ledger=rt.delivery_ledger,
        worktree_pool=rt.worktree_pool,
        backup_manager=rt.backup_manager,
        mail_steward_service=rt.mail_steward,
        mail_steward_auth=rt.mail_steward_auth,
        subagent_resume=rt.subagent_resume,
        model_warmer=lambda **kw: warm_primary_model(rt, **kw),
        soak_reporter=lambda: soak_report(rt),
        soak_resetter=lambda body: soak_reset(rt, body),
        decision_digest_getter=lambda: build_decision_digest(rt),
        efficiency_getter=lambda: rt._efficiency_report(),
        autonomy_grants_handler=lambda act, body=None: autonomy_grants_http(rt, act, body),
        autonomy_subagents_handler=lambda act, body=None: autonomy_subagents_http(rt, act, body),
        board_dispatcher=rt.board_dispatcher,
        approval_guard=lambda row, decision: approval_problem(rt, row, decision),
        on_approval_resolved=lambda aid, dec, sid="": notify_approval_resolved(rt, aid, dec, sid),
        on_approvals_polled=lambda: note_ui_approval_poll(rt),
        auto_review_history=lambda lim: rt.auto_review_audit.list_recent(limit=lim),
        auto_review_tester=lambda pl: dry_run_auto_review(rt, pl),
        permission_rules_getter=rt.permission_rules.list_rules,
        permission_rule_deleter=rt.permission_rules.remove_rule,
        permission_rule_creator=rt.permission_rules.add_rule,
        permission_rule_updater=rt.permission_rules.update_rule,
        permission_rule_suggestions_getter=lambda min_count=2: rt.permission_rules.mine_approval_suggestions(
            rt.store.list_resolved_approvals(status="approved", limit=500),
            min_count=min_count,
        ),
        agent_available=lambda bot_id: bool(getattr(rt.bot_roster.get(bot_id), "enabled", False)),
        bots_status_getter=lambda **kw: list_bots_status(rt, **kw),
        bot_upserter=lambda pl: upsert_bot_profile(rt, pl),
        bot_deleter=lambda bid: delete_bot_profile(rt, bid),
        bot_messages_getter=lambda bid, **kw: get_bot_messages(rt, bid, **kw),
        bot_dm_sender=lambda bid, pl: send_bot_dm(rt, bid, pl),
        artifacts_getter=lambda **kw: list_artifacts(rt, **kw),
        artifact_file_resolver=lambda p: resolve_artifact_file(rt, p),
        session_diff_getter=lambda sid, cp=None: session_diff(rt, sid, cp),
        session_rewinder=lambda sid, **kw: session_rewind(rt, sid, **kw),
        session_forker=lambda sid, **kw: session_fork(rt, sid, **kw),
        session_compressor=lambda sid: session_compress(rt, sid),
        session_mode_getter=lambda sid: get_session_mode(rt, sid),
        session_mode_setter=lambda sid, mode: set_session_mode(rt, sid, mode),
        mcp_resources_lister=rt.mcp.list_resources,
        mcp_resource_reader=rt.mcp.read_resource,
        mcp_prompts_lister=rt.mcp.list_prompts,
        mcp_prompt_getter=rt.mcp.get_prompt,
        droid_os={
            "device_registry": rt.device_registry,
            "safety_supervisor": rt.safety_supervisor,
            "power_manager": rt.power_manager,
            "headless_voice": rt.headless_voice,
            "headlights": getattr(rt, "headlights", None),
            "expression_sync": rt.expression_sync,
            "spatial_world": rt.spatial_world,
            "hive_node": rt.hive_node,
            "ros2_bridge": rt.ros2_bridge,
            "refresh_devices": lambda: refresh_device_registry(rt),
        },
        grokbot_team={
            "agent_runtime": rt,
            "routines": getattr(rt, "routines", None),
            "follow_ups": getattr(rt, "follow_ups", None),
            "bot_exchanges": getattr(rt, "bot_exchanges", None),
            "live_pages": getattr(rt, "live_pages", None),
            "provider_rests": getattr(rt, "provider_rests", None),
            "rooms": getattr(rt, "rooms", None),
            "acp_bridge": getattr(rt, "acp_bridge", None),
            "trigger_routine_webhook": lambda rid, tok, pl=None, **kw: trigger_routine_webhook(rt, rid, tok, pl, **kw),
            "rotate_routine_webhook_token": lambda rid: rotate_routine_webhook_token(rt, rid),
            "activate_event_routines": lambda src, **kw: activate_event_routines(rt, src, **kw),
            "run_routine_now": lambda rid, pl=None: run_routine_now(rt, rid, payload=pl),
            "send_async_bot_message": lambda **kw: send_async_bot_message(rt, **kw),
            "post_room_message": lambda rid, **kw: post_room_message(rt, rid, **kw),
            "import_team_pack": lambda md: import_team_pack_markdown(rt, md),
            "export_team_pack": lambda **kw: export_team_pack_markdown(rt, **kw),
        },
        subsystem_supervisor=getattr(rt, "subsystem_supervisor", None),
    )


async def run_serve_modular_gateway(
    *,
    host: str | None = None,
    port: int | None = None,
    webui_host: str | None = None,
    webui_port: int | None = None,
    state_dir: Path | None = None,
    workspace: Path | None = None,
    static_ui_dir: Path | None = None,
    ui_on_gateway: bool = False,
    portable_core: bool = False,
) -> None:
    """Boot the Gateway API. An explicitly supplied external UI is optional."""
    import jaeger_gateway.runtime as gw_runtime

    ModularGatewayRuntime = gw_runtime.ModularGatewayRuntime
    rt_web = getattr(gw_runtime, "web", web)
    rt_asyncio = getattr(gw_runtime, "asyncio", asyncio)

    gw_host = host or os.environ.get("JAEGER_GATEWAY_HOST") or "127.0.0.1"
    gw_port = int(port or os.environ.get("JAEGER_GATEWAY_PORT") or "33418")
    ui_host = webui_host or os.environ.get("JAEGER_WEBUI_HOST") or gw_host
    ui_port = int(webui_port or os.environ.get("JAEGER_WEBUI_PORT") or "8790")
    serve_external_ui = static_ui_dir is not None and not ui_on_gateway
    if ui_on_gateway and static_ui_dir is not None and not GatewayAuthPolicy._is_loopback(gw_host):
        raise ValueError("The installed Jaeger WebUI requires a loopback Gateway listener.")
    if portable_core and (not GatewayAuthPolicy._is_loopback(gw_host) or (
        serve_external_ui and not GatewayAuthPolicy._is_loopback(ui_host)
    )):
        raise ValueError("Jaeger Core must listen on loopback.")
    allow_lan_env = not portable_core and _env_truthy("JAEGER_ALLOW_LAN_ACCESS", False)

    effective_state_dir = resolve_effective_state_dir(state_dir, portable_core=portable_core)
    lock_wait_raw = os.environ.get("JAEGER_LOCK_WAIT_S", "").strip()
    lock_wait_s = float(lock_wait_raw) if lock_wait_raw else 1.5
    instance_lock = GatewayInstanceLock(effective_state_dir, port=gw_port)
    instance_lock.acquire(wait_s=lock_wait_s)
    startup_watchdog = arm_startup_watchdog(state_dir=effective_state_dir)

    runtime: Any = None
    native_deck = None
    indicator = None
    archive_task: asyncio.Task[None] | None = None
    api_runner: Any = None
    ui_runner: Any = None
    try:
        if startup_watchdog is not None:
            startup_watchdog.report_progress("runtime_init")
        runtime = ModularGatewayRuntime(
            state_dir=state_dir, workspace=workspace, static_ui_dir=static_ui_dir, portable_core=portable_core,
        )
        if not portable_core and runtime.routing.load().routing_mode == "jev":
            def _warm_jev() -> None:
                try:
                    gguf = discover_jev_gguf(runtime.state_dir)
                    if gguf is not None and llamacpp_available():
                        get_cached_llamacpp_scorer(gguf)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            threading.Thread(target=_warm_jev, name="jaeger-jev-warm", daemon=True).start()

        from ..routes_nexus_ui import nexus_ui_dir
        if static_ui_dir is not None or nexus_ui_dir() is not None:
            from ..web_login import issue_local_key
            runtime.auth = replace(runtime.auth, local_client_token=issue_local_key(effective_state_dir))

        api_allow_private = (
            runtime.auth.allow_private_network_unauthenticated
            or allow_lan_env
            or not GatewayAuthPolicy._is_loopback(gw_host)
        )
        api_auth = (
            replace(runtime.auth, allow_private_network_unauthenticated=True)
            if api_allow_private and not runtime.auth.allow_private_network_unauthenticated
            else runtime.auth
        )

        ui_allow_private = (
            runtime.auth.allow_private_network_unauthenticated
            or allow_lan_env
            or ui_host in ("0.0.0.0", "::")
            or not GatewayAuthPolicy._is_loopback(ui_host)
        )
        ui_auth = (
            replace(runtime.auth, allow_private_network_unauthenticated=True)
            if ui_allow_private and not runtime.auth.allow_private_network_unauthenticated
            else runtime.auth
        )

        if startup_watchdog is not None:
            startup_watchdog.report_progress("bind_listeners")
        if not portable_core and sys.platform == "darwin" and getattr(runtime, "modules", None) is not None:
            indicator = runtime.headlights = HeadlightsController(runtime)
        api_app = runtime.build_app(serve_ui=ui_on_gateway and static_ui_dir is not None, auth=api_auth)
        api_runner = rt_web.AppRunner(api_app)
        await api_runner.setup()
        api_site = rt_web.TCPSite(api_runner, gw_host, gw_port)
        await api_site.start()
        if serve_external_ui:
            ui_app = runtime.build_app(serve_ui=True, auth=ui_auth)
            ui_runner = rt_web.AppRunner(ui_app)
            await ui_runner.setup()
            await rt_web.TCPSite(ui_runner, ui_host, ui_port).start()
        if startup_watchdog is not None:
            startup_watchdog.disarm(reason="listeners_bound")
        try:
            from ..build_provenance import collect_build_provenance, write_provenance_receipt

            prov_state_dir = getattr(runtime, "state_dir", None) or effective_state_dir
            write_provenance_receipt(prov_state_dir, collect_build_provenance(state_dir=prov_state_dir))
        except OSError as exc:
            logger.debug("Skipping build provenance receipt refresh on boot: %s", exc)

        gw_host_fmt = f"[{gw_host}]" if ":" in gw_host and not gw_host.startswith("[") else gw_host
        ui_host_fmt = f"[{ui_host}]" if ":" in ui_host and not ui_host.startswith("[") else ui_host
        print(f"[jaeger-gateway] Modular API listening on http://{gw_host_fmt}:{gw_port}", flush=True)
        if serve_external_ui:
            print(f"[jaeger-gateway] External UI listening on http://{ui_host_fmt}:{ui_port}", flush=True)

        stop_event = rt_asyncio.Event()
        loop = rt_asyncio.get_running_loop()
        if hasattr(loop, "get_exception_handler") and hasattr(loop, "set_exception_handler"):
            _prev_exc_handler = loop.get_exception_handler()

            def _gateway_loop_exception_handler(ev_loop: Any, context: dict[str, Any]) -> None:
                exc = context.get("exception")
                if isinstance(exc, OSError) and getattr(exc, "errno", None) == 22 and "connection_made" in str(context.get("message", "")):
                    logger.debug("Ignoring benign macOS EINVAL on pre-closed client socket during tcp_keepalive")
                    return
                if _prev_exc_handler is not None:
                    _prev_exc_handler(ev_loop, context)
                else:
                    ev_loop.default_exception_handler(context)

            loop.set_exception_handler(_gateway_loop_exception_handler)
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                logger.debug("Suppressed exception", exc_info=True)

        # Only the primary serving instance owns USB. UI listeners and test apps never claim it.
        if not portable_core:
            native_deck = api_app.get(NATIVE_DECK)
            if native_deck is not None:
                await native_deck.start()
        if indicator is not None:
            indicator.start()

        if getattr(runtime, "store", None) is not None and hasattr(runtime.store, "auto_archive_sessions"):
            async def _hourly_auto_archive() -> None:
                while not (hasattr(stop_event, "is_set") and stop_event.is_set()):
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=3600.0)
                        break
                    except asyncio.TimeoutError:
                        await asyncio.to_thread(runtime.store.auto_archive_sessions)

            archive_task = asyncio.create_task(_hourly_auto_archive())
        await stop_event.wait()
    finally:
        if startup_watchdog is not None:
            startup_watchdog.disarm(reason="shutdown")
        if archive_task is not None:
            archive_task.cancel()
            await asyncio.gather(archive_task, return_exceptions=True)
        cleanup = []
        if indicator is not None:
            cleanup.append(asyncio.to_thread(indicator.stop))
        if native_deck is not None:
            cleanup.append(native_deck.stop())
        if cleanup:
            for result in await asyncio.gather(*cleanup, return_exceptions=True):
                if isinstance(result, BaseException):
                    print(f"[jaeger-gateway] device shutdown failed: {result}", file=sys.stderr, flush=True)
        if runtime is not None:
            runtime.close()
        if ui_runner is not None:
            await ui_runner.cleanup()
        if api_runner is not None:
            await api_runner.cleanup()
        instance_lock.release()
