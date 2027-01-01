"""Multi-agent Group Chat turn orchestrator powered by JaegerAI's Universal Conversation Manager."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from jaeger_cognition import IdentityProfile
from jaeger_models.invocation import complete_model

from ..client_controls import ClientControls, offline_model, offline_scope
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..core_groups_store import (
    CoreGroupStore,
    GroupRelayGuardError,
    is_group_estop_active,
)
from ..group_settings import (
    GroupRoomSettings,
    load_group_room_settings,
    parse_conversational_directive,
    save_group_room_settings,
)
from ..model_failure import failure, provider_failure
from ..room_connections import valid_locks
from ..stream import SessionEventHub
from .group_agent_context import (
    GroupMemberProfile,
    build_independent_system_prompt,
    build_member_independent_history,
    normalize_member_token,
    resolve_independent_member_profile,
)
from .group_conversation_manager import (
    BROADCAST_MENTIONS,
    MENTION_RE,
    ConversationManager,
    TurnRoutingPlan,
    detect_direct_addressed_members,
    is_repetitive_reply,
    parse_participation_decision,
)
from .group_coordination import assignment_for
from .group_parallel_modes import (
    apply_agent_reaction,
    execute_blind_or_consensus_turn,
    execute_locked_round_table,
    publish_group_typing,
    strip_self_prefix,
    sync_phone_bridge_group_message,
)
from .group_progress import member_receipt
from .group_recovery import Review, prepare_review
from .group_tool_executor import (
    build_group_turn_result,
    can_use_group_tools,
    enqueue_peer_followups,
    format_member_action_summary,
    invoke_group_member,
    resolve_group_turn_model_or_error,
)
from .turn_model_router import (
    UnconfiguredModel,
    guard_with_preflight,
    resolve_model_or_tier,
    resolve_turn_model,
    selection_is_exact,
)
from .vision_inference_service import describe_images

logger = logging.getLogger(__name__)

_DEFAULT_MAX_RESPONDERS = 6
_INLINE_REPLY_RE = re.compile(
    r"^\s*>\s*\[Reply to @([A-Za-z0-9_-]+)(?:\s*·\s*([^\](]+?))?(?:\s*\(msg:([^)]+)\))?\]:\s*([^\n]+)\n+([\s\S]+)$",
    re.IGNORECASE,
)


def _parse_inline_reply_header(raw_prompt: str) -> tuple[dict[str, str] | None, str]:
    m = _INLINE_REPLY_RE.match(str(raw_prompt or ""))
    if not m:
        return None, raw_prompt
    sender_id = str(m.group(1) or "").strip()
    sender_name = str(m.group(2) or sender_id).strip()
    msg_id = str(m.group(3) or "").strip()
    excerpt = str(m.group(4) or "").strip()
    body = str(m.group(5) or "").strip()
    return {
        "sender_id": sender_id,
        "sender_name": sender_name,
        **({"message_id": msg_id} if msg_id else {}),
        "excerpt": excerpt[:200],
    }, (body or raw_prompt)


def resolve_group_members(
    rt: Any,
    group_id: str,
    metadata: Mapping[str, Any],
) -> tuple[list[GroupMemberProfile], CoreGroupStore | None]:
    """Load and resolve active group members from CoreGroupStore or session metadata."""
    core_store: CoreGroupStore | None = None
    raw_entries: list[tuple[str, str]] = []

    if group_id and hasattr(rt, "store") and hasattr(rt.store, "_connect"):
        try:
            core_store = CoreGroupStore(rt.store)
            grp = core_store.get_group(group_id)
            if isinstance(grp, Mapping):
                for m in grp.get("members") or ():
                    if isinstance(m, Mapping):
                        mid = str(m.get("member_id") or "").strip()
                        dname = str(m.get("display_name") or "").strip()
                        if mid:
                            raw_entries.append((mid, dname))
        except Exception:
            logger.debug("CoreGroupStore lookup failed for %s", group_id, exc_info=True)

    if not raw_entries:
        raw_ids = metadata.get("agent_ids")
        if isinstance(raw_ids, list):
            for aid in raw_ids:
                if s := str(aid or "").strip():
                    raw_entries.append((s, ""))

    if not raw_entries:
        raw_entries = [("jaeger", "")]
    else:
        preferred_order = metadata.get("agent_ids")
        if isinstance(preferred_order, list) and preferred_order:
            order_map = {str(aid).strip().lower(): idx for idx, aid in enumerate(preferred_order) if str(aid).strip()}
            raw_entries.sort(key=lambda pair: (order_map.get(pair[0].lower(), len(order_map)), pair[0].lower()))

    members: list[GroupMemberProfile] = []
    seen: set[str] = set()
    for mid, dname in raw_entries:
        prof = resolve_independent_member_profile(rt, mid, fallback_display=dname)
        if prof is None or prof.member_id in seen:
            continue
        seen.add(prof.member_id)
        members.append(prof)
    return members, core_store


def select_group_responders(
    prompt: str,
    members: list[GroupMemberProfile],
    *,
    max_responders: int = _DEFAULT_MAX_RESPONDERS,
) -> list[GroupMemberProfile]:
    """Select group responders for direct @mentions, natural addressing, or broadcast roll-calls.

    Unmatched explicit @mentions return an empty list rather than silently waking every member.
    """
    if not members:
        return []
    cap = max(1, min(int(max_responders), 12))
    addressed, is_broadcast = detect_direct_addressed_members(prompt or "", members)
    if is_broadcast:
        return members[:cap]
    if addressed:
        return addressed[:cap]
    raw_mentions = [normalize_member_token(tok) for tok in MENTION_RE.findall(prompt or "")]
    mentions = [m for m in raw_mentions if m]
    if any(m in BROADCAST_MENTIONS for m in mentions):
        return members[:cap]
    if mentions:
        return []
    return members[:cap]


def _resolve_member_model(
    rt: Any,
    member: GroupMemberProfile,
    *,
    prompt: str,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
    room_agent_model: str = "",
) -> tuple[Any, str]:
    tier = str(getattr(client_controls, "capability_tier", "") or "")
    exact = False
    if client_controls.model:
        exact = selection_is_exact(client_controls.model, capability_tier=tier)
        turn_model = rt._build_active_model(explicit_model_id=client_controls.model, allow_fallback=False)
    elif room_agent_model:
        exact = selection_is_exact(room_agent_model)
        turn_model, _ = resolve_model_or_tier(rt, room_agent_model, allow_fallback=not exact)
    elif member.model_override:
        exact = selection_is_exact(member.model_override)
        turn_model, _ = resolve_model_or_tier(rt, member.model_override, allow_fallback=not exact)
    elif session_model_override:
        exact = selection_is_exact(session_model_override, capability_tier=tier)
        turn_model, _ = resolve_model_or_tier(rt, session_model_override, allow_fallback=not exact)
    else:
        pinned_primary = ""
        try:
            cfg = rt.routing.load()
            if bool(getattr(cfg, "primary_pinned", False)):
                pinned_primary = str(getattr(cfg, "primary", "") or "")
        except Exception:
            logger.debug("Could not read pinned primary while resolving a group member model", exc_info=True)
        exact = selection_is_exact(pinned_primary, capability_tier=tier)
        turn_model, _ = resolve_turn_model(rt, prompt)

    if isinstance(turn_model, UnconfiguredModel):
        return turn_model, ""
    if offline and not offline_model(turn_model):
        return None, "local_model_required"
    turn_model = guard_with_preflight(
        rt, turn_model, is_autonomous=False,
        allow_local_fallback=not exact, allow_provider_failover=not exact,
    )
    base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
    model_id = str(getattr(base_mod, "model_id", getattr(base_mod, "name", "")))
    return turn_model, model_id


def _is_aborted(rt: Any, session_id: str) -> bool:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None) if coord is not None else None
    if isinstance(mailboxes, Mapping):
        mb = mailboxes.get(session_id)
        abort_ev = getattr(mb, "abort_event", None)
        if abort_ev is not None and abort_ev.is_set():
            return True
    return False


def _drain_steered_owner_prompt(rt: Any, session_id: str) -> str:
    coord = getattr(rt, "coordinator", None)
    mailboxes = getattr(coord, "_mailboxes", None) if coord is not None else None
    if not isinstance(mailboxes, Mapping):
        return ""
    mb = mailboxes.get(session_id)
    drain_fn = getattr(mb, "drain_steering", None) if mb is not None else None
    if not callable(drain_fn):
        return ""
    try:
        items = drain_fn() or []
        return "\n".join(str(getattr(it, "text", it) or "").strip() for it in items if str(getattr(it, "text", it) or "").strip()).strip()
    except Exception:
        logger.debug("drain_steering check skipped in group turn", exc_info=True)
        return ""


def _sync_group_owner_prompt(
    rt: Any, core_store: Any, *, group_id: str, session_id: str, request_id: str,
    owner_label: str, prompt: str, user_mentions: list[str],
    owner_authenticated: bool = True, reply_to: Mapping[str, Any] | None = None,
) -> bool:
    if core_store is not None and group_id:
        meta_payload: dict[str, Any] = {"session_id": session_id, "request_id": request_id}
        if isinstance(reply_to, Mapping) and reply_to:
            meta_payload["reply_to"] = dict(reply_to)
        try:
            core_store.append_message(
                group_id, sender_id="owner", content=prompt, sender_kind="human",
                mentions=user_mentions, idempotency_key=f"user:{request_id}",
                metadata=meta_payload, is_relay=False,
            )
        except GroupRelayGuardError as exc:
            if exc.code == "group_not_active" and owner_authenticated and callable(getattr(core_store, "update_group", None)):
                try:
                    core_store.update_group(group_id, {"status": "active"})
                    core_store.append_message(
                        group_id, sender_id="owner", content=prompt, sender_kind="human",
                        mentions=user_mentions, idempotency_key=f"user:{request_id}",
                        metadata=meta_payload, is_relay=False,
                    )
                except Exception:
                    logger.exception("CoreGroupStore auto-reactivation failed for %s", group_id)
                    return False
            else:
                logger.warning("CoreGroupStore owner message guard error for %s: %s", group_id, exc)
                return False
        except Exception:
            logger.exception("CoreGroupStore owner message persistence failed for %s", group_id)
            return False
    sync_phone_bridge_group_message(
        rt, group_id, sender_id="owner", display_name=owner_label, text=prompt,
        is_user=True, idempotency_key=f"user:{request_id}",
    )
    return True


def _persist_attributed_reply(
    rt: Any, core_store: Any, *, group_id: str, session_id: str, request_id: str,
    member: Any, reply_text: str, receipt: dict[str, Any],
    hop_count: int = 1, turn_index: int = 0, extra_meta: Mapping[str, Any] | None = None,
) -> bool:
    msg_meta: dict[str, Any] = {
        "request_id": request_id, "verdict": "complete", "kind": "group_reply",
        "group_id": group_id, "hop_count": hop_count,
        **(dict(extra_meta) if isinstance(extra_meta, Mapping) else {}),
        **receipt, "sender_id": member.member_id, "sender_name": member.display_name,
        "sender_role": member.role, "agent_id": member.member_id,
        "presentation": [{"type": "text", "text": reply_text}],
    }
    if not callable(getattr(rt.store, "append_message", None)):
        logger.error("Group transcript writer unavailable for %s", request_id)
        return False

    idem = f"reply:{request_id}:{member.member_id}" if turn_index == 0 else f"reply:{request_id}:{member.member_id}:h{turn_index}"
    core_msg_id = ""
    if core_store is not None and group_id:
        try:
            cmsg, _ = core_store.append_message(
                group_id, sender_id=member.member_id, content=reply_text, sender_kind="agent",
                hop_count=hop_count, idempotency_key=idem,
                metadata={"session_id": session_id, "sender_name": member.display_name, **dict(extra_meta or {}), **receipt},
                is_relay=False,
            )
            if isinstance(cmsg, Mapping):
                core_msg_id = str(cmsg.get("message_id") or "")
        except Exception:
            logger.warning("CoreGroupStore reply persistence failed for %s/%s", group_id, member.member_id, exc_info=True)
            return False

    if core_msg_id:
        msg_meta["core_message_id"] = core_msg_id
    try:
        rt.store.append_message(session_id, "assistant", reply_text, metadata=msg_meta)
    except Exception:
        logger.exception("Group transcript persistence failed for %s/%s", group_id, member.member_id)
        return False

    sync_phone_bridge_group_message(
        rt, group_id, sender_id=member.member_id, display_name=member.display_name,
        text=reply_text, is_user=False, idempotency_key=idem,
    )
    return True


def _handle_group_directive_or_slash(
    rt: Any, *, core_store: Any, group_id: str, session_id: str, prompt: str,
    members: Sequence[GroupMemberProfile], settings: GroupRoomSettings,
    generation: int, hub: SessionEventHub,
) -> tuple[Mapping[str, Any] | None, GroupRoomSettings, str, str, str]:
    stripped = str(prompt or "").strip()
    if stripped.startswith("/") and not stripped.lower().startswith(("/stop", "/pause", "/resume", "/mute", "/unmute", "/mode")):
        try:
            from .slash_commands import try_slash_command

            if (slash_res := try_slash_command(rt, session_id, stripped, generation, hub)) is not None:
                return slash_res, settings, prompt, "", ""
        except Exception:
            logger.debug("Group slash command fallback", exc_info=True)

    directive = parse_conversational_directive(prompt, members)
    coord = getattr(rt, "coordinator", None)
    if directive.action == "stop":
        if coord is not None and callable(getattr(coord, "cancel_active", None)):
            coord.cancel_active(session_id, reason="Stopped by owner command", cancel_queued=True)
        publish_group_typing(hub, session_id, generation, (), phase="idle", mode=settings.conversation_mode)
        hub.publish(session_id, "text.delta", {"delta": directive.notice}, generation=generation)
        return {"ok": True, "verdict": "complete", "content": directive.notice}, settings, prompt, "", ""

    if directive.settings_patch:
        settings = save_group_room_settings(
            core_store, getattr(rt, "store", None), group_id=group_id, session_id=session_id,
            patch=directive.settings_patch, state_dir=getattr(rt, "state_dir", None),
        )
        hub.publish(session_id, "group.settings_updated", {"group_id": group_id, "settings": settings.to_dict()}, generation=generation)

    if directive.action in ("pause", "resume", "mute", "unmute"):
        if directive.action == "pause" and coord is not None and callable(getattr(coord, "cancel_active", None)):
            coord.cancel_active(session_id, reason="Room paused by owner", cancel_queued=True)
        hub.publish(session_id, "text.delta", {"delta": directive.notice}, generation=generation)
        return {"ok": True, "verdict": "complete", "content": directive.notice}, settings, prompt, "", ""

    if directive.action == "switch_mode" and not directive.remaining_prompt:
        hub.publish(session_id, "text.delta", {"delta": directive.notice}, generation=generation)
        return {"ok": True, "verdict": "complete", "content": directive.notice}, settings, prompt, "", ""

    return None, settings, (directive.remaining_prompt or prompt), directive.turn_mode_override, directive.turn_leader_override


def _run_adaptive_discussion_loop(
    rt: Any,
    *,
    core_store: Any,
    group_id: str,
    session_id: str,
    request_id: str,
    generation: int,
    hub: SessionEventHub,
    manager: ConversationManager,
    review: Review,
    plan: TurnRoutingPlan,
    members: Sequence[GroupMemberProfile],
    settings: GroupRoomSettings,
    group_name: str,
    group_description: str,
    owner_label: str,
    primary_name: str,
    effective_prompt: str,
    raw_prompt: str,
    reply_to: Mapping[str, Any] | None,
    explicit_mentions: bool,
    use_tools: bool,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
    workspace_path: Path | None,
    stopped: Any,
) -> dict[str, Any]:
    """Execute sequential + multi-hop collaborative group turns with silence, reactions, and steer interrupts."""
    queue: list[tuple[GroupMemberProfile, int, str]] = [(m, 0, "") for m in plan.initial_speakers]
    turns_per_member: dict[str, int] = {}
    max_total_turns = max(1, plan.max_total_turns)
    max_turns_per_member = max(2, min(4, plan.max_rounds))
    max_hops = max(1, min(6, plan.max_followups))
    muted_ids = frozenset(m.member_id.lower() for m in members if settings.agent_config(m.member_id).muted)

    replies: list[dict[str, Any]] = []
    streamed_chunks: list[str] = []
    all_tool_calls: list[dict[str, Any]] = []
    prior_actions: list[str] = []
    prior_mutating_calls = 0
    total_p = 0
    total_c = 0
    last_mid = ""
    persisted_any = False
    passed_agents: list[str] = []
    reacted_agents: list[dict[str, str]] = []
    cur_prompt = effective_prompt
    cur_raw = raw_prompt

    while queue and len(replies) < max_total_turns:
        if stopped():
            break
        if settings.owner_interruption and (steered := _drain_steered_owner_prompt(rt, session_id)):
            if parse_conversational_directive(steered, members).action == "stop":
                break
            review.checkpoints.clear()
            cur_prompt = cur_raw = steered
            refreshed = rt.store.list_messages(session_id, latest=True, limit=20) if hasattr(rt.store, "list_messages") else []
            plan = manager.plan_turn(steered, members, settings=settings, recent_messages=refreshed)
            plan.diagnostics["interrupted_and_replanned"] = True
            queue = [(m, 0, "") for m in plan.initial_speakers]
            if not queue:
                break

        member, hop, triggered_by = queue.pop(0)
        if stopped():
            break
        publish_group_typing(hub, session_id, generation, [member], phase="replying", mode=plan.effective_mode)

        turn_model, model_id, fatal = resolve_group_turn_model_or_error(
            rt, member, resolver=_resolve_member_model, prompt=cur_prompt,
            client_controls=client_controls, session_model_override=session_model_override,
            offline=offline, has_replies=bool(replies), provider_failure_fn=provider_failure,
            failure_fn=failure, unconfigured_cls=UnconfiguredModel,
            room_agent_model=settings.agent_config(member.member_id).model,
        )
        if fatal is not None:
            return fatal
        if turn_model is None:
            continue
        last_mid = model_id or last_mid

        tools_allowed = use_tools and not re.search(
            r"\b(?:no tools|without (?:using )?(?:any )?tools|do not use (?:any )?tools)\b", cur_raw, re.IGNORECASE,
        )
        task = review.assignment(member.member_id, cur_prompt)
        assignment = assignment_for(cur_prompt, member, plan, settings)
        tools_allowed = tools_allowed and settings.agent_config(member.member_id).tool_permission != "disabled"
        can_pass = not assignment.required and (member.member_id in plan.can_pass_ids) and not bool(triggered_by)
        member_hist = build_member_independent_history(
            rt, session_id, member=member, owner_label=owner_label,
            settings=replace(settings, shared_room_history=False) if review.checkpoints else settings,
            primary_name=primary_name, effective_prompt=task, raw_prompt=cur_raw,
            current_request_id=request_id, current_round_replies=replies, blind_round=assignment.blind, reply_to=reply_to,
        )
        sys_prompt = build_independent_system_prompt(
            rt, member, group_name=group_name, group_description=group_description,
            all_members=members, settings=settings, effective_mode=plan.effective_mode,
            owner_label=owner_label, tools_enabled=tools_allowed, can_pass=can_pass,
            role_directive=assignment.directive, workspace_path=workspace_path,
            allow_owner_recall=tools_allowed and not offline,
        )
        try:
            res = invoke_group_member(
                rt, session_id=session_id, generation=generation, hub=hub,
                member=member, turn_model=turn_model, model_id=model_id,
                sys_prompt=sys_prompt, turn_history=member_hist, user_request=task,
                prior_actions=prior_actions if assignment.share_actions else [], prior_mutating_calls=prior_mutating_calls,
                explicit_mention=explicit_mentions or bool(triggered_by), use_tools=tools_allowed,
                client_controls=client_controls, offline=offline, stopped=stopped,
                peer_followup_from=triggered_by, settings=settings,
                allow_collab_writes=(plan.effective_mode == "collaboration"), complete_fn=complete_model,
            )
            raw_reply = strip_self_prefix(member, str((res or {}).get("content") or ""))
            usage = (res or {}).get("usage") or {}
            total_p += int(usage.get("prompt_tokens") or 0)
            total_c += int(usage.get("completion_tokens") or 0)
        except Exception as exc:
            logger.warning("Group responder %s failed: %s", member.member_id, exc, exc_info=True)
            if not replies and not queue:
                return provider_failure(exc)
            raw_reply, res = f"(Could not reply right now: {type(exc).__name__})", {"verdict": "error"}

        if stopped():
            break
        receipt, raw_reply = member_receipt(res or {}, raw_reply)
        raw_reply = review.link(member.member_id, receipt, raw_reply, res or {})
        complete = receipt["verdict"] == "complete"
        outcome = parse_participation_decision(raw_reply, allow_silence=not assignment.required and settings.allow_silence and (can_pass or len(replies) > 0))
        if complete and outcome.decision == "pass":
            passed_agents.append(member.member_id)
            continue
        if complete and outcome.decision == "react":
            apply_agent_reaction(
                rt, core_store, group_id=group_id, session_id=session_id,
                hub=hub, generation=generation, member=member, emoji=outcome.reaction_emoji,
            )
            reacted_agents.append({"agent_id": member.member_id, "emoji": outcome.reaction_emoji})
            persisted_any = True
            continue

        reply_text = outcome.text if complete else raw_reply
        member_tools, mut_cnt, action_line = format_member_action_summary(member, res or {})
        if (
            complete and not assignment.required and settings.suppress_repetitive and replies and not triggered_by
            and plan.speaker_selection != "broadcast_roll_call"
            and is_repetitive_reply(reply_text, replies, has_tool_calls=bool(member_tools), allow_disagreements=settings.allow_disagreements)
        ):
            passed_agents.append(f"{member.member_id}:suppressed_repetitive")
            continue

        if member_tools:
            all_tool_calls.extend(member_tools)
            prior_mutating_calls += mut_cnt
            prior_actions.append(action_line)
        over_budget = settings.token_budget > 0 and total_p + total_c >= settings.token_budget
        if over_budget and queue:
            plan.diagnostics["token_budget_reached"] = True
            if complete:
                receipt, reply_text = member_receipt(
                    {**res, "verdict": "budget_exhausted"}, reply_text + " Other speakers are still pending."
                )

        member_turn_idx = turns_per_member.get(member.member_id, 0)
        if stopped():
            break
        extra_meta: dict[str, Any] = {"mode": plan.effective_mode, "model_id": model_id}
        if isinstance(reply_to, Mapping) and reply_to and not replies:
            extra_meta["reply_to"] = dict(reply_to)
        if settings.routing_diagnostics:
            extra_meta["routing_diagnostics"] = {**plan.diagnostics, "passed": list(passed_agents), "reactions": list(reacted_agents)}

        if not _persist_attributed_reply(
            rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
            member=member, reply_text=reply_text, receipt=receipt,
            hop_count=hop + 1, turn_index=member_turn_idx, extra_meta=extra_meta,
        ):
            return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                    "content": "Group reply could not be saved to both histories; it was not published."}
        persisted_any = True
        if stopped():
            break
        turns_per_member[member.member_id] = member_turn_idx + 1
        replies.append({
            **receipt,
            "sender_id": member.member_id, "sender_name": member.display_name, "sender_role": member.role,
            "model_id": model_id, "hop_count": hop + 1, "content": reply_text, "tool_calls": member_tools,
        })
        chunk = f"**{member.display_name}** *({member.role})*\n\n{reply_text}"
        delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
        streamed_chunks.append(chunk)
        if not stopped():
            hub.publish(session_id, "group.speaker_completed", {
                **receipt,
                "sender_id": member.member_id, "sender_name": member.display_name, "sender_role": member.role,
                "model_id": model_id, "hop_count": hop + 1, "content": reply_text,
            }, generation=generation)
            hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)

        if over_budget:
            break
        if complete and plan.allow_followups and not stopped():
            enqueue_peer_followups(
                queue, reply_text=reply_text, member=member, members=members,
                hop=hop, max_hops=max_hops, turns_per_member=turns_per_member,
                max_turns_per_member=max_turns_per_member, replies_count=len(replies),
                max_total_turns=max_total_turns, muted_ids=muted_ids,
            )

    plan.diagnostics["passed"] = passed_agents
    plan.diagnostics["reactions"] = reacted_agents
    natural_silence = bool(passed_agents or reacted_agents) and not replies
    return build_group_turn_result(
        stopped=stopped(), persisted_any=persisted_any or natural_silence, replies=replies,
        streamed_chunks=streamed_chunks, group_id=group_id, all_tool_calls=all_tool_calls,
        last_model_id=last_mid, total_prompt_tokens=total_p, total_completion_tokens=total_c,
        natural_silence=natural_silence,
        routing_diagnostics=plan.diagnostics if settings.routing_diagnostics else None,
    )


def execute_group_turn(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    *,
    images: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    responder_selector: Callable[[str, list[GroupMemberProfile]], Sequence[GroupMemberProfile]] | None = None,
) -> Mapping[str, Any]:
    """Execute a multi-agent turn for a group chat session via Universal ConversationManager."""
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    request_id = str(run_ctx.get("request_id") or f"grp_{uuid.uuid4().hex[:10]}")
    client_controls = ClientControls.parse(run_ctx.get("client_controls"))
    offline = "offline" if client_controls.offline_only else offline_scope(prompt)
    owner_authenticated = run_ctx.get("owner_authenticated") is not False

    if is_group_estop_active(getattr(rt, "state_dir", None), getattr(rt, "governor", None)):
        msg = "Group chat execution is paused while E-Stop is active."
        hub.publish(session_id, "text.delta", {"delta": msg}, generation=generation)
        return {"ok": False, "verdict": "error", "content": msg, "error": "estop_active"}

    sess_row = rt.store.get_session(session_id) if hasattr(rt.store, "get_session") else {}
    sess_meta = dict(metadata or (sess_row.get("metadata") if isinstance(sess_row, Mapping) else None) or {})
    group_id = str(sess_meta.get("group_id") or sess_meta.get("room_id") or "").strip()
    group_name = str((sess_row or {}).get("title") or "Group Chat").strip() or "Group Chat"
    session_model_override = str(sess_meta.get("model") or "").strip()
    raw_ws = str((sess_row or {}).get("workspace") or getattr(rt, "workspace", "") or "").strip()
    workspace_path = Path(raw_ws) if raw_ws else None

    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    owner_raw = str(getattr(ident, "owner_name", "") or "").strip()
    owner_label = owner_raw if (owner_raw and owner_raw.lower() != "owner") else "Owner"
    primary_name = str(getattr(ident, "ai_name", "") or "").strip() or "Jaeger"

    members, core_store = resolve_group_members(rt, group_id, sess_meta)
    if not members:
        msg = "No active agents are configured in this group chat."
        hub.publish(session_id, "text.delta", {"delta": msg}, generation=generation)
        return {"ok": False, "verdict": "error", "content": msg, "error": "no_group_members"}

    group_description = ""
    if core_store is not None and group_id:
        try:
            if isinstance(g_rec := core_store.get_group(group_id), Mapping):
                group_description = str(g_rec.get("description") or "")
                group_name = str(g_rec.get("name") or group_name)
        except Exception:
            logger.debug("Group description lookup skipped", exc_info=True)

    settings = load_group_room_settings(
        core_store, getattr(rt, "store", None), group_id=group_id, session_id=session_id,
        fallback_metadata=sess_meta, state_dir=getattr(rt, "state_dir", None),
    )
    inline_reply, unwrapped_prompt = _parse_inline_reply_header(prompt)
    early_res, settings, active_prompt, mode_override, leader_override = _handle_group_directive_or_slash(
        rt, core_store=core_store, group_id=group_id, session_id=session_id,
        prompt=unwrapped_prompt, members=members, settings=settings, generation=generation, hub=hub,
    )
    if early_res is not None:
        return early_res

    stored = (sess_row.get("metadata") or {}) if isinstance(sess_row, Mapping) else {}
    locks = stored.get("room_models", sess_meta.get("room_models"))
    if locks is not None:
        if offline:
            return failure("local_model_required")
        if not valid_locks(locks, [m.member_id for m in members]):
            return {"ok": False, "verdict": "error", "error": "room_members_changed",
                    "content": "Room members and provider locks no longer match."}

    reply_to = inline_reply or (
        run_ctx.get("reply_to") if isinstance(run_ctx.get("reply_to"), Mapping) else (
            sess_meta.get("pending_reply_to") if isinstance(sess_meta.get("pending_reply_to"), Mapping) else None
        )
    )
    addressed_for_sync, _ = detect_direct_addressed_members(active_prompt, members)
    user_mentions = [m.member_id for m in addressed_for_sync] if addressed_for_sync else []
    if not _sync_group_owner_prompt(
        rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
        owner_label=owner_label, prompt=prompt, user_mentions=user_mentions,
        owner_authenticated=owner_authenticated, reply_to=reply_to,
    ):
        return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                "content": "Your message could not be saved to the group history. No agents were started."}

    if settings.room_paused:
        notice = "Room automatic participation is paused. Click Resume or say `resume` when you want agents to reply."
        hub.publish(session_id, "text.delta", {"delta": notice}, generation=generation)
        return {"ok": True, "verdict": "complete", "content": notice}

    effective_prompt = active_prompt
    if images:
        if offline:
            return failure("offline_vision")
        hub.publish(session_id, "state", {"text": f"Looking at {len(images)} image(s)…"}, generation=generation)
        notes = describe_images(rt, images, hub, generation, session_id, prompt=active_prompt)
        img_block = "\n".join(f"[image {i + 1}] {note}" for i, note in enumerate(notes))
        effective_prompt = f"Attached image(s):\n{img_block}\n\n{active_prompt or '(no text)'}"

    recent_msgs = rt.store.list_messages(session_id, latest=True, limit=20) if hasattr(rt.store, "list_messages") else []
    if locks and any(offline_scope(str(r.get("content") or "")) for r in recent_msgs):
        return failure("local_model_required")

    manager = ConversationManager()
    plan = manager.plan_turn(
        active_prompt, members, settings=settings, recent_messages=recent_msgs,
        reply_to=reply_to, mode_override=mode_override, leader_override=leader_override,
    )
    if responder_selector is not None:
        plan = replace(plan, initial_speakers=list(responder_selector(active_prompt, list(members))))
    use_tools = can_use_group_tools(rt, run_ctx, client_controls, locks=locks, session_id=session_id, offline=offline)
    review = prepare_review(
        rt, session_id, group_id, request_id, effective_prompt, plan, client_controls, offline,
        workspace_path, settings, members, stored,
        eligible=not images and responder_selector is None and use_tools,
    )
    if review.blocker:
        return {"ok": False, "verdict": "incomplete", "content": review.blocker}
    plan, effective_prompt, client_controls, offline = review.plan, review.prompt, review.controls, review.offline
    if plan.next_round_robin_cursor is not None:
        settings = save_group_room_settings(
            core_store, getattr(rt, "store", None), group_id=group_id, session_id=session_id,
            patch={"round_robin_cursor": plan.next_round_robin_cursor}, state_dir=getattr(rt, "state_dir", None),
        )
    if not plan.initial_speakers and locks is None:
        return build_group_turn_result(
            stopped=False, persisted_any=True, replies=[], streamed_chunks=[],
            group_id=group_id, all_tool_calls=[], last_model_id="",
            total_prompt_tokens=0, total_completion_tokens=0,
            natural_silence=True, routing_diagnostics=plan.diagnostics if settings.routing_diagnostics else None,
        )

    rt.governor.begin_owner_work(reason=f"group:{group_id or session_id}")
    try:
        def stopped() -> bool:
            return _is_aborted(rt, session_id) or is_group_estop_active(
                getattr(rt, "state_dir", None), getattr(rt, "governor", None),
            )

        if locks is not None:
            return execute_locked_round_table(
                rt, core_store=core_store, group_id=group_id, session_id=session_id, request_id=request_id,
                generation=generation, hub=hub, locks=locks, rt_speakers=list(responder_selector(active_prompt, list(members))) if responder_selector is not None else select_group_responders(active_prompt, members),
                all_members=members, settings=settings, group_name=group_name, group_description=group_description,
                owner_label=owner_label, primary_name=primary_name, effective_prompt=effective_prompt, raw_prompt=prompt,
                reply_to=reply_to, workspace_path=workspace_path, stopped=stopped, persist_fn=_persist_attributed_reply,
            )
        if plan.blind_parallel or plan.consolidate_consensus:
            return execute_blind_or_consensus_turn(
                rt, core_store=core_store, group_id=group_id, session_id=session_id, request_id=request_id,
                generation=generation, hub=hub, plan=plan, all_members=members, settings=settings,
                group_name=group_name, group_description=group_description, owner_label=owner_label,
                primary_name=primary_name, effective_prompt=effective_prompt, raw_prompt=prompt,
                reply_to=reply_to, client_controls=client_controls, session_model_override=session_model_override,
                offline=offline, workspace_path=workspace_path, stopped=stopped,
                resolver_fn=_resolve_member_model, persist_fn=_persist_attributed_reply,
            )
        return _run_adaptive_discussion_loop(
            rt, core_store=core_store, group_id=group_id, session_id=session_id, request_id=request_id,
            generation=generation, hub=hub, manager=manager, review=review, plan=plan, members=members, settings=settings,
            group_name=group_name, group_description=group_description, owner_label=owner_label,
            primary_name=primary_name, effective_prompt=effective_prompt, raw_prompt=prompt,
            reply_to=reply_to, explicit_mentions=bool(user_mentions), use_tools=use_tools,
            client_controls=client_controls, session_model_override=session_model_override,
            offline=offline, workspace_path=workspace_path, stopped=stopped,
        )
    finally:
        publish_group_typing(hub, session_id, generation, (), phase="idle", mode=plan.effective_mode)
        rt.governor.end_owner_work()


def build_core_group_relay_dispatcher(store: Any, coordinator: Any) -> Any:
    """Build the `/v1/groups` relay dispatcher callback without inflating `server.py`."""
    from .group_relay_dispatch import (
        build_core_group_relay_dispatcher as build_dispatcher,
    )

    return build_dispatcher(store, coordinator)


__all__ = [
    "GroupMemberProfile",
    "build_core_group_relay_dispatcher",
    "execute_group_turn",
    "resolve_group_members",
    "select_group_responders",
]
