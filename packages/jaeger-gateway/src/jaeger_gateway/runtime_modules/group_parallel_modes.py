"""Parallel blind execution (`Independent`), `Consensus` synthesis, Round Table, and sync helpers for Group Chat."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_models.invocation import complete_model

from ..client_controls import ClientControls
from ..group_settings import GroupRoomSettings
from ..model_failure import failure, provider_failure
from ..stream import SessionEventHub
from .group_agent_context import (
    GroupMemberProfile,
    build_independent_system_prompt,
    build_member_independent_history,
)
from .group_conversation_manager import TurnRoutingPlan, synthesize_consensus_recommendation
from .group_tool_executor import (
    build_group_turn_result,
    invoke_group_member,
    resolve_group_turn_model_or_error,
)
from .room_first_pass import first_pass
from .turn_model_router import UnconfiguredModel

logger = logging.getLogger(__name__)


def strip_self_prefix(member: GroupMemberProfile, text: str) -> str:
    cleaned = str(text or "").strip()
    for label in (member.display_name, member.member_id):
        if not label:
            continue
        pat = re.compile(rf"^(?:\*\*|\[)?{re.escape(label)}(?:\*\*|\])?\s*[:\-—]\s*", re.IGNORECASE)
        cleaned = pat.sub("", cleaned).strip()
    return cleaned


def publish_group_typing(
    hub: SessionEventHub,
    session_id: str,
    generation: int,
    speakers: Sequence[GroupMemberProfile],
    *,
    phase: str,
    mode: str,
) -> None:
    hub.publish(
        session_id,
        "group.typing",
        {
            "mode": mode,
            "typing_agents": [
                {"agent_id": m.member_id, "name": m.display_name, "role": m.role, "phase": phase}
                for m in speakers
            ],
        },
        generation=generation,
    )
    if speakers:
        names = ", ".join(m.display_name for m in speakers)
        verb = "are deliberating" if len(speakers) > 1 else f"is {phase}"
        hub.publish(session_id, "state", {"text": f"{names} {verb}…"}, generation=generation)


def sync_phone_bridge_group_message(
    rt: Any,
    group_id: str,
    *,
    sender_id: str,
    display_name: str,
    text: str,
    is_user: bool,
    idempotency_key: str = "",
) -> None:
    """Mirror group chat messages into ~/.jaeger/phone_bridge_state.json for iOS/Hermes parity."""
    if not group_id or not text:
        return
    try:
        from ..compat.hermes.phone_api_state import PhoneBridgeState
        from ..compat.hermes.phone_ws_rpc_groups_ops import _room_event

        state_dir = getattr(rt, "state_dir", None)
        pstate = PhoneBridgeState(state_dir / "phone_bridge_state.json") if state_dir else None
        if pstate is None:
            return
        groups = pstate.get_section("groups") or {}
        grp = groups.get(group_id)
        if not isinstance(grp, dict):
            return
        if idempotency_key:
            for existing in grp.get("messages") or ():
                if isinstance(existing, Mapping) and str(existing.get("idempotency_key") or "") == idempotency_key:
                    return
        now = time.time()
        next_seq = int(grp.get("latest_seq") or len(grp.get("messages") or [])) + 1
        msg: dict[str, Any] = {
            "id": f"gmsg_{uuid.uuid4().hex[:8]}",
            "seq": next_seq,
            "sender": "user" if is_user else sender_id,
            "sender_name": display_name,
            "text": text[:16384],
            "ts": now,
        }
        if idempotency_key:
            msg["idempotency_key"] = idempotency_key
        if is_user:
            ev = _room_event(
                group_id, next_seq, "message.user",
                {"text": msg["text"], "message_id": msg["id"]},
                actor_id="user", event_id=idempotency_key or None,
                authority_epoch=int(grp.get("authority_epoch") or 1),
            )
        else:
            ev = _room_event(
                group_id, next_seq, "message.member",
                {"text": msg["text"], "message_id": msg["id"], "member_id": sender_id, "profile": sender_id},
                actor={"kind": "member", "id": sender_id, "profile": sender_id, "display_name": display_name},
                authority_epoch=int(grp.get("authority_epoch") or 1),
            )
        pstate.update_section(
            "groups",
            lambda s: (
                {
                    **s,
                    group_id: {
                        **s[group_id],
                        "messages": [*(s[group_id].get("messages") or [])[-199:], msg],
                        "log": [*(s[group_id].get("log") or [])[-499:], ev],
                        "latest_seq": next_seq,
                        "revision": int(s[group_id].get("revision") or 1) + 1,
                        "status": "idle" if not is_user else "active",
                        "updated_at": now,
                    },
                }
                if isinstance(s.get(group_id), dict)
                else s
            ),
        )
    except Exception:  # noqa: BLE001
        logger.debug("PhoneBridgeState group sync skipped for %s", group_id, exc_info=True)


def apply_agent_reaction(
    rt: Any,
    core_store: Any,
    *,
    group_id: str,
    session_id: str,
    hub: SessionEventHub,
    generation: int,
    member: GroupMemberProfile,
    emoji: str,
) -> None:
    """Attach an agent's `[REACT:emoji]` onto the latest message in the room instead of text spam."""
    try:
        from ..routes_groups_core import _mirror_reaction_to_session_store

        recent = rt.store.list_messages(session_id, latest=True, limit=2) if hasattr(rt.store, "list_messages") else []
        if not recent:
            return
        target_row = recent[-1]
        row_id = target_row.get("id")
        meta = target_row.get("metadata") if isinstance(target_row.get("metadata"), Mapping) else {}
        core_mid = str(meta.get("core_message_id") or "")
        if core_store is not None and group_id and core_mid and callable(getattr(core_store, "toggle_reaction", None)):
            core_store.toggle_reaction(
                group_id, core_mid, emoji=emoji, actor_id=member.member_id, actor_name=member.display_name, mode="add",
            )
        reactions = _mirror_reaction_to_session_store(
            rt.store, session_id, row_id, emoji=emoji, actor_id=member.member_id, actor_name=member.display_name,
        )
        hub.publish(
            session_id,
            "group.reaction",
            {"group_id": group_id, "message_id": str(row_id), "reactions": reactions, "actor_id": member.member_id},
            generation=generation,
        )
    except Exception:  # noqa: BLE001
        logger.debug("Agent reaction attachment skipped", exc_info=True)


def execute_locked_round_table(
    rt: Any,
    *,
    core_store: Any,
    group_id: str,
    session_id: str,
    request_id: str,
    generation: int,
    hub: SessionEventHub,
    locks: Mapping[str, str],
    rt_speakers: Sequence[GroupMemberProfile],
    all_members: Sequence[GroupMemberProfile],
    settings: GroupRoomSettings,
    group_name: str,
    group_description: str,
    owner_label: str,
    primary_name: str,
    effective_prompt: str,
    raw_prompt: str,
    reply_to: Mapping[str, Any] | None,
    workspace_path: Path | None,
    stopped: Callable[[], bool],
    persist_fn: Callable[..., bool],
) -> dict[str, Any]:
    """Execute 2-company locked Round Table turns against blind base history."""
    publish_group_typing(hub, session_id, generation, rt_speakers, phase="thinking", mode="independent")
    base_hist = build_member_independent_history(
        rt, session_id, member=rt_speakers[0], settings=settings, owner_label=owner_label,
        primary_name=primary_name, effective_prompt=effective_prompt, raw_prompt=raw_prompt,
        blind_round=True, reply_to=reply_to,
    )
    jobs = [
        (m, locks[m.member_id], build_independent_system_prompt(
            rt, m, group_name=group_name, group_description=group_description,
            all_members=all_members, settings=settings, effective_mode="independent",
            owner_label=owner_label, tools_enabled=False, workspace_path=workspace_path,
        ))
        for m in rt_speakers
    ]
    try:
        batch = first_pass(rt, jobs, base_hist, stopped)
    except Exception:
        logger.warning("Room first pass stopped or unavailable", exc_info=True)
        return {
            "ok": False, "verdict": "error",
            "error": "room_interrupted" if stopped() else "room_unavailable",
            "content": "Round Table interrupted." if stopped() else "A locked model failed. No substitute was used.",
        }

    replies: list[dict[str, Any]] = []
    streamed_chunks: list[str] = []
    total_p = 0
    total_c = 0
    last_mid = ""
    persisted = False
    for m in rt_speakers:
        if stopped():
            break
        res, receipt = batch[m.member_id]
        last_mid = receipt["requested_model"]
        reply_text = strip_self_prefix(m, str((res or {}).get("content") or ""))
        usage = (res or {}).get("usage") or {}
        total_p += int(usage.get("prompt_tokens") or 0)
        total_c += int(usage.get("completion_tokens") or 0)
        if not reply_text:
            continue
        if not persist_fn(
            rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
            member=m, reply_text=reply_text, receipt=receipt, hop_count=1, turn_index=0,
        ):
            return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                    "content": "Group reply could not be saved to both histories; it was not published."}
        persisted = True
        replies.append({**receipt, "sender_id": m.member_id, "sender_name": m.display_name, "sender_role": m.role, "hop_count": 1, "content": reply_text, "tool_calls": []})
        chunk = f"**{m.display_name}** *({m.role})* · {receipt['requested_model']}\n\n{reply_text}"
        delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
        streamed_chunks.append(chunk)
        hub.publish(session_id, "group.speaker_completed", {"sender_id": m.member_id, "sender_name": m.display_name, "sender_role": m.role, "content": reply_text, "model_id": last_mid}, generation=generation)
        hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)

    return build_group_turn_result(
        stopped=stopped(), persisted_any=persisted, replies=replies,
        streamed_chunks=streamed_chunks, group_id=group_id, all_tool_calls=[],
        last_model_id=last_mid, total_prompt_tokens=total_p, total_completion_tokens=total_c,
    )


def execute_blind_or_consensus_turn(
    rt: Any,
    *,
    core_store: Any,
    group_id: str,
    session_id: str,
    request_id: str,
    generation: int,
    hub: SessionEventHub,
    plan: TurnRoutingPlan,
    all_members: Sequence[GroupMemberProfile],
    settings: GroupRoomSettings,
    group_name: str,
    group_description: str,
    owner_label: str,
    primary_name: str,
    effective_prompt: str,
    raw_prompt: str,
    reply_to: Mapping[str, Any] | None,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
    workspace_path: Path | None,
    stopped: Callable[[], bool],
    resolver_fn: Callable[..., tuple[Any, str]],
    persist_fn: Callable[..., bool],
) -> dict[str, Any]:
    """Execute blind parallel drafts (`Independent`) or deliberate + synthesize ONE answer (`Consensus`)."""
    phase_label = "deliberating" if plan.consolidate_consensus else "thinking"
    publish_group_typing(hub, session_id, generation, plan.initial_speakers, phase=phase_label, mode=plan.effective_mode)

    models_for_member: dict[str, tuple[Any, str]] = {}
    for m in plan.initial_speakers:
        t_mod, m_id, fatal = resolve_group_turn_model_or_error(
            rt, m, resolver=resolver_fn, prompt=effective_prompt,
            client_controls=client_controls, session_model_override=session_model_override,
            offline=offline, has_replies=bool(models_for_member), provider_failure_fn=provider_failure,
            failure_fn=failure, unconfigured_cls=UnconfiguredModel,
            room_agent_model=settings.agent_config(m.member_id).model,
        )
        if fatal is not None:
            return fatal
        if t_mod is not None:
            models_for_member[m.member_id] = (t_mod, m_id)

    active_speakers = [m for m in plan.initial_speakers if m.member_id in models_for_member]
    member_inputs: dict[str, tuple[Any, str, str, list[dict[str, str]]]] = {}
    for m in active_speakers:
        t_mod, m_id = models_for_member[m.member_id]
        hist = build_member_independent_history(
            rt, session_id, member=m, settings=settings, owner_label=owner_label,
            primary_name=primary_name, effective_prompt=effective_prompt, raw_prompt=raw_prompt,
            current_round_replies=(), blind_round=True, reply_to=reply_to,
        )
        sys_p = build_independent_system_prompt(
            rt, m, group_name=group_name, group_description=group_description,
            all_members=all_members, settings=settings, effective_mode=plan.effective_mode,
            owner_label=owner_label, tools_enabled=False, can_pass=False,
            role_directive=plan.role_directives.get(m.member_id, ""), workspace_path=workspace_path,
        )
        member_inputs[m.member_id] = (t_mod, m_id, sys_p, hist)

    def _worker(m: GroupMemberProfile) -> tuple[GroupMemberProfile, dict[str, Any], str]:
        if stopped():
            return m, {}, ""
        t_mod, m_id, sys_p, hist = member_inputs[m.member_id]
        res = invoke_group_member(
            rt, session_id=session_id, generation=generation, hub=hub,
            member=m, turn_model=t_mod, model_id=m_id, sys_prompt=sys_p,
            turn_history=hist, prior_actions=[], prior_mutating_calls=0,
            explicit_mention=False, use_tools=False, client_controls=client_controls,
            offline=offline, stopped=stopped, settings=settings, complete_fn=complete_model,
        )
        return m, res, m_id

    drafts: list[dict[str, Any]] = []
    total_p = 0
    total_c = 0
    last_mid = ""
    if active_speakers:
        with ThreadPoolExecutor(max_workers=max(1, min(4, len(active_speakers)))) as pool:
            futures = [pool.submit(_worker, m) for m in active_speakers]
            for fut in futures:
                m, res, m_id = fut.result()
                if stopped():
                    break
                text = strip_self_prefix(m, str((res or {}).get("content") or ""))
                usage = (res or {}).get("usage") or {}
                total_p += int(usage.get("prompt_tokens") or 0)
                total_c += int(usage.get("completion_tokens") or 0)
                last_mid = m_id or last_mid
                if text:
                    drafts.append({
                        "member": m, "sender_id": m.member_id, "sender_name": m.display_name,
                        "sender_role": m.role, "model_id": m_id, "content": text,
                    })

    if stopped():
        return build_group_turn_result(
            stopped=True, persisted_any=False, replies=[], streamed_chunks=[],
            group_id=group_id, all_tool_calls=[], last_model_id=last_mid,
            total_prompt_tokens=total_p, total_completion_tokens=total_c,
        )

    replies: list[dict[str, Any]] = []
    streamed_chunks: list[str] = []
    persisted = False

    if plan.consolidate_consensus and drafts:
        synth = plan.synthesizer or drafts[0]["member"]
        publish_group_typing(hub, session_id, generation, [synth], phase="synthesizing consensus", mode="consensus")
        if len(drafts) == 1:
            final_text, synth_mid = drafts[0]["content"], drafts[0]["model_id"]
        else:
            s_mod, synth_mid, s_fatal = resolve_group_turn_model_or_error(
                rt, synth, resolver=resolver_fn, prompt=effective_prompt,
                client_controls=client_controls, session_model_override=session_model_override,
                offline=offline, has_replies=True, provider_failure_fn=provider_failure,
                failure_fn=failure, unconfigured_cls=UnconfiguredModel,
                room_agent_model=settings.agent_config(synth.member_id).model,
            )
            if s_fatal is not None or s_mod is None:
                final_text = drafts[0]["content"]
            else:
                syn_res = synthesize_consensus_recommendation(
                    synthesizer=synth, prompt=effective_prompt, drafts=drafts,
                    group_name=group_name, owner_label=owner_label,
                    turn_model=s_mod, complete_fn=complete_model,
                )
                final_text = strip_self_prefix(synth, str(syn_res.get("content") or "")) or drafts[0]["content"]
                s_usage = syn_res.get("usage") or {}
                total_p += int(s_usage.get("prompt_tokens") or 0)
                total_c += int(s_usage.get("completion_tokens") or 0)
        last_mid = synth_mid or last_mid
        if stopped():
            return build_group_turn_result(
                stopped=True, persisted_any=False, replies=[], streamed_chunks=[],
                group_id=group_id, all_tool_calls=[], last_model_id=last_mid,
                total_prompt_tokens=total_p, total_completion_tokens=total_c,
            )
        extra_meta: dict[str, Any] = {
            "mode": "consensus", "consensus": True, "model_id": last_mid,
            "consensus_contributors": [
                {"agent_id": d["sender_id"], "name": d["sender_name"], "excerpt": d["content"][:400]}
                for d in drafts
            ],
        }
        if settings.routing_diagnostics:
            extra_meta["routing_diagnostics"] = plan.diagnostics
        if not persist_fn(
            rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
            member=synth, reply_text=final_text, receipt={}, hop_count=1, turn_index=0, extra_meta=extra_meta,
        ):
            return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                    "content": "Group consensus reply could not be saved."}
        persisted = True
        replies.append({
            "sender_id": synth.member_id, "sender_name": synth.display_name,
            "sender_role": f"{synth.role} · Room Consensus", "hop_count": 1,
            "content": final_text, "tool_calls": [], "consensus": True,
            "consensus_contributors": extra_meta["consensus_contributors"],
        })
        chunk = f"**{synth.display_name}** *(Room Consensus)*\n\n{final_text}"
        streamed_chunks.append(chunk)
        hub.publish(session_id, "group.speaker_completed", {"sender_id": synth.member_id, "sender_name": synth.display_name, "sender_role": f"{synth.role} · Room Consensus", "content": final_text, "model_id": last_mid, "consensus": True}, generation=generation)
        hub.publish(session_id, "text.delta", {"delta": chunk}, generation=generation)
        return build_group_turn_result(
            stopped=stopped(), persisted_any=persisted, replies=replies,
            streamed_chunks=streamed_chunks, group_id=group_id, all_tool_calls=[],
            last_model_id=last_mid, total_prompt_tokens=total_p, total_completion_tokens=total_c,
            routing_diagnostics=plan.diagnostics if settings.routing_diagnostics else None,
        )

    for d in drafts:
        if stopped():
            break
        m = d["member"]
        extra_ind: dict[str, Any] = {"mode": "independent", "independent": True, "model_id": d["model_id"]}
        if settings.routing_diagnostics:
            extra_ind["routing_diagnostics"] = plan.diagnostics
        if not persist_fn(
            rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
            member=m, reply_text=d["content"], receipt={}, hop_count=1, turn_index=0, extra_meta=extra_ind,
        ):
            return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                    "content": "Independent group reply could not be saved."}
        persisted = True
        replies.append({
            "sender_id": m.member_id, "sender_name": m.display_name, "sender_role": m.role,
            "hop_count": 1, "content": d["content"], "tool_calls": [], "independent": True,
        })
        chunk = f"**{m.display_name}** *({m.role})*\n\n{d['content']}"
        delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
        streamed_chunks.append(chunk)
        hub.publish(session_id, "group.speaker_completed", {"sender_id": m.member_id, "sender_name": m.display_name, "sender_role": m.role, "content": d["content"], "model_id": d["model_id"]}, generation=generation)
        hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)

    return build_group_turn_result(
        stopped=stopped(), persisted_any=persisted, replies=replies,
        streamed_chunks=streamed_chunks, group_id=group_id, all_tool_calls=[],
        last_model_id=last_mid, total_prompt_tokens=total_p, total_completion_tokens=total_c,
        routing_diagnostics=plan.diagnostics if settings.routing_diagnostics else None,
    )
