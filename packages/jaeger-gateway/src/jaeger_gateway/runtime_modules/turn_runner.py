"""Primary chat turn execution orchestrator (`_chat_goal`, `_turn_budget_profile`, `_execute_turn`)."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import os
import re
import time
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import is_dataclass, replace
from functools import partial
from typing import Any

from jaeger_checkpoints import TurnDiffTracker
from jaeger_cognition import (
    IdentityProfile,
    compile_layered_system_prompt,
)
from jaeger_cognition.owner_model import PROFILE_DIRECTIVE
from jaeger_loop import (
    AgentLoop,
    AgentMode,
    PlanModeMiddleware,
    ShellHookMiddleware,
    load_shell_hooks,
    mode_system_note,
)
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models import (
    estimate_local_model_gb,
    infer_local_model_backend,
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
    compose_core_prompt,
    compose_domain_prompt,
)
from ..sse_middleware import _CheckpointDiffMiddleware, _SseLoopMiddleware
from ..store import MAIN_CHAT_SESSION_ID
from ..stream import SessionEventHub
from ..visuals import INLINE_VISUALS_PROMPT_GUIDE
from . import _ACTIVE_TURN_CONTEXT
from .awareness_onboarding_service import awareness_brief
from .character_catalog_service import (
    CharacterUnavailable,
    resolve_run_character_and_agent,
)
from .execution_mode_service import get_effective_session_mode
from .memory_wiki_service import memory_snapshot_block, skills_index_prompt_block
from .target_clarification import ClarifyTarget, missing_target
from .task_continuity import ScopedToolsetRouter as _ScopedToolsetRouter
from .task_continuity import resolve_turn_toolset_and_context
from .tool_dispatcher import tools_for_workspace, workspace_for_session
from .turn_context_builder import (
    authorized_mode_prompt_note,
    collect_hysteresis_history,
    live_runtime_truth_block,
    try_direct_authorized_command,
    try_slash_command,
    volatile_turn_tail,
)
from .turn_model_router import (
    UnconfiguredModel,
    record_turn_telemetry,
    guard_with_preflight,
    resolve_model_or_tier,
    resolve_turn_model,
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


def _configured_remote_aliases(rt: Any) -> tuple[str, ...]:
    try:
        hosts_fn = getattr(getattr(rt, "remote_hosts", None), "list_public", None)
        if not callable(hosts_fn):
            return ()
        return tuple(
            str(h.get("alias") or "").strip()
            for h in hosts_fn()
            if isinstance(h, Mapping) and h.get("enabled", True) and str(h.get("alias") or "").strip()
        )
    except Exception:  # noqa: BLE001
        return ()


def _proactive_initiative_enabled(rt: Any) -> bool:
    init_obj = getattr(rt, "initiative", None)
    if init_obj is None:
        return False
    if callable(getattr(init_obj, "is_enabled", None)):
        return bool(init_obj.is_enabled())
    if callable(getattr(init_obj, "get_config", None)):
        return bool((init_obj.get_config() or {}).get("enabled"))
    cfg = getattr(init_obj, "config", None)
    return bool(getattr(cfg, "enabled", False)) if cfg is not None else False


def chat_goal(rt: Any, session_id: str, prompt: str, images: list[str] | None) -> dict[str, Any] | None:
    command = prompt.strip()
    if command.startswith("[In character: ") and "]\n\n" in command:
        command = command.split("]\n\n", 1)[1].strip()
    parts = command.split(maxsplit=1)
    if not parts or parts[0].lower() != "/goal":
        return None

    def reply(text: str, verdict: str = "complete") -> dict[str, Any]:
        return {"content": text, "verdict": verdict, "tool_calls": []}

    if not OWNER_SCHEDULE_PROPOSAL_ALLOWED.get():
        return reply("Creating a goal from chat requires owner access on the local Gateway.", "denied")
    if images or len(parts) == 1 or len(parts[1]) > 400:
        return reply("Use `/goal <outcome and how to verify it>` with up to 400 characters of text.")

    rows = rt.store.list_messages(session_id, latest=True, limit=1)
    source = rows[0] if rows and rows[0]["role"] == "user" and rows[0]["content"] == prompt else {}
    request_id = source.get("metadata", {}).get("request_id")
    if not request_id:
        return reply("The Gateway could not link the goal to a saved chat request. Please try again.", "failed")
    goal_id = f"goal_{uuid.uuid5(uuid.NAMESPACE_URL, f'{session_id}:{request_id}').hex}"
    goal = rt.learning.upsert_goal(
        goal_id=goal_id, domain="general", title=parts[1],
        checkpoint={"source": "chat", "session_id": session_id, "message_id": source["id"], "request_id": request_id},
    )
    return {
        **reply(f"Goal saved in **Work** (`{goal.goal_id}`). Open it there to see its status and return to this message."),
        "goal": goal.to_dict(),
    }


def turn_budget_profile(rt: Any) -> dict[str, int]:
    """Scale the bounded agent loop with the owner-selected reasoning effort."""
    effort = str(rt.routing.load().reasoning_effort or "medium").strip().lower()
    profiles = {
        "none": {"max_steps": 10, "extra_slices": 0, "max_tool_calls": 10, "max_read_stall": 4,
                 "max_mutating_calls_per_step": 2},
        "minimal": {"max_steps": 12, "extra_slices": 0, "max_tool_calls": 12, "max_read_stall": 4,
                    "max_mutating_calls_per_step": 2},
        "low": {"max_steps": 16, "extra_slices": 0, "max_tool_calls": 16, "max_read_stall": 4,
                "max_mutating_calls_per_step": 2},
        "medium": {"max_steps": 32, "extra_slices": 1, "max_tool_calls": 40, "max_read_stall": 8,
                   "max_mutating_calls_per_step": 4},
        "high": {"max_steps": 48, "extra_slices": 2, "max_tool_calls": 64, "max_read_stall": 12,
                 "max_mutating_calls_per_step": 8},
        "xhigh": {"max_steps": 56, "extra_slices": 2, "max_tool_calls": 64, "max_read_stall": 12,
                  "max_mutating_calls_per_step": 8},
        "max": {"max_steps": 64, "extra_slices": 2, "max_tool_calls": 64, "max_read_stall": 12,
                "max_mutating_calls_per_step": 8},
        "ultra": {"max_steps": 64, "extra_slices": 2, "max_tool_calls": 64, "max_read_stall": 12,
                  "max_mutating_calls_per_step": 8},
    }
    profile = dict(profiles.get(effort, profiles["medium"]))
    if os.environ.get("JAEGER_MAX_STEPS", "").strip():
        profile["max_steps"] = max(4, min(int(os.environ["JAEGER_MAX_STEPS"]), 64))
    if os.environ.get("JAEGER_MAX_TOOL_CALLS", "").strip():
        profile["max_tool_calls"] = max(4, min(int(os.environ["JAEGER_MAX_TOOL_CALLS"]), 64))
    return profile


def _guard_fallback_legs(turn_model: Any, guard: Any) -> Any:
    """Governor-guard the fallback legs of a local-primary turn model.

    guard_with_preflight wraps the turn model in PreflightGuardedModel, which is
    not a dataclass but forwards fallbacks from the inner model. Calling
    dataclasses.replace on that wrapper raised "TypeError: replace() should be
    called on dataclass instances" and interrupted every local chat turn. Guard
    the legs on the inner dataclass instead and keep the preflight wrapper.
    """
    wrapper = None
    target = turn_model
    if not is_dataclass(target):
        inner = getattr(target, "_inner", None)
        if inner is not None and is_dataclass(inner) and not isinstance(inner, type):
            wrapper, target = target, inner
    if not is_dataclass(target) or isinstance(target, type):
        return turn_model
    fields = set(getattr(target, "__dataclass_fields__", {}))
    updates: dict[str, Any] = {}
    if "fallbacks" in fields:
        updates["fallbacks"] = tuple(guard(fb) for fb in (getattr(target, "fallbacks", ()) or ()))
    if "overflow_fallbacks" in fields:
        updates["overflow_fallbacks"] = tuple(
            guard(fb) for fb in (getattr(target, "overflow_fallbacks", ()) or ())
        )
    if not updates:
        return turn_model
    guarded = replace(target, **updates)
    if wrapper is not None:
        wrapper._inner = guarded
        return turn_model
    return guarded


def execute_turn(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    images: list[str] | None = None,
) -> Mapping[str, Any]:
    # Local-only OpenTelemetry GenAI span for the whole turn (restored wiring from before 966fd4235,
    # which wrapped the Gateway turn in jaeger_events.agent_span). Attributes carry IDs and the
    # verdict only, never prompt text or secrets. Telemetry never breaks a turn.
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
            pass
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
        # Resume the same identity even if the client sends only a session ID.
        # Never route a stale or conflicting selection to a different provider.
        saved_character = str(metadata.get("character_id") or "").strip()
        character_id = run_ctx_initial.get("character_id")
        if saved_character and saved_character != "default":
            if character_id is not None and character_id != saved_character:
                return unavailable("character")
            character_id = saved_character
        saved_agents = {
            str(value).strip().lower()
            for value in (metadata.get("bot_id"), metadata.get("agent_id"))
            if value and value != "default"
        }
        if sid.startswith("sess_bot_"):
            saved_agents.add(sid.removeprefix("sess_bot_"))
        if metadata.get("kind") in ("agent_chat", "bot_dm") and not saved_agents:
            return unavailable("agent")
        agent_id = str(run_ctx_initial.get("agent_id") or "").strip().lower()
        if agent_id:
            saved_agents.add(agent_id)
        if len(saved_agents) > 1 or "" in saved_agents:
            return unavailable("agent")
        agent_id = next(iter(saved_agents), "")

    try:
        active_char, active_agent = resolve_run_character_and_agent(
            rt, character_id=character_id, agent_id=agent_id,
        )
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
    client_restricted = not client_controls.tools_enabled or client_controls.read_only_tools or bool(client_controls.disabled_tools)
    owner_actions = share_owner_context and not client_restricted and not offline
    settings = rt.store.awake.chat_settings() if share_owner_context else {}
    recall = settings.get("chat_recall") is True
    reflect = owner_actions and active_char is None and settings.get("turn_reflection") is True
    goal_reply = rt._chat_goal(session_id, prompt, images) if owner_actions else None
    if goal_reply is not None:
        hub.publish(session_id, "text.delta", {"delta": goal_reply["content"]}, generation=generation)
        return goal_reply
    owner_profile_context = ""
    intake = ACTIVE_RUN_CONTEXT.get() or {}
    if owner_actions and session_id == MAIN_CHAT_SESSION_ID and intake.get("owner_local"):
        try:
            rt.identity.owner_model.observe(prompt, session_id=session_id, message_id=intake.get("message_id"))
            owner_profile_context = rt.identity.owner_model.chat_context()
        except (OSError, ValueError):
            pass
    if share_owner_context and not offline and prompt.lstrip().startswith("/"):
        slash_res = try_slash_command(rt, session_id, prompt, generation, hub)
        if slash_res is not None:
            return slash_res
    bot_override = str(getattr(direct_bot, "model_override", "") or "").strip()
    try:
        if client_controls.capability_tier:
            turn_model, task_route = resolve_turn_model(
                rt, prompt, capability_tier=client_controls.capability_tier,
            )
        elif client_controls.model:
            from jaeger_models import is_capability_tier as _is_cap_tier
            if _is_cap_tier(client_controls.model):
                turn_model, task_route = resolve_turn_model(
                    rt, prompt, capability_tier=client_controls.model,
                )
            else:
                turn_model = rt._build_active_model(explicit_model_id=client_controls.model, allow_fallback=False)
                task_route = "client"
        elif bot_override:
            turn_model, _bot_route = resolve_model_or_tier(rt, bot_override, allow_fallback=True)
            task_route = f"bot:{direct_bot.bot_id}" if _bot_route == "override" else f"bot:{direct_bot.bot_id}:{_bot_route}"
        else:
            turn_model, task_route = resolve_turn_model(rt, prompt)
    except (ImportError, OSError, ValueError, RuntimeError, PermissionError) as exc:
        return provider_failure(exc)
    if isinstance(turn_model, UnconfiguredModel):
        return failure("model_unavailable" if client_controls.model else "setup_required")
    if offline and not offline_model(turn_model):
        return failure("local_model_required")
    if offline and images:
        return failure("offline_vision")
    turn_model = guard_with_preflight(rt, turn_model, is_autonomous=False, allow_local_fallback=True)
    base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
    model_id = str(getattr(base_mod, "model_id", base_mod.name))
    local_backend = infer_local_model_backend(model_id)
    needs_local_slot = local_backend is not None
    might_use_local = needs_local_slot or hasattr(turn_model, "local_model")
    rt.governor.begin_owner_work(reason=f"session:{session_id}")
    if getattr(rt, "droid", None) is not None:
        # Optional reflex telemetry must never interrupt the owner turn.
        with suppress(Exception):
            rt.droid.reflex.touch(f"owner_turn:{session_id}")
    acquired = False
    turn_tools = None
    try:
        effective_prompt = prompt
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
                tier=PriorityTier.OWNER_WORK,
                owner_tag=session_id,
                estimated_gb=estimate_local_model_gb(model_id, model=base_mod),
                backend=local_backend,
            )
            if not acquired:
                raise RuntimeError(f"Local chat model slot unavailable: {reason}.")
            # If a local-primary fallback wrapper also carries local fallback legs, guard those
            # fallback legs so a mid-turn failover can never silently load a second heavy model.
            if hasattr(turn_model, "fallbacks") and getattr(turn_model, "fallbacks", None):
                turn_model = _guard_fallback_legs(
                    turn_model,
                    partial(
                        guard_local_model_port,
                        governor=rt.governor,
                        owner_tag=session_id,
                        is_autonomous=False,
                    ),
                )
        elif might_use_local or hasattr(turn_model, "fallbacks"):
            # Cloud-primary hybrid/fallback models only grab the local heavy-model slot if a local leg executes.
            turn_model = guard_local_model_port(
                turn_model,
                governor=rt.governor,
                owner_tag=session_id,
                is_autonomous=False,
            )

        recent_verbatim_newest, digest_prompt_note = collect_hysteresis_history(
            rt, session_id, prompt, effective_prompt, images,
        )

        run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
        embodiment_kind = run_ctx.get("embodiment") or (active_char.avatar_kind if active_char is not None else "flat")
        layered_identity_prompt = compile_layered_system_prompt(
            rt.identity.get() if share_owner_context else IdentityProfile(),
            character=active_char,
            agent=active_agent,
            prompt_text=effective_prompt,
            embodiment_kind=embodiment_kind,
        )
        if direct_bot is not None and getattr(direct_bot, "instructions", ""):
            layered_identity_prompt = (
                f"{layered_identity_prompt}\n\n"
                f"[Specialist Bot: {direct_bot.name} (@{direct_bot.bot_id})]\n"
                f"{direct_bot.instructions}"
            )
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
        tool_gate = ClientToolGate(
            client_controls, turn_tools, scope=None if recall else frozenset(available_tool_names),
            offline=offline, session_id=session_id,
        )
        available_tool_names = [row["name"] for row in tool_gate.list_tools()]
        is_local_owner_chat = session_id == MAIN_CHAT_SESSION_ID and bool(
            OWNER_SCHEDULE_PROPOSAL_ALLOWED.get() or intake.get("owner_local", False)
        )
        promoted_tools = (
            ("propose_work_plan",)
            if (owner_actions and is_local_owner_chat and "propose_work_plan" in available_tool_names and _proactive_initiative_enabled(rt))
            else ()
        )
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
        loop = AgentLoop(
            model=turn_model,
            tools=tool_gate,
            memory=rt.memory,
            reliability=rt.reliability,
            events=rt.events,
            middlewares=[
                PlanModeMiddleware(
                    is_read_only=turn_tools.is_read_only,
                    mode_getter=lambda: get_effective_session_mode(rt, session_id),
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
                }.get(str(rt.routing.load().reasoning_effort or "medium").strip().lower(), "")
                + static_rules
                + (("\n" + project_context_block) if project_context_block else "")
                + skills_index_block
                + (live_runtime_truth_block(rt, turn_workspace) if share_owner_context and not offline else "")
                + owner_memory_block
                + ("\n" + PROFILE_DIRECTIVE if share_owner_context else "")
                + effective_owner_profile_context
                + ("\nNo target has been specified. Ask one short question about the goal before using tools."
                   if needs_target else "")
                + (("\n" + mode_system_note(session_mode)) if session_mode != AgentMode.AGENT else "")
                + (authorized_mode_prompt_note(rt) if share_owner_context else "")
            ),
            volatile_system_suffix=(
                (INLINE_VISUALS_PROMPT_GUIDE if include_visuals_guide else "")
                + digest_prompt_note
                + (awareness_brief(rt) if share_owner_context else "")
                + capability_tail
                + "\n"
                + volatile_turn_tail(rt, session_id, prompt, share_owner_context=share_owner_context, recall_lessons=recall)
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
            result = loop.run_turn(
                effective_prompt,
                # Only the original request can declare a deliverable. Never parse
                # file mentions, role prompts or attached text as new instructions.
                user_request=(
                    "" if client_restricted or is_guest_session(session_id) or session_mode != AgentMode.AGENT
                    else prompt
                ),
                max_steps=turn_budget["max_steps"],
                extra_slices=turn_budget["extra_slices"],
                max_tool_calls=turn_budget["max_tool_calls"],
                max_read_stall=turn_budget["max_read_stall"],
                max_mutating_calls_per_step=turn_budget["max_mutating_calls_per_step"],
                pre_slice_guard=lambda: bool(rt.governor.snapshot().get("estop_active")),
                history=loop.select_history(prompt, iter(recent_verbatim_newest)),
                mailbox=active_mailbox,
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
        turn_elapsed_ms = int((time.monotonic() - turn_started_mono) * 1000)
        actual_base = getattr(turn_model, 'last_responder', None) or getattr(turn_model, "active_model", turn_model)
        actual_model_id = getattr(actual_base, "model_id", actual_base.name)
        record_turn_telemetry(
            rt,
            model_id=actual_model_id,
            client=actual_base,
            prompt=effective_prompt,
            result=result,
            elapsed_ms=turn_elapsed_ms,
            session_id=session_id,
        )
        result["model_id"] = actual_model_id
        session_auto_comp = int((getattr(rt, "_last_auto_compactions", None) or {}).pop(session_id, 0))
        if session_auto_comp:
            result["context_compactions"] = int(result.get("context_compactions") or 0) + session_auto_comp
            if isinstance(result.get("usage"), dict):
                result["usage"]["context_compactions"] = result["context_compactions"]
        if task_route != "default":
            result["task_route"] = task_route
        recovered = None if not owner_actions or result.get("verdict") != "complete" else rt.authorized_tasks.recover_from_provider_refusal(
            prompt,
            str(result.get("content") or ""),
            tool_calls_count=len(result.get("tool_calls") or ()),
            origin="owner",
        )
        if recovered is not None:
            report = recovered.format_chat_report()
            hub.publish(session_id, "text.delta", {"delta": "\n\n" + report}, generation=generation)
            result["provider_reply"] = result.get("content")
            result["content"] = report
            result["authorized_task"] = recovered.to_dict()
            result["verdict"] = "complete" if recovered.status == "verified_success" else recovered.status
        rt.nudges.record_turn(
            session_id,
            tool_calls=len(result.get("tool_calls") or ()),
            verdict=str(result.get("verdict") or ""),
        )
        if reflect and rt.store.awake.chat_settings()["turn_reflection"] is True:
            rt.reflector.schedule_reflection(
                prompt=prompt,
                result=result,
                session_id=session_id,
                source="owner_turn",
            )
        rt.global_bus.publish(
            "chat.turn_completed",
            {"session_id": session_id, "verdict": str(result.get("verdict") or ""), "tool_calls": len(result.get("tool_calls") or ())},
        )
        return result
    finally:
        try:
            if offline and turn_tools is not None:
                from .worker_terminal import close_offline_terminal

                close_offline_terminal(turn_tools)
        finally:
            if acquired:
                rt.governor.release_heavy_model(model_id)
            rt.governor.end_owner_work()
