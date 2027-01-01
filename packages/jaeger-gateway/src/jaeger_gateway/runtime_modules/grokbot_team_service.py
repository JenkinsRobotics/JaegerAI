"""Gateway runtime orchestration for Wave 1 Grok Bot Routines, Silent Follow-Ups & Async Bot Exchanges."""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts import SandboxProfile
from jaeger_orchestration import (
    SUPPORTED_DELIVERY_CHANNELS,
    BotRoutine,
    FollowUpItem,
    RoutineError,
    is_silent_pass,
)
from jaeger_orchestration.routines import routine_lifecycle_status

from ..store import MAIN_CHAT_SESSION_ID
from .acp_turn_runner import execute_acp_bot_turn  # noqa: F401
from .bot_dm_service import append_bot_dm_message, ensure_bot_dm_session
from .coordination_stream import (
    emit_routine_wake,
    pop_exchange_chain_id,
    record_coordinator_routine_outcome,
    set_exchange_chain_id,
)
from .grokbot_bot_messaging import (
    _settle_bot_exchange,  # noqa: F401
    send_async_bot_message,
)
from .grokbot_team_events import (
    activate_event_routines_impl,
    rotate_routine_webhook_token,
)
from .turn_model_router import record_turn_telemetry
from .worker_lifecycle import spawn_worker

logger = logging.getLogger(__name__)

MAX_BOT_EXCHANGE_HOPS = 6
_ACTIVE_BOT_HOP_CHAIN: ContextVar[tuple[str, ...]] = ContextVar("jaeger_active_bot_hop_chain", default=())


def get_active_bot_hop_chain() -> tuple[str, ...]:
    """Return the server-tracked bot-to-bot hop chain for the current execution context."""
    return _ACTIVE_BOT_HOP_CHAIN.get()


def _bot_sandbox_profile(rt: Any, folder: str = "") -> SandboxProfile:
    ws = rt.workspace
    if folder:
        cand = Path(folder).expanduser().resolve()
        if cand.is_dir():
            ws = cand
    return SandboxProfile(workspace=ws, allow_network=True, read_only_default=False)


def _routine_profile(rt: Any, folder: str, *, trigger_type: str = "") -> SandboxProfile:
    from jaeger_contracts import AutonomyMode

    root = Path(rt.workspace).resolve(strict=True)
    allowed_roots = [root]
    src_root = getattr(rt, "_runtime_source_root", None)
    if src_root is not None:
        try:
            allowed_roots.append(Path(src_root).resolve(strict=True))
        except OSError:
            logger.debug("Could not resolve runtime source root in _routine_profile", exc_info=True)
    store = getattr(rt, "store", None)
    if store is not None:
        try:
            from ..projects_repo import ProjectsRepository

            for proj in ProjectsRepository(store).list_projects():
                rp = str(proj.get("root_path") or "").strip()
                if rp:
                    allowed_roots.append(Path(rp).expanduser().resolve(strict=True))
        except Exception:
            logger.debug("Could not load project roots for routine profile", exc_info=True)

    raw_folder = Path(folder).expanduser()
    target = (raw_folder if raw_folder.is_absolute() else (root / raw_folder)).resolve()
    if not target.is_dir() or not any(target.is_relative_to(r) for r in allowed_roots):
        raise ValueError("Invalid routine workspace")

    # Honor Jaeger's existing smart-approval / owner_autonomy policy instead of a redundant read-only muzzle.
    # Untrusted external webhooks or missing owner_autonomy / ask_on_write stay fail-closed read-only.
    is_external_webhook = str(trigger_type or "").strip().lower() == "webhook"
    grants = getattr(rt, "authorized_grants", None)
    owner_autonomy = False
    if grants is not None and callable(getattr(grants, "get_settings", None)):
        try:
            owner_autonomy = bool(grants.get_settings().owner_autonomy)
        except Exception:
            logger.debug("Could not read authorized_grants in _routine_profile", exc_info=True)
    mode = getattr(rt, "_autonomy_mode", AutonomyMode.WORKSPACE_SANDBOX)
    allow_writes = owner_autonomy and (not is_external_webhook) and mode != AutonomyMode.ASK_ON_WRITE
    return SandboxProfile(workspace=target, allow_network=allow_writes, read_only_default=not allow_writes)


def dispatch_routine_run(
    rt: Any,
    routine: BotRoutine,
    *,
    trigger_payload: Mapping[str, Any] | None = None,
    chain_id: str = "",
    trigger_type: str = "",
) -> dict[str, Any]:
    """Spawn an asynchronous subagent run for a due or webhook-triggered BotRoutine."""
    if rt.governor.snapshot().get("estop_active"):
        rt.routines.record_outcome(routine.routine_id, "blocked_estop")
        return {"ok": False, "error": "estop_active"}

    prompt = rt.routines.render_run_prompt(routine)
    if trigger_payload:
        prompt += f"\n\n[Trigger payload]\n{str(dict(trigger_payload))[:1500]}"
    effective_trigger = str(trigger_type or getattr(routine, "trigger_type", "") or "").strip().lower()
    try:
        profile = _routine_profile(rt, routine.folder or '', trigger_type=effective_trigger)
        if routine.deliver_to not in ('main_chat', 'bot_dm', 'silent', 'channel'):
            raise ValueError
        if routine.deliver_to == 'channel' and (
            routine.delivery_channel not in SUPPORTED_DELIVERY_CHANNELS
            or not str(routine.delivery_recipient or '').strip()
        ):
            raise ValueError
    except (ValueError, OSError, RuntimeError):
        rt.routines.record_outcome(routine.routine_id, 'blocked_scope')
        return {'ok': False, 'error': 'invalid_routine_scope'}
    sid = ensure_bot_dm_session(rt, routine.bot_id)
    effective_chain_id = str(chain_id or "").strip()
    if effective_trigger in ("webhook", "event"):
        if not effective_chain_id:
            effective_chain_id = f"wake_{routine.routine_id}_{int(time.time() * 1000)}"
        wake = emit_routine_wake(
            rt,
            routine,
            trigger_type=effective_trigger,
            chain_id=effective_chain_id,
            trigger_payload=trigger_payload,
        )
        if wake.get("dispatcher_woken"):
            # The dispatcher turn runs this routine; do not also spawn a subagent.
            record_coordinator_routine_outcome(rt, routine.routine_id, wake)
            return {
                "ok": True,
                "routine_id": routine.routine_id,
                "bot_id": routine.bot_id,
                "chain_id": effective_chain_id,
                "dispatched_via": "coordinator",
            }
    t0 = time.monotonic()

    def _on_complete(result: Mapping[str, Any]) -> None:
        res = dict(result or {})
        aid = str(res.get("agent_id") or "")
        if effective_chain_id and aid:
            pop_exchange_chain_id(rt, aid)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        try:
            bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", routine.bot_id)
            record_turn_telemetry(
                rt,
                reason="routine", automatic=True,
                assignment_id=routine.routine_id,
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
                session_id=sid,
            )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        ok = bool(res.get("ok", True)) and not res.get("error")
        rt.routines.record_outcome(routine.routine_id, "completed" if ok else "failed")
        content = str(res.get("content") or res.get("error") or "").strip()
        if not content or is_silent_pass(content) or routine.deliver_to == "silent":
            return
        body = f"**[Routine · {routine.name}]**\n\n{content[:3200]}"
        if routine.deliver_to == "main_chat":
            rt.store.main_chat_session()
            dispatch_sid = getattr(rt.store, "dispatch_id", MAIN_CHAT_SESSION_ID)
            routine_meta: dict[str, Any] = {
                "routine_id": routine.routine_id,
                "bot_id": routine.bot_id,
                "source": "routine",
            }
            if effective_chain_id:
                routine_meta["chain_id"] = effective_chain_id
            if effective_trigger:
                routine_meta["trigger_type"] = effective_trigger
            msg_id = rt.store.append_message(dispatch_sid, "assistant", body, metadata=routine_meta)
            rt.hub.publish_scheduled_result(
                session_id=dispatch_sid, job_id=routine.routine_id, message_id=msg_id,
                content=body, created_at=time.time(),
            )
            rt.global_bus.publish(
                "scheduled.result",
                {"bot_id": routine.bot_id, "routine_id": routine.routine_id, "session_id": dispatch_sid, "ok": ok},
            )
        elif routine.deliver_to == "channel":
            channels = getattr(rt, "channels", None)
            if channels is None:
                logger.warning(
                    "Channel hub unavailable for routine %s (%s -> %s)",
                    routine.routine_id,
                    routine.delivery_channel,
                    routine.delivery_recipient,
                )
                rt.global_bus.publish(
                    "scheduled.result",
                    {
                        "bot_id": routine.bot_id,
                        "routine_id": routine.routine_id,
                        "session_id": sid,
                        "ok": ok,
                        "deliver_to": "channel",
                        "channel": routine.delivery_channel,
                        "recipient": routine.delivery_recipient,
                        "delivery_status": "unavailable",
                    },
                )
            else:
                delivery_key = f"routine:{routine.routine_id}:{aid or int(t0 * 1000)}"
                msg = channels.enqueue(
                    channel=routine.delivery_channel,
                    recipient=routine.delivery_recipient,
                    body=body,
                    approved=(routine.delivery_channel == "local_log"),
                    delivery_key=delivery_key,
                )
                rt.global_bus.publish(
                    "scheduled.result",
                    {
                        "bot_id": routine.bot_id,
                        "routine_id": routine.routine_id,
                        "session_id": sid,
                        "ok": ok,
                        "deliver_to": "channel",
                        "channel": msg.channel,
                        "recipient": msg.recipient,
                        "message_id": msg.message_id,
                        "delivery_status": msg.status,
                    },
                )
        else:
            append_bot_dm_message(
                rt,
                routine.bot_id,
                "assistant",
                body,
                meta={"routine_id": routine.routine_id, "source": "routine"},
            )
            rt.global_bus.publish(
                "scheduled.result",
                {"bot_id": routine.bot_id, "routine_id": routine.routine_id, "session_id": sid, "ok": ok},
            )

    def register_worker(agent_id: str) -> None:
        rt._subagent_meta[agent_id] = {
            "agent_id": agent_id,
            "role": routine.bot_id,
            "routine_id": routine.routine_id,
            "task": f"[routine] {routine.name}",
            "started_at": time.time(),
        }
        if effective_chain_id:
            set_exchange_chain_id(rt, agent_id, effective_chain_id)

    agent_id = spawn_worker(rt,
        prompt,
        role=routine.bot_id,
        parent_profile=profile,
        requested_profile=profile,
        depth=1,
        parent_id=sid,
        max_steps=30,
        goal_id=routine.routine_id,
        title=f"Routine: {routine.name}",
        is_autonomous=True,
        on_start=register_worker,
        on_complete=_on_complete,
    )
    out = {"ok": True, "agent_id": agent_id, "routine_id": routine.routine_id, "bot_id": routine.bot_id}
    if effective_chain_id:
        out["chain_id"] = effective_chain_id
    return out


def dispatch_follow_up(rt: Any, item: FollowUpItem) -> dict[str, Any]:
    """Spawn a one-shot follow-up turn; completely suppress posting when bot replies `(pass)`."""
    if rt.governor.snapshot().get("estop_active"):
        return {"ok": False, "error": "estop_active"}

    prompt = (
        f"[FOLLOW-UP CHECK ({item.follow_up_id}, chain={item.chain})]\n"
        f"Your earlier note to yourself:\n{item.note}\n\n"
        "Check status now. If nothing changed and no owner update is needed, reply with literally `(pass)` "
        "so this check stays completely silent (you may optionally call follow_up again if still waiting). "
        "Otherwise provide a concise status update."
    )
    profile = _bot_sandbox_profile(rt)
    sid = ensure_bot_dm_session(rt, item.bot_id)
    t0 = time.monotonic()

    def _on_complete(result: Mapping[str, Any]) -> None:
        res = dict(result or {})
        aid = str(res.get("agent_id") or "")
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        try:
            bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", item.bot_id)
            record_turn_telemetry(
                rt,
                reason="follow_up", automatic=True,
                assignment_id=item.follow_up_id,
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
                session_id=sid,
            )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        content = str(res.get("content") or "").strip()
        ok = res.get("status") == "completed" and res.get("ok") is not False and not res.get("error")
        status = ("cancelled" if res.get("status") == "cancelled" else
                  "failed" if not ok or not content else "passed" if is_silent_pass(content) else "completed")
        if not rt.follow_ups.settle(item.follow_up_id, status) or status == "passed":
            return
        if status != "completed":
            rt.global_bus.publish("scheduled.result", {
                "bot_id": item.bot_id, "follow_up_id": item.follow_up_id,
                "session_id": sid, "ok": False, "status": status,
            })
            return
        append_bot_dm_message(
            rt,
            item.bot_id,
            "assistant",
            content[:3200],
            meta={"follow_up_id": item.follow_up_id, "source": "follow_up"},
        )
        rt.global_bus.publish(
            "scheduled.result",
            {"bot_id": item.bot_id, "follow_up_id": item.follow_up_id, "session_id": sid, "ok": True},
        )

    def register_worker(agent_id: str) -> None:
        rt._subagent_meta[agent_id] = {
            "agent_id": agent_id,
            "role": item.bot_id,
            "follow_up_id": item.follow_up_id,
            "task": f"[follow_up] {item.note[:120]}",
            "started_at": time.time(),
        }

    agent_id = spawn_worker(rt,
        prompt,
        role=item.bot_id,
        parent_profile=profile,
        requested_profile=profile,
        depth=1,
        parent_id=sid,
        max_steps=32,
        goal_id=item.follow_up_id,
        title=f"Follow-up: {item.note[:60]}",
        is_autonomous=True,
        on_start=register_worker,
        on_complete=_on_complete,
    )
    return {"ok": True, "agent_id": agent_id, "follow_up_id": item.follow_up_id}


def routines_and_follow_ups_tick(rt: Any, _ctx: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Proactive CognitionLifeLoop handler claiming due bot routines & one-shot follow-ups."""
    if getattr(rt, "routines", None) is None or getattr(rt, "follow_ups", None) is None:
        return {"acted": False}
    if rt.governor.snapshot().get("estop_active"):
        return {"acted": False, "reason": "estop"}

    fired_routines: list[str] = []
    fired_follow_ups: list[str] = []
    for routine in rt.routines.claim_due(limit=2):
        res = dispatch_routine_run(rt, routine)
        if res.get("ok"):
            fired_routines.append(routine.routine_id)
    for item in rt.follow_ups.claim_due(limit=2):
        res = dispatch_follow_up(rt, item)
        if res.get("ok"):
            fired_follow_ups.append(item.follow_up_id)
    return {
        "acted": bool(fired_routines or fired_follow_ups),
        "routines": fired_routines,
        "follow_ups": fired_follow_ups,
    }


def run_routine_now(rt: Any, routine_id: str, *, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Manually trigger any routine immediately without changing its next cron schedule."""
    routine = rt.routines.get(routine_id)
    if routine is None:
        raise RoutineError("not_found", f"Routine not found: {routine_id}", status=404)
    return dispatch_routine_run(rt, routine, trigger_payload=payload)


def _verify_webhook_signature(secret: str, raw_body: bytes, signature: str) -> bool:
    sig = str(signature or "").strip()
    if not secret or not sig:
        return False
    if sig.lower().startswith("sha256="):
        provided = sig[7:].strip().lower()
    else:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def trigger_routine_webhook(
    rt: Any,
    routine_id: str,
    token: str,
    payload: Mapping[str, Any] | None = None,
    *,
    raw_body: bytes = b"",
    signature: str = "",
    chain_id: str = "",
) -> dict[str, Any]:
    routine = rt.routines.get(routine_id)
    if routine is None:
        raise RoutineError("not_found", f"Routine not found: {routine_id}", status=404)
    if routine.trigger_type != "webhook" or not routine.webhook_token:
        raise RoutineError("not_webhook", f"Routine {routine_id} is not webhook-triggered.", status=400)
    token_ok = bool(token) and hmac.compare_digest(routine.webhook_token, str(token))
    sig_ok = bool(signature) and _verify_webhook_signature(routine.webhook_token, raw_body, signature)
    if not (token_ok or sig_ok):
        raise RoutineError("unauthorized", "Invalid routine webhook token or signature.", status=401)
    now = time.time()
    status = routine_lifecycle_status(routine, now=now)
    if status == "expired":
        try:
            rt.routines.set_enabled(routine.routine_id, False)
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        raise RoutineError("expired", f"Routine {routine_id} has expired.", status=409)
    if status == "disabled":
        raise RoutineError("disabled", f"Routine {routine_id} is paused.", status=409)
    if status == "paused":
        raise RoutineError("paused", f"Routine {routine_id} is temporarily paused.", status=409)
    if status == "outside_window":
        raise RoutineError("outside_window", f"Routine {routine_id} is outside its active timing window.", status=409)
    if status == "cooldown":
        raise RoutineError("cooldown", f"Routine {routine_id} is in cooldown.", status=429)
    # Count the trigger before dispatch: a synchronous run can record
    # completed/failed inside dispatch, and recording afterwards would
    # overwrite that outcome with 'running'.
    rt.routines.record_trigger_run(routine.routine_id, now=now)
    effective_chain = str(chain_id or "").strip() or f"wake_{routine.routine_id}_{int(now * 1000)}"
    res = dispatch_routine_run(
        rt,
        routine,
        trigger_payload=payload,
        chain_id=effective_chain,
        trigger_type="webhook",
    )
    if not res.get("ok"):
        rt.routines.record_outcome(routine.routine_id, str(res.get("error") or "failed"))
    return res


def activate_event_routines(
    rt: Any,
    event_source: str,
    *,
    event_type: str = "",
    payload: Mapping[str, Any] | None = None,
    dry_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Match and dispatch enabled event-triggered routines for an inbound event."""
    return activate_event_routines_impl(
        rt,
        event_source,
        dispatch_fn=dispatch_routine_run,
        event_type=event_type,
        payload=payload,
        dry_run=dry_run,
        now=now,
    )


def dispatch_channel_event_to_routines(
    rt: Any,
    *,
    channel: str,
    sender: str = "",
    text: str = "",
    event_type: str = "message.received",
    metadata: Mapping[str, Any] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Bridge an inbound channel/poller message (Gmail, Slack, GitHub, Linear, etc.) into event routines."""
    payload: dict[str, Any] = dict(metadata) if isinstance(metadata, Mapping) else {}
    if sender and "sender" not in payload:
        payload["sender"] = str(sender)
    if text and "text" not in payload:
        payload["text"] = str(text)[:4000]
    return activate_event_routines(
        rt,
        str(channel or "").strip().lower(),
        event_type=event_type,
        payload=payload,
        dry_run=dry_run,
    )


__all__ = [
    "MAX_BOT_EXCHANGE_HOPS",
    "activate_event_routines",
    "dispatch_channel_event_to_routines",
    "dispatch_follow_up",
    "dispatch_routine_run",
    "get_active_bot_hop_chain",
    "rotate_routine_webhook_token",
    "routines_and_follow_ups_tick",
    "run_routine_now",
    "send_async_bot_message",
    "trigger_routine_webhook",
]
