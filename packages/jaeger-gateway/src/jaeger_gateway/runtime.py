"""Modular standalone Jaeger Gateway Runtime composition root."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from aiohttp import web

from .auth import GatewayAuthPolicy
from .runtime_modules import (
    _ACTIVE_TURN_CONTEXT,
    approval_coordinator as _approvals,
    artifacts_research_service as _artifacts,
    assignment_coordinator as _assignments,
    autodream_coordinator as _autodream,
    autonomy_http_service as _autonomy_http,
    avatar_expression_bridge as _avatar,
    board_worker_coordinator as _board,
    bot_dm_service as _bot_dm,
    channel_bridge_service as _channels,
    character_catalog_service as _characters,
    droid_embodiment_bridge as _droid,
    execution_mode_service as _exec_mode,
    health_restart_service as _health,
    mcp_registry_service as _mcp,
    memory_wiki_service as _memory,
    model_catalog_service as _models_cat,
    people_watch_service as _people,
    predictive_synthesis as _predictive,
    runtime_bootstrap as _bootstrap,
    runtime_config_helpers as _cfg,
    scheduler_service as _scheduler,
    serve_launcher as _launcher,
    session_lifecycle as _sessions,
    subagent_delegator as _subagents,
    subagent_loop_builder as _subagent_loop,
    system_soak_service as _soak,
    tool_apple_integration as _apple,
    tool_browser_remote as _browser,
    tool_dispatcher as _tools,
    turn_context_builder as _turn_ctx,
    turn_model_router as _turn_router,
    turn_runner as _turns,
    vision_camera_service as _vision_cam,
    vision_inference_service as _vision_inf,
    youtube_media_service as _youtube,
)
from .sse_middleware import (
    _CheckpointDiffMiddleware,
    _SseLoopMiddleware,
    _StoppedStream,
    _TRUSTED_SUPERVISED_SESSION,
)
from .store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID
from .stream import SessionEventHub

_env_truthy = _cfg._env_truthy


logger = logging.getLogger(__name__)


class ModularGatewayRuntime:
    """Self-contained modular agentic runtime backed exclusively by standalone jaeger-* packages."""

    _AUTONOMOUS_EXCLUDED_TOOLS = _subagent_loop.AUTONOMOUS_EXCLUDED_TOOLS
    _CHAT_MEDIA_TYPES = _browser.CHAT_MEDIA_TYPES
    _MAX_CHAT_MEDIA_BYTES = _browser.MAX_CHAT_MEDIA_BYTES
    _PROTECTED_SESSIONS = _sessions.PROTECTED_SESSIONS
    _JUNK_TITLE_RE = _sessions.JUNK_TITLE_RE
    _INTERNAL_SESSION_PREFIXES = _sessions.INTERNAL_SESSION_PREFIXES

    def __init__(
        self,
        *,
        state_dir: Path | None = None,
        workspace: Path | None = None,
        model_id: str | None = None,
        static_ui_dir: Path | None = None,
        auth: GatewayAuthPolicy | None = None,
        portable_core: bool = False,
    ) -> None:
        _bootstrap.bootstrap_runtime(
            self,
            state_dir=state_dir,
            workspace=workspace,
            model_id=model_id,
            static_ui_dir=static_ui_dir,
            auth=auth,
            portable_core=portable_core,
        )

    def build_app(self, *, serve_ui: bool = False, auth: GatewayAuthPolicy | None = None) -> web.Application:
        return _launcher.build_runtime_app(self, serve_ui=serve_ui, auth=auth)

    def close(self) -> None:
        mail_auth = self.__dict__.get("mail_steward_auth")
        if mail_auth is not None:
            try:
                mail_auth.close()
            except Exception:  # noqa: BLE001
                logger.debug("MailStewardNativeAuth close failed", exc_info=True)
        ledger = self.__dict__.get("delivery_ledger")
        if ledger is not None:
            try:
                ledger.close()
            except Exception:  # noqa: BLE001
                logger.debug("DeliveryLedger close failed", exc_info=True)
        module_status = self.__dict__.get("module_status")
        if module_status is not None:
            try:
                module_status.close()
            except Exception:  # noqa: BLE001
                logger.debug("GatewayModuleStatusAdapter close failed", exc_info=True)
        if not any(k in self.__dict__ for k in ("_scheduler_thread", "coordinator", "mcp", "sysmon", "browser_manager", "subagents")):
            if "_scheduler_stop" in self.__dict__:
                self.__dict__["_scheduler_stop"].set()
            for mgr in self.__dict__.get("_session_pty_managers", {}).values():
                mgr.close_all()
            return
        _cfg.close_runtime(self)

    def _lazy_state_dir(self) -> Path:
        if "state_dir" in self.__dict__:
            return self.__dict__["state_dir"]
        st = self.__dict__.get("store")
        dbp = getattr(st, "db_path", None) if st is not None else None
        if dbp and str(dbp) != ":memory:":
            sd = Path(str(dbp)).expanduser().resolve().parent
        else:
            env = os.environ.get("JAEGER_STATE_DIR", "").strip()
            sd = Path(env).expanduser().resolve() if env else Path(tempfile.mkdtemp(prefix="jaeger_lazy_rt_"))
        sd.mkdir(parents=True, exist_ok=True)
        self.__dict__["state_dir"] = sd
        return sd

    def __getattr__(self, name: str) -> Any:
        sd = self._lazy_state_dir()
        if name == "state_dir":
            return sd
        if name == "workspace":
            ws = Path(os.environ.get("JAEGER_WORKSPACE") or Path.cwd()).expanduser().resolve()
            self.__dict__["workspace"] = ws
            return ws
        if name in ("portable_core", "_elevated_mode"):
            self.__dict__[name] = False
            return False
        if name in ("_last_ui_approval_poll_at", "_last_proactive_chat_at", "_last_mc_chat_reply_at"):
            self.__dict__[name] = 0.0
            return 0.0
        if name == "_started_at":
            self.__dict__[name] = time.time()
            return self.__dict__[name]
        if name == "static_ui_dir":
            self.__dict__[name] = None
            return None
        if name == "_safe_read_roots":
            self.__dict__[name] = ()
            return ()
        if name == "_drain_state":
            self.__dict__[name] = {"draining": False, "requested_by": "", "reason": "", "requested_at": 0.0, "message_id": "", "ready_ack": False, "ack_note": ""}
            return self.__dict__[name]
        if name in ("_task_model_cache", "_turn_diffs", "_session_modes", "_session_tool_registries", "_session_pty_managers",
                    "_approval_waiters", "_approval_proposals", "_active_board_items", "_verbatim_anchors", "_subagent_meta"):
            self.__dict__[name] = {}
            return self.__dict__[name]
        if name in ("_session_tool_registries_lock", "_approval_waiters_lock"):
            self.__dict__[name] = threading.Lock()
            return self.__dict__[name]
        if name == "_dispatch_chat_lock":
            self.__dict__[name] = threading.RLock()
            return self.__dict__[name]
        if name == "_scheduler_stop":
            self.__dict__[name] = threading.Event()
            return self.__dict__[name]
        if name == "business":
            from .runtime_modules.business_support import create_business_store

            with self.__dict__.setdefault("_business_lock", threading.Lock()):
                if name not in self.__dict__:
                    self.__dict__[name] = create_business_store(self)
                return self.__dict__[name]
        if name == "_autonomy_mode":
            val = _exec_mode.load_autonomy_mode(self)
            self.__dict__[name] = val
            return val
        if name == "reactive_wake":
            from .runtime_modules.reactive_wake_coordinator import ReactiveWakeCoordinator

            val = ReactiveWakeCoordinator(self)
            self.__dict__[name] = val
            return val
        from importlib import import_module
        specs: dict[str, tuple[str, str, Any]] = {
            "store": ("jaeger_gateway.store", "GatewayStore", lambda: ((sd / "modular_gateway.sqlite3",), {})),
            "hub": ("jaeger_gateway.stream", "SessionEventHub", lambda: ((), {"save_tool_receipt": self.store.save_tool_receipt})),
            "global_bus": ("jaeger_gateway.global_events", "GlobalEventBus", lambda: ((), {})),
            "events": ("jaeger_events", "EventBus", lambda: ((), {})),
            "estop_latch": ("jaeger_hardware", "EStopLatch", lambda: ((), {"state_path": sd / "droid/estop.lock", "receipt_log_path": sd / "droid/actuator_receipts.jsonl", "auto_arm": False})),
            "governor": ("jaeger_orchestration", "ResourceGovernor", lambda: ((), {"memory_cap_gb": 24.0, "idle_cooldown_s": 60.0, "estop_latch": self.estop_latch})),
            "routing": ("jaeger_models", "HybridRoutingStore", lambda: ((sd,), {})),
            "provider_config": ("jaeger_models", "ProviderConfigStore", lambda: ((sd,), {})),
            "model_ledger": ("jaeger_models", "ModelUsageLedger", lambda: ((sd / "model_telemetry.sqlite3",), {})),
            "remote_hosts": ("jaeger_tools", "RemoteHostRegistry", lambda: ((sd / "remote_hosts.json",), {})),
            "authorized_grants": ("jaeger_gateway.authorized_tasks", "AuthorizedGrantStore", lambda: ((sd,), {"default_workspace": self.workspace})),
            "authorized_tasks": ("jaeger_gateway.authorized_tasks", "AuthorizedTaskEngine", lambda: ((), {"grants": self.authorized_grants, "remote_hosts": self.remote_hosts, "workspace": self.workspace})),
            "board": ("jaeger_orchestration", "KanbanBoard", lambda: ((sd / "task_board.sqlite3",), {"legacy_db_path": sd / "board.sqlite3"})),
            "task_board": ("jaeger_orchestration", "TaskBoard", lambda: ((sd,), {})),
            "initiative": ("jaeger_cognition", "InitiativeEngine", lambda: ((sd,), {"goal_provider": self._list_autonomous_work_items, "enabled": False})),
            "sysmon": ("jaeger_orchestration", "SystemMonitor", lambda: ((), {"interval_s": 3.0, "history_size": 60})),
            "memory": ("jaeger_memory", "SqliteStateMemory", lambda: ((sd,), {})),
            "learning": ("jaeger_memory", "PersistentLearningStore", lambda: ((sd,), {})),
            "wiki": ("jaeger_memory", "LocalWikiStore", lambda: ((sd / "wiki",), {})),
            "world": ("jaeger_cognition", "WorldModelStore", lambda: ((sd,), {})),
            "identity": ("jaeger_cognition", "IdentityStore", lambda: ((sd,), {})),
            "modules": ("jaeger_gateway.modules", "ModuleToggleRegistry", lambda: ((sd,), {})),
            "reminders": ("jaeger_orchestration", "OneShotReminderStore", lambda: ((sd / "task_board.sqlite3",), {"legacy_db_path": sd / "board.sqlite3"})),
            "workflows": ("jaeger_orchestration", "WorkflowEngine", lambda: ((sd / "workflows.sqlite3",), {})),
            "dry_run": ("jaeger_orchestration", "DryRunSimulator", lambda: ((), {})),
            "cognition_graph": ("jaeger_cognition", "CognitiveGraphEngine", lambda: ((sd,), {})),
            "evidence": ("jaeger_tools", "RetainedEvidenceStore", lambda: ((sd / "evidence",), {})),
            "permission_rules": ("jaeger_gateway.permissions", "OwnerPermissionAllowlist", lambda: ((sd,), {})),
            "reliability": ("jaeger_reliability", "ReliabilityEngine", lambda: ((), {"repeat_threshold": 4, "tool_aliases": {"bash": "shell", "terminal": "shell", "run_shell": "shell"}})),
            "policy": ("jaeger_authority", "PolicyEngine", lambda: ((), {"read_allowed_roots": (), "rules": [], "global_stop_fn": lambda: bool(self.governor.snapshot().get("estop_active")), "embodiment_enabled": True})),
            "sandbox": ("jaeger_authority", "DisabledProcessSandbox", lambda: ((), {})),
            "tools": ("jaeger_tools", "ToolRegistry", lambda: ((), {"workspace": self.workspace, "policy": self.policy, "sandbox": self.sandbox, "autonomy_mode": self._autonomy_mode, "approval_handler": self._request_tool_approval})),
            "mcp": ("jaeger_mcp", "LiveMCPManager", lambda: (([],), {"image_dir": sd / "offload/mcp_images"})),
            "idle_restart": ("jaeger_gateway.idle_restart", "IdleRestartController", lambda: ((), {})),
            "delivery_ledger": ("jaeger_gateway.delivery_ledger", "DeliveryLedger", lambda: ((sd / "delivery_ledger.sqlite3",), {})),
            "worktree_pool": ("jaeger_tools.worktree_pool", "WorktreePool", lambda: ((), {"base_dir": sd / "worktree-pool"})),
            "backup_manager": ("jaeger_memory.backup", "SqliteBackupManager", lambda: ((sd,), {})),
            "assignments": ("jaeger_orchestration", "AssignmentRuntime", lambda: ((sd,), {})),
            "subagent_resume": ("jaeger_orchestration", "SubagentResumeController", lambda: ((self.assignments,), {})),
            "coordinator": ("jaeger_gateway.coordinator", "RunCoordinator", lambda: ((), {"store": self.store, "hub": self.hub, "executor": self._execute_turn, "idle_restart": self.idle_restart})),
            "soak": ("jaeger_gateway.soak", "SoakMonitor", lambda: ((sd,), {})),
            "nudges": ("jaeger_loop", "LearningNudgeTracker", lambda: ((), {})),
            "mail_steward": ("jaeger_gateway.mail_steward_service", "MailStewardAddonService", lambda: ((sd,), {"global_bus": self.global_bus})),
            "mail_steward_auth": ("jaeger_gateway.mail_steward_auth", "MailStewardNativeAuth", lambda: ((sd,), {"enabled": False, "service": self.mail_steward})),
        }
        if name == "model":
            val = self._build_active_model()
        elif name in specs:
            mod, cls_name, args_fn = specs[name]
            args, kwargs = args_fn()
            val = getattr(import_module(mod), cls_name)(*args, **kwargs)
        else:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute {name!r}")
        self.__dict__[name] = val
        return val

    # ── Core Turn, Model & Context Seams ──────────────────────────────────────

    def _execute_turn(
        self,
        session_id: str,
        prompt: str,
        generation: int,
        hub: SessionEventHub,
        images: list[str] | None = None,
    ) -> Mapping[str, Any]:
        return _turns.execute_turn(self, session_id, prompt, generation, hub, images)

    def _chat_goal(self, session_id: str, prompt: str, images: list[str] | None) -> dict[str, Any] | None:
        return _turns.chat_goal(self, session_id, prompt, images)

    def _turn_budget_profile(self) -> dict[str, int]:
        return _turns.turn_budget_profile(self)

    def _build_active_model(self, *, explicit_model_id: str | None = None, allow_fallback: bool = True) -> Any:
        return _turn_router.build_active_model(self, explicit_model_id=explicit_model_id, allow_fallback=allow_fallback)

    def _background_model(
        self, *, is_autonomous: bool = False, routing_snapshot: _turn_router.BackgroundRoute | None = None,
    ) -> Any:
        return _turn_router.background_model(self, is_autonomous=is_autonomous, routing_snapshot=routing_snapshot)

    def _resolve_turn_model(self, prompt: str) -> tuple[Any, str]:
        return _turn_router.resolve_turn_model(self, prompt)

    def _base_model(self) -> Any:
        return _turn_router.base_model(self)

    def _efficiency_report(self) -> dict[str, Any]:
        return _turn_router.efficiency_report(self)

    def _record_turn_telemetry(self, **kw: Any) -> None:
        _turn_router.record_turn_telemetry(self, **kw)

    def warm_primary_model(self, *, keep_alive: str = "15m") -> dict[str, Any]:
        return _turn_router.warm_primary_model(self, keep_alive=keep_alive)

    def _live_runtime_signature(self) -> dict[str, Any]:
        return _turn_ctx.live_runtime_signature(self)

    def _live_runtime_truth_block(self, workspace: Path | None = None) -> str:
        return _turn_ctx.live_runtime_truth_block(self, workspace)

    def _volatile_turn_tail(self, session_id: str, prompt: str) -> str:
        return _turn_ctx.volatile_turn_tail(self, session_id, prompt, share_owner_context=session_id == getattr(self.store, "dispatch_id", MAIN_CHAT_SESSION_ID))

    def _update_routing(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return _models_cat.update_routing(self, payload)

    def _cookbook_info(self, **kw: Any) -> dict[str, Any]:
        return _models_cat.cookbook_info(self, **kw)

    def _run_roundtable(self, **kw: Any) -> dict[str, Any]:
        return _models_cat.run_roundtable(self, **kw)

    def _model_telemetry_info(self, **kw: Any) -> dict[str, Any]:
        return _models_cat.model_telemetry_info(self, **kw)

    def _model_risk_cards(self, **kw: Any) -> dict[str, Any]:
        return _models_cat.model_risk_cards(self, **kw)

    def _run_model_eval(self, **kw: Any) -> dict[str, Any]:
        return _models_cat.run_model_eval(self, **kw)

    # ── Tooling, Approvals, Execution Modes, Health & Sessions ───────────────

    def _workspace_for_session(self, session_id: str) -> Path:
        return _tools.workspace_for_session(self, session_id)

    def _tools_for_workspace(self, workspace: Path) -> Any:
        return _tools.tools_for_workspace(self, workspace)

    def _register_platform_tools(self) -> None:
        _tools.register_platform_tools_on(self)

    def _has_live_ui(self) -> bool:
        return _approvals.has_live_ui(self)

    def _standing_grant_auto_approves(self, proposal: Any) -> bool:
        return _approvals.standing_grant_auto_approves(self, proposal)

    def _request_tool_approval(self, proposal: Any, verdict: Any) -> bool:
        return _approvals.request_tool_approval(self, proposal, verdict)

    def _load_autonomy_mode(self) -> Any:
        return _exec_mode.load_autonomy_mode(self)

    def _set_execution_mode(
        self,
        mode: str | None = None,
        *,
        elevated: bool | None = None,
        auto_review: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return _exec_mode.set_execution_mode(self, mode, elevated=elevated, auto_review=auto_review)

    def _set_elevated_mode(self, enabled: bool) -> dict[str, Any]:
        return _exec_mode.set_elevated_mode(self, enabled)

    @staticmethod
    def _restart_argv() -> list[str]:
        return _health.restart_argv()

    def _gateway_restart(self, **kw: Any) -> dict[str, Any]:
        return _health.gateway_restart(self, **kw)

    def _self_health(self, **kw: Any) -> dict[str, Any]:
        return _health.self_health(self, **kw)

    def _reset_session_context(self, session_id: str | None = None, *, reason: str = "owner_requested") -> dict[str, Any]:
        return _sessions.reset_session_context(self, session_id, reason=reason)

    @classmethod
    def _classify_session(cls, row: Mapping[str, Any]) -> tuple[str, str]:
        return _sessions.classify_session(row)

    @classmethod
    def _ui_section_for_session(cls, row: Mapping[str, Any]) -> str:
        return _sessions.ui_section_for_session(row)

    @classmethod
    def _is_focus_thread(cls, row: Mapping[str, Any]) -> bool:
        return _sessions.is_focus_thread(row)

    def _list_sessions_audit(self, **kw: Any) -> dict[str, Any]:
        return _sessions.list_sessions_audit(self, **kw)

    def _delete_sessions_safe(self, **kw: Any) -> dict[str, Any]:
        return _sessions.delete_sessions_safe(self, **kw)

    # ── Autonomy, Board, Subagents, Scheduler & Bot DMs ──────────────────────

    @staticmethod
    def _extract_turn_evidence(res: Mapping[str, Any], *, model_id: str = "") -> Any:
        return _assignments.extract_turn_evidence(res, model_id=model_id)

    def _build_subagent_loop(
        self, child_id: str, role: str, effective_profile: Any, *, is_autonomous: bool = False
    ) -> Any:
        return _subagent_loop.build_subagent_loop(
            self, child_id, role, effective_profile, is_autonomous=is_autonomous
        )

    def _dispatch_due_scheduled_job(self) -> None:
        _scheduler.dispatch_due_scheduled_job(self)

    def _verify_workspace_completion(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        return _scheduler.verify_rt_workspace_completion(self, spec)

    def _list_autonomous_work_items(self) -> list[dict[str, Any]]:
        return _autodream.list_autonomous_work_items(self)

    def _autonomous_goal_step(self, payload: dict[str, Any]) -> dict[str, Any]:
        return _autodream.autonomous_goal_step(self, payload)

    def build_decision_digest(self) -> dict[str, Any]:
        return _autonomy_http.build_decision_digest(self)

    def _autonomy_subagents_http(self, action: str, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return _autonomy_http.autonomy_subagents_http(self, action, body)

    def list_bots_status(self) -> dict[str, Any]:
        return _bot_dm.list_bots_status(self)

    def get_bot_messages(self, bot_id: str, *, limit: int = 80) -> dict[str, Any]:
        return _bot_dm.get_bot_messages(self, bot_id, limit=limit)

    def send_bot_dm(self, bot_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return _bot_dm.send_bot_dm(self, bot_id, payload)

    def _post_proactive_chat_briefing(self, headline: str, body: str, *, urgent: bool = False) -> bool:
        return _bot_dm.post_proactive_chat_briefing(self, headline, body, urgent=urgent)

    def _ensure_bot_dm_session(self, bot_id: str) -> str:
        return _bot_dm.ensure_bot_dm_session(self, bot_id)

    def _append_bot_dm_message(self, bot_id: str, role: str, body: str, **kw: Any) -> int | None:
        return _bot_dm.append_bot_dm_message(self, bot_id, role, body, **kw)

    async def _handle_channel_inbound(self, *args: Any, **kw: Any) -> None:
        await _channels.handle_channel_inbound(self, *args, **kw)

    def _on_mcp_oauth_token_ready(self, record: Any) -> None:
        _mcp.on_mcp_oauth_token_ready(self, record)

    # ── Platform Tool & Domain Bridge Delegators ─────────────────────────────
    def _agent_bus_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _channels.agent_bus_tool(self, args)
    def _apple_calendar_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.apple_calendar_tool(self, args)
    def _apple_home_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.apple_home_tool(self, args)
    def _apple_notes_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.apple_notes_tool(self, args)
    def _apple_reminders_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.apple_reminders_tool(self, args)
    def _audio_output_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.audio_output_tool(args)
    def _desk_light_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.desk_light_tool(self, args)
    def _owner_timeline_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _apple.owner_timeline_tool(self, args)
    def _assignment_status(self, **kw: Any) -> dict[str, Any]: return _assignments.assignment_status(self, **kw)
    def _coordinate_bots(self, **kw: Any) -> dict[str, Any]: return _assignments.coordinate_bots(self, **kw)
    def _is_specialist_free(self, bot_id: str) -> bool: return _assignments.is_specialist_free(self, bot_id)
    def _on_goal_status_changed(self, goal_id: str | None, status: str) -> dict[str, Any]: return _assignments.on_goal_status_changed(self, goal_id, status)
    def _task_board_add(self, **kw: Any) -> dict[str, Any]: return _board.task_board_add(self, **kw)
    def _task_board_list(self, **kw: Any) -> dict[str, Any]: return _board.task_board_list(self, **kw)
    def _task_board_update(self, **kw: Any) -> dict[str, Any]: return _board.task_board_update(self, **kw)
    def _delegate_task(self, **kw: Any) -> dict[str, Any]: return _subagents.delegate_task(self, **kw)
    def _delegate_status(self, **kw: Any) -> dict[str, Any]: return _subagents.delegate_status(self, **kw)
    def _message_subagent(self, **kw: Any) -> dict[str, Any]: return _subagents.message_subagent(self, **kw)
    def _dispatch_autonomous_work(self, **kw: Any) -> dict[str, Any]: return _subagents.dispatch_autonomous_work(self, **kw)
    def _propose_scheduled_job(self, **kw: Any) -> dict[str, Any]: return _scheduler.propose_scheduled_job(self, **kw)
    def _list_scheduled_jobs(self, **kw: Any) -> dict[str, Any]: return _scheduler.list_scheduled_jobs(self, **kw)
    def _manage_scheduled_job(self, **kw: Any) -> dict[str, Any]: return _scheduler.manage_scheduled_job(self, **kw)
    def _avatar_hud_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _avatar.avatar_hud_tool(self, args)
    def _avatar_packs_info(self) -> dict[str, Any]: return _avatar.avatar_packs_info(self)
    def _avatar_perform_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _avatar.avatar_perform_tool(self, args)
    def _express_avatar(self, **kw: Any) -> dict[str, Any]: return _avatar.express_avatar(self, **kw)
    def _draft_office_preset(self, args: Mapping[str, Any]) -> dict[str, Any]: return _characters.draft_office_preset(self, args)
    def _office_state(self) -> dict[str, Any]: return _characters.office_state(self)
    def _switch_character_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _characters.switch_character_tool(self, args)
    def _browser_gotchas_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.browser_gotchas_tool(self, args)
    def _cognition_graph_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.cognition_graph_tool(self, args)
    def _get_current_time_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.get_current_time_tool(self, args)
    def _import_external_agent_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.import_external_agent_tool(self, args)
    def _jaeger_build_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.jaeger_build_tool(self, args)
    def _quick_reminder_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.quick_reminder_tool(self, args)
    def _task_board_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _tools.task_board_tool(self, args)
    def _mcp_manage_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _mcp.mcp_manage_tool(self, args)
    def _open_in_browser_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _browser.open_in_browser_tool(self, args)
    def _remote_exec(self, **kw: Any) -> dict[str, Any]: return _browser.remote_exec(self, **kw)
    def _send_chat_media_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _browser.send_chat_media_tool(self, args)
    def _supervised_browser_tool(self, *args: Any, **kw: Any) -> Any: return _browser.supervised_browser_tool(self, *args, **kw)
    def _youtube_browse(self, action: str, **kw: Any) -> Any: return _browser.youtube_browse(self, action, **kw)
    def _inspect_video_frames(self, media: Path, scratch: Path, duration: float) -> dict[str, Any]: return _youtube.inspect_video_frames(self, media, scratch, duration)
    def _latest_playlist_video(self, args: Mapping[str, Any]) -> dict[str, Any]: return _youtube.latest_playlist_video_tool(self, args)
    def _watch_video(self, video_id: str, start: float, seconds: float, *, playlist: str = "") -> dict[str, Any]: return _youtube.watch_video(self, video_id, start, seconds, playlist=playlist)
    def _youtube_research_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _youtube.youtube_research_tool(self, args)
    def _droid_act(self, action: str, args: Mapping[str, Any]) -> dict[str, Any]: return _droid.droid_act(self, action, args)
    def _handle_minecraft_chat_message(self, sender: str, text: str) -> dict[str, Any]: return _droid.handle_minecraft_chat_message(self, sender, text)
    def _nexus_control_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _droid.nexus_control_tool(self, args)
    def _nexus_telemetry_tool(self, args: Mapping[str, Any]) -> dict[str, Any]: return _droid.nexus_telemetry_tool(self, args)
    def _live_vision_start(self, **kw: Any) -> dict[str, Any]: return _vision_cam.live_vision_start(self, **kw)
    def _live_vision_stop(self, **kw: Any) -> dict[str, Any]: return _vision_cam.live_vision_stop(self, **kw)
    def _look_at_droid(self, question: str) -> dict[str, Any]: return _vision_cam.look_at_droid(self, question)
    def _inspect_saved_image(self, *, path: str, prompt: str) -> dict[str, Any]: return _vision_inf.inspect_saved_image(self, path=path, prompt=prompt)
    def _call_ollama_vision(self, **kw: Any) -> tuple[str, str]: return _vision_inf.call_ollama_vision(self, **kw)
    def _identify_room_people(self, **kw: Any) -> dict[str, Any]: return _people.identify_room_people(self, **kw)
    def _remember_person(self, **kw: Any) -> dict[str, Any]: return _people.remember_person(self, **kw)
    def _save_operator_calibration(self, payload: Mapping[str, Any]) -> dict[str, Any]: return _people.save_operator_calibration(self, payload)
    def _watch_along_recall(self, question: str, *, top_k: int = 8) -> dict[str, Any]: return _people.watch_along_recall(self, question, top_k=top_k)
    def _forget_memory_fact(self, *, key: str, subject: str = "user") -> dict[str, Any]: return _memory.forget_memory_fact(self, key=key, subject=subject)
    def _list_memory_facts(self, **kw: Any) -> dict[str, Any]: return _memory.list_memory_facts(self, **kw)
    def _sync_memory_md(self) -> dict[str, Any]: return _memory.sync_memory_md(self)
    def _discover_skills(self) -> list[dict[str, Any]]: return _memory.discover_skills(self)
    def _load_unified_skill(self, *, name: str) -> str: return _memory.load_unified_skill(self, name=name)
    def _save_auto_skill(self, name: str, markdown: str) -> Any: return _memory.save_auto_skill(self, name, markdown)
    def _search_unified_skills(self, *, query: str, limit: int = 5) -> dict[str, Any]: return _memory.search_unified_skills(self, query=query, limit=limit)
    def _discover_work_plans(self, ctx: Mapping[str, Any]) -> None: _predictive.discover_work_plans(self, ctx)
    def _owner_plan_forecast(self) -> dict[str, Any]: return _predictive.owner_plan_forecast(self)
    def _propose_work_plan(self, args: Mapping[str, Any]) -> dict[str, Any]: return _predictive.propose_work_plan(self, args)
    def _record_soak_sample(self, *, min_interval_s: float = 0.0) -> bool: return _soak.record_soak_sample(self, min_interval_s=min_interval_s)
    def _run_deep_research(self, **kw: Any) -> dict[str, Any]: return _artifacts.run_deep_research(self, **kw)
    def resolve_artifact_file(self, raw_path: str) -> Path | None: return _artifacts.resolve_artifact_file(self, raw_path)
    def list_artifacts(self, *, category: str = "", limit: int = 120) -> dict[str, Any]: return _artifacts.list_artifacts(self, category=category, limit=limit)


async def serve_modular_gateway(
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
    """Boot the standalone modular Gateway API + WebApp listeners."""
    await _launcher.run_serve_modular_gateway(
        host=host,
        port=port,
        webui_host=webui_host,
        webui_port=webui_port,
        state_dir=state_dir,
        workspace=workspace,
        static_ui_dir=static_ui_dir,
        ui_on_gateway=ui_on_gateway,
        portable_core=portable_core,
    )


__all__ = ["ModularGatewayRuntime", "serve_modular_gateway"]
