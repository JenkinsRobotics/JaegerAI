"""Isolated subagent AgentLoop factory inheriting PolicyEngine, E-Stop, and mailbox."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
import json
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from jaeger_authority import MacOsSeatbeltSandbox
from jaeger_cognition import compile_project_context_block
from jaeger_contracts import AutonomyMode, SandboxProfile, ToolResult
from jaeger_loop import AgentLoop
from jaeger_memory import SpecialistMemoryStore
from jaeger_loop.toolsets import DomainToolsetRouter, ToolsetPlan
from jaeger_models import (
    JevRoutedModel,
    StickyFallbackModel,
    bind_activity_heartbeat,
    estimate_local_model_gb,
    infer_local_model_backend,
    is_local_heavy_model,
)
from jaeger_models.invocation import complete_model
from jaeger_orchestration import PriorityTier, SpecialistBot
from jaeger_tools import ToolRegistry, ToolSpec, register_builtin_tools, register_progressive_tool_bridge

from ..client_controls import requires_owner_context
from ..clarifications import clarification_tool_result
from ..store import AGENT_SESSION_ID
from .approval_coordinator import request_tool_approval
from .approval_policy import (
    resolve_autonomous_worker_approval_level,
    resolve_effective_approval_level,
)
from .board_worker_coordinator import task_board_update
from .bot_dm_service import append_agent_session
from .subagent_delegator import worker_specialist
from .specialist_memory_identity import (
    canonical_specialist_id,
    recall_specialist_notes,
    render_specialist_memory_block,
)
from .tool_dispatcher import tools_for_workspace
from .worker_decisions import WorkerDecision

logger = logging.getLogger(__name__)

_OUTWARD_SHELL_RE = re.compile(
    r"\b(?:git\s+push|npm\s+publish|twine\s+upload|gh\s+(?:pr|issue|release)\s+(?:create|merge|comment)|"
    r"sendmail|mailx|scp\b|rsync\b|ssh\b|aws\s+s3\s+(?:cp|sync|rm)|gcloud\s+.*\s+(?:deploy|delete)|"
    r"curl\s+.*(?:-X\s*(?:POST|PUT|DELETE|PATCH)|-d\b|--data))\b",
    re.IGNORECASE,
)

AUTONOMOUS_EXCLUDED_TOOLS: frozenset[str] = frozenset({
    "delegate_task",
    "delegate_status",
    "propose_scheduled_job",
    "propose_work_plan",
    "send_email",
    "mail_send",
    "batch_move_mail",
    "delete_mail",
    "sweep_mail",
    "channel_send",
    "send_message",
    "publish_video",
    "youtube_upload",
    "droid_act",
    "droid_move",
    "hardware_move",
    "gateway_restart",
    "self_repair",
})

_SUBAGENT_PINNED_TOOLS: tuple[str, ...] = (
    "report_to_parent",
    "task_board_update",
    "save_progress",
    "read_progress",
    "tool_search",
    "tool_describe",
    "tool_call",
    # F-020: one combined specialist memory tool (mode recall|record) keeps a single
    # pinned slot, so search_files/glob and role tools are not crowded out.
    "specialist_memory",
)

_ROLE_DEFAULT_DOMAINS: dict[str, tuple[str, ...]] = {
    "ops": ("remote_nodes", "coding_workspace"),
    "devops": ("remote_nodes", "coding_workspace"),
    "infra": ("remote_nodes", "coding_workspace"),
    "sysadmin": ("remote_nodes", "coding_workspace"),
    "coder": ("coding_workspace",),
    "systems_principal": ("coding_workspace",),
    "robotics_architect": ("coding_workspace",),
    "reliability_auditor": ("coding_workspace",),
    "builder": ("coding_workspace",),
    "engineer": ("coding_workspace",),
    "dev": ("coding_workspace",),
    "qa": ("coding_workspace",),
    "creative_producer": ("coding_workspace", "media_browser"),
    "creator": ("coding_workspace", "media_browser"),
    "research_strategist": ("coding_workspace",),
    "researcher": ("coding_workspace",),
    "research": ("coding_workspace",),
    "analyst": ("coding_workspace",),
    "finance": ("coding_workspace", "apple_pim"),
    "steward": ("coding_workspace", "apple_pim"),
    "life_os": ("apple_pim", "memory_goals_schedule"),
    "mail": ("apple_pim", "memory_goals_schedule"),
    "organizer": ("apple_pim", "memory_goals_schedule"),
}


class _SubagentLivenessMiddleware:
    """Feed transport activity heartbeats into TurnLivenessWatchdog without altering non-streaming transport."""

    def on_model_call(self, ctx: Any, call_next: Any) -> Mapping[str, Any]:
        touch_cb = ctx.metadata.get("_liveness_touch")
        if not callable(touch_cb):
            return call_next(ctx)
        with bind_activity_heartbeat(lambda label="": touch_cb(label or "subagent_activity")):
            return call_next(ctx)

    def on_tool_call(self, ctx: Any, tool_name: str, args: Mapping[str, Any], call_next: Any) -> Any:
        return call_next(tool_name, args)


class _SubagentToolsetRouter:
    """Role-scoped progressive tool router capping worker schemas to <= 16 tools."""

    def __init__(
        self,
        role: str,
        *,
        extra_domain_keywords: Mapping[str, tuple[str, ...]] | None = None,
    ) -> None:
        self._role = (role or "").strip().lower()
        self._base = DomainToolsetRouter(extra_domain_keywords=extra_domain_keywords)

    def select(
        self,
        prompt_text: str,
        *,
        available_tools: Any,
        max_active: int = 16,
        max_domains: int = 2,
    ) -> ToolsetPlan:
        cap = max(8, min(int(max_active), 16))
        avail = [str(t).strip() for t in available_tools if str(t or "").strip()]
        avail_set = set(avail)

        # Combine prompt-routed domains with role default domains (capped at max_domains)
        prompt_plan = self._base.select(
            f"{self._role} {prompt_text}",
            available_tools=avail,
            max_active=cap,
            max_domains=max_domains,
        )
        domains: list[str] = [d for d in prompt_plan.domains if d != "core_chat"]
        for role_dom in _ROLE_DEFAULT_DOMAINS.get(self._role, ()):
            if role_dom != "core_chat" and role_dom not in domains and len(domains) < max_domains:
                domains.append(role_dom)
        if not domains:
            domains.append("coding_workspace")

        active: list[str] = []
        seen: set[str] = set()

        def _add(name: str) -> None:
            if len(active) < cap and name in avail_set and name not in seen:
                active.append(name)
                seen.add(name)

        # 1. Always pin compact worker coordination + progressive bridge tools
        for pinned in _SUBAGENT_PINNED_TOOLS:
            _add(pinned)

        # 1b. Pin essential file/execution + research/audit tools before domain bulk-fill crowds them out
        for core_worker_tool in ("read_file", "write_file", "shell", "load_workspace_skill"):
            _add(core_worker_tool)
        if self._role in ("reliability_auditor", "systems_principal", "ops", "devops"):
            _add("self_health")
        low_prompt = (prompt_text or "").lower()
        if (
            "research" in self._role
            or self._role in ("analyst", "creative_producer", "creator")
            or any(k in low_prompt for k in ("research", "web", "http://", "https://", "url", "source"))
        ):
            for web_tool in ("web_search", "web_fetch"):
                _add(web_tool)

        # 1c. Keep workspace search tools active: one memory slot plus role tools
        # would otherwise push them past the 16-schema cap.
        _add("search_files")
        if not (
            "research" in self._role
            or self._role in ("analyst", "creative_producer", "creator")
        ):
            _add("glob")

        # 2. Fill remaining slots from matched role + prompt domain toolsets
        by_name = {ts.name: ts for ts in self._base.toolsets}
        for dom_name in domains:
            ts = by_name.get(dom_name)
            if ts is None:
                continue
            for exact in ts.exact_tools:
                _add(exact)
            for nm in avail:
                if ts.matches_tool(nm):
                    _add(nm)

        # 3. Backfill high-value general worker utilities if room remains
        for fallback in ("shell", "read_file", "edit_file", "write_file", "search_files", "web_search", "memory_recall", "module_status", "check_back"):
            _add(fallback)

        deferred = tuple(nm for nm in avail if nm not in seen)
        return ToolsetPlan(domains=tuple(domains), active_tools=tuple(active), deferred_tools=deferred)


class _GovernorGuardedModel:
    """Wrap any local heavy ModelPort (Ollama, oMLX, MLX, GGUF) with ResourceGovernor cross-engine residency."""

    def __init__(self, inner: Any, *, governor: Any, owner_tag: str, is_autonomous: bool, fallback_factory: Any = None) -> None:
        self._inner = inner
        self._governor = governor
        self._owner_tag = owner_tag
        self._tier = PriorityTier.AWARENESS_SAFETY if is_autonomous else PriorityTier.OWNER_WORK
        self._fallback_factory = fallback_factory

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "guarded_model")

    @property
    def model_id(self) -> str:
        base = getattr(self._inner, "active_model", getattr(self._inner, "primary", self._inner))
        return str(getattr(base, "model_id", getattr(base, "name", "local")))

    @property
    def active_model(self) -> Any:
        return getattr(self._inner, "active_model", self._inner)

    @property
    def last_responder(self) -> Any:
        resp = getattr(self._inner, "last_responder", None)
        return resp if resp is not None else self._inner

    @property
    def fallbacks(self) -> Any:
        return getattr(self._inner, "fallbacks", ())

    @property
    def last_attempts(self) -> Any:
        return getattr(self._inner, "last_attempts", [])

    def profile(self, model_id: str | None = None) -> Any:
        return self._inner.profile(model_id or self.model_id)

    def complete(self, messages: Any, **kwargs: Any) -> Any:
        mid = self.model_id
        local_backend = infer_local_model_backend(mid)
        acquired = False
        if local_backend is not None and self._governor is not None:
            acquired, reason = self._governor.acquire_heavy_model(
                mid,
                tier=self._tier,
                owner_tag=self._owner_tag,
                estimated_gb=estimate_local_model_gb(mid, model=self._inner),
                backend=local_backend,
            )
            if not acquired:
                fallback_candidates = []
                if callable(self._fallback_factory):
                    fb = self._fallback_factory()
                    if fb is not None:
                        fallback_candidates.append(fb)
                for leg in getattr(self._inner, "fallbacks", ()) or ():
                    if leg is not None and leg not in fallback_candidates:
                        fallback_candidates.append(leg)
                for fb in fallback_candidates:
                    fb_mid = str(getattr(getattr(fb, "active_model", getattr(fb, "primary", fb)), "model_id", ""))
                    if infer_local_model_backend(fb_mid) is None:
                        logger.warning(
                            "Local model slot unavailable (%s: %s); falling back to %s for %s",
                            mid, reason, fb_mid or type(fb).__name__, self._owner_tag,
                        )
                        return complete_model(fb, messages, **kwargs)
                raise RuntimeError(f"Local model slot unavailable ({mid}): {reason}")
        try:
            return complete_model(self._inner, messages, **kwargs)
        finally:
            if acquired and self._governor is not None:
                self._governor.release_heavy_model(mid)


def guard_local_model_port(
    model: Any, *, governor: Any, owner_tag: str, is_autonomous: bool = False, fallback_factory: Any = None,
) -> Any:
    """Ensure every local heavy-model leg (direct, JevRoutedModel, StickyFallbackModel) is governor-guarded."""
    if governor is None or model is None or isinstance(model, _GovernorGuardedModel):
        return model
    from jaeger_models.preflight import PreflightGuardedModel
    kw = dict(governor=governor, owner_tag=owner_tag, is_autonomous=is_autonomous, fallback_factory=fallback_factory)
    if isinstance(model, PreflightGuardedModel):
        guarded_inner = guard_local_model_port(model._inner, **kw)  # noqa: SLF001
        if guarded_inner is model._inner:  # noqa: SLF001
            return model
        return PreflightGuardedModel(
            guarded_inner, gate=model._gate, is_autonomous=model._is_autonomous,  # noqa: SLF001
            allow_local_fallback=model._allow_local_fallback,  # noqa: SLF001
            local_fallback_model=model._local_fallback_model, model_builder=model._model_builder,  # noqa: SLF001
        )
    if isinstance(model, JevRoutedModel):
        return JevRoutedModel(
            local_model=guard_local_model_port(model.local_model, **kw),
            cloud_model=guard_local_model_port(model.cloud_model, **kw),
            router=model.router, default_target=model._default_target,  # noqa: SLF001
            resource_policy=model._resource_policy, rests=model.rests,  # noqa: SLF001
        )
    if isinstance(model, StickyFallbackModel):
        return replace(
            model,
            primary=guard_local_model_port(model.primary, **kw),
            fallbacks=tuple(guard_local_model_port(fb, **kw) for fb in model.fallbacks),
            overflow_fallbacks=tuple(guard_local_model_port(fb, **kw) for fb in model.overflow_fallbacks),
        )
    mid = str(getattr(model, "model_id", getattr(model, "name", "")))
    if is_local_heavy_model(mid):
        return _GovernorGuardedModel(model, **kw)
    return model


def _worker_identity(
    rt: Any, child_id: str, role: str, meta: Mapping[str, Any],
) -> tuple[str, SpecialistBot | None]:
    if meta.get("implicit_role"):
        # A generic label must not inherit a same-named specialist's model,
        # scratch directory, permissions or sender identity.
        return (child_id if rt.bot_roster.get(role) else role), None
    return role, worker_specialist(rt, role, admission=meta)


def _worker_model(
    rt: Any, child_id: str, bot: SpecialistBot | None, inherited_route: Any, *, admitted: bool, is_autonomous: bool,
) -> Any:
    """An admitted delegate must never fall through to a newly selected route."""
    if bot is not None and (override := bot.model_override.strip()):
        from .turn_model_router import resolve_model_or_tier
        model, _ = resolve_model_or_tier(rt, override, allow_fallback=True, is_autonomous=is_autonomous)
    elif inherited_route is not None:
        model = inherited_route.launch(rt)
    elif admitted:
        raise ValueError("Missing admitted worker route. Dispatch again.")
    else:
        model = rt._background_model(is_autonomous=is_autonomous)
    primary_model = getattr(model, "active_model", getattr(model, "primary", model))
    resolved_mid = str(getattr(primary_model, "model_id", getattr(primary_model, "name", "")))
    if child_id in rt._subagent_meta:
        rt._subagent_meta[child_id]["model_id"] = resolved_mid
    from .turn_model_router import guard_with_preflight
    model = guard_with_preflight(rt, model, is_autonomous=is_autonomous, allow_local_fallback=True)
    if getattr(rt, "governor", None) is not None:
        def _cloud_fallback() -> Any:
            cand = getattr(rt, "model", None)
            if cand is None:
                return None
            base = getattr(cand, "active_model", getattr(cand, "primary", cand))
            cmid = str(getattr(base, "model_id", getattr(base, "name", "")))
            return cand if cmid and infer_local_model_backend(cmid) is None else None

        model = guard_local_model_port(
            model,
            governor=rt.governor,
            owner_tag=child_id,
            is_autonomous=is_autonomous,
            fallback_factory=_cloud_fallback,
        )
    # Subagent and routine runs are background work: their local Ollama calls yield to live chat.
    from jaeger_models.local_concurrency import mark_background_local_model

    return mark_background_local_model(model)


def _select_child_sandbox(rt: Any, *, child_elevated: bool) -> Any:
    if rt.portable_core or child_elevated:
        return rt.sandbox
    if sys.platform == "darwin":
        return MacOsSeatbeltSandbox()
    return rt.sandbox


def _register_confined_child_builtins(
    rt: Any,
    child_tools: ToolRegistry,
    *,
    child_workspace: Path,
    child_elevated: bool,
    excluded: frozenset[str],
    rebound_meta_tools: frozenset[str],
    read_only_child: bool,
) -> None:
    """Register builtins directly on child_tools so file/shell closures bind to child_mode & child_sandbox."""
    register_builtin_tools(
        child_tools,
        workspace=child_workspace,
        memory=rt.memory,
        workflows=rt.workflows,
        extra_read_roots=rt._safe_read_roots,
        include_macos=not rt.portable_core,
        include_process_tools=not rt.portable_core,
        allow_network=child_elevated,
        shell_timeout_s=120.0 if child_elevated else 45.0,
    )
    for name in list(child_tools._tools.keys()):  # noqa: SLF001
        spec = child_tools._tools[name]  # noqa: SLF001
        if (
            name in excluded
            or name in rebound_meta_tools
            or requires_owner_context(name)
            or (read_only_child and not spec.read_only)
        ):
            child_tools._tools.pop(name, None)  # noqa: SLF001


def _prepare_child_tool_registry(
    rt: Any,
    *,
    child_workspace: Path,
    child_mode: AutonomyMode,
    effective_profile: SandboxProfile | None,
    worker: WorkerDecision | None,
    bot: SpecialistBot | None,
    is_autonomous: bool,
    extra_writable_roots: tuple[Path, ...] = (),
) -> tuple[ToolRegistry, frozenset[str], frozenset[str], bool, bool]:
    child_elevated = (
        (not rt.portable_core)
        and (child_mode == AutonomyMode.FULL_ACCESS)
        and (effective_profile is None or effective_profile.allow_network)
    )
    child_sandbox = _select_child_sandbox(rt, child_elevated=child_elevated)
    child_tools = ToolRegistry(
        workspace=child_workspace,
        policy=rt.policy,
        sandbox=child_sandbox,
        autonomy_mode=child_mode,
        approval_handler=partial(request_tool_approval, rt, worker=worker) if worker else rt._request_tool_approval,
        proposal_context={"bot_id": bot.bot_id} if bot is not None else None,
        extra_writable_roots=extra_writable_roots,
    )
    read_only_child = bool(effective_profile and effective_profile.read_only_default)
    base_auto_excluded = AUTONOMOUS_EXCLUDED_TOOLS - {"batch_move_mail", "sweep_mail"}
    if bot is not None and bot.send_policy == "allow_connected":
        base_auto_excluded = base_auto_excluded - {"send_email", "mail_send", "channel_send", "send_message"}
    bot_disabled = frozenset(bot.disabled_tools) if bot is not None else frozenset()
    excluded = (
        base_auto_excluded
        | bot_disabled
        | {"message_subagent", "dispatch_autonomous_work", "coordinate_bots", "task_board_add", "create_worker"}
        if is_autonomous
        else (
            bot_disabled
            | frozenset({
                "delegate_task", "delegate_status", "message_subagent", "dispatch_autonomous_work",
                "propose_scheduled_job", "propose_work_plan", "coordinate_bots", "task_board_add", "create_worker",
            })
        )
    )
    rebound_meta_tools = frozenset({"tool_search", "tool_describe", "tool_call"})
    confined_override = (child_mode != rt._autonomy_mode) or (child_elevated != rt._elevated_mode) or bool(extra_writable_roots)
    if confined_override:
        _register_confined_child_builtins(
            rt,
            child_tools,
            child_workspace=child_workspace,
            child_elevated=child_elevated,
            excluded=excluded,
            rebound_meta_tools=rebound_meta_tools,
            read_only_child=read_only_child,
        )
    return child_tools, excluded, rebound_meta_tools, read_only_child, confined_override


def _build_child_skills_index(rt: Any, child_workspace: Path, child_tools: Any) -> str:
    """Build a compact progressive-disclosure skill index when the subagent has skill tools."""
    from .memory_wiki_service import skills_index_prompt_block

    names = {str(t.get("name") or "") for t in (child_tools.list_tools() or ()) if isinstance(t, Mapping)}
    if "load_workspace_skill" not in names:
        return ""
    return skills_index_prompt_block(
        rt, workspace=child_workspace, share_owner_context=True, max_chars=1400, max_skills=14,
    )


def _subagent_scratch_and_roots(role: str, effective_profile: SandboxProfile | None) -> tuple[Path, tuple[Path, ...]]:
    safe_role_slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", (role or "worker").strip().lower()).strip("._-") or "worker"
    cache_root = Path(os.environ.get("JAEGER_CACHE_DIR") or (Path.home() / ".cache" / "jaeger")).expanduser()
    scratch_dir = cache_root / "agent-workspaces" / safe_role_slug
    try:
        scratch_dir.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        logger.debug("Could not create subagent scratch dir %s", scratch_dir, exc_info=True)
    extra = (
        scratch_dir.resolve(),
        *(Path(p).expanduser().resolve() for p in (effective_profile.writable_roots if effective_profile is not None else ())),
    )
    return scratch_dir, extra


def _register_report_to_parent_tool(rt: Any, child_tools: Any, child_id: str, role: str) -> None:
    def _report_to_parent(args: Mapping[str, Any]) -> ToolResult:
        msg = str(args.get("message") or "").strip()[:1200]
        status = str(args.get("status") or "progress").strip().lower()
        if not msg:
            return ToolResult("report_to_parent", False, error="message is required")
        rec = rt.subagents.get_agent(child_id) or {}
        recipient = str(rec.get("parent_id") or AGENT_SESSION_ID)
        res = rt.subagents.send_message(child_id, recipient, f"[{status}] {msg}", kind=f"subagent_{status}")
        append_agent_session(
            rt,
            f"@{role}",
            f"[{status}] {msg}",
            kind=f"subagent_{status}",
            meta={"agent_id": child_id, "role": role},
        )
        rt.global_bus.publish(
            "subagent.report",
            {"agent_id": child_id, "role": role, "status": status, "message": msg[:300]},
        )
        return ToolResult("report_to_parent", True, output=json.dumps(res, ensure_ascii=False))

    child_tools.register(
        ToolSpec(
            name="report_to_parent",
            description="Push a live progress milestone, artifact, or blocker message back to the parent coordinator mid-run.",
            schema={
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Concise update or blocker for Jaeger/owner."},
                    "status": {"type": "string", "enum": ["progress", "milestone", "blocked", "done"], "default": "progress"},
                },
                "required": ["message"],
            },
            handler=_report_to_parent,
            read_only=True,
            tier="read_only",
            source="jaeger-orchestration",
        )
    )



def _specialist_memory_store(rt: Any) -> SpecialistMemoryStore | None:
    existing = getattr(rt, "_specialist_memory", None)
    if isinstance(existing, SpecialistMemoryStore):
        return existing
    state_dir = getattr(rt, "state_dir", None)
    if state_dir is None:
        store_obj = getattr(rt, "store", None)
        db_path = getattr(store_obj, "db_path", None)
        if db_path is not None:
            state_dir = Path(db_path).parent
    if state_dir is None:
        mem_obj = getattr(rt, "memory", None)
        state_dir = getattr(mem_obj, "_state_dir", None)
    if state_dir is None:
        return None
    try:
        sm = SpecialistMemoryStore(Path(state_dir))
    except Exception:  # noqa: BLE001 - memory must never break worker setup
        logger.debug("Specialist memory unavailable", exc_info=True)
        return None
    try:
        setattr(rt, "_specialist_memory", sm)
    except Exception:  # noqa: BLE001
        pass
    return sm


def _register_specialist_memory_tools(
    rt: Any,
    child_tools: Any,
    role: str,
    *,
    read_only_child: bool,
) -> SpecialistMemoryStore | None:
    try:
        sm = _specialist_memory_store(rt)
        if sm is None or not role:
            return None
        memory_id = canonical_specialist_id(role)
    except Exception:  # noqa: BLE001 - memory must never break worker setup
        logger.debug("Specialist memory unavailable", exc_info=True)
        return None

    def _recall(args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        category = str(args.get("category") or "").strip()
        limit = int(args.get("limit") or 12)
        notes = recall_specialist_notes(sm, memory_id, query=query, category=category, limit=limit)
        return ToolResult(
            "specialist_memory",
            True,
            output={
                "mode": "recall",
                "specialist_id": memory_id,
                "count": len(notes),
                "notes": [n.to_dict() for n in notes],
            },
        )

    def _record(args: Mapping[str, Any]) -> ToolResult:
        content = str(args.get("content") or "").strip()
        if not content:
            return ToolResult("specialist_memory", False, error="content is required for mode 'record'")
        key = str(args.get("key") or "").strip()
        category = str(args.get("category") or "note").strip() or "note"
        raw_tags = args.get("tags") or ()
        tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, (list, tuple)) else ()
        note = sm.record(memory_id, content, key=key, category=category, tags=tags, source="specialist")
        return ToolResult("specialist_memory", True, output={"mode": "record", **note.to_dict()})

    def _memory(args: Mapping[str, Any]) -> ToolResult:
        mode = str(args.get("mode") or "").strip().lower()
        if not mode:
            mode = "record" if (not read_only_child and str(args.get("content") or "").strip()) else "recall"
        if mode == "recall":
            return _recall(args)
        if mode == "record":
            if read_only_child:
                return ToolResult("specialist_memory", False, error="this worker is read-only; only mode 'recall' is allowed")
            return _record(args)
        return ToolResult("specialist_memory", False, error="mode must be 'recall' or 'record'")

    if read_only_child:
        description = (
            f"Recall durable memory notes belonging strictly to your own specialist namespace (@{memory_id}). "
            "This worker is read-only, so only mode 'recall' is available."
        )
        properties: dict[str, Any] = {
            "mode": {"type": "string", "enum": ["recall"], "default": "recall"},
        }
    else:
        description = (
            f"Read or save durable memory notes in your own isolated specialist namespace (@{memory_id}). "
            "mode 'recall' returns your notes (optionally filtered by query/category); "
            "mode 'record' saves a note (requires content; a stable key updates an existing note)."
        )
        properties = {
            "mode": {"type": "string", "enum": ["recall", "record"], "description": "recall (default) or record."},
            "content": {"type": "string", "description": "For mode 'record': fact, preference, or lesson to remember."},
            "key": {"type": "string", "description": "For mode 'record': optional stable key to update an existing note."},
            "tags": {"type": "array", "items": {"type": "string"}},
        }
    properties.update({
        "query": {"type": "string", "description": "For mode 'recall': optional search keywords."},
        "category": {"type": "string", "description": "Optional category filter (recall) or category (record)."},
        "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 50},
    })
    child_tools.register(
        ToolSpec(
            name="specialist_memory",
            description=description,
            schema={"type": "object", "properties": properties},
            handler=_memory,
            read_only=read_only_child,
            tier="read_only" if read_only_child else "workspace_write",
            source="jaeger-memory",
        )
    )
    return sm


def build_subagent_loop(
    rt: Any,
    child_id: str,
    role: str,
    effective_profile: SandboxProfile | None,
    *,
    is_autonomous: bool = False,
) -> AgentLoop:
    """Build an isolated child AgentLoop inheriting PolicyEngine, E-Stop, Standing Grants, and two-way mailbox."""
    child_workspace = (
        effective_profile.workspace.expanduser().resolve()
        if effective_profile is not None
        else rt.workspace
    )
    if not child_workspace.is_dir():
        raise RuntimeError("Delegate workspace is no longer a directory")
    meta = rt._subagent_meta.get(child_id) or {}
    inherited_route = meta.pop("inherited_route", None)
    role, bot = _worker_identity(rt, child_id, role, meta)
    source_registry = tools_for_workspace(rt, child_workspace)
    if is_autonomous:
        child_mode = resolve_autonomous_worker_approval_level(
            bot_level=bot.approval_level if bot is not None else None,
            interactive_level=rt._autonomy_mode,
            untrusted=False,
        )
    else:
        child_mode = resolve_effective_approval_level(
            bot_level=bot.approval_level if bot is not None else rt._autonomy_mode,
            chief_level=rt._autonomy_mode,
            untrusted=False,
        )
    if effective_profile is not None and not effective_profile.allow_network and child_mode == AutonomyMode.FULL_ACCESS:
        child_mode = AutonomyMode.WORKSPACE_SANDBOX
    scratch_dir, extra_writable = _subagent_scratch_and_roots(role, effective_profile)
    origin = meta.get("owner_origin")
    worker = WorkerDecision(rt, origin, child_id, role, child_workspace, bot is not None) if origin else None
    child_tools, excluded, rebound_meta_tools, read_only_child, confined_override = _prepare_child_tool_registry(
        rt,
        child_workspace=child_workspace,
        child_mode=child_mode,
        effective_profile=effective_profile,
        worker=worker,
        bot=bot,
        is_autonomous=is_autonomous,
        extra_writable_roots=extra_writable,
    )
    for name, spec in source_registry._tools.items():  # noqa: SLF001
        if name in excluded or name in rebound_meta_tools or requires_owner_context(name):
            continue
        if confined_override and (name in child_tools._tools or name.startswith("pty_")):  # noqa: SLF001
            continue
        if read_only_child and not spec.read_only:
            continue
        if name == "ask_user" and worker:
            spec = replace(spec, handler=partial(clarification_tool_result, rt, worker=worker))
        elif name == "check_back":
            orig_handler = spec.handler

            def _bound_check_back(args: Mapping[str, Any], _orig: Any = orig_handler) -> ToolResult:
                if rt.governor.snapshot().get("estop_active"):
                    return ToolResult("check_back", False, error="E-Stop is active.")
                bound = dict(args or {})
                if not str(bound.get("goal_id") or "").strip():
                    meta = rt._subagent_meta.get(child_id) or {}
                    rec = rt.subagents.get_agent(child_id) or {}
                    inferred_goal = str(meta.get("goal_id") or rec.get("goal_id") or "").strip()
                    if inferred_goal:
                        bound["goal_id"] = inferred_goal
                return _orig(bound)

            spec = replace(spec, handler=_bound_check_back)
        elif name == "message_bot":
            def _bound_message_bot(args: Mapping[str, Any], _role: str = role, _cid: str = child_id) -> ToolResult:
                from .grokbot_team_service import send_async_bot_message

                rec = rt.subagents.get_agent(_cid) or {}
                gid = str((rt._subagent_meta.get(_cid) or {}).get("goal_id") or rec.get("goal_id") or "").strip()
                chains_map = getattr(rt, "_exchange_hop_chains", None) or {}
                inherited = chains_map.get(gid) if gid else None
                chain = tuple(inherited) if inherited else (str(_role or "worker").strip().lower(),)
                try:
                    if args.get("reply_to_exchange_id") or args.get("assignment_key"):
                        raise ValueError("Only the coordinator can resume a handoff.")
                    res = send_async_bot_message(
                        rt,
                        source_bot_id=str(_role or "worker").strip().lower(),
                        target_bot_id=str(args.get("target_bot_id") or ""),
                        text=str(args.get("text") or ""),
                        hop_chain=chain,
                        max_hops=int(args["max_hops"]) if args.get("max_hops") is not None else None,
                        dispatch=bool(args.get("dispatch", True)),
                        wait=bool(args.get("wait", False)),
                    )
                    return ToolResult("message_bot", bool(res.get("ok")), output=json.dumps(res, ensure_ascii=False))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Subagent message_bot failed (%s -> %s): %s", _role, args.get("target_bot_id"), exc, exc_info=True)
                    return ToolResult("message_bot", False, error=str(exc))

            spec = replace(spec, handler=_bound_message_bot)
        elif name == "task_board_update":
            def _bound_board_update(args: Mapping[str, Any], _role: str = role) -> ToolResult:
                res = task_board_update(
                    rt,
                    item_id=str(args["item_id"]),
                    move=str(args["move"]),
                    text=str(args.get("text") or ""),
                    minutes=float(args["minutes"]) if args.get("minutes") is not None else None,
                    actor_kind="bot",
                    actor_id=str(_role or "").strip(),
                )
                return ToolResult("task_board_update", bool(res.get("ok")), output=json.dumps(res, ensure_ascii=False), error=None if res.get("ok") else str(res.get("error") or "task_board_update failed"))

            spec = replace(spec, handler=_bound_board_update)
        assignment_id = str((rt._subagent_meta.get(child_id) or {}).get("assignment_id") or "")
        potentially_outward = not spec.read_only and (
            spec.tier not in ("read_only", "write_local")
            or name in {"shell", "remote_exec", "pty_start", "pty_write", "computer_use", "browser_playwright",
                        "supervised_browser", "send_email", "email_send", "channel_send", "youtube_publish",
                        "social_post", "spend_money", "record_business_spend"}
        )
        if assignment_id and not spec.read_only:
            def _journal_effect(
                args: Mapping[str, Any], _handler: Any = spec.handler, _name: str = name,
                _potentially_outward: bool = potentially_outward,
                _assignment_id: str = assignment_id,
            ) -> ToolResult:
                if rt.governor.snapshot().get("estop_active"):
                    return ToolResult(_name, False, error="E-Stop is active.")
                record = rt.assignments.get(_assignment_id)
                if not record or record.status != "running" or record.agent_id != child_id:
                    return ToolResult(_name, False, error="Assignment has no active execution lease.")
                is_outward = _potentially_outward
                if is_outward and _name == "shell":
                    cmd = str((args or {}).get("command") or "")
                    is_outward = bool(_OUTWARD_SHELL_RE.search(cmd))
                if is_outward and not rt.assignments.record_outward_action(
                    _assignment_id, f"attempt:{_name}", agent_id=child_id,
                ):
                    return ToolResult(_name, False, error="Assignment has no active execution lease.")
                result = _handler(args)
                if is_outward:
                    outcome_tag = "ok" if getattr(result, "ok", False) else "err"
                    rt.assignments.record_outward_action(
                        _assignment_id, f"done:{_name}:{outcome_tag}", agent_id=child_id,
                    )
                return result
            spec = replace(spec, handler=_journal_effect)
        child_tools.register(spec)

    register_progressive_tool_bridge(child_tools, include_tool_call=not read_only_child)
    _register_report_to_parent_tool(rt, child_tools, child_id, role)
    try:
        specialist_mem_store = _register_specialist_memory_tools(rt, child_tools, role, read_only_child=read_only_child)
    except Exception:  # noqa: BLE001 - memory must never break worker setup
        logger.debug("Specialist memory tools unavailable", exc_info=True)
        specialist_mem_store = None
    role_intro = (
        bot.instructions
        if bot is not None and bot.instructions
        else f"You are a focused {role} worker subagent ({child_id}) working for Jaeger."
    )
    if bot is not None and origin and meta.get('specialist_binding'):
        from ..specialist_workspace import specialist_context
        role_intro += specialist_context(rt, bot)
    model = _worker_model(
        rt, child_id, bot, inherited_route, admitted="specialist_binding" in meta, is_autonomous=is_autonomous,
    )
    remote_keywords: tuple[str, ...] = ()
    try:
        hosts_fn = getattr(getattr(rt, "remote_hosts", None), "list_public", None)
        if callable(hosts_fn):
            remote_keywords = tuple(
                str(h.get("alias") or h.get("name") or h.get("host_id") or "").strip()
                for h in hosts_fn()
                if isinstance(h, Mapping) and h.get("enabled", True)
                and str(h.get("alias") or h.get("name") or h.get("host_id") or "").strip()
            )
    except Exception:  # noqa: BLE001
        remote_keywords = ()
    progressive_enabled = os.environ.get("JAEGER_ALL_TOOLS", "").strip().lower() not in ("1", "true", "yes")
    subagent_router = _SubagentToolsetRouter(
        role,
        extra_domain_keywords={"remote_nodes": remote_keywords} if remote_keywords else None,
    )
    project_context = compile_project_context_block(child_workspace)
    child_skills_index = _build_child_skills_index(rt, child_workspace, child_tools)
    specialist_memory_block = ""
    if specialist_mem_store is not None:
        try:
            specialist_memory_block = render_specialist_memory_block(specialist_mem_store, role)
        except Exception:  # noqa: BLE001 - memory must never break worker setup
            logger.debug("Specialist memory prompt block unavailable", exc_info=True)
    specialist_memory_instruction = ""
    if specialist_mem_store is not None:
        can_record = not read_only_child and child_tools.get_spec("specialist_memory") is not None
        specialist_memory_instruction = (
            "Your durable specialist memory: recall older notes with `specialist_memory` (mode `recall`)."
        )
        if can_record:
            specialist_memory_instruction += (
                " When you learn a durable lesson, preference, decision, or verified fact worth keeping"
                " for future tasks, save it with `specialist_memory` (mode `record`; use a stable `key` to update it)."
            )
        specialist_memory_instruction += "\n"

    loop = AgentLoop(
        model=model,
        tools=child_tools,
        memory=rt.memory,
        reliability=rt.reliability,
        events=rt.events,
        middlewares=[_SubagentLivenessMiddleware()],
        session_id=child_id,
        name=f"jaeger_subagent:{role}",
        progressive_tools=progressive_enabled,
        toolset_router=subagent_router,
        max_active_tools=24,
        workspace=child_workspace,
        system_prompt=(
            f"{role_intro} (Worker ID: {child_id})\n"
            + (f"{project_context}\n" if project_context else "")
            + (f"{child_skills_index}\n" if child_skills_index else "")
            + (f"{specialist_memory_block}\n" if specialist_memory_block else "")
            + specialist_memory_instruction
            + f"Primary workspace root (read project files & write required deliverables here): `{child_workspace}`\n"
            + f"Scratch workspace: put ALL temporary, probe, diagnostic, or one-off scripts in `{scratch_dir}` — "
            "NEVER create `tmp_*.py`, `.wtest*`, or scratch files in the repository root, and NEVER write inside `~/.jaeger`.\n"
            "Complete your assigned task end-to-end using your tools, settle Task Board items with "
            "`task_board_update` (`done`, `later`, `ask`, or `failed`), use `report_to_parent` for major "
            "mid-run milestones, honor any live `[Message from ...]` steering messages immediately, "
            "and NEVER claim a file was created, a command succeeded, or a task is done if a tool returned an error or `[deny]` — "
            "report the exact failure with `status='blocked'` instead. Return a concise, evidence-backed result with zero filler."
        ),
    )
    # The roster or permissions may change while tools and the model are prepared.
    if inherited_route is not None:
        inherited_route.validate(rt)
    if not meta.get("implicit_role") and worker_specialist(rt, role, admission=meta) != bot:
        raise ValueError("Specialist settings changed during setup. Dispatch again.")
    return loop
