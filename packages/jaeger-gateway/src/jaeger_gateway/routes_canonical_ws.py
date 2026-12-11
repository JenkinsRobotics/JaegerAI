"""Canonical bidirectional JSON-RPC WebSocket route (`/v1/rpc/ws`, `jaeger-gateway-v1`).

Dedicated chat/session/approval authority transport leaving Droid OS safety &
status on `/v1/ws` completely untouched. Enforces HTTP-equivalent per-method
authorization, strict approval session/generation verification, per-event
generation fidelity, and truthful attachment/model forwarding.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Callable, Mapping

from aiohttp import WSMsgType, web

from .canonical_ws_helpers import (
    CallerContext,
    approval_row_to_pending_prompt,
    materialize_canonical_submission,
    translate_hub_event,
    validate_canonical_submission,
)
from .clarifications import respond_to_clarification
from .contracts import (
    CANONICAL_METHODS,
    CANONICAL_WS_PATH,
    PROTOCOL_VERSION,
    ContractValidationError,
    validate_event_payload,
    validate_method_params,
    validate_method_result,
)
from .contracts.canonical import (
    ClientHelloParams,
    PromptQueueReplaceParams,
    PromptSteerParams,
    PromptStopParams,
    PromptSubmitParams,
    RequestRespondParams,
    RuntimeDescribeParams,
    SessionCreateParams,
    SessionEventsSinceParams,
    SessionListParams,
    SessionMutateParams,
    SessionResumeParams,
)
from .contracts.events import ExecutionState
from .coordinator import RunCoordinator, SubmissionMaterializationError
from .routes_helpers import (
    ACTOR_KEY,
    SCOPES_KEY,
    is_external_channel_session,
    is_owner_actor,
    owner_local_only,
)
from .store import GatewayStore, RequestConflictError
from .stream import SessionEventHub

logger = logging.getLogger(__name__)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _caller_from_request(request: web.Request) -> CallerContext:
    actor = str(request.get(ACTOR_KEY) or "unknown")
    raw_scopes = request.get(SCOPES_KEY)
    scopes = frozenset(raw_scopes) if isinstance(raw_scopes, (set, frozenset, list, tuple)) else frozenset()
    return CallerContext(
        actor=actor,
        scopes=scopes,
        is_owner=is_owner_actor(request),
        is_owner_local=owner_local_only(request),
    )


class CanonicalRpcAuthority:
    """Single-authority dispatcher backing `/v1/rpc/ws`."""

    def __init__(
        self,
        *,
        store: GatewayStore,
        coordinator: RunCoordinator,
        hub: SessionEventHub,
        runtime_info: Callable[[], Mapping[str, Any]] | None = None,
        on_approval_resolved: Callable[[str, str, str], None] | None = None,
        subsystem_supervisor: Any = None,
        extensions_provider: Callable[[], list[dict]] | None = None,
        gateway_version: str = "0.0.8",
    ) -> None:
        self._store = store
        self._coordinator = coordinator
        self._hub = hub
        self._runtime_info = runtime_info
        self._on_approval_resolved = on_approval_resolved
        self._subsystem_supervisor = subsystem_supervisor
        self._extensions_provider = extensions_provider
        self._gateway_version = gateway_version
        self.instance_id = f"gw_{uuid.uuid4().hex[:12]}"
        self.authority_epoch = max(1, int(time.time() * 1000))
        self._revisions: dict[str, int] = {}

    def _revision(self, session_id: str) -> int:
        return self._revisions.get(session_id, 1)

    def _bump_revision(self, session_id: str) -> int:
        nxt = self._revision(session_id) + 1
        self._revisions[session_id] = nxt
        return nxt

    def _require_owner(self, caller: CallerContext, action: str) -> None:
        if not caller.is_owner:
            raise ContractValidationError(4003, f"{action} requires owner access.")

    def _check_session_visible(self, caller: CallerContext, session_id: str) -> bool:
        if not caller.is_owner_local and is_external_channel_session(self._store, session_id):
            return False
        return True

    def _visible_requests(self, caller: CallerContext, *, session_id: str) -> list[dict[str, Any]]:
        rows = self._store.list_pending_approvals(session_id=session_id)
        if not caller.is_owner_local:
            rows = [row for row in rows if row.get("tool_name") != "schedule-proposal"]
        entries = [approval_row_to_pending_prompt(row) for row in rows]
        if caller.is_owner_local:
            active_gen = self._coordinator.active_generation(session_id)
            entries.extend(entry for entry in self._store.clarifications.pending(session_id)
                           if entry["execution_generation"] == active_gen)
        return entries

    def _session_handle(self, row: Mapping[str, Any], *, caller: CallerContext) -> dict[str, Any]:
        sid = str(row["session_id"])
        active_gen = self._coordinator.active_generation(sid)
        hub_gen = self._hub.current_generation(sid)
        gen = max(active_gen, hub_gen)
        pending_approvals = self._visible_requests(caller, session_id=sid)
        if pending_approvals:
            exec_state = ExecutionState.WAITING_APPROVAL.value
        elif active_gen > 0:
            exec_state = ExecutionState.RUNNING.value
        else:
            exec_state = ExecutionState.IDLE.value
        return {
            "session_id": sid,
            "instance_id": self.instance_id,
            "authority_epoch": self.authority_epoch,
            "revision": self._revision(sid),
            "execution_generation": gen,
            "execution_state": exec_state,
            "title": str(row.get("title") or ""),
            "model": row.get("model"),
            "workspace": row.get("workspace") or None,
            "archived": str(row.get("status") or "") == "archived",
            "updated_at": float(row.get("updated_at") or row.get("created_at") or 0.0),
            "message_count": row.get("message_count"),
        }

    def _stored_messages(self, session_id: str, *, limit: int) -> list[dict[str, Any]]:
        rows = self._store.list_messages(session_id, limit=max(1, min(limit, 500)), latest=True)
        out: list[dict[str, Any]] = []
        for row in rows:
            role = str(row.get("role") or "assistant")
            if role not in ("user", "assistant", "system", "tool"):
                role = "assistant"
            meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
            out.append(
                {
                    "id": int(row.get("id") or 0),
                    "role": role,
                    "content": str(row.get("content") or ""),
                    "created_at": float(row.get("created_at") or 0.0),
                    "request_id": meta.get("request_id"),
                    "metadata": dict(meta),
                }
            )
        return out

    def _session_snapshot(
        self,
        row: Mapping[str, Any],
        *,
        caller: CallerContext,
        include_messages: bool,
        message_limit: int,
        latest_seq: int | None = None,
    ) -> dict[str, Any]:
        sid = str(row["session_id"])
        qstate = self._coordinator.queue_state(sid)
        queued = [
            {
                "input_id": str(item["request_id"]),
                "request_id": str(item["request_id"]),
                "text": str(item["prompt"]),
                "queued_at": float(item.get("enqueued_at") or 0.0),
            }
            for item in qstate.get("queue", ())
        ]
        return {
            "handle": self._session_handle(row, caller=caller),
            "latest_seq": self._hub.latest_seq(sid) if latest_seq is None else max(0, int(latest_seq)),
            "messages": self._stored_messages(sid, limit=message_limit) if include_messages else [],
            "queued": queued,
            "open_requests": self._visible_requests(caller, session_id=sid),
        }

    def _replay_window(
        self, session_id: str, *, caller: CallerContext, after_seq: int, limit: int = 500
    ) -> dict[str, Any]:
        if not self._check_session_visible(caller, session_id) or self._store.get_session(session_id) is None:
            return {
                "session_id": session_id,
                "authority_epoch": self.authority_epoch,
                "latest_seq": 0,
                "truncated": False,
                "snapshot_required": False,
                "events": [],
                "error": "not_found",
            }
        effective_after = max(0, int(after_seq))
        raw_items, stream_latest, stream_earliest = self._hub.replay_snapshot(session_id, after_seq=effective_after)
        # Replay and live subscription MUST share ONE consistent cursor derived from this exact
        # atomic snapshot — never re-query `hub.latest_seq()` after the replay read!
        cursor = int(raw_items[-1]["seq"]) if raw_items else stream_latest
        evicted = stream_earliest > 0 and stream_earliest > (effective_after + 1)
        ahead = effective_after > stream_latest

        translated: list[dict[str, Any]] = []
        for rec in raw_items:
            if str(rec.get("event") or "").startswith("clarification.") and not caller.is_owner_local:
                continue
            mapped = translate_hub_event(rec)
            if mapped is None:
                continue
            ev_name, ev_payload, ev_gen = mapped
            validated = validate_event_payload(ev_name, ev_payload).model_dump(mode="json", exclude_none=False)
            translated.append(
                {
                    "seq": max(1, int(rec["seq"])),
                    "event": ev_name,
                    "session_id": session_id,
                    "authority_epoch": self.authority_epoch,
                    "execution_generation": max(0, ev_gen),
                    "timestamp_ms": _now_ms(),
                    "payload": validated,
                }
            )
        limit_truncated = len(translated) > limit
        if limit_truncated:
            translated = translated[-limit:]
        truncated = limit_truncated or evicted
        return {
            "session_id": session_id,
            "authority_epoch": self.authority_epoch,
            "latest_seq": cursor,
            "truncated": truncated,
            "snapshot_required": truncated or ahead,
            "events": translated,
            "error": None,
        }

    def _handle_client_hello(
        self, params: ClientHelloParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        replays: list[dict[str, Any]] = []
        seen_prompt_ids: set[str] = set()
        open_requests: list[dict[str, Any]] = []

        for sid, watermark in sorted(params.watermarks.items()):
            epoch_mismatch = params.authority_epoch is not None and params.authority_epoch != self.authority_epoch
            window = self._replay_window(sid, caller=caller, after_seq=0 if epoch_mismatch else watermark)
            if epoch_mismatch and window["error"] is None:
                window["snapshot_required"] = True
            replays.append(window)
            if window["error"] is None:
                subscribe(sid, int(window["latest_seq"]))
                for entry in self._visible_requests(caller, session_id=sid):
                    pid = entry["prompt_id"]
                    if pid and pid not in seen_prompt_ids:
                        seen_prompt_ids.add(pid)
                        open_requests.append(entry)

        return {
            "instance_id": self.instance_id,
            "authority_epoch": self.authority_epoch,
            "server_requests_enabled": bool(params.supports_server_requests),
            "replays": replays,
            "open_requests": open_requests,
        }

    def _handle_runtime_describe(
        self, _params: RuntimeDescribeParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        info = self._runtime_info() if callable(self._runtime_info) else {}
        subsystems: list[dict[str, Any]] = [
            {"name": "sqlite_store", "healthy": True, "isolated": False, "detail": "WAL journal active"},
            {"name": "run_coordinator", "healthy": True, "isolated": False, "detail": "single-fiber active"},
        ]
        if self._subsystem_supervisor is not None and hasattr(self._subsystem_supervisor, "snapshot"):
            subsystems.extend(self._subsystem_supervisor.snapshot())
        return {
            "protocol": PROTOCOL_VERSION,
            "instance_id": self.instance_id,
            "authority_epoch": self.authority_epoch,
            "gateway_version": str(info.get("version") or self._gateway_version),
            "default_model": str(info.get("model") or info.get("default_model") or ""),
            "methods": sorted(CANONICAL_METHODS.keys()),
            "subsystems": subsystems,
            "extensions": self._extensions_provider() if self._extensions_provider and caller.is_owner else [],
        }

    def _handle_session_create(
        self, params: SessionCreateParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        self._require_owner(caller, "session.create")
        req_sid = (params.session_id or "").strip() or None
        row = self._store.get_session(req_sid) if req_sid else None
        if row is None:
            meta: dict[str, Any] | None = None
            if req_sid and req_sid.startswith("sess_bot_"):
                bot_id = req_sid[len("sess_bot_") :].strip().lower()
                meta = {"kind": "bot_dm", "bot_id": bot_id, "internal": True}
            row = self._store.create_session(
                title=params.title or "New Session",
                workspace=params.workspace or "",
                metadata=meta,
                session_id=req_sid,
            )
        sid = str(row["session_id"])
        cursor = self._hub.latest_seq(sid)
        subscribe(sid, cursor)
        return self._session_snapshot(row, caller=caller, include_messages=True, message_limit=50, latest_seq=cursor)

    def _handle_session_resume(
        self, params: SessionResumeParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        if not self._check_session_visible(caller, params.session_id):
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        row = self._store.get_session(params.session_id)
        if row is None:
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        if params.after_seq > 0:
            cursor = min(params.after_seq, self._hub.latest_seq(params.session_id))
        else:
            cursor = self._hub.history_cursor(params.session_id)
        subscribe(params.session_id, cursor)
        return self._session_snapshot(
            row,
            caller=caller,
            include_messages=params.include_messages,
            message_limit=params.message_limit,
            latest_seq=cursor,
        )

    def _handle_session_list(
        self, params: SessionListParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        rows = self._store.list_sessions_with_counts(limit=params.limit)
        handles = [
            self._session_handle(row, caller=caller)
            for row in rows
            if self._check_session_visible(caller, str(row["session_id"]))
            and (params.include_archived or str(row.get("status") or "") != "archived")
        ]
        return {"sessions": handles}

    def _handle_session_mutate(
        self, params: SessionMutateParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        self._require_owner(caller, "session.mutate")
        if not self._check_session_visible(caller, params.session_id):
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        row = self._store.get_session(params.session_id)
        if row is None:
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        cur_rev = self._revision(params.session_id)
        if params.expected_revision is not None and params.expected_revision != cur_rev:
            raise ContractValidationError(
                4009,
                f"Revision mismatch: expected {params.expected_revision}, current {cur_rev}",
                field_path="expected_revision",
            )
        if params.title is not None:
            updated = self._store.rename_session(params.session_id, params.title)
            if updated is not None:
                row = updated
        if params.archived is not None:
            self._store.set_session_status(params.session_id, "archived" if params.archived else "active")
            row = self._store.get_session(params.session_id) or row
        self._bump_revision(params.session_id)
        return self._session_handle(row, caller=caller)

    def _handle_session_events_since(
        self, params: SessionEventsSinceParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        epoch_mismatch = params.authority_epoch is not None and params.authority_epoch != self.authority_epoch
        window = self._replay_window(
            params.session_id,
            caller=caller,
            after_seq=0 if epoch_mismatch else params.after_seq,
            limit=params.limit,
        )
        if epoch_mismatch and window["error"] is None:
            window["snapshot_required"] = True
        if window["error"] is None:
            subscribe(params.session_id, int(window["latest_seq"]))
        return window

    def _refuse_submit(
        self, params: PromptSubmitParams, reason: str, *, gen: int = 0, replayed: bool = False
    ) -> dict[str, Any]:
        return {
            "admitted": False,
            "session_id": params.session_id,
            "input_id": params.input_id,
            "request_id": params.input_id,
            "execution_generation": gen,
            "queued": False,
            "queue_position": 0,
            "replayed": bool(replayed),
            "refusal_reason": reason,
        }

    def _handle_prompt_submit(
        self, params: PromptSubmitParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        if not self._check_session_visible(caller, params.session_id) or self._store.get_session(params.session_id) is None:
            return self._refuse_submit(params, "session_not_found")
        try:
            validated = validate_canonical_submission(
                prompt=params.prompt,
                attachments=params.attachments,
                images=params.images,
                model=params.model,
            )
        except ValueError as exc:
            return self._refuse_submit(params, str(exc))

        cursor_before_submit = self._hub.latest_seq(params.session_id)
        try:
            rid, _fut, replayed = self._coordinator.submit_with_receipt(
                params.session_id,
                validated.admission_prompt,
                request_id=params.input_id,
                owner_schedule_proposal_allowed=caller.is_owner_local,
                client_controls=validated.client_controls,
                fingerprint_prompt=validated.admission_prompt,
                fingerprint_extra=validated.admission_extra,
                materialize_submission=lambda req_id: materialize_canonical_submission(
                    self._store,
                    params.session_id,
                    validated,
                    request_id=req_id,
                ),
            )
        except SubmissionMaterializationError as exc:
            cur_gen = max(
                self._coordinator.active_generation(params.session_id),
                self._hub.current_generation(params.session_id),
            )
            return self._refuse_submit(params, str(exc), gen=cur_gen, replayed=exc.replayed)
        except (RequestConflictError, RuntimeError, OSError) as exc:
            cur_gen = max(
                self._coordinator.active_generation(params.session_id),
                self._hub.current_generation(params.session_id),
            )
            return self._refuse_submit(params, str(exc), gen=cur_gen)

        sub_cursor = self._hub.history_cursor(params.session_id) if replayed else cursor_before_submit
        subscribe(params.session_id, sub_cursor)

        qstate = self._coordinator.queue_state(params.session_id)
        q_ids = [item["request_id"] for item in qstate.get("queue", ())]
        queued = bool(qstate.get("active")) and (rid in q_ids)
        gen = max(self._coordinator.active_generation(params.session_id), self._hub.current_generation(params.session_id))
        return {
            "admitted": True,
            "session_id": params.session_id,
            "input_id": params.input_id,
            "request_id": rid,
            "execution_generation": gen,
            "queued": queued,
            "queue_position": (q_ids.index(rid) + 1) if queued else 0,
            "replayed": replayed,
            "refusal_reason": None,
        }

    def _handle_prompt_stop(
        self, params: PromptStopParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        self._require_owner(caller, "prompt.stop")
        if not self._check_session_visible(caller, params.session_id):
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        active_gen = self._coordinator.active_generation(params.session_id)
        if active_gen == 0:
            return {"ok": False, "session_id": params.session_id, "execution_generation": 0, "detail": "no_active_run"}
        if params.execution_generation != active_gen:
            return {
                "ok": False,
                "session_id": params.session_id,
                "execution_generation": active_gen,
                "detail": f"stale_generation: expected {active_gen}, got {params.execution_generation}",
            }
        res = self._coordinator.cancel_active(params.session_id, reason="Stopped via canonical RPC")
        return {
            "ok": bool(res.get("cancelled")),
            "session_id": params.session_id,
            "execution_generation": active_gen,
            "detail": str(res.get("reason") or res.get("message") or ""),
        }

    def _handle_prompt_steer(
        self, params: PromptSteerParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        self._require_owner(caller, "prompt.steer")
        if not self._check_session_visible(caller, params.session_id):
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        active_gen = self._coordinator.active_generation(params.session_id)
        if active_gen == 0:
            return {"ok": False, "session_id": params.session_id, "execution_generation": 0, "detail": "no_active_run"}
        if params.execution_generation != active_gen:
            return {
                "ok": False,
                "session_id": params.session_id,
                "execution_generation": active_gen,
                "detail": f"stale_generation: expected {active_gen}, got {params.execution_generation}",
            }
        res = self._coordinator.steer(params.session_id, params.text, existing_only=True)
        return {
            "ok": bool(res.get("steered")),
            "session_id": params.session_id,
            "execution_generation": active_gen,
            "detail": str(res.get("mode") or "steered"),
        }

    def _handle_prompt_queue_replace(
        self, params: PromptQueueReplaceParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        self._require_owner(caller, "prompt.queue_replace")
        if not self._check_session_visible(caller, params.session_id):
            raise ContractValidationError(4004, f"Session not found: {params.session_id}", field_path="session_id")
        ok = self._coordinator.replace_queued(params.session_id, params.input_id, params.text)
        gen = max(self._coordinator.active_generation(params.session_id), self._hub.current_generation(params.session_id))
        return {
            "ok": ok,
            "session_id": params.session_id,
            "execution_generation": gen,
            "detail": "updated" if ok else "queued_item_not_found",
        }

    def _handle_request_respond(
        self, params: RequestRespondParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        self._require_owner(caller, "request.respond")
        if params.prompt_id.startswith("clarify_"):
            return respond_to_clarification(self._store, self._coordinator, params, owner_local=caller.is_owner_local)
        existing = self._store.get_approval(params.prompt_id)
        if existing is None or str(existing.get("status") or "") != "pending":
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        is_schedule = str(existing.get("tool_name") or "") == "schedule-proposal"
        if is_schedule and not caller.is_owner_local:
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        approval_sid = str(existing.get("session_id") or "")
        if not self._check_session_visible(caller, approval_sid):
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        if approval_sid != params.session_id:
            return {"ok": False, "prompt_id": params.prompt_id, "status": "session_mismatch"}
        expected_gen = max(1, int(existing.get("execution_generation") or 1))
        if params.execution_generation != expected_gen:
            return {"ok": False, "prompt_id": params.prompt_id, "status": "stale_generation"}

        decision = str(params.payload.get("decision") or "deny").strip().lower()
        if is_schedule and decision not in ("approve", "deny"):
            raise ContractValidationError(4001, "schedule-proposal decision must be approve or deny", field_path="payload.decision")
        always = (not is_schedule) and decision in ("allow_always", "always")
        note = str(params.payload.get("note") or ("approved_always" if always else ""))
        row = self._store.resolve_approval(
            params.prompt_id,
            decision="approve" if always else decision,
            note=note,
            allow_schedule_approval=caller.is_owner_local,
        )
        if row is None:
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        notify_dec = "allow_always" if (always and row.get("status") == "approved") else str(row.get("status") or decision)
        if self._on_approval_resolved is not None:
            self._on_approval_resolved(params.prompt_id, notify_dec, approval_sid)
        self._hub.publish(
            approval_sid,
            "approval.resolved",
            {"approval_id": params.prompt_id, "decision": notify_dec, "execution_generation": expected_gen},
            generation=self._hub.current_generation(approval_sid),
        )
        return {"ok": True, "prompt_id": params.prompt_id, "status": str(row.get("status") or notify_dec)}

    def dispatch(
        self,
        method: str,
        raw_params: object,
        subscribe: Callable[[str, int], None],
        *,
        caller: CallerContext | None = None,
    ) -> dict[str, Any]:
        effective_caller = caller or CallerContext()
        validated_params = validate_method_params(method, raw_params)
        table: dict[str, Callable[[Any, CallerContext, Callable[[str, int], None]], dict[str, Any]]] = {
            "client.hello": self._handle_client_hello,
            "runtime.describe": self._handle_runtime_describe,
            "session.create": self._handle_session_create,
            "session.resume": self._handle_session_resume,
            "session.list": self._handle_session_list,
            "session.mutate": self._handle_session_mutate,
            "session.events.since": self._handle_session_events_since,
            "prompt.submit": self._handle_prompt_submit,
            "prompt.stop": self._handle_prompt_stop,
            "prompt.steer": self._handle_prompt_steer,
            "prompt.queue_replace": self._handle_prompt_queue_replace,
            "request.respond": self._handle_request_respond,
        }
        handler = table.get(method)
        if handler is None:
            raise ContractValidationError(-32601, f"Unimplemented canonical method: {method}")
        raw_result = handler(validated_params, effective_caller, subscribe)
        return validate_method_result(method, raw_result).model_dump(mode="json", exclude_none=False)


def register_canonical_ws_routes(
    app: web.Application,
    *,
    store: GatewayStore,
    coordinator: RunCoordinator,
    hub: SessionEventHub,
    runtime_info: Callable[[], Mapping[str, Any]] | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    subsystem_supervisor: Any = None,
    extensions_provider: Callable[[], list[dict]] | None = None,
) -> CanonicalRpcAuthority:
    """Mount `/v1/rpc/ws` canonical JSON-RPC WebSocket transport onto ``app``."""
    authority = CanonicalRpcAuthority(
        store=store,
        coordinator=coordinator,
        hub=hub,
        runtime_info=runtime_info,
        on_approval_resolved=on_approval_resolved,
        subsystem_supervisor=subsystem_supervisor,
        extensions_provider=extensions_provider,
    )

    async def canonical_ws(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        caller = _caller_from_request(request)
        send_lock = asyncio.Lock()
        pump_tasks: dict[str, asyncio.Task[None]] = {}
        pump_cursors: dict[str, int] = {}

        async def _send_json(frame: Mapping[str, Any]) -> None:
            async with send_lock:
                if not ws.closed:
                    await ws.send_json(dict(frame))

        async def _session_pump(session_id: str) -> None:
            try:
                while not ws.closed:
                    cursor = pump_cursors.get(session_id, 0)
                    events = await hub.wait_for_events_async(session_id, cursor, timeout=10.0)
                    if not events:
                        continue
                    for rec in events:
                        seq = int(rec["seq"])
                        pump_cursors[session_id] = max(pump_cursors.get(session_id, 0), seq)
                        if str(rec.get("event") or "").startswith("clarification.") and not caller.is_owner_local:
                            continue
                        mapped = translate_hub_event(rec)
                        if mapped is None:
                            continue
                        ev_name, ev_payload, ev_gen = mapped
                        validated = validate_event_payload(ev_name, ev_payload).model_dump(
                            mode="json", exclude_none=False
                        )
                        await _send_json(
                            {
                                "jsonrpc": "2.0",
                                "method": "event",
                                "params": {
                                    "event": ev_name,
                                    "seq": seq,
                                    "authority_epoch": authority.authority_epoch,
                                    "session_id": session_id,
                                    "execution_generation": max(0, ev_gen),
                                    "timestamp_ms": _now_ms(),
                                    "payload": validated,
                                },
                            }
                        )
            except (asyncio.CancelledError, ConnectionResetError):
                logger.debug("Canonical WS pump closed for session=%s", session_id)
                return
            except Exception:
                logger.exception("Canonical WS event pump failed for session=%s", session_id)

        def _subscribe(session_id: str, start_cursor: int) -> None:
            if session_id in pump_tasks and not pump_tasks[session_id].done():
                return
            pump_cursors[session_id] = max(0, int(start_cursor))
            task = asyncio.create_task(_session_pump(session_id), name=f"jaeger-ws-pump-{session_id[:12]}")
            pump_tasks[session_id] = task

        ready_payload = validate_event_payload(
            "gateway.ready",
            {
                "protocol": PROTOCOL_VERSION,
                "instance_id": authority.instance_id,
                "authority_epoch": authority.authority_epoch,
                "gateway_version": authority._gateway_version,
                "capabilities": ["resumed_handshake", "server_requests", "generation_fencing"],
            },
        ).model_dump(mode="json", exclude_none=False)
        await _send_json(
            {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "event": "gateway.ready",
                    "seq": 0,
                    "authority_epoch": authority.authority_epoch,
                    "timestamp_ms": _now_ms(),
                    "payload": ready_payload,
                },
            }
        )

        try:
            async for msg in ws:
                if msg.type == WSMsgType.ERROR:
                    break
                if msg.type != WSMsgType.TEXT:
                    continue
                req_id = ""
                try:
                    frame = json.loads(msg.data)
                    if not isinstance(frame, dict):
                        raise ContractValidationError(-32600, "JSON-RPC frame must be an object")
                    req_id = str(frame.get("id") or "")
                    method = str(frame.get("method") or "")
                    params = frame.get("params") if frame.get("params") is not None else {}
                    pending_subs: list[tuple[str, int]] = []
                    result = authority.dispatch(
                        method,
                        params,
                        lambda s, c: pending_subs.append((s, c)),
                        caller=caller,
                    )
                    await _send_json({"jsonrpc": "2.0", "id": req_id, "result": result})
                    for sub_sid, sub_cursor in pending_subs:
                        _subscribe(sub_sid, sub_cursor)
                except json.JSONDecodeError as exc:
                    await _send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32700, "message": f"Invalid JSON: {exc.msg}"},
                        }
                    )
                except ContractValidationError as exc:
                    err_obj: dict[str, Any] = {"code": exc.code, "message": str(exc)}
                    if exc.field_path:
                        err_obj["field_path"] = exc.field_path
                    await _send_json({"jsonrpc": "2.0", "id": req_id, "error": err_obj})
                except Exception as exc:
                    logger.exception("Unhandled canonical WS RPC error for id=%s", req_id)
                    await _send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32603, "message": f"Internal error: {type(exc).__name__}"},
                        }
                    )
        finally:
            for task in pump_tasks.values():
                task.cancel()
            if pump_tasks:
                await asyncio.gather(*pump_tasks.values(), return_exceptions=True)
        return ws

    app.router.add_get(CANONICAL_WS_PATH, canonical_ws)
    return authority


__all__ = ["CallerContext", "CanonicalRpcAuthority", "register_canonical_ws_routes"]
