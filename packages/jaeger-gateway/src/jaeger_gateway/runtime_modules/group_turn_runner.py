"""Multi-agent Group Chat turn orchestrator for Nexus & Hermes rooms.

Routes prompts sent to ``metadata["kind"] == "group"`` sessions across the room's
configured local agents, persists attributed messages to both the session transcript
and ``CoreGroupStore`` / ``PhoneBridgeState``, and streams each member's response
live over ``SessionEventHub``.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import time
import uuid
from collections.abc import Mapping
from typing import Any

from jaeger_cognition import IdentityProfile, compile_layered_system_prompt
from jaeger_models import estimate_local_model_gb, infer_local_model_backend
from jaeger_models.invocation import complete_model
from jaeger_orchestration import PriorityTier

from ..agent_registry import resolve_agent_id
from ..client_controls import ClientControls, offline_model, offline_scope
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..core_groups_store import CoreGroupStore, is_group_estop_active
from ..model_failure import failure, provider_failure
from ..stream import SessionEventHub
from .character_catalog_service import resolve_run_character_and_agent
from .subagent_loop_builder import guard_local_model_port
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
    group_block = (
        f"\n\n<group_chat_context>\n"
        f"Room: {group_name}\n"
        f"Owner in room: {owner_label}\n"
        f"Active members in this group chat ({len(all_members)}):\n"
        f"{roster_lines}\n\n"
        f"Group chat rules:\n"
        f"- You are speaking as **{member.display_name}** (@{member.member_id}). Stay authentically in your own voice and specialty.\n"
        f"- Acknowledge the room and your teammates naturally; do NOT claim you are alone or that no other agents are in the group.\n"
        f"- Respond concisely (usually 1–4 sentences unless depth is explicitly requested) and NEVER write dialogue on behalf of other members.\n"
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
    elif session_model_override:
        exact = selection_is_exact(session_model_override, capability_tier=tier)
        turn_model, _ = resolve_model_or_tier(rt, session_model_override, allow_fallback=not exact)
    elif member.model_override:
        exact = selection_is_exact(member.model_override)
        turn_model, _ = resolve_model_or_tier(rt, member.model_override, allow_fallback=not exact)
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
) -> None:
    if core_store is not None and group_id:
        try:
            core_store.append_message(
                group_id, sender_id="owner", content=prompt, sender_kind="human",
                mentions=user_mentions, idempotency_key=f"user:{request_id}",
                metadata={"session_id": session_id, "request_id": request_id}, is_relay=False,
            )
        except Exception:  # noqa: BLE001
            logger.debug("CoreGroupStore user message sync skipped for %s", group_id, exc_info=True)
    _sync_phone_bridge_group_message(
        rt, group_id, sender_id="owner", display_name=owner_label, text=prompt,
        is_user=True, idempotency_key=f"user:{request_id}",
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

    # Sync owner prompt into CoreGroupStore + PhoneBridgeState.
    user_mentions = [m.member_id for m in responders] if _MENTION_RE.search(prompt or "") else []
    _sync_group_owner_prompt(
        rt, core_store, group_id=group_id, session_id=session_id, request_id=request_id,
        owner_label=owner_label, prompt=prompt, user_mentions=user_mentions,
    )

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

    rt.governor.begin_owner_work(reason=f"group:{group_id or session_id}")
    turn_history = list(base_history)
    replies: list[dict[str, Any]] = []
    streamed_chunks: list[str] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    last_model_id = ""
    persisted_any = False

    try:
        for idx, member in enumerate(responders):
            if _is_aborted(rt, session_id):
                break
            hub.publish(
                session_id,
                "state",
                {"text": f"{member.display_name} is replying ({idx + 1}/{len(responders)})…"},
                generation=generation,
            )
            try:
                turn_model, model_id = _resolve_member_model(
                    rt,
                    member,
                    prompt=effective_prompt,
                    client_controls=client_controls,
                    session_model_override=session_model_override,
                    offline=offline,
                )
            except (ImportError, OSError, ValueError, RuntimeError, PermissionError) as exc:
                if not replies:
                    return provider_failure(exc)
                logger.warning("Group member %s model resolution failed: %s", member.member_id, exc)
                continue

            if turn_model is None and model_id == "local_model_required":
                if not replies:
                    return failure("local_model_required")
                logger.warning("Group member %s requires local model after partial reply", member.member_id)
                continue
            if isinstance(turn_model, UnconfiguredModel):
                if not replies:
                    return failure("model_unavailable" if client_controls.model else "setup_required")
                continue

            last_model_id = model_id or last_model_id
            local_backend = infer_local_model_backend(model_id)
            needs_local_slot = local_backend is not None
            acquired = False
            try:
                if needs_local_slot:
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

                sys_prompt = _build_member_system_prompt(
                    rt,
                    member,
                    group_name=group_name,
                    all_members=members,
                    owner_label=owner_label,
                )
                model_messages: list[dict[str, Any]] = [
                    {"role": "system", "content": sys_prompt},
                    *turn_history,
                ]
                res = complete_model(
                    turn_model,
                    model_messages,
                    max_tokens=480,
                    temperature=0.6,
                )
                reply_text = str((res or {}).get("content") or "").strip()
                # Strip accidental leading "[Name]: " or "**Name:** " self-prefixes.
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
                if not replies and idx == len(responders) - 1:
                    return provider_failure(exc)
                reply_text = f"(Could not reply right now: {type(exc).__name__})"
            finally:
                if acquired and model_id:
                    rt.governor.release_heavy_model(model_id)

            if not reply_text:
                continue

            # Persist individual attributed message into session transcript.
            msg_meta: dict[str, Any] = {
                "request_id": request_id,
                "verdict": "complete",
                "kind": "group_reply",
                "group_id": group_id,
                "sender_id": member.member_id,
                "sender_name": member.display_name,
                "sender_role": member.role,
                "agent_id": member.member_id,
                "presentation": [{"type": "text", "text": reply_text}],
            }
            if hasattr(rt.store, "append_message"):
                rt.store.append_message(session_id, "assistant", reply_text, metadata=msg_meta)
                persisted_any = True

            if core_store is not None and group_id:
                try:
                    core_store.append_message(
                        group_id,
                        sender_id=member.member_id,
                        content=reply_text,
                        sender_kind="agent",
                        hop_count=1,
                        idempotency_key=f"reply:{request_id}:{member.member_id}",
                        metadata={"session_id": session_id, "sender_name": member.display_name},
                        is_relay=False,
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("CoreGroupStore reply sync skipped for %s/%s", group_id, member.member_id, exc_info=True)

            _sync_phone_bridge_group_message(
                rt,
                group_id,
                sender_id=member.member_id,
                display_name=member.display_name,
                text=reply_text,
                is_user=False,
                idempotency_key=f"reply:{request_id}:{member.member_id}",
            )

            replies.append({
                "sender_id": member.member_id,
                "sender_name": member.display_name,
                "sender_role": member.role,
                "content": reply_text,
            })
            turn_history.append({"role": "assistant", "content": f"[{member.display_name}]: {reply_text}"})

            chunk = f"**{member.display_name}** *({member.role})*\n\n{reply_text}"
            delta = chunk if not streamed_chunks else f"\n\n---\n\n{chunk}"
            streamed_chunks.append(chunk)
            hub.publish(session_id, "text.delta", {"delta": delta}, generation=generation)
    finally:
        rt.governor.end_owner_work()

    combined = "\n\n---\n\n".join(streamed_chunks)
    if not replies:
        return {
            "ok": False,
            "verdict": "error",
            "content": "None of the group members were able to respond.",
            "error": "no_group_replies",
        }
    return {
        "ok": True,
        "verdict": "complete",
        "content": combined,
        "group_id": group_id,
        "group_messages_persisted": persisted_any,
        "group_replies": replies,
        "model_id": last_model_id,
        "usage": {
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "model_calls": len(replies),
        },
    }


def build_core_group_relay_dispatcher(store: Any, coordinator: Any) -> Any:
    """Build the `/v1/groups` relay dispatcher callback without inflating `server.py`."""
    import uuid as _uuid

    def _core_group_relay_dispatcher(group: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
        gid = str(group.get("group_id") or "").strip()
        text = str(message.get("content") or "").strip()
        if not gid or not text or coordinator is None:
            return {"dispatched": False, "reason": "coordinator_unavailable"}
        meta = group.get("metadata") if isinstance(group.get("metadata"), Mapping) else {}
        linked_sid = str(meta.get("session_id") or "").strip()
        safe_gid = "".join(c if (c.isalnum() or c in "-_") else "_" for c in gid).strip("_") or "default"
        target_sid = linked_sid if (linked_sid and not linked_sid.startswith("group:")) else f"sess_group_{safe_gid}"
        member_ids = [
            str(m.get("member_id") or "").strip()
            for m in (group.get("members") or ())
            if isinstance(m, Mapping) and str(m.get("member_id") or "").strip()
        ] or ["jaeger"]
        if store.get_session(target_sid) is None:
            store.create_session(
                session_id=target_sid,
                title=str(group.get("name") or f"Group · {gid}"),
                metadata={"kind": "group", "group_id": gid, "agent_ids": member_ids},
            )
        req_id = f"grprelay_{str(message.get('message_id') or _uuid.uuid4().hex[:10])}"
        rid, _fut = coordinator.submit(target_sid, text, request_id=req_id, owner_authenticated=True)
        return {"dispatched": True, "session_id": target_sid, "request_id": rid}

    return _core_group_relay_dispatcher


__all__ = [
    "GroupMemberProfile",
    "build_core_group_relay_dispatcher",
    "execute_group_turn",
    "resolve_group_members",
    "select_group_responders",
]
