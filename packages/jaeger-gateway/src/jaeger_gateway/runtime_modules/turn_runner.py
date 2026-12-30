"""Primary chat turn execution orchestrator (`_chat_goal`, `_turn_budget_profile`, `_execute_turn`)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import os
import re
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from functools import partial
from typing import Any

from jaeger_authority import evaluate_cloud_egress
from jaeger_checkpoints import TurnDiffTracker
from jaeger_cognition import IdentityProfile, compile_layered_system_prompt
from jaeger_cognition.owner_model import PROFILE_DIRECTIVE
from jaeger_events import live as live_events
from jaeger_loop import (
    AgentLoop, AgentMode, PlanModeMiddleware, ShellHookMiddleware, load_shell_hooks, mode_system_note,
)
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models import estimate_local_model_gb, infer_local_model_backend

_HIGH_CONFIDENCE_PRIVATE_PAYLOAD_RE = re.compile(
    r"(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b"
    r"|\bghp_[A-Za-z0-9]{20,}\b"
    r"|\bSSN\s*[:#]?\s*\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)
from jaeger_orchestration import PriorityTier
from jaeger_tools import expand_file_mentions

from ..client_controls import (
    ClientControls,
    ClientToolGate,
    offline_model,
    offline_scope,
    offline_tools,
    requires_owner_context,
)
from ..coordinator import ACTIVE_RUN_CONTEXT, OWNER_SCHEDULE_PROPOSAL_ALLOWED
from ..diagnostics_service import build_capability_truth
from ..model_failure import ProviderBoundary, ProviderFailed, failure, provider_failure
from ..multimodal_turn import attach_hot_vision_frame
from ..prompt_composer import (
    compose_capability_tail,
    compose_self_assessment,
    compose_core_prompt,
    compose_domain_prompt,
)
from ..sse_middleware import _CheckpointDiffMiddleware, _SseLoopMiddleware
from ..store import resolve_dispatch_session_id
from ..stream import SessionEventHub
from ..visuals import INLINE_VISUALS_PROMPT_GUIDE
from . import _ACTIVE_TURN_CONTEXT
from .awareness_onboarding_service import awareness_brief
from .character_catalog_service import (
    CharacterUnavailable,
    resolve_run_character_and_agent,
)
from .execution_mode_service import get_effective_session_mode, set_session_mode
from .memory_wiki_service import memory_snapshot_block, skills_index_prompt_block
from .target_clarification import ClarifyTarget, missing_target
from .task_continuity import ScopedToolsetRouter as _ScopedToolsetRouter
from .task_continuity import resolve_turn_toolset_and_context
from .tool_dispatcher import tools_for_workspace, workspace_for_session
from .turn_chat_model_selection import resolve_chat_turn_model as resolve_chat_turn_model
from .turn_context_builder import (
    authorized_mode_prompt_note,
    collect_hysteresis_history,
    live_runtime_truth_block,
    try_direct_authorized_command,
    try_slash_command,
    volatile_turn_tail,
)
from .turn_execution_settlement import (
    chat_goal as chat_goal,
    configured_remote_aliases as _configured_remote_aliases,
    guard_fallback_legs as _guard_fallback_legs,
    proactive_initiative_enabled as _proactive_initiative_enabled,
    settle_turn_execution,
    turn_budget_profile,
)
from .turn_model_router import (
    UnconfiguredModel,
    guard_with_preflight,
    infer_model_provider,
    resolve_model_or_tier as resolve_model_or_tier,
    resolve_turn_model as resolve_turn_model,
)
from .vision_inference_service import describe_images

try:
    from ..auth.guest_profile import (
        filter_guest_tools,
        guest_system_prompt_addendum,
        is_guest_session,
    )
except ModuleNotFoundError as exc:
    if exc.name != "jaeger_gateway.auth.guest_profile":
        raise

    def is_guest_session(_session_id: str | None) -> bool:
        return False

    def filter_guest_tools(_names: Any) -> list[str]:
        return []

    def guest_system_prompt_addendum() -> str:
        return ""

_VISUAL_PROMPT_RE = re.compile(
    r"\b(?:diagram|flowchart|mermaid|architecture|how\s+does\s+.*work|where\s+does\s+.*break|"
    r"compare|comparison|table|chart|benchmark|visuali[sz]e|pipeline\s+flow)\b",
    re.IGNORECASE,
)


def execute_turn(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    images: list[str] | None = None,
) -> Mapping[str, Any]:
    # Local telemetry records IDs and verdict only; failures must not break the turn.
    try:
        from jaeger_events import agent_span, mark
        ctx = ACTIVE_RUN_CONTEXT.get() or {}
        request_id = str(ctx.get("request_id") or "") or None
        mode = str(ctx.get("interaction_tier") or "") or None
    except Exception:  # noqa: BLE001
        logger.debug("turn telemetry span setup failed; running turn without span", exc_info=True)
        return _execute_turn_inner(rt, session_id, prompt, generation, hub, images)
    with agent_span("jaeger", session_id, request_id, mode) as current:
        result = _execute_turn_inner(rt, session_id, prompt, generation, hub, images)
        try:
            if isinstance(result, Mapping):
                mark(current, **{"jaeger.verdict": str(result.get("verdict") or ""),
                                 "jaeger.tool_calls": len(result.get("tool_calls") or ())})
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        return result


def _execute_turn_inner(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    images: list[str] | None = None,
) -> Mapping[str, Any]:
    from .acp_turn_runner import execute_acp_bot_turn, resolve_acp_bot_for_turn
    from .subagent_loop_builder import guard_local_model_port

    run_ctx_initial = ACTIVE_RUN_CONTEXT.get()
    if run_ctx_initial is None:
        run_ctx_initial = {}
    if getattr(rt, "reactive_wake", None) is not None:
        rt.reactive_wake.note_turn_started(session_id, is_reactive=bool(run_ctx_initial.get("reactive_wake")))

    def unavailable(scope: str) -> Mapping[str, Any]:
        run_ctx_initial["journal_excluded"] = True
        message = f"The selected {scope} is unavailable. Restore it or start a new chat."
        return {"ok": False, "verdict": "error", "content": message, "error": message}

    client_controls = ClientControls.parse(run_ctx_initial.get("client_controls"))
    offline = "offline" if client_controls.offline_only else offline_scope(prompt)
    guest = is_guest_session(session_id)
    sid = session_id.strip().lower()
    if not guest and sid.startswith("sess_guest_"):
        # A retained guest chat must never become an owner chat on a smaller install.
        return unavailable("guest profile")

    agent_id = ""
    character_id = "default"
    if not guest:
        metadata = (rt.store.get_session(session_id) or {}).get("metadata") or {}
        if metadata.get("restricted") or metadata.get("kind") == "guest":
            return unavailable("restricted profile")
        if metadata.get("kind") == "group":
            from .group_turn_runner import execute_group_turn
            run_ctx_initial["journal_excluded"] = True
            return execute_group_turn(rt, session_id, prompt, generation, hub, images=images, metadata=metadata)
        # Resume the same identity even if the client sends only a session ID.
        # Never route a stale or conflicting selection to a different provider.
        saved_character = str(metadata.get("character_id") or "").strip()
        character_id = run_ctx_initial.get("character_id")
        if saved_character and saved_character != "default":
            if character_id is not None and character_id != saved_character:
                return unavailable("character")
            character_id = saved_character
        from ..agent_registry import resolve_agent_id

        # Treat primary agent ("jaeger") sessions as owner primary sessions (not specialist lookups).
        saved_agent = str(metadata.get("agent_id") or "").strip().lower()
        if (
            saved_agent in ("jaeger", "default")
            and not metadata.get("bot_id")
            and metadata.get("kind") not in ("agent_chat", "bot_dm")
        ):
            saved_agent = ""
        saved_agents = {
            resolve_agent_id(str(v).strip().lower())
            for v in (metadata.get("bot_id"), saved_agent)
            if v and str(v).strip().lower() != "default"
        }
        if sid.startswith("sess_bot_"):
            saved_agents.add(resolve_agent_id(sid.removeprefix("sess_bot_")))
        if metadata.get("kind") in ("agent_chat", "bot_dm") and not saved_agents:
            return unavailable("agent")
        raw_req_agent = str(run_ctx_initial.get("agent_id") or "").strip().lower()
        if raw_req_agent in ("jaeger", "default") and not saved_agents:
            raw_req_agent = ""
        agent_id = resolve_agent_id(raw_req_agent) if raw_req_agent else ""
        if agent_id:
            saved_agents.add(agent_id)
        if len(saved_agents) > 1 or "" in saved_agents:
            return unavailable("agent")
        agent_id = next(iter(saved_agents), "")

    try:
        active_char, active_agent = resolve_run_character_and_agent(rt, character_id=character_id, agent_id=agent_id)
    except CharacterUnavailable:
        return unavailable("character")

    acp_bot = None if guest else resolve_acp_bot_for_turn(rt, session_id, run_ctx_initial)
    if acp_bot is not None:
        run_ctx_initial["journal_excluded"] = True
        if offline:
            return failure("local_model_required")
        return execute_acp_bot_turn(rt, acp_bot, session_id, prompt, generation, hub)

    direct_bot = None
    if agent_id and getattr(rt, "bot_roster", None) is not None:
        direct_bot = rt.bot_roster.get(agent_id)
        if direct_bot is None and hasattr(rt.bot_roster, "list_bots"):
            from ..agent_registry import resolve_agent_id

            direct_bot = next(
                (b for b in rt.bot_roster.list_bots() if resolve_agent_id(b.bot_id) == agent_id),
                None,
            )
        if direct_bot is not None and (
            not getattr(direct_bot, "enabled", True) or getattr(direct_bot, "backend", "jaeger_loop") == "acp"
        ):
            return unavailable("agent")

    if agent_id and direct_bot is None and active_agent is None:
        return unavailable("agent")
    share_owner_context = (
        not guest and direct_bot is None and active_agent is None
        and (active_char is None or active_char.share_owner_memory)
    )
    if not share_owner_context or active_char is not None:
        run_ctx_initial["journal_excluded"] = True
    if direct_bot is not None and getattr(direct_bot, "disabled_tools", ()):
        client_controls = replace(
            client_controls,
            disabled_tools=tuple(sorted(set(client_controls.disabled_tools).union(direct_bot.disabled_tools))),
        )
    if (
        active_agent is not None
        and getattr(active_agent, "read_only", False)
        and direct_bot is None
        and not client_controls.read_only_tools
    ):
        client_controls = replace(client_controls, read_only_tools=True)
    client_restricted = not client_controls.tools_enabled or client_controls.read_only_tools or bool(client_controls.disabled_tools)
    owner_actions = share_owner_context and not client_restricted and not offline
    settings = rt.store.awake.chat_settings() if share_owner_context else {}
    recall = settings.get("chat_recall") is True
    reflect = owner_actions and active_char is None and settings.get("turn_reflection") is True
    workflow_prompt: str | None = None
    workflow_meta: dict[str, Any] = {}
    goal_reply = rt._chat_goal(session_id, prompt, images) if owner_actions else None
    if goal_reply is not None:
        if isinstance(goal_reply, Mapping) and goal_reply.get("delegate_prompt"):
            workflow_prompt = str(goal_reply["delegate_prompt"])
            if isinstance(goal_reply.get("workflow_meta"), Mapping):
                workflow_meta = dict(goal_reply["workflow_meta"])
        else:
            hub.publish(session_id, "text.delta", {"delta": goal_reply["content"]}, generation=generation)
            return goal_reply
    owner_profile_context = ""
    intake = ACTIVE_RUN_CONTEXT.get() or {}
    dispatch_sid = resolve_dispatch_session_id(rt)
    if owner_actions and session_id == dispatch_sid and intake.get("owner_local"):
        try:
            rt.identity.owner_model.observe(prompt, session_id=session_id, message_id=intake.get("message_id"))
            owner_profile_context = rt.identity.owner_model.chat_context()
        except (OSError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
    if share_owner_context and not offline and workflow_prompt is None:
        if prompt.lstrip().startswith("/"):
            slash_res = try_slash_command(rt, session_id, prompt, generation, hub)
            if slash_res is not None:
                return slash_res
        from .slash_commands import expand_workflow_slash_command

        expanded = expand_workflow_slash_command(prompt, rt=rt)
        if expanded is not None:
            workflow_prompt, workflow_meta = expanded
            if workflow_meta.get("plan_review_only"):
                set_session_mode(rt, session_id, "plan")
            if workflow_meta.get("goal_mode") and not workflow_meta.get("read_only_turn") and owner_actions:
                # Inline `/goal` anywhere in a prompt also persists the goal durably!
                from .turn_execution_settlement import persist_inline_goal

                goal_obj = persist_inline_goal(rt, session_id, prompt, str(workflow_meta.get("goal_text") or ""))
                if goal_obj is not None:
                    workflow_prompt = f"[Saved persistent goal `{goal_obj['goal_id']}`]\n" + workflow_prompt
    bot_override = str(getattr(direct_bot, "model_override", "") or "").strip()
    session_model_override = ""
    session_local_only = False
    try:
        sess_row = rt.store.get_session(session_id) if hasattr(rt.store, "get_session") else None
        if isinstance(sess_row, Mapping):
            sess_meta = sess_row.get("metadata") or {}
            session_model_override = str(sess_meta.get("model") or "").strip()
            session_local_only = bool(
                sess_meta.get("local_only") is True or sess_meta.get("privacy_scope") == "local_only"
            )
    except Exception:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        session_model_override = ""
        session_local_only = False
    routing_cfg_pre = rt.routing.load()
    privacy_blocked = not evaluate_cloud_egress(prompt or "", local_only_mode=session_local_only).cloud_allowed
    sensitive_local_required = session_local_only or (
        bool(getattr(routing_cfg_pre, "jev_sensitive_local_only", True))
        and (privacy_blocked or bool(_HIGH_CONFIDENCE_PRIVATE_PAYLOAD_RE.search(prompt or "")))
    )
    from .shared_objectives import brief
    peer_brief = brief(
        rt, run_ctx_initial, agent_id, prompt or "",
        guest or offline or active_char is not None or privacy_blocked or sensitive_local_required
        or bool(_HIGH_CONFIDENCE_PRIVATE_PAYLOAD_RE.search(prompt or "")),
    )
    requested_model_id = (
        str(client_controls.model or "").strip()
        or session_model_override
        or bot_override
        or str(getattr(routing_cfg_pre, "primary", "") or "").strip()
    )
    try:
        turn_model, task_route, exact_selection = resolve_chat_turn_model(
            rt,
            prompt,
            client_controls=client_controls,
            session_model_override=session_model_override,
            bot_override=bot_override,
            direct_bot=direct_bot,
            sensitive_local_required=sensitive_local_required,
            routing_cfg=routing_cfg_pre,
        )
    except (ImportError, OSError, ValueError, RuntimeError, PermissionError) as exc:
        return provider_failure(exc)
    if isinstance(turn_model, UnconfiguredModel):
        if sensitive_local_required:
            return failure("local_model_required")
        return failure("model_unavailable" if client_controls.model else "setup_required")
    if (offline or sensitive_local_required) and not offline_model(turn_model):
        return failure("local_model_required")
    if offline and images:
        return failure("offline_vision")
    turn_model = guard_with_preflight(
        rt,
        turn_model,
        is_autonomous=False,
        allow_local_fallback=not exact_selection,
        allow_provider_failover=not exact_selection,
    )
    base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
    model_id = str(getattr(base_mod, "model_id", base_mod.name))
    routing_snapshot = rt.routing.load()
    active_model_info: dict[str, Any] = {
        "session_id": session_id,
        "model_id": model_id,
        "requested_model": requested_model_id or model_id,
        "session_override_model": session_model_override,
        "provider": infer_model_provider(model_id),
        "route": str(task_route or "default"),
        "saved_primary": str(getattr(routing_snapshot, "primary", "") or "").strip(),
        "fallback_model": str(getattr(routing_snapshot, "fallback", "") or "").strip(),
        "reasoning_effort": str(getattr(routing_snapshot, "reasoning_effort", "medium") or "medium").strip(),
    }
    if isinstance(run_ctx_initial, dict):
        run_ctx_initial["active_model_info"] = dict(active_model_info)
    local_backend = infer_local_model_backend(model_id)
    needs_local_slot = local_backend is not None
    might_use_local = needs_local_slot or hasattr(turn_model, "local_model")
    is_reactive_wake = bool((ACTIVE_RUN_CONTEXT.get() or {}).get("reactive_wake"))
    if not is_reactive_wake:
        rt.governor.begin_owner_work(reason=f"session:{session_id}")
        if getattr(rt, "droid", None) is not None:
            with suppress(Exception):
                rt.droid.reflex.touch(f"owner_turn:{session_id}")
    acquired = False
    turn_tools = None
    try:
        effective_prompt = workflow_prompt or prompt
        saved_imgs = list((ACTIVE_RUN_CONTEXT.get() or {}).get("image_attachments") or [])
        voice_turn = bool((ACTIVE_RUN_CONTEXT.get() or {}).get("voice_mode"))
        if not offline and not images and share_owner_context:
            images, _auto_vision_frame, _ = attach_hot_vision_frame(
                rt,
                prompt=prompt,
                images=images,
                voice_mode=voice_turn,
            )
        if images:
            hub.publish(session_id, "state", {"text": f"Looking at {len(images)} image(s)…"}, generation=generation)
            notes = describe_images(
                rt,
                images,
                hub,
                generation,
                session_id,
                prompt=prompt,
                keep_alive=0 if might_use_local else "2m",
            )
            lines: list[str] = []
            for i, note in enumerate(notes):
                path_hint = ""
                if i < len(saved_imgs) and saved_imgs[i].get("path"):
                    path_hint = f" (saved at {saved_imgs[i]['path']})"
                lines.append(f"[image {i + 1}{path_hint}] {note}")
            block = "\n".join(lines)
            effective_prompt = (
                f"The owner attached {len(images)} image(s). What the vision model sees in them:\n{block}\n\n"
                f"Owner's message: {prompt or '(no text — describe what you see)'}"
            )

        if needs_local_slot:
            acquired, reason = rt.governor.acquire_heavy_model(
                model_id,
                tier=PriorityTier.IDLE_LIFE if is_reactive_wake else PriorityTier.OWNER_WORK,
                owner_tag=session_id,
                estimated_gb=estimate_local_model_gb(model_id, model=base_mod),
                backend=local_backend,
            )
            if not acquired:
                raise RuntimeError(f"Local chat model slot unavailable: {reason}.")
            if hasattr(turn_model, "fallbacks") and getattr(turn_model, "fallbacks", None):
                turn_model = _guard_fallback_legs(
                    turn_model,
                    partial(
                        guard_local_model_port,
                        governor=rt.governor,
                        owner_tag=session_id,
                        is_autonomous=is_reactive_wake,
                    ),
                )
        elif might_use_local or hasattr(turn_model, "fallbacks"):
            turn_model = guard_local_model_port(
                turn_model,
                governor=rt.governor,
                owner_tag=session_id,
                is_autonomous=is_reactive_wake,
            )

        recent_verbatim_newest, digest_prompt_note = collect_hysteresis_history(
            rt, session_id, prompt, effective_prompt, images,
        )

        run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
        embodiment_kind = run_ctx.get("embodiment") or (active_char.avatar_kind if active_char is not None else "flat")
        if share_owner_context:
            prompt_identity = rt.identity.get()
        elif not guest and (active_agent is not None or direct_bot is not None):
            sname = str(getattr(direct_bot, "name", "") or getattr(active_agent, "name", "") or "").strip() or agent_id
            prompt_identity = IdentityProfile(ai_name=sname)
        else:
            prompt_identity = IdentityProfile()
        layered_identity_prompt = compile_layered_system_prompt(
            prompt_identity, character=active_char, agent=active_agent,
            prompt_text=effective_prompt, embodiment_kind=embodiment_kind,
        )
        if direct_bot is not None:
            from ..specialist_workspace import direct_context
            layered_identity_prompt += direct_context(rt, direct_bot, guest)
        owner_memory_block = memory_snapshot_block(rt) if recall else ""
        effective_owner_profile_context = owner_profile_context if share_owner_context else ""

        turn_workspace = workspace_for_session(rt, session_id, require_bound=True)
        turn_tools = offline_tools(rt, turn_workspace, offline, session_id=session_id) if offline else tools_for_workspace(rt, turn_workspace)
        if not guest:
            effective_prompt, _expanded_mentions = expand_file_mentions(effective_prompt, turn_workspace)
        needs_target = (
            share_owner_context and not active_char and not client_controls.system_prompt
            and not (images or saved_imgs or recent_verbatim_newest or digest_prompt_note)
            and effective_prompt == prompt and missing_target(prompt)
        )
        if workflow_meta.get("force_agent_mode") and get_effective_session_mode(rt, session_id) == AgentMode.PLAN:
            set_session_mode(rt, session_id, "agent")
        session_mode = get_effective_session_mode(rt, session_id)
        available_tool_names = [
            str(t.get("name") or "")
            for t in (turn_tools.list_tools() or ())
            if isinstance(t, Mapping) and t.get("name") and t["name"] not in client_controls.disabled_tools
        ]
        if guest:
            available_tool_names = filter_guest_tools(available_tool_names)
        elif not share_owner_context:
            available_tool_names = [name for name in available_tool_names if not requires_owner_context(name)]
        elif not recall:
            available_tool_names = [
                name for name in available_tool_names
                if not name.startswith(("memory_", "learning_")) and name != "execute_with_tools"
            ]
        _chan_ok = (
            not guest and not offline and active_char is None
            and (direct_bot is not None or active_agent is not None or share_owner_context)
            and intake.get("owner_local") is True and intake.get("owner_authenticated") is True
            and not intake.get("reactive_wake") and not client_controls.system_prompt
            and rt.store.awake.chat_settings().get("chat_recall") is True
        )
        tool_gate = ClientToolGate(
            client_controls, turn_tools, scope=None if recall else frozenset(available_tool_names),
            offline=offline, session_id=session_id,
            channel_agent=(agent_id or "jaeger") if _chan_ok else "",
            owner_recall=bool(recall and owner_actions and active_char is None
                              and intake.get("owner_local") is True
                              and intake.get("owner_authenticated") is True
                              and not client_controls.system_prompt),
        )
        available_tool_names = [row["name"] for row in tool_gate.list_tools()]
        is_local_owner_chat = session_id == dispatch_sid and bool(
            OWNER_SCHEDULE_PROPOSAL_ALLOWED.get() or intake.get("owner_local", False)
        )
        promoted_list: list[str] = []
        if (
            owner_actions
            and is_local_owner_chat
            and "propose_work_plan" in available_tool_names
            and (_proactive_initiative_enabled(rt) or bool(workflow_meta.get("workflows")))
        ):
            promoted_list.append("propose_work_plan")
        for tool_name in workflow_meta.get("promoted_tools") or ():
            if tool_name in available_tool_names and tool_name not in promoted_list:
                promoted_list.append(tool_name)
        promoted_tools = tuple(promoted_list)
        remote_aliases = _configured_remote_aliases(rt)
        base_router = DomainToolsetRouter(
            extra_domain_keywords={"remote_nodes": remote_aliases} if remote_aliases else None
        )
        turn_tool_plan, project_context_block, active_task = resolve_turn_toolset_and_context(
            store=rt.store,
            session_id=session_id,
            prompt=effective_prompt,
            turn_workspace=turn_workspace,
            available_tools=available_tool_names,
            guest=guest,
            needs_target=needs_target,
            request_id=str(run_ctx_initial.get("request_id") or ""),
            base_router=base_router,
            max_active=24,
        )
        hint_domains = (
            (str(active_task["domain"]),)
            if isinstance(active_task, Mapping) and active_task.get("domain")
            else ()
        )
        turn_toolset_router: Any = (
            _ScopedToolsetRouter(base_router, promoted=promoted_tools, hint_domains=hint_domains)
            if (promoted_tools or hint_domains)
            else base_router
        )
        if promoted_tools:
            turn_tool_plan = turn_toolset_router.select(
                effective_prompt,
                available_tools=available_tool_names,
                max_active=24,
            )
        domain_guidance_block = compose_domain_prompt(
            turn_tool_plan.domains,
            active_tools=turn_tool_plan.active_tools,
        )
        include_visuals_guide = bool(_VISUAL_PROMPT_RE.search(effective_prompt or ""))
        static_rules = (
            "\n"
            + compose_core_prompt()
            + (("\n" + domain_guidance_block) if domain_guidance_block else "")
        )
        capability_tail = (
            "Offline task. Only workspace file tools and sandboxed shell are available. Do not use external services."
            " If a requested path or action is denied, explain the boundary and stop without substituting another destination or action."
            if offline else compose_capability_tail(build_capability_truth(rt))
        )
        if share_owner_context and not guest and not offline:
            capability_tail += compose_self_assessment(prompt, available_tool_names)
        landmarks_summary = rt.room_landmarks.summarize_room() if share_owner_context and hasattr(rt, "room_landmarks") else ""
        if landmarks_summary:
            capability_tail = capability_tail + "\n" + landmarks_summary
        hook_rules = () if offline else load_shell_hooks(
            rt.state_dir / "hooks.json",
            turn_workspace / ".jaeger" / "hooks.json",
        )
        hook_mw = ShellHookMiddleware(hook_rules, workspace=turn_workspace)
        turn_diff = rt._turn_diffs.setdefault(session_id, TurnDiffTracker())
        rt.checkpoint_manager.new_turn()
        checkpoint_mw = _CheckpointDiffMiddleware(
            session_id=session_id,
            workspace=turn_workspace,
            shadow_store=rt.shadow_checkpoints,
            turn_diff=turn_diff,
            checkpoint_manager=rt.checkpoint_manager,
        )
        progressive_enabled = os.environ.get("JAEGER_ALL_TOOLS", "").strip().lower() not in ("1", "true", "yes")
        from ..routes_session_context import session_disabled_context_ids

        disabled_ctx_ids = session_disabled_context_ids(getattr(rt, "state_dir", None), session_id)
        skills_index_block = (
            skills_index_prompt_block(
                rt,
                workspace=turn_workspace,
                share_owner_context=share_owner_context,
                disabled_ids=disabled_ctx_ids,
            )
            if (not guest and "load_workspace_skill" in available_tool_names)
            else ""
        )
        turn_read_only_override = bool(workflow_meta.get("read_only_turn"))
        turn_extra_allowed_tools = frozenset(workflow_meta.get("extra_allowed_tools") or ())
        effective_effort = str(rt.routing.load().reasoning_effort or "medium").strip().lower()
        if workflow_meta.get("elevate_effort") and effective_effort in ("none", "minimal", "low", "medium"):
            effective_effort = "high"
        if workflow_meta.get("workflows"):
            run_ctx_initial["slash_workflows"] = tuple(workflow_meta["workflows"])
        if workflow_meta.get("plan_review_only"):
            run_ctx_initial["slash_plan_review_only"] = True
        loop = AgentLoop(
            model=turn_model,
            tools=tool_gate,
            memory=rt.memory,
            reliability=rt.reliability,
            events=rt.events,
            middlewares=[
                PlanModeMiddleware(
                    is_read_only=turn_tools.is_read_only,
                    mode_getter=lambda: AgentMode.PLAN if turn_read_only_override else get_effective_session_mode(rt, session_id),
                    extra_allowed_tools=turn_extra_allowed_tools,
                ),
                hook_mw,
                checkpoint_mw,
                *([ClarifyTarget()] if needs_target else []),
                _SseLoopMiddleware(session_id, generation, hub, global_bus=rt.global_bus,
                                   mailbox=rt.coordinator.get_active_mailbox(session_id), model=turn_model),
                ProviderBoundary(),
            ],
            session_id=session_id,
            progressive_tools=progressive_enabled,
            toolset_router=turn_toolset_router,
            max_active_tools=24,
            verify_after_edit=(
                not client_restricted
                and session_mode == AgentMode.AGENT
                and not turn_read_only_override
                and bool(workflow_meta.get("goal_mode") or workflow_meta.get("boost_budget"))
            ),
            workspace=turn_workspace,
            system_prompt=(
                layered_identity_prompt
                + (guest_system_prompt_addendum() if guest else "")
                + ("\nOwner conversation instructions:\n" + client_controls.system_prompt if client_controls.system_prompt else "")
                + {
                    "none": "\nReasoning effort: off. Answer directly and concisely without extended deliberation.",
                    "minimal": "\nReasoning effort: minimal. Use the shortest direct approach to the task.",
                    "low": "\nReasoning effort: low. Use a direct approach to the task.",
                    "medium": "",
                    "high": "\nReasoning effort: high. Examine alternatives and verify important assumptions before answering.",
                    "xhigh": "\nReasoning effort: extra high. Think thoroughly, examine edge cases, and verify every assumption before answering.",
                    "max": "\nReasoning effort: max. Apply deep systematic analysis and verify every assumption and edge case.",
                    "ultra": "\nReasoning effort: ultra. Apply maximum-depth analysis, double-check all edge cases, and verify rigorously.",
                }.get(effective_effort, "")
                + static_rules
                + peer_brief
                + (("\n" + project_context_block) if project_context_block else "")
                + skills_index_block
                + (live_runtime_truth_block(rt, turn_workspace) if share_owner_context and not offline else "")
                + owner_memory_block
                + ("\n" + PROFILE_DIRECTIVE if share_owner_context else "")
                + effective_owner_profile_context
                + ("\nNo target has been specified. Ask one short question about the goal before using tools."
                   if needs_target else "")
                + (
                    "\n" + mode_system_note(session_mode)
                    if session_mode != AgentMode.AGENT
                    else (
                        "\nActive session mode: AGENT — mutating tools are ENABLED (any prior compacted note saying PLAN mode or mutating tools blocked is superseded)."
                        if (
                            workflow_meta.get("force_agent_mode")
                            or "PLAN mode" in digest_prompt_note
                            or any("PLAN mode" in str(m.get("content") or "") for m in recent_verbatim_newest[-6:])
                        )
                        else ""
                    )
                )
                + (authorized_mode_prompt_note(rt) if share_owner_context else "")
            ),
            volatile_system_suffix=(
                (INLINE_VISUALS_PROMPT_GUIDE if include_visuals_guide else "")
                + digest_prompt_note
                + (awareness_brief(rt) if share_owner_context else "")
                + capability_tail
                + "\n"
                + volatile_turn_tail(
                    rt,
                    session_id,
                    prompt,
                    share_owner_context=share_owner_context,
                    recall_lessons=recall,
                    active_model_info=active_model_info,
                )
            ),
        )
        direct_rec = try_direct_authorized_command(rt, prompt) if owner_actions else None
        if direct_rec is not None:
            text = direct_rec.format_chat_report()
            hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
            res_direct: dict[str, Any] = {
                "content": text,
                "verdict": "complete" if direct_rec.status == "verified_success" else direct_rec.status,
                "tool_calls": [],
                "authorized_task": direct_rec.to_dict(),
            }
            rt.global_bus.publish(
                "chat.turn_completed",
                {"session_id": session_id, "verdict": res_direct["verdict"], "tool_calls": 0, "workflow": direct_rec.workflow},
            )
            return res_direct

        turn_budget = client_controls.budget(turn_budget_profile(rt))
        if workflow_meta.get("boost_budget"):
            turn_budget = {
                **turn_budget,
                "max_steps": max(int(turn_budget["max_steps"]), 80),
                "extra_slices": max(int(turn_budget["extra_slices"]), 5 if workflow_meta.get("goal_mode") else 4),
                "max_tool_calls": max(int(turn_budget["max_tool_calls"]), 280 if workflow_meta.get("goal_mode") else 220),
            }
        active_mailbox = rt.coordinator.get_active_mailbox(session_id)
        if hook_rules:
            for outcome in hook_mw.fire_event("UserPromptSubmit", {"session_id": session_id, "prompt": prompt}):
                if outcome.blocked:
                    msg = f"Prompt blocked by lifecycle hook: {outcome.reason}"
                    hub.publish(session_id, "text.delta", {"delta": msg}, generation=generation)
                    return {"content": msg, "verdict": "blocked_by_hook", "tool_calls": []}
        turn_token = _ACTIVE_TURN_CONTEXT.set((session_id, generation))
        turn_started_mono = time.monotonic()
        try:
            with live_events.bind(lambda ev, data: hub.publish(session_id, ev, dict(data), generation=generation)):
                result = loop.run_turn(
                    effective_prompt,
                    user_request=(
                        "" if client_restricted or is_guest_session(session_id) or session_mode != AgentMode.AGENT or turn_read_only_override
                        else prompt
                    ),
                    max_steps=turn_budget["max_steps"],
                    extra_slices=turn_budget["extra_slices"],
                    max_tool_calls=turn_budget["max_tool_calls"],
                    max_read_stall=turn_budget["max_read_stall"],
                    max_mutating_calls_per_step=turn_budget["max_mutating_calls_per_step"],
                    pre_slice_guard=lambda: bool(rt.governor.snapshot().get("estop_active")) or (is_reactive_wake and rt.coordinator.has_queued_owner_run(session_id)),
                    history=loop.select_history(prompt, iter(recent_verbatim_newest)),
                    mailbox=active_mailbox,
                    goal_mode=bool(workflow_meta.get("goal_mode") or (prompt.lstrip().startswith("[Reactive Worker Settlement") and rt.learning.list_goals(status="active"))),
                    allow_continue_after_verify=bool(workflow_meta.get("continue_after_verify") or workflow_meta.get("goal_mode") or prompt.lstrip().startswith("[Reactive Worker Settlement") or (not client_restricted and not guest and session_mode == AgentMode.AGENT and not turn_read_only_override)),
                    auto_continue_multistep=bool(not client_restricted and not guest and session_mode == AgentMode.AGENT and not turn_read_only_override),
                )
        except ProviderFailed as exc:
            return exc.result
        finally:
            _ACTIVE_TURN_CONTEXT.reset(turn_token)
        if hook_rules:
            hook_mw.fire_event(
                "Stop",
                {
                    "session_id": session_id,
                    "verdict": str(result.get("verdict") or ""),
                    "tool_calls": len(result.get("tool_calls") or ()),
                },
            )
        return settle_turn_execution(
            rt,
            session_id=session_id,
            generation=generation,
            hub=hub,
            prompt=prompt,
            effective_prompt=effective_prompt,
            result=result,
            turn_model=turn_model,
            model_id=model_id,
            requested_model_id=requested_model_id,
            task_route=task_route,
            turn_started_mono=turn_started_mono,
            owner_actions=owner_actions,
            reflect=reflect,
        )
    finally:
        try:
            if offline and turn_tools is not None:
                from .worker_terminal import close_offline_terminal

                close_offline_terminal(turn_tools)
        finally:
            if acquired:
                rt.governor.release_heavy_model(model_id)
            if not is_reactive_wake:
                rt.governor.end_owner_work()
            dispatcher = getattr(rt, "board_dispatcher", None)
            if dispatcher is not None and hasattr(dispatcher, "poke"):
                with suppress(Exception):
                    dispatcher.poke()
