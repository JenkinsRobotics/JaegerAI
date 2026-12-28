"""Adapt the self-hosted Hermes phone wire format at the edge of the Gateway."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets

from ...canonical_ws_events import SocketSubscriptions
from ...contracts import ContractValidationError
from .phone_media import _normalize_phone_media
from .phone_session_usage import with_session_usage

_LOG = logging.getLogger(__name__)


_EVENT_PASSTHROUGH_MAP = {
    "turn.started": "message.start",
    "thinking.delta": "reasoning.delta",
    "usage.updated": "session.usage",
    "message.interim": "message.interim",
    "reasoning.available": "reasoning.available",
    "tool.progress": "tool.progress",
    "tool.generating": "tool.generating",
    "tool.output_risk": "tool.output_risk",
    "subagent.start": "subagent.start",
    "subagent.started": "subagent.start",
    "subagent.progress": "subagent.progress",
    "subagent.step": "subagent.progress",
    "subagent.tool": "subagent.tool",
    "subagent.tool_call": "subagent.tool",
    "subagent.thinking": "subagent.thinking",
    "subagent.thought": "subagent.thinking",
    "subagent.complete": "subagent.complete",
    "subagent.completed": "subagent.complete",
    "subagent.failed": "subagent.complete",
    "subagent.spawn_requested": "subagent.spawn_requested",
    "todo.updated": "todo.updated",
    "todo.changed": "todo.updated",
    "review.summary": "review.summary",
    "notification.show": "notification.show",
    "notification.clear": "notification.clear",
    "approval.cancelled": "approval.cancelled",
    "agent.terminal.output": "agent.terminal.output",
    "agent.print": "agent.print",
    "terminal.close": "terminal.close",
    "voice.partial": "voice.partial",
    "voice.transcript": "voice.transcript",
    "voice.interrupted": "voice.interrupted",
    "platforms.changed": "platforms.changed",
    "pairing.changed": "pairing.changed",
    "browser.progress": "browser.progress",
    "preview.open": "preview.open",
    "preview.close": "preview.close",
    "preview.restart.progress": "preview.restart.progress",
    "preview.restart.complete": "preview.restart.complete",
    "pane.reveal": "pane.reveal",
    "plugin.card": "plugin.card",
    "session.resume_progress": "session.resume_progress",
    "session.reclaimed": "session.reclaimed",
    "connection.request": "connection.request",
    "connection.update": "connection.update",
    "display.lease": "display.lease",
    "onboarding.ended": "onboarding.ended",
    "setup.ready": "setup.ready",
}

SUPPORTED_SERVER_REQUESTS: tuple[str, ...] = (
    "approval",
    "clarify",
    "secret",
    "terminal.read",
    "window.read",
    "preview.read",
    "preview.act",
    "theme.apply",
    "theme.pick",
    "plugin.request",
    "device.authorize",
    "device.cancel",
    "device.exec",
    "device.release",
    "setup_beat",
    "tour",
)

POLICY_BLOCKED_SERVER_REQUESTS: frozenset[str] = frozenset({
    "sudo",
    "display.install.sudo",
    "vault.code",
    "vault.save_login",
    "vault.unlock_prompt",
})

#: Hermes iOS / desktop `prompt.submit` fields explicitly accepted or translated by `phone_params`.
PHONE_PROMPT_ACCEPTED_PARAMS: frozenset[str] = frozenset({
    "text",
    "prompt",
    "input_id",
    "submission_id",
    "images",
    "hosted_images",
    "attachments",
    "truncate_before_row_id",
    "truncate_before_message_id",
    "truncate_before_user_ordinal",
    "confirm_truncate",
    "confirm_empty_truncate",
    "rebind_survivor_row_ids",
    "voice_turn",
    "voice_aside",
    "voice_context",
    "reply_to",
    "queued",
    "surface",
    "title_preview",
    "turn_author",
    "unattended",
    "profile",
    "model_override",
})


def post_rpc_push_event(method: str, result: dict, params: dict) -> tuple[str, dict] | None:
    """Build a real WS push event after a mutating phone RPC succeeds."""
    if method in ("groups.create", "groups.send", "groups.members.update", "groups.disband", "groups.rename", "groups.context"):
        rid = str(result.get("room_id") or result.get("group_id") or (result.get("room") or {}).get("room_id") or "")
        return (
            "groups.changed",
            {
                "room_ids": [rid] if rid else [],
                "room_id": rid,
                "action": method,
                "room": result.get("room"),
            },
        )
    if method in ("session.create", "session.archive", "session.title", "session.set_hidden", "session.branch", "session.branch_stored", "session.branch_whole"):
        return ("sessions.changed", {"action": method, "session_id": result.get("session_id") or params.get("session_id") or ""})
    if method in ("session.cwd.set", "session.workspace.move", "session.status"):
        return ("session.info", {"action": method, "session_id": result.get("session_id") or params.get("session_id") or "", "info": result})
    if method == "session.control":
        return ("session.control.update", {"session_id": params.get("session_id") or "", "control": result})
    if method in ("projects.create", "projects.archive", "projects.delete", "projects.update", "projects.add_folder", "projects.remove_folder", "projects.set_primary", "projects.set_active"):
        return ("projects.changed", {"action": method, "project": result.get("project")})
    if method in ("skills.manage", "skills.reload"):
        return ("skills.changed", {"action": method, "count": result.get("count", 0)})
    if method == "cron.manage":
        return ("cron.changed", {"action": params.get("action") or "update"})
    if method == "config.set":
        key = str(params.get("key") or "")
        sid = str(params.get("session_id") or "")
        if sid and key in ("model", "reasoning", "reasoning_effort", "thinking", "fast", "service_tier", "approval", "approval_mode", "approvals.mode", "yolo"):
            info_patch = {
                k: result[k]
                for k in ("model", "provider", "reasoning_effort", "reasoning_effort_wire", "service_tier", "fast", "approval_mode", "yolo")
                if k in result
            }
            if info_patch:
                return ("session.info", {"session_id": sid, **info_patch})
        return ("model_catalog.changed", {"key": key, "updated": True})
    if method == "message.react":
        return ("message.reaction", {"message_id": params.get("message_id") or "", "reaction": params.get("reaction") or params.get("emoji") or ""})
    if method in ("bot_relay.deliver", "bot_relay.reply"):
        return ("bot_relay.outbox.pending", {"action": method, "delivery": result})
    if method == "prompt.background":
        return ("background.complete", {"ok": bool(result.get("ok", True)), "result": result})
    if method == "prompt.btw":
        return ("btw.complete", {"ok": bool(result.get("ok", True)), "result": result})
    if method in ("voice.toggle", "voice.record", "voice.tts"):
        return ("voice.status", {"action": method, "voice": result.get("voice") or result})
    if method == "wake.feed" and result.get("detected"):
        return ("wake.detected", {"wake": result})
    if method in ("display.lease.acquire", "display.lease.release"):
        return ("display.lease", {"action": method, "lease": result.get("lease") or result})
    if method == "onboarding.skip" or (method == "onboarding.set_run" and result.get("completed")):
        return ("onboarding.ended", {"action": method, "onboarding": result})
    if method in ("setup.status", "setup.runtime_check") and result.get("ok"):
        return ("setup.ready", {"ready": True, "backend": "jaeger"})
    if method in ("handoff.request", "handoff.fail"):
        return ("subagent.progress", {"action": method, "handoff": result.get("handoff") or result})
    if method in ("subagent.steer", "subagent.interrupt"):
        return ("subagent.progress", {"action": method, "subagent_id": result.get("subagent_id") or "", "status": result.get("status") or "updated"})
    if method == "connection.respond":
        return ("connection.update", {"connection_id": result.get("connection_id") or "", "decision": result.get("decision") or ""})
    if method == "process.kill":
        return ("status.update", {"kind": "process_stopped", "text": f"Stopped {result.get('target') or 'task'}"})
    return None


def event_params(event, *, hermes_wire=False):
    """Keep the canonical fields for paired clients and expose Hermes' type and text fields."""
    name = event["event"]
    payload = dict(event["payload"])
    if name in _EVENT_PASSTHROUGH_MAP:
        name = _EVENT_PASSTHROUGH_MAP[name]
    if name == "gateway.ready":
        payload = dict(skin={}, change_events=True, heartbeat=False, resumed_handshake=False,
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
    jaeger_extensions = False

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


_INTERNAL_SETTLEMENT_SOURCES = frozenset({
    "check_back_result", "reactive_worker_settlement", "worker_settlement", "subagent_handoff",
})
_HANDOFF_PREFIX_RE = re.compile(r"^\*\*@[a-z0-9_.-]+\s+handoff\s+\(", re.IGNORECASE)


def _is_internal_settlement_row(row: dict) -> bool:
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    if str(meta.get("source") or "").strip().lower() in _INTERNAL_SETTLEMENT_SOURCES:
        return True
    role, trimmed = str(row.get("role") or "").strip().lower(), str(row.get("content") or "").strip()
    if role == "user" and trimmed.startswith("[Reactive Worker Settlement"):
        return True
    return role == "assistant" and (trimmed.startswith("**Check-back update (") or bool(_HANDOFF_PREFIX_RE.match(trimmed)))


def transcript(messages):
    """Public Hermes history row: every wire key present; sidecars stay null."""
    rows = []
    for row in messages:
        if _is_internal_settlement_row(row):
            continue
        content = row.get("content") or ""
        ts = row.get("created_at") if row.get("created_at") is not None else row.get("timestamp")
        wire = {key: None for key in PUBLIC_WIRE_KEYS}
        wire.update(
            id=row.get("id"), row_id=row.get("id"), session_id=row.get("session_id"),
            role=row.get("role"), content=content, text=content, timestamp=ts, created_at=ts,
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


def _qualify_phone_model(model, provider) -> str:
    """Keep a Hermes provider slug on the stored model id. Bare names route to the wrong backend."""
    if not isinstance(model, str):
        return ""
    bare = model.strip()
    if not bare:
        return ""
    slug = provider.strip() if isinstance(provider, str) else ""
    if slug and ":" not in bare and "/" not in bare:
        from .phone_catalog import _CLOUD_PROVIDERS

        if slug in _CLOUD_PROVIDERS or slug in {"omlx", "gguf", "ollama"}:
            return f"{slug}:{bare}"
    return bare


def phone_params(method, params, *, device_id=""):
    """Translate only chat parameters. A declared client or project never changes authorization."""
    if not isinstance(params, dict):
        raise ContractValidationError(-32602, "Expected a parameter object.")
    if params.get("profile") not in (None, "", "default", "jaeger") and not method.startswith("groups."):
        raise ContractValidationError(4004, "Unknown phone profile.")
    if method == "client.hello":
        out_hello: dict = {
            "client_id": str(params.get("client_id") or device_id or "phone-client"),
            "source": str(params.get("source") or "mobile") if str(params.get("source") or "mobile") in ("desktop", "web", "tui", "cli", "mobile") else "mobile",
        }
        if isinstance(params.get("supports_server_requests"), bool):
            out_hello["supports_server_requests"] = params["supports_server_requests"]
        raw_epoch = params.get("authority_epoch", params.get("replay_epoch"))
        if isinstance(raw_epoch, int) and not isinstance(raw_epoch, bool):
            out_hello["authority_epoch"] = raw_epoch
        elif isinstance(raw_epoch, str) and raw_epoch.strip().isdigit():
            out_hello["authority_epoch"] = int(raw_epoch.strip())
        if isinstance(params.get("watermarks"), dict):
            out_hello["watermarks"] = {
                str(k): int(v)
                for k, v in params["watermarks"].items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
        return out_hello
    if method == "session.create":
        qualified_model = _qualify_phone_model(params.get("model"), params.get("provider"))
        if qualified_model:
            params = {**params, "model": qualified_model}
        if any(params.get(k) for k in ("cwd_explicit", "messages", "parent_session_id", "hidden", "room_plumbing")):
            raise ContractValidationError(4003, "Create a new text chat on this phone.")
        params = {**params, "source": "mobile"}
        key = params.pop("idempotency_key", None)
        if key:
            if not isinstance(key, str) or not device_id or params.get("session_id"):
                raise ContractValidationError(-32602, "Invalid chat creation key.")
            digest = hashlib.sha256(f"{device_id}\0{key}".encode()).hexdigest()
            params["session_id"] = "sess_phone_" + digest[:32]
    if method == "session.resume":
        if params.get("omit_messages") or params.get("defer_history") or params.get("lazy"):
            params = {**params, "include_messages": False}
        elif "message_limit" not in params:
            # Cap inline resume transcript to 50 recent messages so long chats mount instantaneously
            # and never delay the iOS composer / Send button; older rows page via REST / session.transcript.
            params = {**params, "message_limit": 50}
    if method == "session.events.since":
        updated_since = dict(params)
        if "last_seen" in updated_since and "after_seq" not in updated_since:
            updated_since["after_seq"] = updated_since.get("last_seen") or 0
        if "replay_epoch" in updated_since and "authority_epoch" not in updated_since:
            raw_ep = updated_since.get("replay_epoch")
            if isinstance(raw_ep, int) and not isinstance(raw_ep, bool):
                updated_since["authority_epoch"] = raw_ep
            elif isinstance(raw_ep, str) and raw_ep.strip():
                updated_since["authority_epoch"] = int(raw_ep.strip()) if raw_ep.strip().isdigit() else -1
        params = updated_since
    if method == "prompt.submit" and (
        "text" in params or "prompt" in params or "images" in params or "hosted_images" in params or "attachments" in params
    ):
        from .phone_prompt_truncation import FORBIDDEN_INTERNAL_PROMPT_KEYS, extract_phone_truncation

        raw_text = params.get("text") if "text" in params else params.get("prompt", "")
        if raw_text is None:
            raw_text = params.get("prompt") if params.get("prompt") is not None else ""
        if not isinstance(raw_text, str) or any(params.get(k) is not None for k in FORBIDDEN_INTERNAL_PROMPT_KEYS):
            raise ContractValidationError(4000, "Unsupported prompt option on phone pairing.")
        images, attachments = _normalize_phone_media(params)
        prompt_text = raw_text.strip()
        if not prompt_text and (images or attachments):
            prompt_text = "Inspect and respond to the attached image(s)/file(s)."
        out_params: dict = dict(
            session_id=params.get("session_id"),
            prompt=prompt_text,
            input_id=params.get("input_id") or params.get("submission_id") or secrets.token_hex(16),
        )
        if images:
            out_params["images"] = images
        if attachments:
            out_params["attachments"] = attachments
        trunc_spec = extract_phone_truncation(params)
        if trunc_spec is not None:
            out_params["_phone_truncation"] = trunc_spec
        chosen = params.get("model")
        provider = params.get("provider")
        if chosen is None:
            chosen = params.get("model_override")
        if isinstance(chosen, dict):
            provider = chosen.get("provider") or provider
            chosen = chosen.get("model")
        qualified_model = _qualify_phone_model(chosen, provider)
        if qualified_model:
            out_params["model"] = qualified_model
        params = out_params
    if method == "prompt.steer" and "text" not in params and "prompt" in params:
        params = {**params, "text": params.get("prompt")}
    ignore = {
        "session.create": {"profile", "cols", "cwd", "cwd_explicit", "close_on_disconnect",
                           "follow_profile_config", "hidden", "provider", "messages", "parent_session_id",
                           "room_plumbing", "reasoning_effort", "fast", "service_tier"},
        "session.resume": {"profile", "cols", "source", "lazy", "defer_history", "omit_messages",
                           "eager_build", "close_on_disconnect", "inline_images"},
        "session.list": {"profile"},
        "session.history": {"profile"},
        "session.events.since": {"profile", "last_seen", "replay_epoch"},
        "prompt.stop": {"profile"},
        "prompt.steer": {"profile", "prompt"},
    }
    return {k: v for k, v in params.items() if k not in ignore.get(method, ())}


def _epoch_ts(val) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str) and val.strip():
        from datetime import datetime
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
        except ValueError as exc:
            _LOG.debug("Ignoring non-ISO session timestamp %r: %s", val, exc)
            return 0.0
    return 0.0


def strict_hermes_result(method, result):
    """Serialize closed Hermes schemas without mutating Jaeger's extended phone data."""
    def select(row, *keys):
        return {key: row[key] for key in keys if key in row}

    if method in ("session.create", "session.resume", "session.activate"):
        snapshot = select(result, "session_id", "stored_session_id", "messages", "info", "message_count")
        if method != "session.create":
            snapshot.update(select(result, "running", "status", "started_at", "session_key", "resumed",
                                   "messages_omitted", "queued"))
        return snapshot
    if method == "session.list":
        return dict(sessions=[select(row, "id", "resolved_id", "title", "preview", "started_at", "message_count",
                                     "live_message_count", "source", "_lineage_root_id") for row in result["sessions"]])
    if method == "session.events.since":
        return select(result, "events", "latest_seq", "truncated", "count", "epoch", "open_requests")
    if method == "commands.catalog":
        return dict(result,
                    commands={k: select(v, "argument_mode", "desktop", "desktop_subcommands", "slash_exec")
                              for k, v in result["commands"].items()},
                    categories=[select(c, "name", "pairs") for c in result["categories"]],
                    skills={k: select(v, "usage", "origin") for k, v in result["skills"].items()})
    if method == "session.control.read":
        return dict(control=select(result["control"], "goal", "loop", "heartbeat", "revision", "updated_at"))
    return result


def phone_result(method, result, *, model="", hermes_wire=False, effort_info=None):
    if method in ("session.create", "session.resume"):
        handle = result["handle"]
        sid = handle["session_id"]
        messages = transcript(result["messages"])
        busy = handle["execution_state"] != "idle"
        options = model_options(handle.get("model") or model)
        epoch = int(result.get("authority_epoch") or 1)
        last_seq = int(result.get("last_sequence") or result.get("latest_seq") or 0)
        rev = int(handle.get("revision") or 1)
        exec_gen = int(handle.get("execution_generation") or 0)
        started_ts = _epoch_ts(handle.get("created_at"))
        updated_ts = _epoch_ts(handle.get("updated_at") or handle.get("created_at"))
        extra_info = dict(effort_info) if isinstance(effort_info, dict) else {}
        info = dict(model=options["model"], provider=options["provider"], profile="default",
                    profile_id="default", profile_name="default",
                    desktop_protocol="2", stored_session_id=sid, title=handle["title"], running=busy,
                    archived=bool(handle.get("archived")), started_at=started_ts, last_active_at=updated_ts,
                    **extra_info)
        snapshot = dict(
            session_id=sid, stored_session_id=sid, messages=messages, info=info,
            message_count=handle.get("message_count") or len(messages),
            running=busy, authority_epoch=epoch, replay_epoch=str(epoch),
            last_sequence=last_seq, subscription_id=f"sub_{sid}",
            revision=rev, execution_generation=exec_gen,
            pending=[], prompts=[],
        )
        if hermes_wire and method == "session.create":
            return snapshot
        snapshot.update(status="working" if busy else "idle", started_at=started_ts)
        queued = result.get("queued") or []
        queued_prompt = {"user": queued[0]["text"]} if queued else None
        if not hermes_wire:
            return {**result, **snapshot}
        # Hermes LiveSessionSnapshot.queued is a single optional QueuedPrompt.
        # The Gateway's FIFO stays internal, including its request IDs.
        snapshot.update(session_key=sid, resumed=sid, messages_omitted=bool(result.get("messages_omitted")))
        if queued_prompt is not None:
            snapshot["queued"] = queued_prompt
        # This handshake negotiates no Hermes server requests. Gateway approvals
        # remain pending on their original authority, never resolved by projection.
        return snapshot
    if method == "session.list":
        scope = result.get("scope") if result.get("scope") in ("stored", "live") else "stored"
        if hermes_wire:
            out = dict(
                scope=scope,
                sessions=[with_session_usage(dict(
                    id=row["session_id"], session_id=row["session_id"], resolved_id=row["session_id"],
                    _lineage_root_id=row["session_id"],
                    title=row["title"], root_title=row["title"],
                    profile=row.get("profile") or "default",
                    is_default_profile=(row.get("profile") or "default") == "default",
                    source=row.get("source") or "local",
                    model=row.get("model") or "",
                    running=row.get("execution_state", "idle") != "idle",
                    pinned=bool(row.get("pinned")), archived=bool(row.get("archived")),
                    unread=bool(row.get("unread")),
                    is_home=bool(row.get("is_home")),
                    is_dispatch=bool(row.get("is_dispatch")),
                    hidden=bool(row.get("hidden") or row.get("is_home")),
                    preview=str(row.get("preview") or ""),
                    started_at=_epoch_ts(row.get("created_at")),
                    last_active=_epoch_ts(row.get("updated_at") or row.get("created_at")),
                    last_active_at=_epoch_ts(row.get("updated_at") or row.get("created_at")),
                    message_count=row.get("message_count") or 0))
                    for row in result["sessions"]],
            )
            if scope == "stored":
                out["next_cursor"] = result.get("next_cursor")
            return out
        return dict(
            result,
            scope=scope,
            next_cursor=result.get("next_cursor") if scope == "stored" else None,
            sessions=[with_session_usage(dict(
                row, id=row["session_id"], session_id=row["session_id"], resolved_id=row["session_id"],
                _lineage_root_id=row["session_id"], root_title=row["title"],
                profile=row.get("profile") or "default",
                is_default_profile=(row.get("profile") or "default") == "default",
                running=row.get("execution_state", "idle") != "idle",
                started_at=_epoch_ts(row.get("created_at")),
                last_active=_epoch_ts(row.get("updated_at") or row.get("created_at")),
                last_active_at=_epoch_ts(row.get("updated_at") or row.get("created_at")),
                message_count=row.get("message_count") or 0))
                for row in result["sessions"]],
        )
    if method == "session.history":
        return dict({} if hermes_wire else result, count=len(result["messages"]), messages=transcript(result["messages"]))
    if method == "session.events.since":
        events = [event_params(e, hermes_wire=hermes_wire) for e in result["events"]]
        truncated = bool(result.get("truncated") or result.get("snapshot_required"))
        window = dict(latest_seq=result["latest_seq"], truncated=truncated) if hermes_wire else dict(result, truncated=truncated)
        epoch_s = str(result["authority_epoch"])
        window.update(
            events=events, count=len(events), epoch=epoch_s, replay_epoch=epoch_s,
            last_sequence=int(result["latest_seq"]), snapshot_required=truncated,
            open_requests=[] if hermes_wire else result.get("open_requests", []),
        )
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
    if not provider:
        return dict(provider="", model=model, providers=[])
    from .phone_catalog import _model_caps_for_phone

    caps = _model_caps_for_phone({}, provider, model)
    providers = [dict(
        slug=provider,
        name="oMLX" if provider == "omlx" else provider,
        is_current=True,
        authenticated=True,
        models=[model],
        selectable_models=[model],
        total_models=1,
        capabilities={model: caps},
    )]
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
from .phone_ws_rpc_groups_relay import build_groups_capabilities

CHAT_READS = frozenset({"commands.catalog", "config.get", "process.list", "rollback.list",
                        "session.control.read", "session.usage"})


from ...runtime_modules.slash_commands import SLASH_COMMAND_SPECS

_SLASH_CATALOG = {
    spec["name"]: {
        "name": spec["name"],
        "usage": spec["usage"],
        "description": spec["description"],
        "category": spec["category"],
        **({"argument_mode": "text"} if "<" in spec["usage"] or "[" in spec["usage"] else {}),
    }
    for spec in SLASH_COMMAND_SPECS
}


def _discover_skills_map(workspace_root=None):
    skills = {}
    roots = []
    if workspace_root is not None:
        roots.append(Path(workspace_root) / "skills")
    roots.append(Path.home() / ".jaeger" / "skills")
    for sdir in roots:
        if not sdir.is_dir():
            continue
        for entry in sorted(sdir.iterdir()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir() or entry.suffix == ".md":
                sname = entry.stem if entry.is_file() else entry.name
                skills.setdefault(sname, {"name": sname, "path": str(entry), "source": "jaeger"})
    return skills


def chat_read(method, params, model, *, state=None, store=None, workspace_root=None, routing_provider=None, execution_mode_getter=None):
    if method == "commands.catalog":
        skills = _discover_skills_map(workspace_root)
        pairs = [[cmd, meta["description"]] for cmd, meta in _SLASH_CATALOG.items()]
        canon = {cmd: cmd for cmd in _SLASH_CATALOG}
        cat_pairs: dict[str, list[list[str]]] = {}
        for cmd, meta in _SLASH_CATALOG.items():
            cat_pairs.setdefault(meta["category"], []).append([cmd, meta["description"]])
        categories = [
            {"id": c, "name": c.title(), "label": c.title(), "pairs": cat_pairs[c]}
            for c in sorted(cat_pairs)
        ]
        return dict(
            pairs=pairs,
            sub={},
            canon=canon,
            commands=dict(_SLASH_CATALOG),
            categories=categories,
            skills=skills,
            skill_count=len(skills),
        )
    if method == "config.get":
        key = params.get("key")
        if not isinstance(key, str):
            raise ContractValidationError(-32602, "Expected a configuration key.")
        if key == "provider":
            options = model_options(model)
            return dict(model=options["model"], provider=options["provider"])
        secret_bits = ("key", "secret", "token", "password", "passwd", "credential")
        cfg = {}
        if state is not None:
            for sec_name in ("ui_preferences", "config", "config_overrides"):
                for k, v in (state.get_section(sec_name) or {}).items():
                    if k != "_rev" and not any(b in str(k).lower() for b in secret_bits):
                        cfg[k] = v
        sid = str(params.get("session_id") or "").strip()
        live_effort = None
        if state is not None and sid:
            live_effort = (state.get_section("session_reasoning") or {}).get(sid)
        if not live_effort and callable(routing_provider):
            try:
                snap = routing_provider() or {}
                routing = snap.get("routing") if isinstance(snap.get("routing"), dict) else snap
                if isinstance(routing, dict):
                    live_effort = routing.get("reasoning_effort")
            except Exception:  # noqa: BLE001
                _LOG.debug("Could not read reasoning_effort from routing_provider", exc_info=True)
                live_effort = None
        effort_val = str(live_effort or cfg.get("reasoning_effort") or "medium").strip().lower() or "medium"
        shown = bool(cfg.get("show_reasoning", True))
        if key in ("reasoning", "reasoning_effort", "thinking"):
            return {"value": effort_val, "display": "show" if shown else "hide"}
        if key == "show_reasoning":
            return {"value": "1" if shown else "0"}
        if key in ("fast", "service_tier"):
            tier = None
            if state is not None and sid:
                tier = (state.get_section("session_service_tier") or {}).get(sid)
            tier_val = str(tier or cfg.get("service_tier") or cfg.get("fast") or "normal").strip().lower()
            out_tier = {"priority": "fast", "on": "fast", "off": "normal"}.get(tier_val, tier_val or "normal")
            if key == "service_tier":
                return {"value": out_tier, "options": ["normal", "fast"]}
            return {"value": out_tier}
        def _resolve_live_approval_mode() -> str:
            mode = None
            if callable(execution_mode_getter):
                try:
                    raw_exec = execution_mode_getter()
                    em = str(raw_exec.get("autonomy_mode") if isinstance(raw_exec, dict) else raw_exec or "").strip().lower()
                    if em:
                        if em == "full_access":
                            mode = "off"
                        elif em in ("ask_on_write", "supervised"):
                            mode = "manual"
                        elif em in ("auto_accept_edits", "balanced"):
                            mode = "balanced"
                        else:
                            mode = "smart"
                except Exception:  # noqa: BLE001
                    _LOG.debug("Could not read approval mode from execution_mode_getter", exc_info=True)
                    mode = None
            if not mode and state is not None and sid:
                mode = (state.get_section("session_approval_mode") or {}).get(sid)
            if not mode:
                mode = cfg.get("approval_mode") or cfg.get("approvals.mode")
            return str(mode or "smart").strip().lower()

        if key in ("approvals.mode", "approval_mode", "approval", "yolo"):
            mode_val = _resolve_live_approval_mode()
            if key == "yolo":
                return {"value": "1" if mode_val == "off" else "0"}
            return {"value": mode_val}
        live_mode_val = _resolve_live_approval_mode()
        defaults = {"theme": "auto", "skin": "default", "details_mode": "collapsed",
                    "density": "off", "busy": "queue", "reasoning_effort": effort_val,
                    "approval_mode": live_mode_val}
        merged = {**defaults, **cfg, "approval_mode": live_mode_val, "reasoning_effort": effort_val}
        if key == "full":
            return {"config": merged}
        return {"value": merged.get(key)}
    if method == "process.list":
        procs = []
        if store is not None and hasattr(store, "list_sessions"):
            for row in store.list_sessions(limit=50) or ():
                if isinstance(row, dict) and str(row.get("execution_state") or "idle") != "idle":
                    procs.append({
                        "id": str(row.get("session_id") or ""),
                        "kind": "agent_turn",
                        "status": str(row.get("execution_state") or "running"),
                        "title": str(row.get("title") or ""),
                    })
        return {"processes": procs}
    if method == "rollback.list":
        cps_map = (state.get_section("checkpoints") or {}) if state is not None else {}
        cps = [{"id": k, **(v if isinstance(v, dict) else {})} for k, v in cps_map.items()]
        return dict(enabled=state is not None, checkpoints=cps)
    if method == "session.control.read":
        sid = str(params.get("session_id") or "")
        ctrl = ((state.get_section("session_control") or {}).get(sid) if state is not None else None) or {}
        return dict(control=dict(
            goal=ctrl.get("goal"),
            loop=ctrl.get("loop"),
            heartbeat=ctrl.get("heartbeat"),
            locked=bool(ctrl.get("locked", False)),
            controller=ctrl.get("controller"),
            revision=str(ctrl.get("revision") or ""),
            updated_at=float(ctrl.get("updated_at") or 0),
        ))
    if method == "session.usage":
        opts = model_options(model)
        out = {"model": opts["model"], "provider": opts["provider"]}
        sid = str(params.get("session_id") or "")
        if sid and store is not None and hasattr(store, "history_page"):
            page = store.history_page(sid, limit=1)
            if isinstance(page, dict):
                out["message_count"] = int(page.get("total") or 0)
        return out
    raise ContractValidationError(-32601, "Unknown phone read.")


def phone_probe(method):
    if method == "connectors.accounts":
        return {"accounts": []}
    if method == "mcp.servers.list":
        return {"servers": []}
    if method == "delegation.status":
        return dict(active=[], paused=False, max_spawn_depth=0, max_concurrent_children=0)
    if method == "client.capabilities":
        return dict(server_requests=list(SUPPORTED_SERVER_REQUESTS), declines_not_shown=False, canonical_clarify_batch=False,
                    client_activity=True, project_sessions_paging=True, device_bridge=True)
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
        return build_groups_capabilities()
    if method == "ping":
        return {"pong": True}
    return None
