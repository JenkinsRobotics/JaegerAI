"""Adapt the self-hosted Hermes phone wire format at the edge of the Gateway."""

from __future__ import annotations

import secrets

from .canonical_ws_events import SocketSubscriptions
from .contracts import ContractValidationError


def event_params(event):
    """Keep the canonical fields for paired clients and expose Hermes' type and text fields."""
    name = event["event"]
    payload = dict(event["payload"])
    if name == "gateway.ready":
        payload.update(skin={}, change_events=False, heartbeat=False, resumed_handshake=False,
                       session_authority=False, replay_epoch=str(event["authority_epoch"]))
    elif name == "message.delta":
        if payload.get("channel") == "reasoning":
            name = "reasoning.delta"
        payload["text"] = payload["delta"]
    elif name == "message.complete":
        verdict = payload.get("verdict")
        payload.update(text=payload["content"], status="interrupted" if verdict == "cancelled"
                       else "error" if verdict == "error" or payload.get("error") else "complete")
    return {**event, "type": name, "payload": payload}


class PhoneSubscriptions(SocketSubscriptions):
    async def send(self, frame):
        if frame.get("method") == "event":
            frame = {**frame, "params": event_params(frame["params"])}
        await super().send(frame)


def transcript(messages):
    return [dict(id=row["id"], row_id=row["id"], role=row["role"], content=row["content"],
                 text=row["content"], timestamp=row["created_at"], created_at=row["created_at"])
            for row in messages]


def phone_params(method, params):
    """Translate only chat parameters. A declared client or project never changes authorization."""
    if not isinstance(params, dict):
        raise ContractValidationError(-32602, "Expected a parameter object.")
    if params.get("profile") not in (None, "", "default"):
        raise ContractValidationError(4004, "Unknown phone profile.")
    if method == "session.create":
        if any(params.get(k) for k in ("cwd_explicit", "messages", "parent_session_id", "hidden")):
            raise ContractValidationError(4003, "Create a new text chat on this phone.")
        params = {**params, "source": "mobile"}
    if method == "session.resume" and params.get("omit_messages"):
        params = {**params, "include_messages": False}
    if method == "session.events.since" and "last_seen" in params:
        params = {**params, "after_seq": params.get("last_seen") or 0}
    if method == "prompt.submit" and "text" in params:
        if not isinstance(params["text"], str) or any(params.get(k) for k in
                ("images", "attachments", "truncate_before_row_id", "truncate_before_user_ordinal",
                 "truncate_before_message_id", "prompt")):
            raise ContractValidationError(4000, "Send a plain text message.")
        params = dict(session_id=params.get("session_id"), prompt=params["text"],
                      input_id=params.get("input_id") or params.get("submission_id") or secrets.token_hex(16))
    ignore = {
        "session.create": {"profile", "cols", "cwd", "cwd_explicit", "close_on_disconnect",
                           "follow_profile_config", "hidden", "provider", "messages", "parent_session_id"},
        "session.resume": {"profile", "cols", "source", "lazy", "defer_history", "omit_messages",
                           "eager_build", "close_on_disconnect", "inline_images"},
        "session.list": {"profile", "include_hidden"},
        "session.history": {"profile"},
        "session.events.since": {"profile", "last_seen", "replay_epoch"},
    }
    return {k: v for k, v in params.items() if k not in ignore.get(method, ())}


def phone_result(method, result):
    if method in ("session.create", "session.resume"):
        handle = result["handle"]
        sid = handle["session_id"]
        messages = transcript(result["messages"])
        busy = handle["execution_state"] != "idle"
        return dict(result, session_id=sid, stored_session_id=sid, messages=messages,
                    message_count=handle.get("message_count") or len(messages),
                    info={"model": handle.get("model") or "", "provider": "", "profile": "default"},
                    running=busy, status="working" if busy else "idle", started_at=handle["created_at"])
    if method == "session.list":
        return dict(result, sessions=[dict(row, id=row["session_id"], started_at=row["created_at"],
                                           message_count=row["message_count"] or 0) for row in result["sessions"]])
    if method == "session.history":
        return dict(result, count=len(result["messages"]), messages=transcript(result["messages"]))
    if method == "session.events.since":
        return dict(result, events=[event_params(e) for e in result["events"]], count=len(result["events"]),
                    epoch=str(result["authority_epoch"]), open_requests=result.get("open_requests", []))
    if method == "prompt.submit":
        if not result["admitted"]:
            raise ContractValidationError(4000, result.get("refusal_reason") or "Unable to send this message.")
        return dict(result, status="queued" if result["queued"] else "streaming")
    return result


def phone_probe(method):
    if method == "client.capabilities":
        return dict(server_requests=[], declines_not_shown=False, canonical_clarify_batch=False,
                    client_activity=False, project_sessions_paging=False, device_bridge=False)
    if method == "gateway.capabilities":
        return dict(per_session_exclusive_submit=False, resumed_handshake=False)
    if method == "ping":
        return {"pong": True}
    return None
