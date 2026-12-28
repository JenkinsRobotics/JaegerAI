"""Visible coordination stream cards, peer reply wake-on-reply, and routine wake chain tracking."""

from __future__ import annotations

from contextvars import ContextVar
import hashlib
import logging
from typing import Any, Mapping

from jaeger_orchestration import RoutineError

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..dispatch import resolve_dispatch_session_id
from ..store import MAIN_CHAT_SESSION_ID
from .bot_dm_service import ensure_bot_dm_session

logger = logging.getLogger(__name__)

MAX_PEER_FAN_OUT = 4
OWNER_DIRECT_TARGETS = frozenset(
    {"owner", "user", "matthew", "main_chat", "sess_jaeger_chat", "dispatch"}
)
_SENSITIVE_KEYS = frozenset({"token", "webhook_token", "secret", "signature", "authorization", "api_key"})

ACTIVE_CHAIN_ID: ContextVar[str] = ContextVar("jaeger_active_chain_id", default="")


def _bounded_set(rt: Any, attr: str) -> set[str]:
    bag = getattr(rt, attr, None)
    if not isinstance(bag, set):
        bag = set()
        setattr(rt, attr, bag)
    if len(bag) > 2048:
        bag.clear()
    return bag


def _chain_map(rt: Any, attr: str) -> dict[str, str]:
    mapping = getattr(rt, attr, None)
    if not isinstance(mapping, dict):
        mapping = {}
        setattr(rt, attr, mapping)
    if len(mapping) > 1024:
        mapping.clear()
    return mapping


def set_session_chain_id(rt: Any, session_id: str, chain_id: str) -> None:
    sid = str(session_id or "").strip()
    cid = str(chain_id or "").strip()
    if sid and cid:
        _chain_map(rt, "_session_chain_ids")[sid] = cid


def set_exchange_chain_id(rt: Any, key: str, chain_id: str) -> None:
    k = str(key or "").strip()
    cid = str(chain_id or "").strip()
    if k and cid:
        _chain_map(rt, "_exchange_chain_ids")[k] = cid


def pop_exchange_chain_id(rt: Any, key: str) -> None:
    mapping = getattr(rt, "_exchange_chain_ids", None)
    if isinstance(mapping, dict):
        mapping.pop(str(key or "").strip(), None)


def get_active_chain_id(rt: Any = None, *, origin_session: str = "") -> str:
    """Resolve the active coordination chain_id from ContextVar, active run context, or session map."""
    ambient = str(ACTIVE_CHAIN_ID.get() or "").strip()
    if ambient:
        return ambient
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    ctx_cid = str(ctx.get("chain_id") or "").strip()
    if ctx_cid:
        return ctx_cid
    if rt is not None:
        smap = getattr(rt, "_session_chain_ids", None)
        if isinstance(smap, dict):
            for candidate in (origin_session, str(ctx.get("session_id") or "").strip()):
                cid = str(smap.get(candidate) or "").strip()
                if cid:
                    return cid
    return ""


def is_dispatch_session(rt: Any, session_id: str) -> bool:
    sid = str(session_id or "").strip()
    if not sid:
        return False
    return sid in {MAIN_CHAT_SESSION_ID, resolve_dispatch_session_id(rt)}


def resolve_exchange_origin(
    rt: Any,
    *,
    src: str,
    dst: str,
    explicit_origin: str = "",
) -> str:
    """Resolve and validate origin_session so specialists never deliver directly into Matthew's chat."""
    clean_src = str(src or "chief").strip().lower()
    clean_dst = str(dst or "").strip().lower()
    if clean_src != "chief" and clean_dst in OWNER_DIRECT_TARGETS:
        raise RoutineError(
            "owner_delivery_forbidden",
            "Specialists cannot message the owner directly; reply to the requesting coordinator instead.",
            status=403,
        )
    explicit = str(explicit_origin or "").strip()
    if clean_src == "chief":
        return explicit or resolve_dispatch_session_id(rt)
    if explicit and not is_dispatch_session(rt, explicit):
        return explicit
    return ensure_bot_dm_session(rt, clean_src)


def _safe_preview(value: Any, *, limit: int = 240) -> str:
    if isinstance(value, Mapping):
        clean = {
            str(k): v
            for k, v in value.items()
            if str(k).strip().lower() not in _SENSITIVE_KEYS
        }
        return str(clean)[:limit]
    return str(value or "").strip()[:limit]


def emit_coordination_card(
    rt: Any,
    *,
    session_id: str,
    kind: str,
    text: str,
    metadata: Mapping[str, Any],
    dedupe_key: str = "",
) -> int | None:
    """Append a visible coordination_stream assistant card and publish live coordination.stream events."""
    sid = str(session_id or "").strip()
    if not sid or getattr(rt, "store", None) is None:
        return None
    if dedupe_key:
        seen = _bounded_set(rt, "_emitted_coord_keys")
        if dedupe_key in seen:
            return None
        seen.add(dedupe_key)
    if is_dispatch_session(rt, sid) and hasattr(rt.store, "main_chat_session"):
        try:
            rt.store.main_chat_session()
        except Exception:  # noqa: BLE001
            logger.debug("main_chat_session ensure failed for %s", sid, exc_info=True)
    meta_out = dict(metadata)
    meta_out["source"] = "coordination_stream"
    meta_out["kind"] = kind
    try:
        msg_id = rt.store.append_message(sid, "assistant", text, metadata=meta_out)
    except Exception:  # noqa: BLE001
        logger.debug("Failed to append coordination_stream card to %s", sid, exc_info=True)
        return None
    event_payload = {
        "session_id": sid,
        "message_id": msg_id,
        "metadata": meta_out,
    }
    hub = getattr(rt, "hub", None)
    if hub is not None and hasattr(hub, "publish"):
        try:
            hub.publish(sid, "coordination.stream", event_payload)
        except Exception:  # noqa: BLE001
            logger.debug("hub.publish coordination.stream skipped for %s", sid, exc_info=True)
    bus = getattr(rt, "global_bus", None)
    if bus is not None and hasattr(bus, "publish"):
        try:
            bus.publish("coordination.stream", event_payload)
        except Exception:  # noqa: BLE001
            logger.debug("global_bus.publish coordination.stream skipped for %s", sid, exc_info=True)
    return msg_id


def emit_peer_message_card(rt: Any, *, ex: Mapping[str, Any]) -> int | None:
    """Emit the outbound Messaged @Bot card on the coordinator dispatch stream."""
    src = str(ex.get("source_bot_id") or "").strip().lower()
    dst = str(ex.get("target_bot_id") or "").strip().lower()
    origin_sid = str(ex.get("origin_session") or "").strip()
    if src != "chief" and not is_dispatch_session(rt, origin_sid):
        return None
    if not origin_sid:
        origin_sid = resolve_dispatch_session_id(rt)
    ask_id = str(ex.get("exchange_id") or "")
    target_sid = ensure_bot_dm_session(rt, dst)
    metadata = {
        "source": "coordination_stream",
        "kind": "peer_message",
        "chain_id": str(ex.get("chain_id") or ""),
        "ask_id": ask_id,
        "replying_to": str(ex.get("reply_to_exchange_id") or ""),
        "from_bot": src,
        "to_bot": dst,
        "origin_session": origin_sid,
        "target_session_id": target_sid,
        "priority": str(ex.get("priority") or "normal"),
        "status": str(ex.get("status") or "queued"),
        "hop": int(ex.get("hops") or 1),
        "hop_chain": list(ex.get("hop_chain") or [src, dst]),
        "preview": _safe_preview(ex.get("request_text") or ""),
        "routine_id": "",
        "trigger_type": "",
    }
    return emit_coordination_card(
        rt,
        session_id=origin_sid,
        kind="peer_message",
        text=f"Messaged @{dst}",
        metadata=metadata,
        dedupe_key=f"peer_message:{ask_id}" if ask_id else "",
    )


def _peer_wake_keys(ask_id: str, replying_to: str) -> list[str]:
    keys = [ask_id] if ask_id else []
    reply_ref = str(replying_to or "").strip()
    if reply_ref and reply_ref not in keys:
        keys.append(f"to:{reply_ref}")
    return keys


def _submit_peer_wake(
    rt: Any,
    *,
    origin_sid: str,
    ask_id: str,
    wake_msg: str,
    replying_to: str = "",
    check_only: bool = False,
) -> tuple[bool, str]:
    reactive = getattr(rt, "reactive_wake", None)
    if reactive is not None and hasattr(reactive, "admit_peer_reply"):
        try:
            return reactive.admit_peer_reply(
                session_id=origin_sid,
                dedup_key=ask_id,
                message=wake_msg,
                replying_to=replying_to,
                check_only=check_only,
            )
        except Exception:  # noqa: BLE001
            logger.debug("reactive_wake.admit_peer_reply failed for %s", ask_id, exc_info=True)
            return False, "error"
    coord = getattr(rt, "coordinator", None)
    if coord is not None and hasattr(coord, "submit"):
        seen = _bounded_set(rt, "_emitted_peer_wakes")
        keys = _peer_wake_keys(ask_id, replying_to)
        if any(key in seen for key in keys):
            return False, "duplicate"
        if check_only:
            return True, ""
        seen.update(keys)
        digest = hashlib.sha256(f"{origin_sid}\0peer_reply:{ask_id}".encode("utf-8")).hexdigest()[:16]
        try:
            coord.submit(
                origin_sid,
                wake_msg,
                request_id=f"rwake_{digest}",
                multitask_strategy="enqueue",
                owner_schedule_proposal_allowed=False,
                owner_authenticated=False,
                system_wake=True,
            )
            return True, ""
        except Exception:  # noqa: BLE001
            seen.difference_update(keys)
            logger.debug("coordinator.submit peer wake failed for %s", ask_id, exc_info=True)
            return False, "error"
    return False, "unavailable"


def handle_peer_exchange_settled(rt: Any, *, settled: Mapping[str, Any]) -> dict[str, Any]:
    """Emit Reply from @Bot card on coordinator origin and wake coordinator when priority enables wake."""
    src = str(settled.get("source_bot_id") or "").strip().lower()
    dst = str(settled.get("target_bot_id") or "").strip().lower()
    origin_sid = str(settled.get("origin_session") or "").strip()
    if src != "chief" and not is_dispatch_session(rt, origin_sid):
        return {"emitted": False, "message_id": None, "woken": False, "wake_skipped": "specialist_origin"}
    if not origin_sid:
        origin_sid = resolve_dispatch_session_id(rt)
    ask_id = str(settled.get("exchange_id") or "")
    chain_id = str(settled.get("chain_id") or "")
    status = str(settled.get("status") or "completed")
    reply_preview = _safe_preview(settled.get("reply_text") or settled.get("detail") or "")
    priority_label = str(settled.get("priority") or "normal")
    wake_on_reply = bool(settled.get("wake_on_reply", True)) and priority_label != "low"

    replying_to = str(settled.get("reply_to_exchange_id") or "").strip()
    woken = False
    wake_skipped = ""
    wake_eligible = False
    wake_msg = ""
    if wake_on_reply:
        wake_msg = (
            f"[Peer Reply from @{dst} (ask_id={ask_id}, status={status}"
            + (f", chain_id={chain_id}" if chain_id else "")
            + f")]\n{reply_preview}\n\n"
            "Act on this specialist reply and continue the coordination chain or update the owner concisely."
        )
        # Decide eligibility (dedup + depth) without starting the turn, so the
        # reply card is persisted before an idle coordinator can begin.
        wake_eligible, wake_skipped = _submit_peer_wake(
            rt,
            origin_sid=origin_sid,
            ask_id=ask_id,
            wake_msg=wake_msg,
            replying_to=replying_to,
            check_only=True,
        )

    target_sid = ensure_bot_dm_session(rt, dst)
    metadata: dict[str, Any] = {
        "source": "coordination_stream",
        "kind": "peer_reply",
        "chain_id": chain_id,
        "ask_id": ask_id,
        "replying_to": str(settled.get("reply_to_exchange_id") or ask_id),
        "from_bot": dst,
        "to_bot": src,
        "origin_session": origin_sid,
        "target_session_id": target_sid,
        "priority": priority_label,
        "status": status,
        "hop": int(settled.get("hops") or 1),
        "hop_chain": list(settled.get("hop_chain") or [src, dst]),
        "preview": reply_preview,
        "routine_id": "",
        "trigger_type": "",
    }
    if wake_skipped == "depth":
        metadata["wake_skipped"] = "depth"

    msg_id = emit_coordination_card(
        rt,
        session_id=origin_sid,
        kind="peer_reply",
        text=f"Reply from @{dst}",
        metadata=metadata,
        dedupe_key=f"peer_reply:{ask_id}" if ask_id else "",
    )
    if wake_on_reply and wake_eligible:
        if chain_id:
            set_session_chain_id(rt, origin_sid, chain_id)
        woken, submit_skipped = _submit_peer_wake(
            rt,
            origin_sid=origin_sid,
            ask_id=ask_id,
            wake_msg=wake_msg,
            replying_to=replying_to,
        )
        if not woken and submit_skipped:
            wake_skipped = submit_skipped
    return {
        "emitted": msg_id is not None,
        "message_id": msg_id,
        "woken": woken,
        "wake_skipped": wake_skipped,
    }


def emit_routine_wake(
    rt: Any,
    routine: Any,
    *,
    trigger_type: str,
    chain_id: str,
    trigger_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a routine_wake card on the dispatch stream, bind chain_id, and wake dispatcher if applicable."""
    dispatch_sid = resolve_dispatch_session_id(rt)
    set_session_chain_id(rt, dispatch_sid, chain_id)
    set_exchange_chain_id(rt, str(routine.routine_id), chain_id)

    clean_trigger = str(trigger_type or "webhook").strip().lower()
    prefix = "Webhook" if clean_trigger == "webhook" else ("Event" if clean_trigger == "event" else "Routine")
    card_text = f"{prefix} · {routine.name}"
    preview = _safe_preview(trigger_payload if trigger_payload else getattr(routine, "instruction", ""))
    target_sid = ensure_bot_dm_session(rt, str(routine.bot_id))

    metadata = {
        "source": "coordination_stream",
        "kind": "routine_wake",
        "chain_id": chain_id,
        "ask_id": "",
        "replying_to": "",
        "from_bot": "chief",
        "to_bot": str(routine.bot_id),
        "origin_session": dispatch_sid,
        "target_session_id": target_sid,
        "priority": "normal",
        "status": "queued",
        "hop": 0,
        "hop_chain": [str(routine.bot_id)],
        "preview": preview,
        "routine_id": str(routine.routine_id),
        "trigger_type": clean_trigger,
    }
    msg_id = emit_coordination_card(
        rt,
        session_id=dispatch_sid,
        kind="routine_wake",
        text=card_text,
        metadata=metadata,
        dedupe_key=f"routine_wake:{chain_id}",
    )

    dispatcher_woken = False
    # Only a routine owned by the dispatcher itself wakes chief. A specialist
    # routine that delivers to main_chat is still run by that specialist.
    is_dispatcher_wake = str(routine.bot_id).strip().lower() == "chief"
    coord = getattr(rt, "coordinator", None)
    if is_dispatcher_wake and coord is not None and hasattr(coord, "submit"):
        seen_submits = _bounded_set(rt, "_emitted_wake_submits")
        if chain_id in seen_submits:
            # Duplicate delivery of a chain already handed to the coordinator.
            dispatcher_woken = True
        else:
            seen_submits.add(chain_id)
            digest = hashlib.sha256(f"{dispatch_sid}\0routine_wake:{chain_id}".encode("utf-8")).hexdigest()[:16]
            wake_prompt = (
                f"[{prefix} Wake · {routine.name} (routine_id={routine.routine_id}, chain_id={chain_id})]\n"
                f"{getattr(routine, 'instruction', '')[:1200]}"
                + (f"\n\n[Trigger payload]\n{preview}" if preview else "")
            )
            try:
                coord.submit(
                    dispatch_sid,
                    wake_prompt,
                    request_id=f"rwake_{digest}",
                    multitask_strategy="enqueue",
                    owner_schedule_proposal_allowed=False,
                    owner_authenticated=False,
                    system_wake=True,
                )
                dispatcher_woken = True
            except Exception:  # noqa: BLE001
                seen_submits.discard(chain_id)
                logger.debug("coordinator.submit routine_wake failed for %s", chain_id, exc_info=True)

    return {
        "chain_id": chain_id,
        "message_id": msg_id,
        "dispatcher_woken": dispatcher_woken,
    }




def invoke_subagent_message_bot(
    rt: Any,
    *,
    role: str,
    child_id: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    """Invoke send_async_bot_message from a child subagent with inherited hop chain and chain_id."""
    from .grokbot_team_service import send_async_bot_message

    rec = rt.subagents.get_agent(child_id) or {}
    gid = str((rt._subagent_meta.get(child_id) or {}).get("goal_id") or rec.get("goal_id") or "").strip()
    chains_map = getattr(rt, "_exchange_hop_chains", None) or {}
    inherited = chains_map.get(gid) if gid else None
    chain = tuple(inherited) if inherited else (str(role or "worker").strip().lower(),)
    cid_map = getattr(rt, "_exchange_chain_ids", None) or {}
    inherited_cid = str(args.get("chain_id") or cid_map.get(gid) or cid_map.get(child_id) or "").strip()
    if args.get("reply_to_exchange_id") or args.get("assignment_key"):
        raise ValueError("Only the coordinator can resume a handoff.")
    return send_async_bot_message(
        rt,
        source_bot_id=str(role or "worker").strip().lower(),
        target_bot_id=str(args.get("target_bot_id") or ""),
        text=str(args.get("text") or ""),
        hop_chain=chain,
        max_hops=int(args["max_hops"]) if args.get("max_hops") is not None else None,
        dispatch=bool(args.get("dispatch", True)),
        wait=bool(args.get("wait", False)),
        chain_id=inherited_cid,
        priority=args.get("priority", True),
    )

__all__ = [
    "invoke_subagent_message_bot",
    "ACTIVE_CHAIN_ID",
    "MAX_PEER_FAN_OUT",
    "OWNER_DIRECT_TARGETS",
    "emit_coordination_card",
    "emit_peer_message_card",
    "emit_routine_wake",
    "get_active_chain_id",
    "handle_peer_exchange_settled",
    "is_dispatch_session",
    "pop_exchange_chain_id",
    "resolve_exchange_origin",
    "set_exchange_chain_id",
    "set_session_chain_id",
]
