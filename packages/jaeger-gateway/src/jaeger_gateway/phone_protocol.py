"""Adapt the self-hosted Hermes phone wire format at the edge of the Gateway."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets

from .canonical_ws_events import SocketSubscriptions
from .contracts import ContractValidationError
from .phone_session_usage import with_session_usage


def event_params(event, *, hermes_wire=False):
    """Keep the canonical fields for paired clients and expose Hermes' type and text fields."""
    name = event["event"]
    payload = dict(event["payload"])
    if name == "gateway.ready":
        payload = dict(skin={}, change_events=False, heartbeat=False, resumed_handshake=False,
                       session_authority=False, replay_epoch=str(event["authority_epoch"]))
    elif name == "message.delta":
        if payload.get("channel") == "reasoning":
            name = "reasoning.delta"
        payload["text"] = payload["delta"]
        if hermes_wire:
            payload = {"text": payload["text"]}
    elif name == "message.complete":
        verdict = payload.get("verdict")
        payload.update(text=payload["content"], status="interrupted" if verdict == "cancelled"
                       else "error" if verdict == "error" or payload.get("error") else "complete")
        if hermes_wire:
            payload = {k: payload[k] for k in ("text", "status", "error") if payload.get(k) is not None}
    elif hermes_wire and name in ("tool.start", "tool.complete"):
        label = "preview" if name == "tool.start" else "result_text"
        text = payload.get("summary") or payload.get("error") or payload.get("output_preview") or ""
        payload = {"tool_id": payload["call_id"], "name": payload["tool_name"], label: text}
    elif hermes_wire and name == "turn.state":
        name = "status.update"
        payload = {"kind": payload["state"], "text": payload.get("phase") or payload["state"]}
    return {**event, "type": name, "payload": payload}


class PhoneSubscriptions(SocketSubscriptions):
    # The official client starts each socket with client.capabilities.
    hermes_wire = False

    def attached(self):
        return {sid for sid, task in self._tasks.items() if not task.done()}

    async def detach(self, sid):
        if not isinstance(sid, str) or not sid:
            raise ContractValidationError(-32602, "Expected a session ID.")
        task = self._tasks.pop(sid, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return {"closed": task is not None, "messages": []}

    async def send(self, frame):
        if frame.get("method") == "event":
            frame = {**frame, "params": event_params(frame["params"], hermes_wire=self.hermes_wire)}
        await super().send(frame)


PUBLIC_WIRE_KEYS = (
    "id", "session_id", "role", "content", "tool_call_id", "tool_calls", "tool_name", "effect_disposition",
    "timestamp", "token_count", "finish_reason", "reasoning", "reasoning_content", "reasoning_details",
    "codex_reasoning_items", "codex_message_items", "platform_message_id", "observed", "active", "compacted",
    "api_content", "display_kind", "display_metadata", "message_uid", "absorbed_message_uids", "tool_call_uids",
    "tool_call_uid",
)
# Present on the wire as null; never copy model sidecars or hidden reasoning.
_PRIVATE_NULL = frozenset({
    "api_content", "reasoning", "reasoning_content", "reasoning_details",
    "codex_reasoning_items", "codex_message_items",
})


def transcript(messages):
    """Public Hermes history row: every wire key present; sidecars stay null."""
    rows = []
    for row in messages:
        content = row.get("content") or ""
        ts = row.get("created_at") if row.get("created_at") is not None else row.get("timestamp")
        wire = {key: None for key in PUBLIC_WIRE_KEYS}
        wire.update(
            id=row.get("id"),
            row_id=row.get("id"),
            session_id=row.get("session_id"),
            role=row.get("role"),
            content=content,
            text=content,
            timestamp=ts,
            created_at=ts,
            observed=int(row["observed"]) if "observed" in row else 0,
            active=int(row["active"]) if "active" in row else 1,
            compacted=int(row["compacted"]) if "compacted" in row else 0,
            display_kind=row.get("display_kind"),
        )
        # Keep arbitrary display metadata private until a public schema is defined.
        for key in _PRIVATE_NULL:
            wire[key] = None
        rows.append(wire)
    return rows


def phone_params(method, params, *, device_id=""):
    """Translate only chat parameters. A declared client or project never changes authorization."""
    if not isinstance(params, dict):
        raise ContractValidationError(-32602, "Expected a parameter object.")
    if params.get("profile") not in (None, "", "default"):
        raise ContractValidationError(4004, "Unknown phone profile.")
    if method == "session.create":
        if any(params.get(k) for k in ("cwd_explicit", "messages", "parent_session_id", "hidden", "room_plumbing")):
            raise ContractValidationError(4003, "Create a new text chat on this phone.")
        params = {**params, "source": "mobile"}
        key = params.pop("idempotency_key", None)
        if key:
            if not isinstance(key, str) or not device_id or params.get("session_id"):
                raise ContractValidationError(-32602, "Invalid chat creation key.")
            digest = hashlib.sha256(f"{device_id}\0{key}".encode()).hexdigest()
            params["session_id"] = "sess_phone_" + digest[:32]
    if method == "session.resume" and (params.get("omit_messages") or params.get("defer_history")):
        params = {**params, "include_messages": False}
    if method == "session.events.since" and "last_seen" in params:
        params = {**params, "after_seq": params.get("last_seen") or 0}
    if method == "prompt.submit" and "text" in params:
        if not isinstance(params["text"], str) or any(params.get(k) for k in
                ("images", "attachments", "truncate_before_row_id", "truncate_before_user_ordinal",
                 "truncate_before_message_id", "prompt", "hosted_images", "hosted_task", "voice_turn")):
            raise ContractValidationError(4000, "Send a plain text message.")
        params = dict(session_id=params.get("session_id"), prompt=params["text"],
                      input_id=params.get("input_id") or params.get("submission_id") or secrets.token_hex(16))
    ignore = {
        "session.create": {"profile", "cols", "cwd", "cwd_explicit", "close_on_disconnect",
                           "follow_profile_config", "hidden", "provider", "messages", "parent_session_id",
                           "room_plumbing", "reasoning_effort", "fast", "service_tier"},
        "session.resume": {"profile", "cols", "source", "lazy", "defer_history", "omit_messages",
                           "eager_build", "close_on_disconnect", "inline_images"},
        "session.list": {"profile", "include_hidden"},
        "session.history": {"profile"},
        "session.events.since": {"profile", "last_seen", "replay_epoch"},
    }
    return {k: v for k, v in params.items() if k not in ignore.get(method, ())}


def phone_result(method, result, *, model="", hermes_wire=False):
    if method in ("session.create", "session.resume"):
        handle = result["handle"]
        sid = handle["session_id"]
        messages = transcript(result["messages"])
        busy = handle["execution_state"] != "idle"
        options = model_options(handle.get("model") or model)
        info = dict(model=options["model"], provider=options["provider"], profile="default",
                    stored_session_id=sid, title=handle["title"], running=busy)
        snapshot = dict(session_id=sid, stored_session_id=sid, messages=messages, info=info,
                        message_count=handle.get("message_count") or len(messages))
        if hermes_wire and method == "session.create":
            return snapshot
        snapshot.update(running=busy, status="working" if busy else "idle", started_at=handle["created_at"])
        if not hermes_wire:
            return {**result, **snapshot}
        # Hermes LiveSessionSnapshot.queued is a single optional QueuedPrompt.
        # The Gateway's FIFO stays internal, including its request IDs.
        snapshot.update(session_key=sid, resumed=sid, messages_omitted=bool(result.get("messages_omitted")))
        queued = result.get("queued") or []
        if queued:
            snapshot["queued"] = {"user": queued[0]["text"]}
        # This handshake negotiates no Hermes server requests. Gateway approvals
        # remain pending on their original authority, never resolved by projection.
        return snapshot
    if method == "session.list":
        if hermes_wire:
            return dict(sessions=[with_session_usage(dict(
                                       id=row["session_id"], title=row["title"], source="jaeger",
                                       started_at=row["created_at"], message_count=row["message_count"] or 0))
                                  for row in result["sessions"]])
        return dict(result, sessions=[with_session_usage(dict(
                                           row, id=row["session_id"], started_at=row["created_at"],
                                           message_count=row["message_count"] or 0)) for row in result["sessions"]])
    if method == "session.history":
        return dict({} if hermes_wire else result, count=len(result["messages"]), messages=transcript(result["messages"]))
    if method == "session.events.since":
        events = [event_params(e, hermes_wire=hermes_wire) for e in result["events"]]
        window = dict(latest_seq=result["latest_seq"], truncated=result["truncated"]) if hermes_wire else dict(result)
        window.update(events=events, count=len(events), epoch=str(result["authority_epoch"]),
                      open_requests=[] if hermes_wire else result.get("open_requests", []))
        return window
    if method == "prompt.submit":
        if not result["admitted"]:
            raise ContractValidationError(4000, result.get("refusal_reason") or "Unable to send this message.")
        return dict({} if hermes_wire else result, status="queued" if result["queued"] else "streaming")
    return result


def model_options(selected=""):
    """Only advertise the configured chat model, with no service endpoints or credentials."""
    selected = selected or os.environ.get("JAEGER_MODEL", "")
    provider, sep, model = selected.partition(":")
    if not sep:
        model, provider = selected, ""
    if not re.fullmatch(r"[A-Za-z0-9._-]{0,48}", provider) or not re.fullmatch(r"[A-Za-z0-9_.:/+-]{1,128}", model):
        return dict(provider="", model="", providers=[])
    providers = [dict(slug=provider, name="oMLX" if provider == "omlx" else provider,
                      is_current=True, models=[model], total_models=1)] if provider else []
    return dict(provider=provider, model=model, providers=providers)


def active_sessions(rows, current_id, attached, model):
    """Only include running or attached sessions from the caller's own visible list."""
    sessions = []
    for row in rows:
        sid = row["session_id"]
        busy = row["execution_state"] != "idle"
        if not busy and sid not in attached:
            continue
        sessions.append(dict(id=sid, session_key=sid, current=sid == current_id, title=row["title"],
                             started_at=row["created_at"], last_active=row["updated_at"],
                             message_count=row.get("message_count") or 0, preview="", source="jaeger",
                             model=model_options(row.get("model") or model)["model"],
                             status="working" if busy else "idle"))
        sessions[-1] = with_session_usage(sessions[-1])
    return {"sessions": sessions}


# A paired phone has a chat capability. These discovery calls describe what
# that capability exposes, without reading the Mac's configuration or accounts.
CHAT_READS = frozenset({"commands.catalog", "config.get", "process.list", "rollback.list",
                        "session.control.read", "session.usage"})


def chat_read(method, params, model):
    if method == "commands.catalog":
        return dict(pairs=[], sub={}, canon={}, commands={}, categories=[], skills={}, skill_count=0)
    if method == "config.get":
        key = params.get("key")
        if not isinstance(key, str):
            raise ContractValidationError(-32602, "Expected a configuration key.")
        if key == "provider":
            options = model_options(model)
            return dict(model=options["model"], provider=options["provider"])
        if key == "full":
            return {"config": {}}
        return {"value": {"theme": "auto", "skin": "default", "details_mode": "collapsed",
                          "density": "off", "busy": "queue"}.get(key)}
    if method == "process.list":
        return {"processes": []}
    if method == "rollback.list":
        return dict(enabled=False, checkpoints=[])
    if method == "session.control.read":
        return dict(control=dict(goal=None, loop=None, heartbeat=None, revision="", updated_at=0))
    if method == "session.usage":
        # No provider counters are reported on this surface. Unknown cost is not zero.
        return {"model": model_options(model)["model"]}
    raise ContractValidationError(-32601, "Unknown phone read.")


def phone_probe(method):
    if method == "connectors.accounts":
        return {"accounts": []}
    if method == "mcp.servers.list":
        return {"servers": []}
    if method == "delegation.status":
        return dict(active=[], paused=False, max_spawn_depth=0, max_concurrent_children=0)
    if method == "client.capabilities":
        return dict(server_requests=[], declines_not_shown=False, canonical_clarify_batch=False,
                    client_activity=False, project_sessions_paging=False, device_bridge=False)
    if method == "gateway.capabilities":
        return dict(per_session_exclusive_submit=False, resumed_handshake=False)
    if method == "projects.list":
        return dict(projects=[], active_id=None)
    if method == "projects.tree":
        return dict(projects=[], active_id=None, scoped_session_ids=[])
    if method == "display.status":
        return dict(profile="default", profile_key="default", supported=False, installed=False,
                    running=False, missing=[], geometry="", blocker="Remote desktop is unavailable on this pairing.",
                    lease=dict(holder="human", since=0, epoch=0, reason="disabled"))
    if method == "groups.list":
        return dict(rooms=[], next_offset=None)
    if method == "groups.capabilities":
        return dict(protocol_version=1, driver=False, persistent_process=False, authority_gateway_id="",
                    room_link=dict(enabled=False, reason="Group chats are unavailable on this pairing."),
                    features=[], methods=[], max_log_limit=0, seatable_profiles=[])
    if method == "ping":
        return {"pong": True}
    return None
