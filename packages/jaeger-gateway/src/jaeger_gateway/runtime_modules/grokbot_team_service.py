"""Gateway runtime orchestration for Wave 1 Grok Bot Routines, Silent Follow-Ups & Async Bot Exchanges."""

from __future__ import annotations

import hmac
import time
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts import SandboxProfile
from jaeger_orchestration import BotRoutine, FollowUpItem, RoutineError, is_silent_pass

from ..store import MAIN_CHAT_SESSION_ID
from .bot_dm_service import append_bot_dm_message, ensure_bot_dm_session
from .turn_model_router import record_turn_telemetry

MAX_BOT_EXCHANGE_HOPS = 6


def _bot_sandbox_profile(rt: Any, folder: str = "") -> SandboxProfile:
    ws = rt.workspace
    if folder:
        cand = Path(folder).expanduser().resolve()
        if cand.is_dir():
            ws = cand
    return SandboxProfile(workspace=ws, allow_network=True, read_only_default=False)


def dispatch_routine_run(rt: Any, routine: BotRoutine, *, trigger_payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Spawn an asynchronous subagent run for a due or webhook-triggered BotRoutine."""
    if rt.governor.snapshot().get("estop_active"):
        rt.routines.record_outcome(routine.routine_id, "blocked_estop")
        return {"ok": False, "error": "estop_active"}

    prompt = rt.routines.render_run_prompt(routine)
    if trigger_payload:
        prompt += f"\n\n[Trigger payload]\n{str(dict(trigger_payload))[:1500]}"
    profile = _bot_sandbox_profile(rt, routine.folder)
    sid = ensure_bot_dm_session(rt, routine.bot_id)
    t0 = time.monotonic()

    def _on_complete(result: Mapping[str, Any]) -> None:
        res = dict(result or {})
        aid = str(res.get("agent_id") or "")
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        try:
            bg_model_id = (rt._subagent_meta.get(aid) or {}).get("model_id", routine.bot_id)
            record_turn_telemetry(
                rt,
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
                session_id=sid,
            )
        except Exception:  # noqa: BLE001
            pass
        ok = bool(res.get("ok", True)) and not res.get("error")
        rt.routines.record_outcome(routine.routine_id, "completed" if ok else "failed")
        content = str(res.get("content") or res.get("error") or "").strip()
        if not content or is_silent_pass(content) or routine.deliver_to == "silent":
            return
        body = f"**[Routine · {routine.name}]**\n\n{content[:3200]}"
        if routine.deliver_to == "main_chat":
            rt.store.main_chat_session()
            msg_id = rt.store.append_message(
                MAIN_CHAT_SESSION_ID,
                "assistant",
                body,
                metadata={"routine_id": routine.routine_id, "bot_id": routine.bot_id, "source": "routine"},
            )
            rt.hub.publish_scheduled_result(
                session_id=MAIN_CHAT_SESSION_ID,
                job_id=routine.routine_id,
                message_id=msg_id,
                content=body,
                created_at=time.time(),
            )
            rt.global_bus.publish(
                "scheduled.result",
                {"bot_id": routine.bot_id, "routine_id": routine.routine_id, "session_id": MAIN_CHAT_SESSION_ID, "ok": ok},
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

    agent_id = rt.subagents.spawn(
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
        on_complete=_on_complete,
    )
    rt._subagent_meta[agent_id] = {
        "agent_id": agent_id,
        "role": routine.bot_id,
        "routine_id": routine.routine_id,
        "task": f"[routine] {routine.name}",
        "started_at": time.time(),
    }
    return {"ok": True, "agent_id": agent_id, "routine_id": routine.routine_id, "bot_id": routine.bot_id}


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
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
                session_id=sid,
            )
        except Exception:  # noqa: BLE001
            pass
        content = str(res.get("content") or "").strip()
        if not content or is_silent_pass(content):
            rt.follow_ups.mark_passed(item.follow_up_id)
            return
        if item.room_id and getattr(rt, "rooms", None) is not None:
            try:
                rt.rooms.append_message(
                    room_id=item.room_id,
                    author=item.bot_id,
                    author_kind="bot",
                    content=content[:3200],
                )
                rt.global_bus.publish(
                    "room.message",
                    {"room_id": item.room_id, "author": item.bot_id, "preview": content[:240]},
                )
                return
            except Exception:  # noqa: BLE001
                pass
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

    agent_id = rt.subagents.spawn(
        prompt,
        role=item.bot_id,
        parent_profile=profile,
        requested_profile=profile,
        depth=1,
        parent_id=sid,
        max_steps=16,
        goal_id=item.follow_up_id,
        title=f"Follow-up: {item.note[:60]}",
        is_autonomous=True,
        on_complete=_on_complete,
    )
    rt._subagent_meta[agent_id] = {
        "agent_id": agent_id,
        "role": item.bot_id,
        "follow_up_id": item.follow_up_id,
        "task": f"[follow_up] {item.note[:120]}",
        "started_at": time.time(),
    }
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


def trigger_routine_webhook(rt: Any, routine_id: str, token: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
    routine = rt.routines.get(routine_id)
    if routine is None:
        raise RoutineError("not_found", f"Routine not found: {routine_id}", status=404)
    if routine.trigger_type != "webhook" or not routine.webhook_token:
        raise RoutineError("not_webhook", f"Routine {routine_id} is not webhook-triggered.", status=400)
    if not token or not hmac.compare_digest(routine.webhook_token, str(token)):
        raise RoutineError("unauthorized", "Invalid routine webhook token.", status=401)
    if not routine.enabled:
        raise RoutineError("disabled", f"Routine {routine_id} is paused.", status=409)
    return dispatch_routine_run(rt, routine, trigger_payload=payload)


def send_async_bot_message(
    rt: Any,
    *,
    source_bot_id: str,
    target_bot_id: str,
    text: str,
    hops: int = 0,
    dispatch: bool = True,
) -> dict[str, Any]:
    """Enqueue an async bot-to-bot exchange and optionally wake target bot without blocking caller."""
    if int(hops) >= MAX_BOT_EXCHANGE_HOPS:
        raise RoutineError(
            "hop_limit",
            f"Bot-to-bot exchange reached max hop limit ({MAX_BOT_EXCHANGE_HOPS}); stopping loop.",
            status=429,
        )
    src = str(source_bot_id or "chief").strip().lower()
    dst = str(target_bot_id or "").strip().lower()
    if dst != "chief" and rt.bot_roster.get(dst) is None:
        raise RoutineError("unknown_bot", f"Target bot '@{dst}' not found in roster.", status=404)

    ex = rt.bot_exchanges.enqueue(source_bot_id=src, target_bot_id=dst, text=text, hops=hops)
    rt.global_bus.publish(
        "bot.exchange",
        {
            "exchange_id": ex["exchange_id"],
            "source_bot_id": src,
            "target_bot_id": dst,
            "bot_id": dst,
            "status": "queued",
            "preview": ex["request_text"][:200],
        },
    )
    if not dispatch or rt.governor.snapshot().get("estop_active"):
        return {"ok": True, "exchange": ex, "dispatched": False}

    eid = ex["exchange_id"]
    sid = ensure_bot_dm_session(rt, dst)
    prompt = (
        f"[ASYNC BOT MESSAGE from @{src} (exchange={eid}, hop={hops})]\n"
        f"{text}\n\n"
        "Respond concisely with the answer or action taken. Your reply will be recorded on this exchange."
    )
    profile = _bot_sandbox_profile(rt)

    def _on_complete(result: Mapping[str, Any]) -> None:
        res = dict(result or {})
        ok = bool(res.get("ok", True)) and not res.get("error")
        reply = str(res.get("content") or res.get("error") or "").strip()
        try:
            rt.bot_exchanges.settle(
                eid,
                status="completed" if ok else "failed",
                reply=reply,
                detail="" if ok else str(res.get("error") or "failed"),
            )
            rt.global_bus.publish(
                "bot.exchange",
                {
                    "exchange_id": eid,
                    "source_bot_id": src,
                    "target_bot_id": dst,
                    "bot_id": src,
                    "status": "completed" if ok else "failed",
                    "preview": reply[:200],
                },
            )
        except Exception:  # noqa: BLE001
            pass

    agent_id = rt.subagents.spawn(
        prompt,
        role=dst,
        parent_profile=profile,
        requested_profile=profile,
        depth=1,
        parent_id=sid,
        max_steps=16,
        goal_id=eid,
        title=f"@{src} -> @{dst}: {text[:50]}",
        is_autonomous=True,
        on_complete=_on_complete,
    )
    return {"ok": True, "exchange": ex, "dispatched": True, "agent_id": agent_id}


__all__ = [
    "MAX_BOT_EXCHANGE_HOPS",
    "dispatch_follow_up",
    "dispatch_routine_run",
    "routines_and_follow_ups_tick",
    "run_routine_now",
    "send_async_bot_message",
    "trigger_routine_webhook",
]
