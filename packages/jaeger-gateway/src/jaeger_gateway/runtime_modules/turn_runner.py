"""Primary chat turn execution orchestrator (`_chat_goal`, `_turn_budget_profile`, `_execute_turn`)."""

from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any, Mapping

from jaeger_cognition import compile_layered_system_prompt, compile_project_context_block
from jaeger_cognition.owner_model import PROFILE_DIRECTIVE
from jaeger_checkpoints import TurnDiffTracker
from jaeger_loop import (
    PLAN_MODE_SYSTEM_NOTE,
    AgentLoop,
    AgentMode,
    PlanModeMiddleware,
    ShellHookMiddleware,
    load_shell_hooks,
)
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models import (
    OllamaModel,
    build_default_model,
    estimate_local_model_gb,
    infer_local_model_backend,
)
from jaeger_orchestration import PriorityTier
from jaeger_tools import expand_file_mentions

from ..client_controls import ClientControls, ClientToolGate
from ..coordinator import ACTIVE_RUN_CONTEXT, OWNER_SCHEDULE_PROPOSAL_ALLOWED
from ..diagnostics_service import build_capability_truth
from ..multimodal_turn import attach_hot_vision_frame
from ..prompt_composer import compose_capability_tail, compose_core_prompt, compose_domain_prompt
from ..sse_middleware import _CheckpointDiffMiddleware, _SseLoopMiddleware
from ..store import MAIN_CHAT_SESSION_ID
from ..stream import SessionEventHub
from ..visuals import INLINE_VISUALS_PROMPT_GUIDE
from . import _ACTIVE_TURN_CONTEXT
from .awareness_onboarding_service import awareness_brief
from .character_catalog_service import resolve_run_character_and_agent
from .execution_mode_service import get_effective_session_mode
from .memory_wiki_service import memory_snapshot_block
try:
    from ..auth.guest_profile import filter_guest_tools, guest_system_prompt_addendum, is_guest_session
except ImportError:
    def is_guest_session(_session_id: str | None) -> bool:
        return False

    def filter_guest_tools(names: Any) -> list[str]:
        return list(names)

    def guest_system_prompt_addendum() -> str:
        return ""
from .tool_dispatcher import tools_for_workspace, workspace_for_session
from .turn_context_builder import (
    authorized_mode_prompt_note,
    collect_hysteresis_history,
    live_runtime_truth_block,
    try_direct_authorized_command,
    try_slash_command,
    volatile_turn_tail,
)
from .turn_model_router import record_turn_telemetry, resolve_turn_model
from .vision_inference_service import describe_images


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


class _ScopedToolsetRouter:
    """Wrap DomainToolsetRouter to promote turn-eligible tools (<= max_active) consistently."""

    def __init__(self, base: DomainToolsetRouter, promoted: tuple[str, ...] = ()) -> None:
        self._base = base
        self._promoted = tuple(p for p in promoted if p)

    def select(
        self,
        prompt_text: str,
        *,
        available_tools: Any,
        max_active: int = 24,
        max_domains: int = 2,
    ) -> Any:
        plan = self._base.select(
            prompt_text,
            available_tools=available_tools,
            max_active=max_active,
            max_domains=max_domains,
        )
        if not self._promoted:
            return plan
        avail = [str(t).strip() for t in available_tools if str(t or "").strip()]
        avail_set = set(avail)
        active = list(plan.active_tools)
        cap = max(6, min(int(max_active), 32))
        for name in self._promoted:
            if name in avail_set and name not in active:
                if len(active) >= cap:
                    evict_idx = next(
                        (i for i in range(len(active) - 1, -1, -1) if active[i] not in ("tool_search", "tool_describe", "tool_call")),
                        None,
                    )
                    if evict_idx is not None:
                        active.pop(evict_idx)
                if len(active) < cap:
                    active.append(name)
        active_set = set(active)
        deferred = tuple(t for t in avail if t not in active_set)
        return type(plan)(domains=plan.domains, active_tools=tuple(active), deferred_tools=deferred)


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
        "low": {"max_steps": 12, "extra_slices": 0, "max_tool_calls": 12, "max_read_stall": 4,
                "max_mutating_calls_per_step": 2},
        "medium": {"max_steps": 32, "extra_slices": 1, "max_tool_calls": 40, "max_read_stall": 8,
                   "max_mutating_calls_per_step": 4},
        "high": {"max_steps": 48, "extra_slices": 2, "max_tool_calls": 64, "max_read_stall": 12,
                 "max_mutating_calls_per_step": 8},
    }
    profile = dict(profiles.get(effort, profiles["medium"]))
    if os.environ.get("JAEGER_MAX_STEPS", "").strip():
        profile["max_steps"] = max(4, min(int(os.environ["JAEGER_MAX_STEPS"]), 64))
    if os.environ.get("JAEGER_MAX_TOOL_CALLS", "").strip():
        profile["max_tool_calls"] = max(4, min(int(os.environ["JAEGER_MAX_TOOL_CALLS"]), 64))
    return profile


def execute_turn(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    images: list[str] | None = None,
) -> Mapping[str, Any]:
    from .acp_turn_runner import execute_acp_bot_turn, resolve_acp_bot_for_turn
    from .subagent_loop_builder import guard_local_model_port

    run_ctx_initial = ACTIVE_RUN_CONTEXT.get() or {}
    acp_bot = resolve_acp_bot_for_turn(rt, session_id, run_ctx_initial)
    if acp_bot is not None:
        return execute_acp_bot_turn(rt, acp_bot, session_id, prompt, generation, hub)

    direct_bot = None
    if hasattr(rt, "bot_roster") and rt.bot_roster is not None:
        bot_lookup = (
            session_id[len("sess_bot_") :].strip().lower()
            if str(session_id or "").startswith("sess_bot_")
            else str(run_ctx_initial.get("agent_id") or "").strip().lower()
        )
        if bot_lookup:
            cand_bot = rt.bot_roster.get(bot_lookup)
            if cand_bot is not None and getattr(cand_bot, "enabled", True) and getattr(cand_bot, "backend", "jaeger_loop") != "acp":
                direct_bot = cand_bot

    client_controls = ClientControls.parse((ACTIVE_RUN_CONTEXT.get() or {}).get("client_controls"))
    client_restricted = not client_controls.tools_enabled or client_controls.read_only_tools or bool(client_controls.disabled_tools)
    goal_reply = None if client_restricted else rt._chat_goal(session_id, prompt, images)
    if goal_reply is not None:
        hub.publish(session_id, "text.delta", {"delta": goal_reply["content"]}, generation=generation)
        return goal_reply
    owner_profile_context = ""
    intake = ACTIVE_RUN_CONTEXT.get() or {}
    if not client_restricted and session_id == MAIN_CHAT_SESSION_ID and intake.get("owner_local"):
        try:
            rt.identity.owner_model.observe(prompt, session_id=session_id, message_id=intake.get("message_id"))
            owner_profile_context = rt.identity.owner_model.chat_context()
        except (OSError, ValueError):
            pass
    rt.governor.begin_owner_work(reason=f"session:{session_id}")
    if getattr(rt, "droid", None) is not None:
        try:
            rt.droid.reflex.touch(f"owner_turn:{session_id}")
        except Exception:  # noqa: BLE001
            pass
    turn_model, task_route = resolve_turn_model(rt, prompt)
    bot_override = str(getattr(direct_bot, "model_override", "") or "").strip() if direct_bot is not None else ""
    if client_controls.model:
        turn_model = rt._build_active_model(explicit_model_id=client_controls.model, allow_fallback=False)
        task_route = "client"
    elif bot_override:
        turn_model = build_default_model(model=bot_override)
        task_route = f"bot:{direct_bot.bot_id}"
    base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
    model_id = str(getattr(base_mod, "model_id", base_mod.name))
    local_backend = infer_local_model_backend(model_id)
    needs_local_slot = local_backend is not None
    might_use_local = needs_local_slot or hasattr(turn_model, "local_model")
    acquired = False
    try:
        effective_prompt = prompt
        saved_imgs = list((ACTIVE_RUN_CONTEXT.get() or {}).get("image_attachments") or [])
        voice_turn = bool((ACTIVE_RUN_CONTEXT.get() or {}).get("voice_mode"))
        if not images:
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
                estimated_gb=estimate_local_model_gb(model_id),
                backend=local_backend,
            )
            if not acquired:
                raise RuntimeError(f"Local chat model slot unavailable: {reason}.")
            # If a local-primary fallback wrapper also carries local fallback legs, guard those
            # fallback legs so a mid-turn failover can never silently load a second heavy model.
            if hasattr(turn_model, "fallbacks") and getattr(turn_model, "fallbacks", None):
                from dataclasses import replace as _dc_replace

                turn_model = _dc_replace(
                    turn_model,
                    fallbacks=tuple(
                        guard_local_model_port(fb, governor=rt.governor, owner_tag=session_id, is_autonomous=False)
                        for fb in turn_model.fallbacks
                    ),
                    overflow_fallbacks=tuple(
                        guard_local_model_port(fb, governor=rt.governor, owner_tag=session_id, is_autonomous=False)
                        for fb in getattr(turn_model, "overflow_fallbacks", ())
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
        active_char, active_agent = resolve_run_character_and_agent(
            rt,
            character_id=run_ctx.get("character_id"),
            agent_id=run_ctx.get("agent_id"),
        )
        embodiment_kind = run_ctx.get("embodiment") or (active_char.avatar_kind if active_char is not None else "flat")
        layered_identity_prompt = compile_layered_system_prompt(
            rt.identity.get(),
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
        share_owner_context = active_char is None or active_char.share_owner_memory
        owner_memory_block = memory_snapshot_block(rt) if share_owner_context else ""
        effective_owner_profile_context = owner_profile_context if share_owner_context else ""

        turn_workspace = workspace_for_session(rt, session_id)
        turn_tools = tools_for_workspace(rt, turn_workspace)
        effective_prompt, _expanded_mentions = expand_file_mentions(effective_prompt, turn_workspace)
        session_mode = get_effective_session_mode(rt, session_id)
        available_tool_names = [
            str(t.get("name") or "")
            for t in (turn_tools.list_tools() or ())
            if isinstance(t, Mapping) and t.get("name")
        ]
        if is_guest_session(session_id):
            available_tool_names = filter_guest_tools(available_tool_names)
        is_local_owner_chat = session_id == MAIN_CHAT_SESSION_ID and bool(
            OWNER_SCHEDULE_PROPOSAL_ALLOWED.get() or intake.get("owner_local", False)
        )
        promoted_tools = (
            ("propose_work_plan",)
            if (not client_restricted and is_local_owner_chat and "propose_work_plan" in available_tool_names and _proactive_initiative_enabled(rt))
            else ()
        )
        remote_aliases = _configured_remote_aliases(rt)
        base_router = DomainToolsetRouter(
            extra_domain_keywords={"remote_nodes": remote_aliases} if remote_aliases else None
        )
        turn_toolset_router: Any = _ScopedToolsetRouter(base_router, promoted=promoted_tools) if promoted_tools else base_router
        turn_tool_plan = turn_toolset_router.select(
            effective_prompt,
            available_tools=available_tool_names,
            max_active=24,
        )
        # Only load repo AGENTS.md / project instructions on coding/workspace turns (saves ~1,800 chars on personal chat)
        project_context_block = (
            compile_project_context_block(turn_workspace)
            if "coding_workspace" in turn_tool_plan.domains
            else ""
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
            + (INLINE_VISUALS_PROMPT_GUIDE if include_visuals_guide else "")
        )
        capability_tail = compose_capability_tail(build_capability_truth(rt))
        landmarks_summary = rt.room_landmarks.summarize_room() if hasattr(rt, "room_landmarks") else ""
        if landmarks_summary:
            capability_tail = capability_tail + "\n" + landmarks_summary
        hook_rules = load_shell_hooks(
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
        loop = AgentLoop(
            model=turn_model,
            tools=turn_tools,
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
                _SseLoopMiddleware(session_id, generation, hub, global_bus=rt.global_bus,
                                   mailbox=rt.coordinator.get_active_mailbox(session_id), model=turn_model),
                ClientToolGate(client_controls, turn_tools),
            ],
            session_id=session_id,
            verify_after_edit=True,
            progressive_tools=progressive_enabled,
            toolset_router=turn_toolset_router,
            max_active_tools=24,
            workspace=turn_workspace,
            system_prompt=(
                layered_identity_prompt
                + (guest_system_prompt_addendum() if is_guest_session(session_id) else "")
                + ("\nOwner conversation instructions:\n" + client_controls.system_prompt if client_controls.system_prompt else "")
                + {"low": "\nReasoning effort: low. Use a direct approach to the task.",
                   "medium": "",
                   "high": "\nReasoning effort: high. Examine alternatives and verify important assumptions before answering."}[rt.routing.load().reasoning_effort]
                + static_rules
                + (("\n" + project_context_block) if project_context_block else "")
                + live_runtime_truth_block(rt, turn_workspace)
                + owner_memory_block
                + "\n" + PROFILE_DIRECTIVE
                + effective_owner_profile_context
                + digest_prompt_note
                + (("\n" + PLAN_MODE_SYSTEM_NOTE) if session_mode == AgentMode.PLAN else "")
                + authorized_mode_prompt_note(rt)
            ),
            volatile_system_suffix=(
                awareness_brief(rt)
                + capability_tail
                + "\n"
                + volatile_turn_tail(rt, session_id, prompt)
            ),
        )
        slash_res = try_slash_command(rt, session_id, prompt, generation, hub)
        if slash_res is not None:
            return slash_res

        direct_rec = None if client_restricted else try_direct_authorized_command(rt, prompt)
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
                max_steps=turn_budget["max_steps"],
                extra_slices=turn_budget["extra_slices"],
                max_tool_calls=turn_budget["max_tool_calls"],
                max_read_stall=turn_budget["max_read_stall"],
                max_mutating_calls_per_step=turn_budget["max_mutating_calls_per_step"],
                pre_slice_guard=lambda: bool(rt.governor.snapshot().get("estop_active")),
                history=loop.select_history(prompt, iter(recent_verbatim_newest)),
                mailbox=active_mailbox,
            )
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
        actual_base = getattr(turn_model, "active_model", turn_model)
        actual_model_id = getattr(actual_base, "model_id", actual_base.name)
        record_turn_telemetry(
            rt,
            model_id=actual_model_id,
            prompt=effective_prompt,
            result=result,
            elapsed_ms=turn_elapsed_ms,
            session_id=session_id,
        )
        if task_route != "default":
            result["task_route"] = task_route
            result["model_id"] = actual_model_id
        recovered = None if client_restricted else rt.authorized_tasks.recover_from_provider_refusal(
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
        if not client_restricted:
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
        if acquired:
            rt.governor.release_heavy_model(model_id)
        rt.governor.end_owner_work()
