"""Multi-agent Group Chat turn orchestrator for Nexus & Hermes rooms.

Routes prompts sent to ``metadata["kind"] == "group"`` sessions across the room's
configured local agents, persists attributed messages to both the session transcript
and ``CoreGroupStore`` / ``PhoneBridgeState``, and streams each member's response
live over ``SessionEventHub``.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jaeger_cognition import IdentityProfile, compile_layered_system_prompt
from jaeger_models.invocation import complete_model

from ..agent_registry import resolve_agent_id
from ..client_controls import ClientControls, offline_model, offline_scope
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..core_groups_store import CoreGroupStore, is_group_estop_active
from ..model_failure import failure, provider_failure
from ..room_connections import valid_locks
from ..stream import SessionEventHub
from .character_catalog_service import resolve_run_character_and_agent
from .group_tool_executor import (
    build_group_turn_result,
    can_use_group_tools,
    enqueue_peer_followups,
    format_member_action_summary,
    invoke_group_member,
    resolve_group_turn_model_or_error,
)
from .room_first_pass import first_pass
from .turn_model_router import (
    UnconfiguredModel,
    guard_with_preflight,
    resolve_model_or_tier,
    resolve_turn_model,
    selection_is_exact,
)
from .vision_inference_service import describe_images

logger = logging.getLogger(__name__)

_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_-]{1,64})")
_BROADCAST_MENTIONS = frozenset({"all", "everyone", "everybody", "team", "room"})
_DEFAULT_MAX_RESPONDERS = 6


@dataclass(frozen=True)
class GroupMemberProfile:
    member_id: str
    display_name: str
    role: str
    instructions: str
    model_override: str
    aliases: tuple[str, ...]
    is_primary: bool


def _normalize_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "", str(raw or "").strip().lower())


def _resolve_member_profile(rt: Any, raw_member_id: str, fallback_display: str = "") -> GroupMemberProfile | None:
    raw = str(raw_member_id or "").strip()
    if not raw:
        return None
    low = raw.lower()
    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    primary_name = str(getattr(ident, "ai_name", "") or "").strip() or "Jaeger"

    if low in ("jaeger", "default") or (primary_name and low == primary_name.lower()):
        aliases = tuple(
            dict.fromkeys(
                tok
                for tok in ("jaeger", "default", _normalize_token(primary_name))
                if tok
            )
        )
        return GroupMemberProfile(
            member_id="jaeger",
            display_name=primary_name,
            role="Primary Agent & Coordinator",
            instructions="",
            model_override="",
            aliases=aliases,
            is_primary=True,
        )

    canonical_id = resolve_agent_id(low) or low
    direct_bot = None
    if getattr(rt, "bot_roster", None) is not None:
        direct_bot = rt.bot_roster.get(canonical_id) or rt.bot_roster.get(low)
        if direct_bot is not None and not getattr(direct_bot, "enabled", True):
            return None

    spec_agent = None
    try:
        _, spec_agent = resolve_run_character_and_agent(rt, character_id="default", agent_id=canonical_id)
    except Exception:  # noqa: BLE001
        logger.debug("Could not resolve native specialist identity for %s", canonical_id, exc_info=True)

    display_name = ""
    role = "Specialist Agent"
    instructions_parts: list[str] = []
    aliases_set: set[str] = {_normalize_token(raw), _normalize_token(canonical_id)}

    if direct_bot is not None:
        display_name = str(getattr(direct_bot, "name", "") or "").strip()
        spec_text = str(getattr(direct_bot, "specialty", "") or "").strip()
        if spec_text:
            role = spec_text
        instr = str(getattr(direct_bot, "instructions", "") or "").strip()
        if instr:
            instructions_parts.append(instr)
        for alias in getattr(direct_bot, "aliases", ()) or ():
            tok = _normalize_token(str(alias))
            if tok:
                aliases_set.add(tok)

    if spec_agent is not None:
        if not display_name:
            display_name = str(getattr(spec_agent, "name", "") or "").strip()
        if role == "Specialist Agent" and getattr(spec_agent, "role", ""):
            role = str(spec_agent.role).strip()
        discipline = str(getattr(spec_agent, "discipline", "") or "").strip()
        if discipline and discipline not in instructions_parts:
            instructions_parts.append(discipline)
        aliases_set.add(_normalize_token(spec_agent.name))

    if not display_name:
        display_name = fallback_display.strip() or raw.replace("_", " ").title()
    aliases_set.add(_normalize_token(display_name))
    aliases_set.discard("")

    return GroupMemberProfile(
        member_id=canonical_id,
        display_name=display_name,
        role=role,
        instructions="\n".join(instructions_parts).strip(),
        model_override=str(getattr(direct_bot, "model_override", "") or "").strip() if direct_bot is not None else "",
        aliases=tuple(sorted(aliases_set)),
        is_primary=False,
    )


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
        except Exception:  # noqa: BLE001
            logger.debug("CoreGroupStore lookup failed for %s", group_id, exc_info=True)

    if not raw_entries:
        raw_ids = metadata.get("agent_ids")
        if isinstance(raw_ids, list):
            for aid in raw_ids:
                s = str(aid or "").strip()
                if s:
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
        prof = _resolve_member_profile(rt, mid, fallback_display=dname)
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
    """Choose which group members should answer this turn based on @mentions."""
    if not members:
        return []
    cap = max(1, min(int(max_responders), 12))
    raw_mentions = [_normalize_token(tok) for tok in _MENTION_RE.findall(prompt or "")]
    mentions = [m for m in raw_mentions if m]
    if any(m in _BROADCAST_MENTIONS for m in mentions):
        return members[:cap]
    if mentions:
        matched: list[GroupMemberProfile] = []
        seen: set[str] = set()
        for tok in mentions:
            for member in members:
                if member.member_id in seen:
                    continue
                if tok == member.member_id or tok in member.aliases:
                    seen.add(member.member_id)
                    matched.append(member)
        if matched:
            return matched[:cap]
    return members[:cap]


def _sync_phone_bridge_group_message(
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
                group_id,
                next_seq,
                "message.user",
                {"text": msg["text"], "message_id": msg["id"]},
                actor_id="user",
                event_id=idempotency_key or None,
                authority_epoch=int(grp.get("authority_epoch") or 1),
            )
        else:
            ev = _room_event(
                group_id,
                next_seq,
                "message.member",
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


def _format_recent_group_history(
    rt: Any,
    session_id: str,
    *,
    owner_label: str,
    primary_name: str,
    limit: int = 16,
) -> list[dict[str, str]]:
    """Build speaker-attributed transcript history for group chat context."""
    rows = rt.store.list_messages(session_id, latest=True, limit=limit) if hasattr(rt.store, "list_messages") else []
    history: list[dict[str, str]] = []
    for row in rows:
        role = str(row.get("role") or "").strip().lower()
        content = str(row.get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        if role == "user":
            history.append({"role": "user", "content": f"[{owner_label}]: {content}"})
        else:
            speaker = str(meta.get("sender_name") or meta.get("agent_name") or meta.get("sender_id") or primary_name).strip()
            history.append({"role": "assistant", "content": f"[{speaker}]: {content}"})
    return history


def _build_member_system_prompt(
    rt: Any,
    member: GroupMemberProfile,
    *,
    group_name: str,
    all_members: list[GroupMemberProfile],
    owner_label: str,
    tools_enabled: bool = False,
) -> str:
    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    if member.is_primary:
        base = compile_layered_system_prompt(ident, character=None, agent=None)
    else:
        _, spec_agent = resolve_run_character_and_agent(rt, character_id="default", agent_id=member.member_id)
        member_identity = IdentityProfile(
            ai_name=member.display_name,
            owner_name=ident.owner_name,
        )
        base = compile_layered_system_prompt(member_identity, character=None, agent=spec_agent)
        if member.instructions:
            base += f"\n\n[Specialist Profile: {member.display_name} (@{member.member_id})]\n{member.instructions}"

    roster_lines = "\n".join(
        f"- {m.display_name} (@{m.member_id}) — {m.role}" + (" [you]" if m.member_id == member.member_id else "")
        for m in all_members
    )
    tool_rule = (
        "- You have live workspace tools enabled in this group chat. When asked to inspect, verify, edit, or run tests, "
        "use your tools directly and report verified results—never claim you lack tool access or fabricate outputs.\n"
        if tools_enabled
        else "- Tools are disabled for this turn (text-only/relayed/locked mode). Do not claim to have executed commands or edited files.\n"
    )
    group_block = (
        f"\n\n<group_chat_context>\n"
        f"Room: {group_name}\n"
        f"Owner in room: {owner_label}\n"
        f"Active members in this group chat ({len(all_members)}):\n"
        f"{roster_lines}\n\n"
        f"Group chat rules:\n"
        f"- You are speaking as **{member.display_name}** (@{member.member_id}). Stay authentically in your own voice and specialty.\n"
        f"- Acknowledge the room and your teammates naturally; do NOT claim you are alone or that no other agents are in the group.\n"
        f"{tool_rule}"
        f"- Respond concisely unless depth or execution output is requested, and NEVER write dialogue on behalf of other members.\n"
        f"- Do NOT prefix your reply with your own name (the UI already displays your speaker badge).\n"
        f"</group_chat_context>"
    )
    return base + group_block


def _resolve_member_model(
    rt: Any,
    member: GroupMemberProfile,
    *,
    prompt: str,
    client_controls: ClientControls,
    session_model_override: str,
    offline: str,
) -> tuple[Any, str]:
    tier = str(getattr(client_controls, "capability_tier", "") or "")
    exact = False
    if client_controls.model:
        exact = selection_is_exact(client_controls.model, capability_tier=tier)
        turn_model = rt._build_active_model(explicit_model_id=client_controls.model, allow_fallback=False)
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
        except Exception:  # noqa: BLE001
            logger.debug("Could not read pinned primary while resolving a group member model", exc_info=True)
            pinned_primary = ""
        exact = selection_is_exact(pinned_primary, capability_tier=tier)
        turn_model, _ = resolve_turn_model(rt, prompt)

    if isinstance(turn_model, UnconfiguredModel):
        return turn_model, ""
    if offline and not offline_model(turn_model):
        return None, "local_model_required"
    turn_model = guard_with_preflight(
        rt,
        turn_model,
        is_autonomous=False,
        allow_local_fallback=not exact,
        allow_provider_failover=not exact,
    )
    base_mod = getattr(turn_model, "active_model", getattr(turn_model, "primary", turn_model))
    model_id = str(getattr(base_mod, "model_id", getattr(base_mod, "name", "")))
    return turn_model, model_id


def _is_aborted(rt: Any, session_id: str) -> bool:
    coord = getattr(rt, "coordinator", None)
    if coord is None:
        return False
    mailboxes = getattr(coord, "_mailboxes", None)
    if isinstance(mailboxes, Mapping):
        mb = mailboxes.get(session_id)
        abort_ev = getattr(mb, "abort_event", None)
        if abort_ev is not None and abort_ev.is_set():
            return True
    return False


def _sync_group_owner_prompt(
    rt: Any,
    core_store: Any,
    *,
    group_id: str,
    session_id: str,
    request_id: str,
    owner_label: str,
    prompt: str,
    user_mentions: list[str],
) -> bool:
    if core_store is not None and group_id:
        try:
            core_store.append_message(
                group_id, sender_id="owner", content=prompt, sender_kind="human",
                mentions=user_mentions, idempotency_key=f"user:{request_id}",
                metadata={"session_id": session_id, "request_id": request_id}, is_relay=False,
            )
        except Exception:  # noqa: BLE001
            logger.exception("CoreGroupStore owner message persistence failed for %s", group_id)
            return False
    _sync_phone_bridge_group_message(
        rt, group_id, sender_id="owner", display_name=owner_label, text=prompt,
        is_user=True, idempotency_key=f"user:{request_id}",
    )
    return True


def _persist_attributed_reply(
    rt: Any, core_store: Any, *, group_id: str, session_id: str, request_id: str,
    member: Any, reply_text: str, receipt: dict[str, Any],
    hop_count: int = 1, turn_index: int = 0,
) -> bool:
    msg_meta: dict[str, Any] = {
        "request_id": request_id,
        "verdict": "complete",
        "kind": "group_reply",
        "group_id": group_id,
        "hop_count": hop_count,
        **receipt,
        "sender_id": member.member_id,
        "sender_name": member.display_name,
        "sender_role": member.role,
        "agent_id": member.member_id,
        "presentation": [{"type": "text", "text": reply_text}],
    }
    if not callable(getattr(rt.store, "append_message", None)):
        logger.error("Group transcript writer unavailable for %s", request_id)
        return False

    idem = f"reply:{request_id}:{member.member_id}" if turn_index == 0 else f"reply:{request_id}:{member.member_id}:h{turn_index}"
    if core_store is not None and group_id:
        try:
            core_store.append_message(
                group_id,
                sender_id=member.member_id,
                content=reply_text,
                sender_kind="agent",
                hop_count=hop_count,
                idempotency_key=idem,
                metadata={"session_id": session_id, "sender_name": member.display_name},
                is_relay=False,
            )
        except Exception:  # noqa: BLE001
            logger.warning("CoreGroupStore reply persistence failed for %s/%s", group_id, member.member_id, exc_info=True)
            return False

    try:
        rt.store.append_message(session_id, "assistant", reply_text, metadata=msg_meta)
    except Exception:  # noqa: BLE001
        logger.exception("Group transcript persistence failed for %s/%s", group_id, member.member_id)
        return False

    _sync_phone_bridge_group_message(
        rt,
        group_id,
        sender_id=member.member_id,
        display_name=member.display_name,
        text=reply_text,
        is_user=False,
        idempotency_key=idem,
    )

    return True


def execute_group_turn(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
    *,
    images: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    """Execute a multi-agent turn for a group chat session and persist per-agent replies."""
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    request_id = str(run_ctx.get("request_id") or f"grp_{uuid.uuid4().hex[:10]}")
    client_controls = ClientControls.parse(run_ctx.get("client_controls"))
    offline = "offline" if client_controls.offline_only else offline_scope(prompt)

    if is_group_estop_active(getattr(rt, "state_dir", None), getattr(rt, "governor", None)):
        msg = "Group chat execution is paused while E-Stop is active."
        hub.publish(session_id, "text.delta", {"delta": msg}, generation=generation)
        return {"ok": False, "verdict": "error", "content": msg, "error": "estop_active"}

    sess_row = rt.store.get_session(session_id) if hasattr(rt.store, "get_session") else {}
    sess_meta = dict(metadata or (sess_row.get("metadata") if isinstance(sess_row, Mapping) else None) or {})
    group_id = str(sess_meta.get("group_id") or sess_meta.get("room_id") or "").strip()
    group_name = str((sess_row or {}).get("title") or "Group Chat").strip() or "Group Chat"
    session_model_override = str(sess_meta.get("model") or "").strip()

    ident = rt.identity.get() if hasattr(rt, "identity") else IdentityProfile()
    owner_name_raw = str(getattr(ident, "owner_name", "") or "").strip()
    owner_label = owner_name_raw if (owner_name_raw and owner_name_raw.lower() != "owner") else "Owner"
    primary_name = str(getattr(ident, "ai_name", "") or "").strip() or "Jaeger"

    members, core_store = resolve_group_members(rt, group_id, sess_meta)
    responders = select_group_responders(prompt, members)
    if not responders:
        msg = "No active agents are configured in this group chat."
        hub.publish(session_id, "text.delta", {"delta": msg}, generation=generation)
        return {"ok": False, "verdict": "error", "content": msg, "error": "no_group_members"}

    stored = (sess_row.get("metadata") or {}) if isinstance(sess_row, Mapping) else {}
    locks = stored.get("room_models", sess_meta.get("room_models"))
    if locks is not None:
        if offline:
            return failure("local_model_required")
        if not valid_locks(locks, [m.member_id for m in members]):
            return {"ok": False, "verdict": "error", "error": "room_members_changed",
                    "content": "Room members and provider locks no longer match."}

    # Sync owner prompt into CoreGroupStore + PhoneBridgeState.
    user_mentions = [m.member_id for m in responders] if _MENTION_RE.search(prompt or "") else []
    if not _sync_group_owner_prompt(
        rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
        owner_label=owner_label, prompt=prompt, user_mentions=user_mentions,
    ):
        return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                "content": "Your message could not be saved to the group history. No agents were started."}

    effective_prompt = prompt
    if images:
        if offline:
            return failure("offline_vision")
        hub.publish(session_id, "state", {"text": f"Looking at {len(images)} image(s)…"}, generation=generation)
        notes = describe_images(rt, images, hub, generation, session_id, prompt=prompt)
        img_block = "\n".join(f"[image {i + 1}] {note}" for i, note in enumerate(notes))
        effective_prompt = f"Attached image(s):\n{img_block}\n\n{prompt or '(no text)'}"

    base_history = _format_recent_group_history(rt, session_id, owner_label=owner_label, primary_name=primary_name, limit=16)
    # Coordinator already persisted the latest user message before calling execute_turn;
    # avoid duplicating it if it's already the last item in base_history.
    user_line = f"[{owner_label}]: {effective_prompt}"
    if base_history and base_history[-1]["role"] == "user" and prompt.strip() in base_history[-1]["content"]:
        base_history[-1] = {"role": "user", "content": user_line}
    else:
        base_history.append({"role": "user", "content": user_line})

    if locks and any(offline_scope(row["content"]) for row in base_history):
        return failure("local_model_required")
    rt.governor.begin_owner_work(reason=f"group:{group_id or session_id}")
    turn_history = list(base_history)
    replies: list[dict[str, Any]] = []
    streamed_chunks: list[str] = []
    all_tool_calls: list[dict[str, Any]] = []
    prior_actions: list[str] = []
    prior_mutating_calls = 0
    explicit_mentions = bool(user_mentions)
    use_tools = can_use_group_tools(
        rt, run_ctx, client_controls, locks=locks, session_id=session_id, offline=offline,
    )
    total_prompt_tokens = 0
    total_completion_tokens = 0
    last_model_id = ""
    persisted_any = False

    try:
        def stopped():
            return _is_aborted(rt, session_id) or is_group_estop_active(
                getattr(rt, "state_dir", None), getattr(rt, "governor", None))

        batch = {}
        if locks is not None:
            jobs = [(m, locks[m.member_id], _build_member_system_prompt(
                rt, m, group_name=group_name, all_members=members, owner_label=owner_label)) for m in responders]
            hub.publish(session_id, "state", {"text": "Preparing independent replies…"}, generation=generation)
            try:
                batch = first_pass(rt, jobs, base_history, stopped)
            except Exception:
                logger.warning("Room first pass stopped or unavailable", exc_info=True)
                return {"ok": False, "verdict": "error", "error": "room_interrupted" if stopped() else "room_unavailable",
                        "content": "Round Table interrupted." if stopped() else "A locked model failed. No substitute was used."}
        queue: list[tuple[GroupMemberProfile, int, str]] = [(m, 0, "") for m in responders]
        turns_per_member: dict[str, int] = {}
        max_total_turns = min(6, len(responders) + 2)
        max_turns_per_member = 2
        max_hops = 2
        turn_cursor = 0
        while queue and len(replies) < max_total_turns:
            member, hop, triggered_by = queue.pop(0)
            turn_cursor += 1
            if stopped():
                break
            hub.publish(
                session_id,
                "state",
                {"text": f"{member.display_name} is replying ({turn_cursor}/{turn_cursor + len(queue)})…"},
                generation=generation,
            )
            receipt = {}
            res: dict[str, Any] | None = None
            if batch:
                res, receipt = batch[member.member_id]
                model_id = last_model_id = receipt["requested_model"]
            else:
                turn_model, model_id, fatal = resolve_group_turn_model_or_error(
                    rt, member, resolver=_resolve_member_model, prompt=effective_prompt,
                    client_controls=client_controls, session_model_override=session_model_override,
                    offline=offline, has_replies=bool(replies), provider_failure_fn=provider_failure,
                    failure_fn=failure, unconfigured_cls=UnconfiguredModel,
                )
                if fatal is not None:
                    return fatal
                if turn_model is None:
                    continue
                last_model_id = model_id or last_model_id
            try:
                if not batch:
                    sys_prompt = _build_member_system_prompt(
                        rt, member, group_name=group_name, all_members=members,
                        owner_label=owner_label, tools_enabled=use_tools,
                    )
                    res = invoke_group_member(
                        rt, session_id=session_id, generation=generation, hub=hub,
                        member=member, turn_model=turn_model, model_id=model_id,
                        sys_prompt=sys_prompt, turn_history=turn_history,
                        prior_actions=prior_actions, prior_mutating_calls=prior_mutating_calls,
                        explicit_mention=explicit_mentions or bool(triggered_by), use_tools=use_tools,
                        client_controls=client_controls, offline=offline, stopped=stopped,
                        peer_followup_from=triggered_by, complete_fn=complete_model,
                    )
                reply_text = str((res or {}).get("content") or "").strip()
                prefix_re = re.compile(
                    rf"^(?:\*\*|\[)?{re.escape(member.display_name)}(?:\*\*|\])?\s*[:\-—]\s*",
                    re.IGNORECASE,
                )
                reply_text = prefix_re.sub("", reply_text).strip()
                usage = (res or {}).get("usage") or {}
                total_prompt_tokens += int(usage.get("prompt_tokens") or 0)
                total_completion_tokens += int(usage.get("completion_tokens") or 0)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Group responder %s failed: %s", member.member_id, exc, exc_info=True)
                if not replies and not queue:
                    return provider_failure(exc)
                reply_text = f"(Could not reply right now: {type(exc).__name__})"

            # Recheck cancellation immediately after generation so a stopped turn never persists or publishes.
            if stopped():
                break
            if not reply_text:
                continue

            member_tools, mut_cnt, action_line = format_member_action_summary(member, res or {})
            if member_tools:
                all_tool_calls.extend(member_tools)
                prior_mutating_calls += mut_cnt
                prior_actions.append(action_line)

            member_turn_idx = turns_per_member.get(member.member_id, 0)
            if stopped():
                break
            if not _persist_attributed_reply(
                rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
                member=member, reply_text=reply_text, receipt=receipt,
                hop_count=hop + 1, turn_index=member_turn_idx,
            ):
                return {"ok": False, "verdict": "error", "error": "group_history_write_failed",
                        "content": "Group reply could not be saved to both histories; it was not published. "
                                   "A partial record may exist; check histories before retrying."}
            persisted_any = True
            if stopped():
                break
            turns_per_member[member.member_id] = member_turn_idx + 1

            replies.append({
                **receipt,
                "sender_id": member.member_id,
                "sender_name": member.display_name,
                "sender_role": member.role,
                "hop_count": hop + 1,
                "content": reply_text,
                "tool_calls": member_tools,
            })
            turn_history.append({"role": "assistant", "content": f"[{member.display_name}]: {reply_text}"})

            chunk = f"**{member.display_name}** *({member.role})*\n\n{reply_text}"
            if receipt:
                chunk = chunk.replace("\n\n", f" · {receipt['requested_model']}\n\n", 1)
            delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
            streamed_chunks.append(chunk)
            if not stopped():
                hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)

            if locks is None and not stopped():
                enqueue_peer_followups(
                    queue, reply_text=reply_text, member=member, members=members,
                    hop=hop, max_hops=max_hops, turns_per_member=turns_per_member,
                    max_turns_per_member=max_turns_per_member,
                    replies_count=len(replies), max_total_turns=max_total_turns,
                )
    finally:
        rt.governor.end_owner_work()

    return build_group_turn_result(
        stopped=stopped(),
        persisted_any=persisted_any,
        replies=replies,
        streamed_chunks=streamed_chunks,
        group_id=group_id,
        all_tool_calls=all_tool_calls,
        last_model_id=last_model_id,
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
    )


def build_core_group_relay_dispatcher(store: Any, coordinator: Any) -> Any:
    """Build the `/v1/groups` relay dispatcher callback without inflating `server.py`."""
    from .group_relay_dispatch import build_core_group_relay_dispatcher as build_dispatcher

    return build_dispatcher(store, coordinator)

__all__ = [
    "GroupMemberProfile",
    "build_core_group_relay_dispatcher",
    "execute_group_turn",
    "resolve_group_members",
    "select_group_responders",
]
