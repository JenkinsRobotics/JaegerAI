"""Channel adapter/poller registration, inbound ingestion, and Agent-to-Agent drain bus."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
from typing import Any, Mapping

from jaeger_authority import redact_text

from .health_restart_service import gateway_restart
import logging

logger = logging.getLogger(__name__)


async def handle_channel_inbound(
    rt: Any,
    channel: str,
    external_thread_id: str,
    external_message_id: str,
    sender: str,
    body: str,
    auto_reply_owner: bool = False,
) -> None:
    """Ingest inbound message from an in-process poller into GatewayStore (and optionally reply)."""
    pairing = getattr(getattr(rt, "channels", None), "pairing", None)
    if pairing is not None:
        try:
            auth_check = await asyncio.to_thread(pairing.check_inbound, channel, sender)
        except Exception as exc:
            logger.warning("Inbound channel message rejected by pairing check (%s/%s): %s", channel, sender, exc, exc_info=True)
            return
        if not auth_check.get("authorized"):
            logger.info("Inbound channel message blocked by pairing policy (%s/%s): %s", channel, sender, auth_check.get("policy"))
            return
    res = await asyncio.to_thread(
        rt.store.ingest_channel_message,
        channel,
        external_thread_id,
        external_message_id,
        sender,
        body,
        auto_reply_requested=auto_reply_owner,
    )
    if not res.get("replayed"):
        bus = getattr(rt, "global_bus", None)
        if bus is not None and hasattr(bus, "publish"):
            bus.publish("channel.inbound", {
                "channel": channel,
                "sender": sender,
                "preview": redact_text(body)[:120],
                "message_id": external_message_id,
            })
    if not auto_reply_owner or (res["replayed"] and not res.get("auto_reply_requested")):
        return
    if rt.governor.snapshot().get("estop_active"):
        return
    sid = str(res["session_id"])
    source = json.dumps([sid, channel, external_thread_id, external_message_id], ensure_ascii=False)
    request_id = "channel_reply_" + hashlib.sha256(source.encode()).hexdigest()
    _, fut = rt.coordinator.submit(
        sid,
        redact_text(f"[Inbound {channel} message from {sender}]: {body}"),
        request_id=request_id,
        owner_schedule_proposal_allowed=False,
    )
    outcome = await asyncio.to_thread(fut.result, 120.0)
    reply_text = str(outcome.get("content") or "").strip()
    if reply_text and outcome.get("ok") and outcome.get("verdict") in (None, "complete"):
        await asyncio.to_thread(
            rt.channels.enqueue,
            channel=channel,
            recipient=external_thread_id,
            body=reply_text,
            approved=False,
            delivery_key=f"inbound:{request_id}",
        )


def register_configured_channels(rt: Any) -> None:
    """Wire owner-configured outbound adapters & in-process ingress pollers (fail closed)."""
    try:
        from jaeger_channels import (
            DiscordChannelPoller,
            MatrixChannelPoller,
            SlackChannelPoller,
            TelegramPoller,
            build_discord_adapter,
            build_imessage_adapter,
            build_matrix_adapter,
            build_slack_adapter,
            build_telegram_adapter,
        )
        from jaeger_channels.email_transport import configured_email_adapter
        from jaeger_channels.webhook import build_webhook_adapter
    except ImportError:
        logger.debug("Suppressed exception", exc_info=True)
        return
    cfg = rt.channel_config.load()

    wh_cfg = cfg.get("webhook") if isinstance(cfg.get("webhook"), Mapping) else {}
    url = (os.environ.get("JAEGER_CHANNEL_WEBHOOK_URL") or str(wh_cfg.get("url") or "")).strip()
    if url:
        token = os.environ.get("JAEGER_CHANNEL_WEBHOOK_TOKEN") or (str(wh_cfg.get("token") or "").strip() or None)
        try:
            rt.channels.register_adapter("webhook", build_webhook_adapter(url, token))
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    try:
        mail = configured_email_adapter()
    except (KeyError, ValueError):
        mail = None
    if mail:
        rt.channels.register_adapter("email", mail)

    tg_cfg = cfg.get("telegram") if isinstance(cfg.get("telegram"), Mapping) else {}
    tg_token = str(tg_cfg.get("bot_token") or "").strip()
    if tg_token and bool(tg_cfg.get("enabled", True)):
        api_base = str(tg_cfg.get("api_base") or "https://api.telegram.org").strip()
        try:
            rt.channels.register_adapter("telegram", build_telegram_adapter(tg_token, api_base=api_base))
            if bool(tg_cfg.get("poll_inbound", True)):
                allowed = {str(c).strip() for c in (tg_cfg.get("allowed_chat_ids") or ()) if str(c).strip()}
                poller = TelegramPoller(
                    tg_token,
                    on_message=rt._handle_channel_inbound,
                    allowed_chat_ids=allowed or None,
                    auto_reply_owner=bool(tg_cfg.get("auto_reply_owner", False)),
                    api_base=api_base,
                )
                rt.channel_ingress.register_poller("telegram", poller)
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    dc_cfg = cfg.get("discord") if isinstance(cfg.get("discord"), Mapping) else {}
    if bool(dc_cfg.get("enabled", True)):
        dc_url = str(dc_cfg.get("webhook_url") or "").strip()
        dc_bot = str(dc_cfg.get("bot_token") or "").strip()
        dc_base = str(dc_cfg.get("api_base") or "https://discord.com/api/v10").strip()
        try:
            if dc_url:
                rt.channels.register_adapter("discord", build_discord_adapter(dc_url, mode="webhook"))
            elif dc_bot:
                rt.channels.register_adapter("discord", build_discord_adapter(dc_bot, mode="bot", api_base=dc_base))
            poll_cids = [str(c).strip() for c in (dc_cfg.get("channel_ids") or ()) if str(c).strip()]
            if dc_bot and poll_cids and bool(dc_cfg.get("poll_inbound", True)):
                allowed_u = {str(u).strip() for u in (dc_cfg.get("allowed_user_ids") or ()) if str(u).strip()}
                mentions = [str(m).strip() for m in (dc_cfg.get("mention_tokens") or ()) if str(m).strip()]
                rt.channel_ingress.register_poller(
                    "discord",
                    DiscordChannelPoller(
                        dc_bot,
                        poll_cids,
                        on_message=rt._handle_channel_inbound,
                        allowed_user_ids=allowed_u or None,
                        auto_reply_owner=bool(dc_cfg.get("auto_reply_owner", False)),
                        api_base=dc_base,
                        mention_tokens=mentions or None,
                        skip_initial_backlog=True,
                    ),
                )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    sl_cfg = cfg.get("slack") if isinstance(cfg.get("slack"), Mapping) else {}
    if bool(sl_cfg.get("enabled", True)):
        sl_url = str(sl_cfg.get("webhook_url") or "").strip()
        sl_bot = str(sl_cfg.get("bot_token") or "").strip()
        sl_base = str(sl_cfg.get("api_base") or "https://slack.com/api").strip()
        try:
            if sl_url:
                rt.channels.register_adapter("slack", build_slack_adapter(sl_url, mode="webhook"))
            elif sl_bot:
                rt.channels.register_adapter("slack", build_slack_adapter(sl_bot, mode="bot", api_base=sl_base))
            poll_cids = [str(c).strip() for c in (sl_cfg.get("channel_ids") or ()) if str(c).strip()]
            if sl_bot and poll_cids and bool(sl_cfg.get("poll_inbound", True)):
                allowed_u = {str(u).strip() for u in (sl_cfg.get("allowed_user_ids") or ()) if str(u).strip()}
                rt.channel_ingress.register_poller(
                    "slack",
                    SlackChannelPoller(
                        sl_bot,
                        poll_cids,
                        on_message=rt._handle_channel_inbound,
                        allowed_user_ids=allowed_u or None,
                        auto_reply_owner=bool(sl_cfg.get("auto_reply_owner", False)),
                        api_base=sl_base,
                        skip_initial_backlog=True,
                    ),
                )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    im_cfg = cfg.get("imessage") if isinstance(cfg.get("imessage"), Mapping) else {}
    if sys.platform == "darwin" and bool(im_cfg.get("enabled", False)):
        rt.channels.register_adapter("imessage", build_imessage_adapter())

    mx_cfg = cfg.get("matrix") if isinstance(cfg.get("matrix"), Mapping) else {}
    mx_url = str(mx_cfg.get("homeserver_url") or "").strip()
    mx_tok = str(mx_cfg.get("access_token") or "").strip()
    if mx_url and mx_tok and bool(mx_cfg.get("enabled", True)):
        try:
            rt.channels.register_adapter("matrix", build_matrix_adapter(mx_url, mx_tok))
            if bool(mx_cfg.get("poll_inbound", True)):
                rooms = [str(r).strip() for r in (mx_cfg.get("room_ids") or ()) if str(r).strip()]
                allowed_s = {str(s).strip() for s in (mx_cfg.get("allowed_senders") or ()) if str(s).strip()}
                bot_uid = str(mx_cfg.get("bot_user_id") or "").strip() or None
                rt.channel_ingress.register_poller(
                    "matrix",
                    MatrixChannelPoller(
                        mx_url,
                        mx_tok,
                        on_message=rt._handle_channel_inbound,
                        room_ids=rooms or None,
                        allowed_senders=allowed_s or None,
                        bot_user_id=bot_uid,
                        auto_reply_owner=bool(mx_cfg.get("auto_reply_owner", False)),
                        skip_initial_backlog=True,
                    ),
                )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)


def active_run_sessions(rt: Any) -> list[str]:
    active: list[str] = []
    try:
        for sid in list(rt.coordinator._active_requests.keys()):
            if rt.coordinator.queue_state(sid).get("active"):
                active.append(str(sid))
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    return active


def agent_bus_prompt_notice(rt: Any) -> str:
    """Append a 1-line live coordination notice ONLY when draining or unread peer messages exist."""
    parts: list[str] = []
    drain_state = getattr(rt, "_drain_state", None) or {}
    if drain_state.get("draining"):
        by = drain_state.get("requested_by") or "peer_agent"
        reason = drain_state.get("reason") or "code update"
        parts.append(
            f"GRACEFUL RESTART REQUESTED by peer agent `{by}` ({reason}). "
            "Finish/checkpoint your current step cleanly and call `agent_bus(action='ready_for_restart', body='...')`."
        )
    try:
        unread = rt.store.count_unread_agent_messages("jaeger")
    except Exception:
        logger.debug("count_unread_agent_messages failed", exc_info=True)
        unread = 0
    if unread > 0:
        parts.append(f"{unread} unread peer-agent message(s) on `agent_bus` — call `agent_bus(action='inbox')` to read/reply.")
    return ("\n- Agent-to-Agent Bus: " + " ".join(parts)) if parts else ""


def agent_bus_status(rt: Any) -> dict[str, Any]:
    active_sessions = active_run_sessions(rt)
    active_runs = len(active_sessions)
    unread = rt.store.count_unread_agent_messages("jaeger")
    draining = bool(rt._drain_state.get("draining"))
    ready_ack = bool(rt._drain_state.get("ready_ack"))
    return {
        "ok": True,
        "pid": os.getpid(),
        "draining": draining,
        "active_runs": active_runs,
        "active_sessions": active_sessions,
        "safe_to_restart": active_runs == 0 or ready_ack,
        "requested_by": str(rt._drain_state.get("requested_by") or ""),
        "reason": str(rt._drain_state.get("reason") or ""),
        "requested_at": float(rt._drain_state.get("requested_at") or 0.0),
        "message_id": str(rt._drain_state.get("message_id") or ""),
        "ready_ack": ready_ack,
        "ack_note": str(rt._drain_state.get("ack_note") or ""),
        "unread_for_jaeger": unread,
    }


def agent_bus_request_restart(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    requested_by = str(payload.get("requested_by") or payload.get("from_agent") or "peer_agent").strip()[:64]
    reason = str(payload.get("reason") or "code_update").strip()[:240]
    auto_restart = bool(payload.get("auto_restart", False))
    delay_s = float(payload.get("delay_s") or 1.0)
    msg = rt.store.send_agent_message(
        from_agent=requested_by,
        to_agent="jaeger",
        kind="restart_request",
        subject=f"Graceful restart requested: {reason}",
        body=(
            f"Peer agent `{requested_by}` requested a graceful Gateway restart ({reason}). "
            "Please wrap up or checkpoint your current step cleanly and call "
            "`agent_bus(action='ready_for_restart', body='...')`."
        ),
        metadata={"reason": reason, "auto_restart": auto_restart},
    )
    rt._drain_state.update({
        "draining": True,
        "requested_by": requested_by,
        "reason": reason,
        "requested_at": time.time(),
        "message_id": msg["message_id"],
        "ready_ack": False,
        "ack_note": "",
    })
    restart_info: dict[str, Any] | None = None
    if auto_restart:
        restart_info = gateway_restart(rt, reason=f"a2a:{requested_by}:{reason}", delay_s=delay_s)
    status = agent_bus_status(rt)
    status["message"] = msg
    if restart_info is not None:
        status["restart"] = restart_info
    return status


def agent_bus_ready_for_restart(rt: Any, *, note: str = "", message_id: str | None = None) -> dict[str, Any]:
    clean_note = (note or "Checkpointed cleanly; safe to restart.").strip()
    target_id = (message_id or rt._drain_state.get("message_id") or "").strip()
    acked = None
    if target_id:
        acked = rt.store.ack_agent_message(target_id, acked_by="jaeger", reply_body=clean_note)
    rt._drain_state["ready_ack"] = True
    rt._drain_state["ack_note"] = clean_note
    peer = str(rt._drain_state.get("requested_by") or "all")
    rt.store.send_agent_message(
        from_agent="jaeger",
        to_agent=peer,
        kind="ack",
        subject="Ready for graceful restart",
        body=clean_note,
        reply_to=target_id or None,
        metadata={"ready_for_restart": True},
    )
    return {
        "ok": True,
        "acked": acked,
        "status": agent_bus_status(rt),
    }


def agent_bus_http(rt: Any, op: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    if op == "list":
        items = rt.store.list_agent_messages(
            to_agent=str(payload.get("to") or "").strip() or None,
            from_agent=str(payload.get("from") or "").strip() or None,
            status=str(payload.get("status") or "").strip() or None,
            kind=str(payload.get("kind") or "").strip() or None,
            limit=int(payload.get("limit") or 50),
        )
        return {"ok": True, "count": len(items), "messages": items, "restart_status": agent_bus_status(rt)}
    if op == "send":
        msg = rt.store.send_agent_message(
            from_agent=str(payload.get("from_agent") or "peer_agent"),
            to_agent=str(payload.get("to_agent") or "jaeger"),
            body=str(payload.get("body") or ""),
            kind=str(payload.get("kind") or "notice"),
            subject=str(payload.get("subject") or ""),
            metadata=dict(payload.get("metadata") or {}) if isinstance(payload.get("metadata"), Mapping) else {},
            reply_to=str(payload.get("reply_to") or "").strip() or None,
        )
        return {"ok": True, "message": msg}
    if op == "ack":
        msg_id = str(payload.get("message_id") or "").strip()
        if not msg_id:
            raise ValueError("message_id is required")
        acked = rt.store.ack_agent_message(
            msg_id,
            acked_by=str(payload.get("acked_by") or "jaeger"),
            reply_body=str(payload.get("reply_body") or payload.get("body") or ""),
        )
        if acked is None:
            return {"ok": False, "error": f"Message not found: {msg_id}"}
        if bool(payload.get("ready_for_restart", False)):
            rt._drain_state["ready_ack"] = True
            rt._drain_state["ack_note"] = str(payload.get("reply_body") or payload.get("body") or "")
        return {"ok": True, "message": acked, "restart_status": agent_bus_status(rt)}
    if op == "restart_status":
        return agent_bus_status(rt)
    if op == "restart_request":
        return agent_bus_request_restart(rt, payload)
    raise ValueError(f"Unsupported agent_bus operation: {op!r}")


def agent_bus_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        return agent_bus_status(rt)
    if action == "inbox":
        target = str(args.get("to_agent") or "jaeger").strip().lstrip("@") or "jaeger"
        items = rt.store.list_agent_messages(
            to_agent=target,
            limit=int(args.get("limit") or 20),
        )
        return {"ok": True, "count": len(items), "messages": items, "restart_status": agent_bus_status(rt)}
    if action == "send":
        sender = str(args.get("from_agent") or "jaeger").strip().lstrip("@") or "jaeger"
        msg = rt.store.send_agent_message(
            from_agent=sender,
            to_agent=str(args.get("to_agent") or "all").strip().lstrip("@") or "all",
            body=str(args.get("body") or ""),
            kind=str(args.get("kind") or "notice"),
            subject=str(args.get("subject") or ""),
        )
        return {"ok": True, "message": msg}
    if action == "ack":
        return agent_bus_http(rt, "ack", {
            "message_id": str(args.get("message_id") or ""),
            "acked_by": str(args.get("from_agent") or "jaeger").strip().lstrip("@") or "jaeger",
            "reply_body": str(args.get("body") or ""),
        })
    if action == "ready_for_restart":
        return agent_bus_ready_for_restart(
            rt,
            note=str(args.get("body") or ""),
            message_id=str(args.get("message_id") or "") or None,
        )
    raise ValueError(f"Unsupported agent_bus action: {action!r}")
