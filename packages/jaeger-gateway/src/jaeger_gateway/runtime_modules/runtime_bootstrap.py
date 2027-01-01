"""ModularGatewayRuntime __init__ wiring decomposed into clean initialization stages."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from jaeger_acp import AcpAgentBridge
from jaeger_authority import (
    DisabledProcessSandbox,
    MacOsSeatbeltSandbox,
    PermissionRules,
    PolicyEngine,
    UnconfinedSandbox,
)
from jaeger_checkpoints import CheckpointManager, ShadowCheckpointStore
from jaeger_cognition import (
    AutoDreamEngine,
    CognitiveGraphEngine,
    CognitiveLifeLoop,
    GoalDossierStore,
    IdentityStore,
    InitiativeEngine,
    PostTaskReflector,
    WorldModelStore,
)
from jaeger_contracts import AutonomyMode
from jaeger_events import EventBus
from jaeger_loop import AgentMode, LearningNudgeTracker, TurnMailbox
from jaeger_mcp import (
    LiveMCPManager,
    MCPOAuthFlowManager,
    MCPOAuthTokenStore,
    load_mcp_server_configs,
)
from jaeger_memory import LocalWikiStore, PersistentLearningStore, SqliteStateMemory
from jaeger_models import (
    ConversationCacheMarkStore,
    HybridRoutingStore,
    ModelUsageLedger,
    PreflightGate,
    ProviderConfigStore,
    SharedProviderRestRegistry,
    load_secrets_into_env,
)
from jaeger_orchestration import (
    AssignmentRuntime,
    BotExchangeStore,
    BotRoster,
    CheckBackStore,
    DryRunSimulator,
    DurableMailbox,
    FollowUpStore,
    KanbanBoard,
    OneShotReminderStore,
    ResourceGovernor,
    RoutineStore,
    SubagentOrchestrator,
    SubagentResumeController,
    SystemMonitor,
    TaskBoard,
    TaskBoardDispatcher,
    WorkflowEngine,
)
from jaeger_reliability import ReliabilityEngine
from jaeger_skills import ensure_starter_skills
from jaeger_tools import (
    BrowserRunJudge,
    PtySessionManager,
    RemoteHostRegistry,
    RetainedEvidenceStore,
    SiteGotchasStore,
    SSHBackend,
    ToolRegistry,
    register_builtin_tools,
)

from ..auth import GatewayAuthPolicy
from ..authorized_tasks import AuthorizedGrantStore, AuthorizedTaskEngine
from ..browser_manager import BrowserWorkerManager
from ..coordinator import RunCoordinator
from ..global_events import GlobalEventBus
from ..live_pages import LivePageStore
from ..modules import ModuleToggleRegistry
from ..permissions import OwnerPermissionAllowlist
from ..soak import SoakMonitor
from ..store import GatewayStore
from ..stream import SessionEventHub
from ..tool_workspace import ToolWorkspace
from .approval_policy import (
    AutoReviewAuditStore,
    GatewayApprovalInspector,
    UndoReceiptStore,
)
from .assignment_coordinator import (
    check_back_and_assignments_tick,
    list_dispatchable_specialists,
    on_assignment_parent_wake,
    resolve_dispatch_bot_id,
)
from .autodream_coordinator import autonomous_goal_step, autonomous_maintenance_step
from .avatar_expression_bridge import on_cognition_state_change
from .awareness_onboarding_service import cognition_heartbeat
from .board_worker_coordinator import (
    can_dispatch_board_work,
    is_board_item_active,
    preferred_bot_for_board_item,
    reconcile_board_results,
    run_board_item_worker,
)
from .companion_activity import companion_tick, idle_game_tick
from .droid_embodiment_bridge import (
    autonomous_minecraft_step,
    poll_minecraft_chat_tick,
)
from .execution_mode_service import load_auto_review_config, load_autonomy_mode
from .grokbot_team_service import routines_and_follow_ups_tick
from .instance_lock import resolve_effective_state_dir
from .mcp_registry_service import is_mcp_globally_enabled
from .memory_wiki_service import (
    evolve_auto_skill,
    read_auto_skill,
    save_auto_skill,
    save_reflected_skill,
    sync_memory_md,
    synthesize_procedural_skill,
)
from .model_residency import register_default_residency_backends
from .proactive_agenda import autonomous_agenda_step
from .runtime_config_helpers import (
    _env_truthy,
    installed_app_version,
    installed_git_commit,
    probe_app_version,
    probe_git_commit,
    runtime_source_root,
)
from .runtime_embodiment_bootstrap import init_embodiment_and_vision
from .settings_extended_domains import load_startup_settings
from .subsystem_supervisor import build_runtime_subsystem_supervisor
from .system_soak_service import (
    on_system_pressure,
    on_system_sample,
    record_soak_sample,
)

# Injection seam: embedders and tests may override the default for registering the
# network residency backends (Ollama / oMLX). ``None`` follows the environment flag.
_network_engines_default: bool | None = None


def set_network_engines_default(enabled: bool | None) -> None:
    """Override (or reset, with ``None``) the default for network residency backends."""
    global _network_engines_default
    _network_engines_default = enabled


def _resolve_network_engines(include_network_engines: bool | None) -> bool:
    if include_network_engines is not None:
        return include_network_engines
    if _network_engines_default is not None:
        return _network_engines_default
    return _env_truthy("JAEGER_ENABLE_RESIDENCY_BACKENDS", True)


def _init_core_stores(
    rt: Any,
    *,
    state_dir: Path | None,
    workspace: Path | None,
    portable_core: bool,
    include_network_engines: bool | None = None,
) -> None:
    rt.portable_core = portable_core
    rt.state_dir = resolve_effective_state_dir(state_dir, portable_core=portable_core)
    rt.state_dir.mkdir(parents=True, exist_ok=True)
    from jaeger_reliability.storage_guard import rescue_corrupt_json_files

    from .config_hot_reload import ConfigHotReloader
    from .process_watchdog import StartupWatchdog

    rt.process_watchdog = StartupWatchdog(state_dir=rt.state_dir)
    rt.process_watchdog.reap_stale_orphans()
    rescued_json = rescue_corrupt_json_files(rt.state_dir)
    if rescued_json:
        logger.warning("Quarantined %d corrupt state JSON file(s) at boot: %s", len(rescued_json), rescued_json)
    rt.process_watchdog.mark("state_dir_verified")
    load_secrets_into_env(rt.state_dir)
    rt.provider_config = ProviderConfigStore(rt.state_dir)
    rt.provider_rests = SharedProviderRestRegistry()
    from ..plan_access import PlanAccess
    from ..xai_access import XaiAccess
    rt.plan_access = PlanAccess(rt.state_dir)
    rt.xai_access = XaiAccess(rt.state_dir, manager=rt.plan_access.manager)
    rt.routing = HybridRoutingStore(rt.state_dir)
    rt.model_ledger = ModelUsageLedger(rt.state_dir / "model_telemetry.sqlite3")
    rt.preflight_gate = PreflightGate(
        rests=rt.provider_rests,
        ledger=rt.model_ledger,
        config_provider=rt.routing.load,
    )
    try:
        ensure_starter_skills(rt.state_dir / "skills")
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    rt.live_pages = LivePageStore(rt.state_dir)
    rt._runtime_source_root = runtime_source_root()
    if portable_core:
        default_workspace = rt.state_dir / "workspace"
    else:
        cwd_resolved = Path.cwd().resolve()
        src_resolved = rt._runtime_source_root.resolve() if rt._runtime_source_root else None
        if src_resolved is not None and (cwd_resolved == src_resolved or cwd_resolved.is_relative_to(src_resolved)):
            default_workspace = Path.home() / "Jaeger Workspace"
        else:
            default_workspace = cwd_resolved
    rt.workspace = (
        Path(workspace).expanduser().resolve()
        if workspace is not None
        else Path(os.environ.get("JAEGER_WORKSPACE") or default_workspace).expanduser().resolve()
    )
    if rt.workspace == default_workspace.resolve() and (portable_core or default_workspace == (Path.home() / "Jaeger Workspace")):
        rt.workspace.mkdir(parents=True, exist_ok=True)

    rt.tool_workspace = ToolWorkspace(rt.workspace)
    rt._started_at = time.time()
    rt._boot_git_commit = (
        probe_git_commit(rt._runtime_source_root) if rt._runtime_source_root else None
    ) or installed_git_commit()
    rt._boot_app_version = (
        probe_app_version(rt._runtime_source_root) if rt._runtime_source_root else None
    ) or installed_app_version()
    rt.events = EventBus()
    rt.global_bus = GlobalEventBus()
    _bridged_loop_events = frozenset({
        "context.compacted",
        "tools.promoted",
        "turn.strategy_shift",
        "turn.convergence_forced",
        "turn.loop_halted",
        "turn.budget_exhausted",
        "subagent.spawned",
        "subagent.completed",
        "subagent.failed",
        "subagent.cancelled",
        "subagent.message",
    })

    def _bridge_to_global_bus(ev: Any) -> None:
        ev_type = str(getattr(ev, "event_type", "") or "")
        if ev_type not in _bridged_loop_events:
            return
        target_type = ev_type if ev_type.startswith("subagent.") else f"loop.{ev_type}"
        payload = dict(getattr(ev, "payload", None) or {})
        sid = str(getattr(ev, "session_id", "") or "")
        if sid and "session_id" not in payload:
            payload["session_id"] = sid
        rt.global_bus.publish(target_type, payload)

    rt.events.subscribe("*", _bridge_to_global_bus, name="gateway_global_bus_bridge")
    rt._last_mc_chat_reply_at = 0.0
    rt.memory = SqliteStateMemory(rt.state_dir)
    rt.learning = PersistentLearningStore(rt.state_dir)
    rt.wiki = LocalWikiStore(rt.state_dir / "wiki")
    rt.evidence = RetainedEvidenceStore(rt.state_dir / "evidence")
    rt.site_gotchas = SiteGotchasStore(rt.state_dir / "browser_gotchas.json")
    rt.browser_judge = BrowserRunJudge(gotchas_store=rt.site_gotchas)
    rt.board = KanbanBoard(rt.state_dir / "task_board.sqlite3", legacy_db_path=rt.state_dir / "board.sqlite3")
    rt.reminders = OneShotReminderStore(rt.state_dir / "task_board.sqlite3", legacy_db_path=rt.state_dir / "board.sqlite3")
    rt._agent_mode = AgentMode.AGENT
    rt.workflows = WorkflowEngine(rt.state_dir / "workflows.sqlite3")
    rt.dry_run = DryRunSimulator()
    droid_state_dir = rt.state_dir / "droid"
    try:
        from jaeger_hardware import (
            ChassisProfile,
            DeviceRegistry,
            EStopLatch,
            SafetySupervisorDaemon,
        )
    except ImportError:
        ChassisProfile = DeviceRegistry = EStopLatch = SafetySupervisorDaemon = None  # type: ignore[assignment]
    if EStopLatch is not None:
        rt.estop_latch = EStopLatch(
            state_path=droid_state_dir / "estop.lock",
            receipt_log_path=droid_state_dir / "actuator_receipts.jsonl",
            auto_arm=False,
        )
    else:
        rt.estop_latch = None
    rt.governor = ResourceGovernor(
        memory_cap_gb=24.0,
        idle_cooldown_s=60.0,
        estop_latch=rt.estop_latch,
    )
    register_default_residency_backends(
        rt.governor,
        include_network_engines=_resolve_network_engines(include_network_engines),
    )
    chassis_cfg_path = droid_state_dir / "chassis.yaml"
    if ChassisProfile is not None and DeviceRegistry is not None and SafetySupervisorDaemon is not None and rt.estop_latch is not None:
        rt.chassis_profile = ChassisProfile.load(chassis_cfg_path) if chassis_cfg_path.is_file() else ChassisProfile()
        rt.device_registry = DeviceRegistry(profile=rt.chassis_profile, boot_id=rt.estop_latch.boot_id)
        rt.safety_supervisor = SafetySupervisorDaemon(estop_latch=rt.estop_latch, watchdog_timeout_s=0.25)
    else:
        rt.chassis_profile = None
        rt.device_registry = None
        rt.safety_supervisor = None
    rt.sysmon = SystemMonitor(
        interval_s=3.0,
        history_size=60,
        on_pressure=lambda snap: on_system_pressure(rt, snap),
        on_sample=lambda snap: on_system_sample(rt, snap),
    )
    rt.world = WorldModelStore(rt.state_dir)
    rt.identity = IdentityStore(rt.state_dir, learning_store=getattr(rt, "learning", None))
    rt.modules = ModuleToggleRegistry(rt.state_dir)
    rt.config_reloader = ConfigHotReloader(state_dir=rt.state_dir)
    rt.config_reloader.on_change("model_routing.json", lambda _fn, _data: rt.routing.load())
    rt.config_reloader.on_change("modules.json", lambda _fn, _data: rt.modules.snapshot())
    from jaeger_orchestration.delivery_circuit_breaker import DeliveryCircuitBreaker

    rt.delivery_circuit_breaker = DeliveryCircuitBreaker(
        state_path=rt.state_dir / "delivery_circuit_state.json",
    )
    if _env_truthy("JAEGER_MODULE_STATUS_ENABLED", default=False):
        from .module_status_adapter import init_module_status_adapter
        init_module_status_adapter(rt)
    else:
        rt.module_status = None
        toolsets_mod = sys.modules.get("jaeger_loop.toolsets")
        if toolsets_mod is not None and callable(getattr(toolsets_mod, "set_default_status_filter", None)):
            toolsets_mod.set_default_status_filter(None)


def _init_autonomy_and_orchestration(rt: Any, *, portable_core: bool) -> None:
    rt.cognition = CognitiveLifeLoop(
        world=rt.world,
        governor=rt.governor,
        tick_interval_s=15.0,
        on_state_change=lambda st: on_cognition_state_change(rt, st),
    )
    if rt.minecraft is not None:
        rt.governor.register_idle_preempt_hook(lambda reason: rt.minecraft.pause(reason=reason))
        rt.cognition.register_idle_life_handler("minecraft", lambda ctx: idle_game_tick(rt, ctx))
    rt.store = GatewayStore(rt.state_dir / "modular_gateway.sqlite3")
    rt.store.awake.on_change = rt.cognition.signal_wake
    try:
        rt.store.prune_abandoned_sessions()
        rt.store.auto_archive_sessions()
    except Exception:
        logger.debug("Session startup housekeeping skipped", exc_info=True)
    rt._drain_state = {
        "draining": False, "requested_by": "", "reason": "",
        "requested_at": 0.0, "message_id": "", "ready_ack": False, "ack_note": "",
    }
    rt.cognition_graph = (
        getattr(getattr(rt.identity, "owner_model", None), "_graph", None)
        or CognitiveGraphEngine(rt.state_dir)
    )
    rt.reflector = PostTaskReflector(
        learning_store=rt.learning,
        world_model=rt.world,
        cognition_graph=rt.cognition_graph,
        skill_saver=lambda name, md: save_reflected_skill(rt, name, md),
        skill_evolver=lambda name, md: evolve_auto_skill(rt, name, md),
        skill_reader=lambda name: read_auto_skill(rt, name),
        skill_synthesizer=synthesize_procedural_skill,
        allow_generic_template_skills=False,
        memory_sync=lambda: sync_memory_md(rt),
        event_publisher=rt.global_bus.publish,
        is_estop=lambda: bool(rt.governor.snapshot().get("estop_active")),
    )
    from jaeger_skills.skill_sandbox_probe import sandbox_probe_skill

    rt.autodream = AutoDreamEngine(
        rt.state_dir,
        learning_store=rt.learning,
        cognition_graph=rt.cognition_graph,
        world_model=rt.world,
        skill_saver=lambda name, md: save_auto_skill(rt, name, md),
        skill_probe_fn=sandbox_probe_skill,
        board_card_creator=lambda *args, **kwargs: rt.board.create_card(*args, **kwargs),
    )
    rt._last_proactive_chat_at = 0.0
    rt.initiative = InitiativeEngine(
        rt.state_dir,
        goal_provider=rt._list_autonomous_work_items,
        goal_executor=lambda pl: autonomous_goal_step(rt, pl),
        agenda_executor=lambda pl: autonomous_agenda_step(rt, pl),
        minecraft_executor=(lambda pl: autonomous_minecraft_step(rt, pl)) if rt.minecraft is not None else None,
        maintenance_executor=lambda pl: autonomous_maintenance_step(rt, pl),
        enabled=not portable_core,
        cooldown_s=60.0,
        max_actions_per_hour=24,
        maintenance_interval_s=7200.0,
        auto_goal_mode="proactive",
        auto_goal_cooldown_s=300.0,
        max_active_goals=12,
    )
    rt.cognition.register_proactive_handler("scheduler_heartbeat", lambda ctx: cognition_heartbeat(rt, ctx))
    rt.cognition.register_proactive_handler("minecraft_chat_bridge", lambda ctx: poll_minecraft_chat_tick(rt, ctx))
    rt.cognition.register_proactive_handler("companion", lambda ctx: companion_tick(rt, ctx))
    rt.hub = SessionEventHub(save_tool_receipt=rt.store.save_tool_receipt)
    rt.reliability = ReliabilityEngine(
        repeat_threshold=4,
        tool_aliases={"bash": "shell", "terminal": "shell", "run_shell": "shell"},
    )
    rt.browser_manager = BrowserWorkerManager(rt.state_dir, workspace=rt.workspace)
    rt.youtube_browser_manager = BrowserWorkerManager(rt.state_dir, supervised=False)
    rt._browser_session = None
    rt._supervised_browser_instance = None
    rt._verbatim_anchors = {}
    rt._task_model_cache = {}
    rt.remote_hosts = RemoteHostRegistry(rt.state_dir / "remote_hosts.json")
    rt.ssh_backend = SSHBackend(rt.remote_hosts)
    rt.authorized_grants = AuthorizedGrantStore(rt.state_dir, default_workspace=rt.workspace)
    rt.authorized_tasks = AuthorizedTaskEngine(
        grants=rt.authorized_grants,
        remote_hosts=rt.remote_hosts,
        workspace=rt.workspace,
    )
    rt.nudges = LearningNudgeTracker()
    rt.dossiers = GoalDossierStore(rt.state_dir)
    rt.mailbox = DurableMailbox(rt.state_dir)
    # The desktop already presents Jaeger through the owner's identity. Only
    # add specialists by choice. Headless deployments retain their starter team.
    rt.bot_roster = BotRoster(rt.state_dir, seed_specialists=rt.static_ui_dir is None)
    rt.routines = RoutineStore(rt.state_dir)
    rt.follow_ups = FollowUpStore(rt.state_dir)
    rt.bot_exchanges = BotExchangeStore(rt.state_dir)
    rt.acp_bridge = AcpAgentBridge(
        workspace=rt.workspace,
        rests=rt.provider_rests,
        worktree_dir=(rt.state_dir / "acp-worktrees") if portable_core else None,
    )
    rt.undo_receipts = UndoReceiptStore()
    rt.assignments = AssignmentRuntime(
        rt.state_dir,
        max_depth=2,
        max_continuations=4,
        on_wake=lambda parent, items: on_assignment_parent_wake(rt, parent, items),
    )
    rt.subagent_resume = SubagentResumeController(rt.assignments)
    rt._last_boot_auto_resume = rt.subagent_resume.run_post_restart_auto_resume()
    rt.task_board = TaskBoard(rt.state_dir)
    from .lead_continuation import wire_workstream_c_runtime
    wire_workstream_c_runtime(rt)
    rt.check_backs = CheckBackStore(rt.state_dir)
    rt._active_board_items = {}
    rt._dispatch_chat_lock = threading.RLock()
    rt.subagents = SubagentOrchestrator(
        loop_factory=rt._build_subagent_loop,
        events=rt.events,
        mailbox=rt.mailbox,
        mailbox_factory=TurnMailbox,
        on_retire=lambda aid: rt._subagent_meta.pop(aid, None),
        max_depth=2,
        max_workers=4,
    )
    rt._subagent_meta = {}
    from .reactive_wake_coordinator import ReactiveWakeCoordinator

    rt.reactive_wake = ReactiveWakeCoordinator(rt)
    rt.board_dispatcher = TaskBoardDispatcher(
        board=rt.task_board,
        list_bots=lambda: [b.bot_id for b in list_dispatchable_specialists(rt)],
        is_bot_free=rt._is_specialist_free,
        is_item_active=lambda item_id: is_board_item_active(rt, item_id),
        start_item=lambda item, bot_id, wake_note="": run_board_item_worker(rt, item, bot_id, wake_note),
        can_dispatch=lambda: can_dispatch_board_work(rt),
        preferred_bot=lambda item: preferred_bot_for_board_item(rt, item),
        resolve_bot=lambda raw_bot: resolve_dispatch_bot_id(rt, raw_bot),
        max_concurrent=2,
        lease_grace_s=25.0,
        poll_interval_s=8.0,
    )
    reconcile_board_results(rt)
    rt.cognition.register_proactive_handler("check_back_and_assignments", lambda ctx: check_back_and_assignments_tick(rt, ctx))
    rt.cognition.register_proactive_handler("routines_and_follow_ups", lambda ctx: routines_and_follow_ups_tick(rt, ctx))


def _init_tools_models_and_coordinator(
    rt: Any, *, model_id: str | None, static_ui_dir: Path | None, auth: GatewayAuthPolicy | None, portable_core: bool
) -> None:
    src_root = getattr(rt, "_runtime_source_root", None)
    jaeger_cache_root = Path(os.environ.get("JAEGER_CACHE_DIR", "").strip() or (Path.home() / ".cache" / "jaeger")).expanduser()
    agent_ws_cache = jaeger_cache_root / "agent-workspaces"
    worktrees_cache = jaeger_cache_root / "worktrees"
    safe_read_roots = (
        rt.state_dir / "uploads",
        rt.state_dir / "offload",
        rt.state_dir / "reports",
        rt.state_dir / "venv",
        rt.state_dir / "MEMORY.md",
        rt.state_dir / "USER.md",
        rt.state_dir / "logs" / "tool_results",
        *((agent_ws_cache, worktrees_cache) if not portable_core else ()),
        *((src_root,) if isinstance(src_root, Path) and not portable_core else ()),
    )
    rt._safe_read_roots = safe_read_roots
    glob_rules = PermissionRules.load_from_files(
        rt.state_dir / "permission_rules_glob.json",
        rt.workspace / ".jaeger" / "permissions.json",
    )
    from jaeger_authority import default_evasion_suite

    rt.permission_rules = OwnerPermissionAllowlist(rt.state_dir)
    rt.policy = PolicyEngine(
        read_allowed_roots=safe_read_roots,
        rules=glob_rules,
        extra_inspectors=(GatewayApprovalInspector(rt.permission_rules, glob_rules),),
        detector_suite=default_evasion_suite(self_repo_root=src_root if isinstance(src_root, Path) else None),
        global_stop_fn=lambda: bool(rt.governor.snapshot().get("estop_active")),
        embodiment_enabled=True,
    )
    rt.shadow_checkpoints = ShadowCheckpointStore(rt.state_dir / "shadow_checkpoints")
    rt.checkpoint_manager = CheckpointManager(store_root=rt.state_dir / "checkpoints")
    rt._turn_diffs = {}
    rt._session_modes = {}
    rt._autonomy_mode = load_autonomy_mode(rt)
    rt._auto_review_config = load_auto_review_config(rt)
    rt.auto_review_audit = AutoReviewAuditStore()
    if portable_core and rt._autonomy_mode == AutonomyMode.FULL_ACCESS:
        rt._autonomy_mode = AutonomyMode.WORKSPACE_SANDBOX
    rt._elevated_mode = (not portable_core) and (rt._autonomy_mode == AutonomyMode.FULL_ACCESS)
    if portable_core:
        rt.sandbox = DisabledProcessSandbox()
    elif rt._elevated_mode or sys.platform != "darwin":
        rt.sandbox = UnconfinedSandbox()
    else:
        rt.sandbox = MacOsSeatbeltSandbox()
    rt.pty = None if portable_core else PtySessionManager(rt.workspace, sandbox=rt.sandbox)
    rt._approval_waiters_lock = threading.Lock()
    rt._approval_waiters = {}
    rt._approval_proposals = {}
    rt._last_ui_approval_poll_at = 0.0
    rt.tools = ToolRegistry(
        workspace=rt.workspace,
        policy=rt.policy,
        sandbox=rt.sandbox,
        autonomy_mode=rt._autonomy_mode,
        approval_handler=rt._request_tool_approval,
    )
    rt._session_tool_registries = {}
    rt._session_pty_managers = {}
    rt._session_tool_registries_lock = threading.Lock()
    register_builtin_tools(
        rt.tools,
        workspace=rt.workspace,
        memory=rt.memory,
        workflows=rt.workflows,
        extra_read_roots=safe_read_roots,
        include_macos=not portable_core,
        include_process_tools=not portable_core,
        allow_network=rt._elevated_mode,
        shell_timeout_s=120.0 if rt._elevated_mode else 45.0,
    )
    rt.worldview = None
    if os.environ.get("JAEGER_WORLDVIEW_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"):
        try:
            from jaeger_worldview import WorldviewService

            rt.worldview = WorldviewService(
                enabled=True,
                estop_checker=lambda: bool(rt.governor.snapshot().get("estop_active")),
            )
        except ImportError:
            logger.debug("Optional jaeger-worldview extension not installed; skipping initialization")
    rt._register_platform_tools()

    rt.cache_health = ConversationCacheMarkStore()
    rt._mcp_config_path = rt.state_dir / "mcp_servers.json"
    rt.mcp_oauth = MCPOAuthFlowManager(
        MCPOAuthTokenStore(rt.state_dir / "mcp_oauth_tokens.json"),
        on_token_ready=lambda rec: rt._on_mcp_oauth_token_ready(rec),
    )
    mcp_configs = (
        load_mcp_server_configs(rt._mcp_config_path)
        if is_mcp_globally_enabled(rt.state_dir)
        else []
    )
    rt.mcp = LiveMCPManager(
        mcp_configs,
        image_dir=rt.state_dir / "offload" / "mcp_images",
        oauth_manager=rt.mcp_oauth,
        schema_cache_path=rt.state_dir / "mcp_schema_cache.json",
    )
    rt.model = rt._build_active_model(explicit_model_id=model_id)
    rt.static_ui_dir = static_ui_dir
    if auth is not None:
        rt.auth = auth
    else:
        gw_token = (os.environ.get("JAEGER_GATEWAY_TOKEN") or "").strip()
        default_tokens = {gw_token: "owner:token"} if gw_token else {}
        startup_cfg = load_startup_settings(rt.state_dir)
        allow_lan = not portable_core and _env_truthy(
            "JAEGER_ALLOW_LAN_ACCESS",
            bool(startup_cfg.get("lan_read_only", False)),
        )
        rt.auth = GatewayAuthPolicy(
            tokens=default_tokens,
            allow_loopback_unauthenticated=True,
            allow_private_network_unauthenticated=allow_lan,
        )
    from .worker_reviews import stop_children
    rt.coordinator = RunCoordinator(
        store=rt.store,
        hub=rt.hub,
        executor=rt._execute_turn,
        worker_count=rt.subagents.active_count,
        on_stop=lambda sid, rid: stop_children(rt, sid, rid),
        idle_restart=rt.idle_restart,
    )
    rt.soak = SoakMonitor(rt.state_dir)
    rt.store.reconcile_claimed_jobs(completion_checker=rt._verify_workspace_completion)
    if not portable_core:
        from .self_repair_service import deliver_pending_repair_receipts

        deliver_pending_repair_receipts(rt)
    record_soak_sample(rt, min_interval_s=0.0)
    rt._scheduler_stop = threading.Event()
    rt._scheduler_thread = None
    rt.subsystem_supervisor = build_runtime_subsystem_supervisor(rt, portable_core=portable_core)
    if getattr(rt, "process_watchdog", None) is not None:
        rt.process_watchdog.mark_ready()
    from .restart_resume_service import schedule_post_restart_resumes

    rt._last_boot_chat_resume = schedule_post_restart_resumes(rt)
    rt.reactive_wake.restore_reviews()


def bootstrap_runtime(
    rt: Any,
    *,
    state_dir: Path | None = None,
    workspace: Path | None = None,
    model_id: str | None = None,
    static_ui_dir: Path | None = None,
    auth: GatewayAuthPolicy | None = None,
    portable_core: bool = False,
    include_network_engines: bool | None = None,
) -> None:
    """Build the gateway runtime.

    ``include_network_engines`` controls registration of the network residency backends
    (Ollama / oMLX). ``None`` follows ``JAEGER_ENABLE_RESIDENCY_BACKENDS`` (default on);
    callers and tests can pass ``False`` to keep bootstrap off the network.
    """
    effective_sd = resolve_effective_state_dir(state_dir)
    effective_portable = portable_core or _env_truthy(
        "JAEGER_PORTABLE_CORE",
        bool(load_startup_settings(effective_sd).get("portable_core", False)),
    )
    _init_core_stores(
        rt,
        state_dir=state_dir,
        workspace=workspace,
        portable_core=effective_portable,
        include_network_engines=include_network_engines,
    )
    rt.static_ui_dir = static_ui_dir
    init_embodiment_and_vision(rt, portable_core=effective_portable)
    _init_autonomy_and_orchestration(rt, portable_core=effective_portable)
    _init_tools_models_and_coordinator(
        rt, model_id=model_id, static_ui_dir=rt.static_ui_dir, auth=auth, portable_core=effective_portable
    )
    from .live_work_wiring import install_live_work
    install_live_work(rt)
