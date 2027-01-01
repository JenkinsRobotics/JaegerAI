"""Governed AgentLoop tool execution for authenticated local Group Chat turns (JAI-004).

Keeps group chat execution strictly fail-closed while enforcing Phase 3 genuine agent
independence:
- Only owner-authenticated local turns with tools enabled and no Round Table locks get tools.
- Relayed peer/channel messages (owner_authenticated=False) NEVER receive tool privileges.
- Enforces each agent's individual `read_only`, `disabled_tools`, `tool_scope`, room
  `tool_permission`, `requires_owner_context` exclusion, and session `/plan`/`/chat` mode.
- Broadcast turns guard against duplicate concurrent file mutations by secondary responders.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from jaeger_events import EventBus
from jaeger_loop import AgentLoop
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models import estimate_local_model_gb, infer_local_model_backend
from jaeger_models.invocation import complete_model
from jaeger_orchestration import PriorityTier
from jaeger_reliability import ReliabilityEngine

from ..client_controls import (
    ClientControls,
    ClientToolGate,
    offline_tools,
    requires_owner_context,
)
from ..group_settings import GroupRoomSettings
from ..sse_middleware import _TRUSTED_SUPERVISED_SESSION
from ..stream import SessionEventHub
from .group_progress import group_verdict, progress_for
from .group_recovery import ReviewReader, review_slices, unattended_review
from .subagent_loop_builder import guard_local_model_port
from .tool_dispatcher import tools_for_workspace, workspace_for_session

logger = logging.getLogger(__name__)

# Tools that must NEVER be exposed inside group chat turns (Main-Chat-only or private DM recall).
_GROUP_FORBIDDEN_TOOLS = frozenset({
    "chat_tasks",
    "chat_task_control",
    "session_search",
    "session_reset",
})

# Coordination/delegation tools reserved for the primary coordinator (jaeger/Ares) in group chats.
_PRIMARY_ONLY_GROUP_TOOLS = frozenset({
    "delegate_task",
    "spawn_agent",
    "coordinate_bots",
    "execute_with_tools",
})

_MUTATING_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "apply_patch",
    "delete_file",
    "shell",
    "execute_code",
})


def _resolve_group_workspace_and_tools(rt: Any, session_id: str, offline: str, prompt: str = "") -> tuple[Path | None, Any]:
    workspace: Path | None = None
    try:
        workspace = workspace_for_session(rt, session_id, require_bound=False)
    except Exception:
        logger.debug("workspace_for_session fallback in group chat for %s", session_id, exc_info=True)
    if workspace is None:
        raw_ws = getattr(rt, "workspace", None)
        if raw_ws is not None:
            workspace = Path(raw_ws)
    tools: Any = None
    if workspace is not None:
        try:
            tools = (
                offline_tools(rt, workspace, offline, session_id=session_id, prompt=prompt)
                if offline
                else tools_for_workspace(rt, workspace)
            )
        except Exception:
            logger.debug("tools_for_workspace fallback in group chat for %s", session_id, exc_info=True)
    if tools is None:
        tools = getattr(rt, "tools", None)
    return workspace, tools


def _session_interactive_mode(rt: Any, session_id: str) -> str:
    try:
        from .execution_mode_service import get_effective_session_mode

        mode = get_effective_session_mode(rt, session_id)
        val = str(getattr(mode, "value", mode) or "agent").strip().lower()
        return val
    except Exception:
        logger.debug("session_mode lookup fallback for %s", session_id, exc_info=True)
        return "chat"


def can_use_group_tools(
    rt: Any,
    run_ctx: Mapping[str, Any],
    client_controls: ClientControls,
    *,
    locks: Any,
    session_id: str,
    offline: str,
) -> bool:
    """Return True only for authenticated local owner group turns with a real executable tool registry."""
    if locks is not None:
        return False
    if run_ctx.get("owner_authenticated") is not True:
        return False
    if run_ctx.get("reactive_wake") or client_controls.system_prompt:
        return False
    if not client_controls.tools_enabled:
        return False
    if _session_interactive_mode(rt, session_id) == "chat":
        return False
    _ws, tools = _resolve_group_workspace_and_tools(rt, session_id, offline)
    if tools is None or not callable(getattr(tools, "execute", None)):
        return False
    list_fn = getattr(tools, "list_tools", None)
    if not callable(list_fn):
        return False
    return bool(list_fn())


def _member_tool_scope(
    tools: Any,
    *,
    member: Any,
    disabled: tuple[str, ...],
) -> frozenset[str]:
    is_primary = bool(getattr(member, "is_primary", False))
    member_disabled = set(getattr(member, "disabled_tools", ()) or ())
    disabled_set = set(disabled) | member_disabled
    explicit_scope = set(getattr(member, "tool_scope", ()) or ())

    names: set[str] = set()
    for row in tools.list_tools() or ():
        if not isinstance(row, Mapping):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name in _GROUP_FORBIDDEN_TOOLS or name in disabled_set:
            continue
        if not is_primary and (name in _PRIMARY_ONLY_GROUP_TOOLS or requires_owner_context(name)):
            continue
        if explicit_scope and name not in explicit_scope:
            continue
        names.add(name)
    return frozenset(names)


def _format_group_loop_prompt(
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    *,
    peer_followup_from: str = "",
) -> str:
    if not turn_history:
        return ""
    latest = str(turn_history[-1].get("content") or "").strip()
    prior_lines = [
        f"({row.get('role', 'user')}) {str(row.get('content') or '').strip()}"
        for row in turn_history[:-1][-14:]
        if str(row.get("content") or "").strip()
    ]
    sections: list[str] = []
    if prior_lines:
        sections.append("<recent_group_transcript>\n" + "\n".join(prior_lines) + "\n</recent_group_transcript>")
    if prior_actions:
        sections.append(
            "<this_turn_teammate_actions>\n"
            + "\n".join(prior_actions)
            + "\nDo not repeat edits, commands, or assignments already completed above; "
            "independently verify or handle only remaining work.\n"
            "</this_turn_teammate_actions>"
        )
    if peer_followup_from:
        sections.append(
            f"<peer_followup>\n{peer_followup_from} directly addressed you in this room. "
            "Answer their concrete question, blocker, or handoff concisely and take only the specific "
            "action needed next. Do not repeat full status tables already posted to the owner.\n</peer_followup>"
        )
    sections.append(latest)
    return "\n\n".join(sections)


_PEER_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._-])@([A-Za-z0-9][A-Za-z0-9_-]{0,48})")
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|`[^`]+`")


def extract_peer_followup_targets(
    reply_text: str,
    *,
    speaker: Any,
    members: Sequence[Any],
) -> list[Any]:
    """Return distinct group members explicitly @mentioned by another member for a direct follow-up."""
    cleaned = _CODE_BLOCK_RE.sub(" ", str(reply_text or ""))
    tokens = [m.group(1).strip().lower() for m in _PEER_MENTION_RE.finditer(cleaned)]
    if not tokens:
        return []
    speaker_id = str(getattr(speaker, "member_id", "") or "").strip().lower()
    targets: list[Any] = []
    seen: set[str] = {speaker_id}
    for tok in tokens:
        clean_tok = re.sub(r"[^a-z0-9_-]+", "", tok)
        for member in members:
            mid = str(getattr(member, "member_id", "") or "").strip().lower()
            if not mid or mid in seen:
                continue
            dname = re.sub(r"[^a-z0-9_-]+", "", str(getattr(member, "display_name", "") or "").strip().lower())
            aliases = {mid, dname, *(str(a).strip().lower() for a in (getattr(member, "aliases", ()) or ()))}
            if getattr(member, "is_primary", False):
                aliases.update({"jaeger", "chief", "ares", "primary"})
            aliases.discard("")
            if tok in aliases or clean_tok in aliases:
                seen.add(mid)
                targets.append(member)
                break
    return targets


def enqueue_peer_followups(
    queue: list[tuple[Any, int, str]],
    *,
    reply_text: str,
    member: Any,
    members: Sequence[Any],
    hop: int,
    max_hops: int,
    turns_per_member: Mapping[str, int],
    max_turns_per_member: int,
    replies_count: int,
    max_total_turns: int,
    muted_ids: frozenset[str] = frozenset(),
) -> None:
    """Append bounded peer follow-up turns when a reply explicitly @mentions another member."""
    if hop >= max_hops or reply_text.startswith("(Could not reply"):
        return
    queued_index = {q[0].member_id: idx for idx, q in enumerate(queue)}
    for target in extract_peer_followup_targets(reply_text, speaker=member, members=members):
        if target.member_id.lower() in muted_ids:
            continue
        if target.member_id in queued_index:
            idx = queued_index[target.member_id]
            existing_target, existing_hop, existing_trigger = queue[idx]
            if not existing_trigger:
                queue[idx] = (existing_target, max(existing_hop, hop + 1), member.display_name)
            continue
        if (
            turns_per_member.get(target.member_id, 0) < max_turns_per_member
            and replies_count + len(queue) < max_total_turns
        ):
            queue.append((target, hop + 1, member.display_name))
            queued_index[target.member_id] = len(queue) - 1


def resolve_group_turn_model_or_error(
    rt: Any,
    member: Any,
    *,
    resolver: Any,
    prompt: str,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
    has_replies: bool,
    provider_failure_fn: Any,
    failure_fn: Any,
    unconfigured_cls: type,
    room_agent_model: str = "",
) -> tuple[Any, str, dict[str, Any] | None]:
    """Resolve one group member's model or return a fatal failure dict when no replies exist yet."""
    try:
        try:
            turn_model, model_id = resolver(
                rt, member, prompt=prompt, client_controls=client_controls,
                session_model_override=session_model_override, offline=offline,
                room_agent_model=room_agent_model,
            )
        except TypeError:
            turn_model, model_id = resolver(
                rt, member, prompt=prompt, client_controls=client_controls,
                session_model_override=session_model_override, offline=offline,
            )
    except (ImportError, OSError, ValueError, RuntimeError, PermissionError) as exc:
        if not has_replies:
            return None, "", provider_failure_fn(exc)
        logger.warning("Group member %s model resolution failed: %s", member.member_id, exc)
        return None, "", None
    if turn_model is None and model_id == "local_model_required":
        return (None, "", failure_fn("local_model_required")) if not has_replies else (None, "", None)
    if isinstance(turn_model, unconfigured_cls):
        err = "model_unavailable" if (client_controls.model or room_agent_model) else "setup_required"
        return (None, "", failure_fn(err)) if not has_replies else (None, "", None)
    return turn_model, model_id, None


def _session_mailbox(rt: Any, session_id: str) -> Any:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None)
    if isinstance(mailboxes, Mapping):
        return mailboxes.get(session_id)
    return None


def _cross_room_recall_enabled(rt: Any, offline: str, settings: GroupRoomSettings | None) -> bool:
    if offline:
        return False
    mode = settings.cross_room_memory if settings is not None else "opt_in"
    if mode == "off":
        return False
    if mode == "on":
        return True
    store = getattr(rt, "store", None)
    awake = getattr(store, "awake", None)
    if awake is None or not callable(getattr(awake, "chat_settings", None)):
        return False
    try:
        return awake.chat_settings().get("chat_recall") is True
    except Exception:
        logger.debug("chat_settings check failed in group tool executor", exc_info=True)
        return False


def _extract_tool_counts(tool_calls: list[dict[str, Any]]) -> tuple[int, int, int]:
    ok_calls = 0
    failed_calls = 0
    mutating_calls = 0
    for tc in tool_calls:
        if not isinstance(tc, Mapping):
            continue
        ok = tc.get("ok") is not False
        if ok:
            ok_calls += 1
            if str(tc.get("tool") or "").strip() in _MUTATING_TOOL_NAMES:
                mutating_calls += 1
        else:
            failed_calls += 1
    return ok_calls, failed_calls, mutating_calls


def group_turn_budget(rt: Any, controls: ClientControls, primary: bool) -> dict[str, int]:
    """Honor owner effort and narrower per-client limits without multiplying the room budget."""
    from .turn_execution_settlement import turn_budget_profile

    profile = controls.budget(turn_budget_profile(rt))
    return {
        "max_steps": min(profile["max_steps"], 40 if primary else 16),
        "max_tool_calls": min(profile["max_tool_calls"], 40),
    }


def run_group_member_with_tools(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    hub: SessionEventHub,
    member: Any,
    turn_model: Any,
    sys_prompt: str,
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    prior_mutating_calls: int,
    explicit_mention: bool,
    client_controls: ClientControls,
    offline: str,
    stopped: Any,
    user_request: str | None = None,
    peer_followup_from: str = "",
    settings: GroupRoomSettings | None = None,
    allow_collab_writes: bool = False,
    complete_fn: Any = complete_model,
) -> dict[str, Any]:
    """Execute one group member turn through a governed, live-streamed AgentLoop."""
    workspace, base_tools = _resolve_group_workspace_and_tools(rt, session_id, offline, user_request or "")
    is_primary = bool(getattr(member, "is_primary", False))
    agent_cfg = settings.agent_config(member.member_id) if settings is not None else None
    tool_perm = agent_cfg.tool_permission if agent_cfg is not None else "default"
    sess_mode = _session_interactive_mode(rt, session_id)

    member_controls = client_controls
    force_read_only = (
        bool(getattr(member, "read_only", False))
        or tool_perm == "read_only"
        or sess_mode == "plan"
        or (prior_mutating_calls > 0 and not explicit_mention)
        or (bool(peer_followup_from) and not is_primary and not allow_collab_writes)
    )
    if sess_mode == "chat":
        member_controls = replace(client_controls, tools_enabled=False)
    elif force_read_only:
        member_controls = replace(client_controls, read_only_tools=True)

    scope = _member_tool_scope(
        base_tools,
        member=member,
        disabled=member_controls.disabled_tools,
    )
    channel_agent = member.member_id if _cross_room_recall_enabled(rt, offline, settings) else ""
    automatic = member_controls.read_only_tools and unattended_review(user_request or "") and not peer_followup_from
    if automatic:
        scope = frozenset(scope & {"read_file"})
    gate = ReviewReader if automatic else ClientToolGate
    tool_gate = gate(
        member_controls,
        base_tools,
        scope=scope,
        offline=offline,
        session_id=session_id,
        channel_agent=channel_agent,
        owner_recall=False,
    )

    bus = EventBus()

    def _on_tool_start(ev: Any) -> None:
        payload = dict(ev.payload or {})
        hub.publish(
            session_id,
            "tool.started",
            {
                "tool": str(payload.get("tool") or ""),
                "sender_id": member.member_id,
                "sender_name": member.display_name,
            },
            generation=generation,
        )

    def _on_tool_result(ev: Any) -> None:
        payload = dict(ev.payload or {})
        hub.publish(
            session_id,
            "tool.completed",
            {
                "tool": str(payload.get("tool") or ""),
                "ok": bool(payload.get("ok", False)),
                "sender_id": member.member_id,
                "sender_name": member.display_name,
            },
            generation=generation,
        )

    bus.subscribe("tool.start", _on_tool_start)
    bus.subscribe("tool.result", _on_tool_result)

    loop = AgentLoop(
        model=turn_model,
        tools=tool_gate,
        reliability=ReliabilityEngine(repeat_threshold=3),
        events=bus,
        system_prompt=sys_prompt,
        session_id=session_id,
        name=f"group:{member.member_id}",
        progressive_tools=True,
        toolset_router=DomainToolsetRouter(),
        max_active_tools=24,
        workspace=workspace,
    )
    loop_prompt = _format_group_loop_prompt(
        turn_history,
        prior_actions,
        peer_followup_from=peer_followup_from,
    )
    if prior_mutating_calls and not explicit_mention:
        # The second speaker must verify the change, never satisfy a second edit obligation.
        user_request = "Independently verify the prior work using read-only tools. Report gaps."
        loop_prompt += "\n\nYour assignment: " + user_request
    sup_tok = _TRUSTED_SUPERVISED_SESSION.set(session_id) if is_primary else None
    try:
        budget = group_turn_budget(rt, member_controls, is_primary)
        guard = stopped
        if isinstance(tool_gate, ReviewReader):
            budget = review_slices(rt, member_controls, budget, is_primary)

            def guard():
                if _session_interactive_mode(rt, session_id) == "chat":
                    tool_gate.blocker = "Review paused because Chat mode is active."
                    return True
                return tool_gate.checkpoint(rt, member.member_id, stopped)

        raw = loop.run_turn(
            loop_prompt, user_request=user_request,
            max_steps=budget["max_steps"], extra_slices=budget.get("extra_slices", 0),
            max_tool_calls=budget["max_tool_calls"], allow_continue_after_verify=automatic,
            max_read_stall=32 if automatic else 8,
            mailbox=_session_mailbox(rt, session_id), pre_slice_guard=guard,
        )
    finally:
        if sup_tok is not None:
            _TRUSTED_SUPERVISED_SESSION.reset(sup_tok)
    blocker = tool_gate.blocker if isinstance(tool_gate, ReviewReader) else ""
    tool_calls = list(raw.get("tool_calls") or [])
    ok_calls, failed_calls, mutating_calls = _extract_tool_counts(tool_calls)
    return {
        "content": blocker or str(raw.get("content") or "").strip(),
        "usage": dict(raw.get("usage") or {}),
        "verdict": "incomplete" if blocker else str(raw.get("verdict") or "complete"),
        "tool_calls": tool_calls,
        "unattended_review": automatic,
        "review_checkpoints": tool_gate.checkpoints if isinstance(tool_gate, ReviewReader) else 0,
        "ok_tool_calls": ok_calls,
        "failed_tool_calls": failed_calls,
        "mutating_tool_calls": mutating_calls,
        "verification": raw.get("verification") if isinstance(raw.get("verification"), Mapping) else {},
    }


def invoke_group_member(
    rt: Any,
    *,
    session_id: str,
    generation: int,
    hub: SessionEventHub,
    member: Any,
    turn_model: Any,
    model_id: str,
    sys_prompt: str,
    turn_history: list[dict[str, str]],
    prior_actions: list[str],
    prior_mutating_calls: int,
    explicit_mention: bool,
    use_tools: bool,
    client_controls: ClientControls,
    offline: str,
    stopped: Any,
    user_request: str | None = None,
    peer_followup_from: str = "",
    settings: GroupRoomSettings | None = None,
    allow_collab_writes: bool = False,
    max_tokens: int = 1400,
    complete_fn: Any = complete_model,
) -> dict[str, Any]:
    """Acquire local model slot if needed and invoke a group member (with governed tools or text-only)."""
    acquired = False
    agent_cfg = settings.agent_config(member.member_id) if settings is not None else None
    member_tools_allowed = use_tools and (agent_cfg is None or agent_cfg.tool_permission != "disabled")
    eff_max_tokens = (agent_cfg.max_tokens if (agent_cfg and agent_cfg.max_tokens > 0) else max_tokens) or 1400
    try:
        local_backend = infer_local_model_backend(model_id)
        if local_backend is not None:
            base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
            acquired, reason = rt.governor.acquire_heavy_model(
                model_id,
                tier=PriorityTier.OWNER_WORK,
                owner_tag=session_id,
                estimated_gb=estimate_local_model_gb(model_id, model=base_mod),
                backend=local_backend,
            )
            if not acquired:
                raise RuntimeError(f"Local chat model slot unavailable: {reason}.")
        elif hasattr(turn_model, "local_model") or hasattr(turn_model, "fallbacks"):
            turn_model = guard_local_model_port(
                turn_model,
                governor=rt.governor,
                owner_tag=session_id,
                is_autonomous=False,
            )

        if member_tools_allowed:
            return run_group_member_with_tools(
                rt,
                session_id=session_id,
                generation=generation,
                hub=hub,
                member=member,
                turn_model=turn_model,
                sys_prompt=sys_prompt,
                turn_history=turn_history, user_request=user_request,
                prior_actions=prior_actions,
                prior_mutating_calls=prior_mutating_calls,
                explicit_mention=explicit_mention,
                client_controls=client_controls,
                offline=offline,
                stopped=stopped,
                peer_followup_from=peer_followup_from,
                settings=settings,
                allow_collab_writes=allow_collab_writes,
            )
        model_messages = [{"role": "system", "content": sys_prompt}, *turn_history]
        if peer_followup_from:
            model_messages.append({
                "role": "user",
                "content": f"{peer_followup_from} addressed you directly. Reply concisely to their specific point.",
            })
        return dict(complete_fn(turn_model, model_messages, max_tokens=eff_max_tokens, temperature=0.6) or {})
    finally:
        if acquired and model_id:
            rt.governor.release_heavy_model(model_id)


def format_member_action_summary(member: Any, res: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int, str]:
    """Extract tool calls, mutating count, and concise teammate ledger line from one member result."""
    member_tools = list(res.get("tool_calls") or []) if isinstance(res, Mapping) else []
    if not member_tools:
        return [], 0, ""
    mut_count = int(res.get("mutating_tool_calls") or 0)
    used_names = ", ".join(dict.fromkeys(str(tc.get("tool") or "") for tc in member_tools if tc.get("tool")))
    line = (
        f"- {member.display_name} (@{member.member_id}) ran: {used_names} "
        f"({int(res.get('ok_tool_calls') or 0)} ok, {int(res.get('failed_tool_calls') or 0)} failed)"
    )
    if reads := progress_for(member_tools)["reads"]:
        line += " Successful reads (basenames only): " + ", ".join(reads)
    return member_tools, mut_count, line


def build_group_turn_result(
    *,
    stopped: bool,
    persisted_any: bool,
    replies: list[dict[str, Any]],
    streamed_chunks: list[str],
    group_id: str,
    all_tool_calls: list[dict[str, Any]],
    last_model_id: str,
    total_prompt_tokens: int,
    total_completion_tokens: int,
    natural_silence: bool = False,
    routing_diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the final structured return payload for an executed group turn."""
    if stopped:
        return {
            "ok": False,
            "verdict": "error",
            "error": "group_interrupted",
            "content": "Group conversation interrupted.",
            "group_messages_persisted": persisted_any,
            **({"routing_diagnostics": dict(routing_diagnostics)} if routing_diagnostics else {}),
        }
    if not replies and natural_silence:
        return {
            "ok": True,
            "verdict": "complete",
            "content": "",
            "group_id": group_id,
            "group_messages_persisted": True,
            "group_replies": [],
            "natural_silence": True,
            "tool_calls": all_tool_calls,
            "model_id": last_model_id,
            "usage": {"prompt_tokens": total_prompt_tokens, "completion_tokens": total_completion_tokens, "model_calls": 0},
            **({"routing_diagnostics": dict(routing_diagnostics)} if routing_diagnostics else {}),
        }
    if not replies:
        return {
            "ok": False,
            "verdict": "error",
            "content": "None of the group members were able to respond.",
            "error": "no_group_replies",
        }
    verdict = group_verdict(replies)
    return {
        "ok": verdict == "complete",
        "verdict": verdict,
        "content": "\n\n---\n\n".join(streamed_chunks),
        "group_id": group_id,
        "group_messages_persisted": persisted_any,
        "group_replies": replies,
        "tool_calls": all_tool_calls,
        "model_id": last_model_id,
        "usage": {
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "model_calls": sum(int(reply.get("model_calls") or 1) for reply in replies),
        },
        **({"routing_diagnostics": dict(routing_diagnostics)} if routing_diagnostics else {}),
    }
