# health: allow JH009 -- canonical WS route table kept in one module; split tracked separately
"""Canonical bidirectional JSON-RPC WebSocket route (`/v1/rpc/ws`, `jaeger-gateway-v1`).

Dedicated chat/session/approval authority transport leaving Droid OS safety &
status on `/v1/ws` completely untouched. Enforces HTTP-equivalent per-method
authorization, strict approval session/generation verification, per-event
generation fidelity, and truthful attachment/model forwarding.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import logging
import time
import uuid

from typing import Any, Callable, Mapping

from aiohttp import WSMsgType, web

from .canonical_ws_events import SocketSubscriptions, session_event
from .canonical_ws_helpers import (
    CallerContext,
    approval_row_to_pending_prompt,
    materialize_canonical_submission,
    validate_canonical_submission,
)
from .canonical_ws_history import check_fence, delete_idle_session, read_history, stored_messages
from .clarifications import respond_to_clarification
from .client_controls import ClientControls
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
    SessionDeleteParams,
    SessionHistoryParams,
    SessionListParams,
    SessionMutateParams,
    SessionResumeParams,
)
from .contracts.events import ExecutionState
from .routes_workspace import workbench_project
from .tool_workspace import ToolWorkspace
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
from .compat.hermes.phone_binding import prepare
from .compat.hermes.phone_directory import PhoneDirectory
from .compat.hermes.phone_profiles import home_id, session_profile
from .compat.hermes.phone_protocol import (CHAT_READS, PhoneSubscriptions, active_sessions, chat_read, model_options,
                             phone_probe, phone_result, post_rpc_push_event, strict_hermes_result)
from .compat.hermes.phone_transport import CHAT_WS, PHONE, PHONE_METHODS, PHONE_SESSIONS
from .compat.hermes.phone_api_state import PhoneBridgeState
from .compat.hermes.phone_ws_rpc_dispatch import (
    EXTENDED_PHONE_WS_METHODS,
    PHONE_BRIDGE_STATE_KEY,
    PHONE_EXECUTION_MODE_GETTER_KEY,
    PHONE_EXECUTION_MODE_SETTER_KEY,
    PHONE_INSTALL_ID_KEY,
    PHONE_MODEL_SELECTOR_KEY,
    PHONE_MODELS_PROVIDER_KEY,
    PHONE_RUNTIME_KEY,
    PHONE_ROUTING_PROVIDER_KEY,
    PHONE_ROUTING_UPDATER_KEY,
    PHONE_TOOLS_PROVIDER_KEY,
    PHONE_WORKSPACE_ROOT_KEY,
    dispatch_extended_phone_ws_rpc,
)

logger = logging.getLogger(__name__)


def _session_model(value: str) -> str:
    value = value.strip()
    try:
        return ClientControls.parse({"model": value}).model
    except ValueError as exc:
        raise ContractValidationError(4000, str(exc), field_path="model") from exc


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
        approval_guard: Callable[[Mapping[str, Any], str], str | None] | None = None,
        on_approval_resolved: Callable[[str, str, str], None] | None = None,
        subsystem_supervisor: Any = None,
        extensions_provider: Callable[[], list[dict]] | None = None,
        agent_available: Callable[[str], bool] | None = None,
        tool_workspace: ToolWorkspace | None = None,
        gateway_version: str = "0.0.9",
    ) -> None:
        self._agent_available = agent_available
        self._tool_workspace = tool_workspace
        self._store = store
        self._coordinator = coordinator
        self._hub = hub
        self._runtime_info = runtime_info
        self._approval_guard = approval_guard
        self._on_approval_resolved = on_approval_resolved
        self._subsystem_supervisor = subsystem_supervisor
        self._extensions_provider = extensions_provider
        self._gateway_version = gateway_version
        self.instance_id = f"gw_{uuid.uuid4().hex[:12]}"
        self.authority_epoch = max(1, int(time.time() * 1000))

    @staticmethod
    def _revision(row: Mapping[str, Any]) -> int:
        revision = (row.get("metadata") or {}).get("session_revision")
        return revision if type(revision) is int and revision > 0 else 1

    def _require_owner(self, caller: CallerContext, action: str) -> None:
        if not caller.is_owner:
            raise ContractValidationError(4003, f"{action} requires owner access.")

    def _phone_specialist(self, caller, agent_id):
        return (caller.is_owner and caller.actor.startswith("owner:phone:")
                and "phone:specialist" in caller.scopes
                and agent_id in PhoneDirectory(self._store, self, None).rows())

    def _check_session_visible(self, caller: CallerContext, session_id: str) -> bool:
        if not caller.approvals.sessions.permits(session_id):
            return False
        if not caller.is_owner_local and is_external_channel_session(self._store, session_id):
            return False
        return True

    def _visible_requests(self, caller: CallerContext, *, session_id: str) -> list[dict[str, Any]]:
        audience = caller.approvals
        if not audience.allowed:
            return []
        rows = self._store.list_pending_approvals(session_id=session_id)
        entries = [approval_row_to_pending_prompt(row) for row in rows if audience.accepts(row)]
        if caller.is_owner_local:
            active_gen = self._coordinator.active_generation(session_id)
            entries.extend(entry for entry in self._store.clarifications.pending(session_id)
                           if self._store.clarifications.current(
                               entry["prompt_id"], session_id, entry["execution_generation"], active_gen,
                           ))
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
            # Legacy dispatcher logs must not synthesize a second agent in the sidebar.
            "agent_id": None if sid == "sess_bot_chief" else (row.get("metadata") or {}).get("bot_id"),
            "instance_id": self.instance_id,
            "authority_epoch": self.authority_epoch,
            "revision": self._revision(row),
            "execution_generation": gen,
            "execution_state": exec_state,
            "title": str(row.get("title") or ""),
            "model": (row.get("metadata") or {}).get("model") or row.get("model"),
            "workspace": row.get("workspace") or None,
            "archived": bool((row.get("metadata") or {}).get("archived", row.get("status") == "archived")),
            "pinned": bool((row.get("metadata") or {}).get("pinned")),
            "unread": bool((row.get("metadata") or {}).get("unread")),
            "created_at": float(row.get("created_at") or 0),
            "updated_at": float(row.get("updated_at") or row.get("created_at") or 0.0),
            "message_count": row.get("message_count"),
        }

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
            "messages": stored_messages(self._store.list_messages(
                sid, limit=max(1, min(message_limit, 500)), latest=True, visibility=caller.approvals.sessions,
            )) if include_messages else [],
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
            event = session_event(rec, session_id=session_id, authority_epoch=self.authority_epoch, caller=caller)
            if event is not None:
                translated.append(event)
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

    def _bind_workspace(self, caller: CallerContext, path: str) -> str:
        if not caller.is_owner_local:
            raise ContractValidationError(4003, "Changing projects requires a local owner.", field_path="workspace")
        try:
            return workbench_project(self._tool_workspace, path)
        except ValueError as exc:
            raise ContractValidationError(4000, str(exc), field_path="workspace") from exc

    def _handle_session_create(
        self, params: SessionCreateParams, caller: CallerContext, subscribe: Callable[[str, int], None]
    ) -> dict[str, Any]:
        self._require_owner(caller, "session.create")
        req_sid = (params.session_id or "").strip() or None
        if req_sid and req_sid.lower() == "sess_bot_chief":
            raise ContractValidationError(4004, "Use Jaeger for the lead conversation.", field_path="session_id")
        if req_sid and not self._check_session_visible(caller, req_sid):
            raise ContractValidationError(4004, "Session not_found", field_path="session_id")
        if params.agent_id is not None:
            if self._phone_specialist(caller, params.agent_id):
                existing = self._store.get_session(req_sid) if req_sid else None
                if existing and session_profile(existing) != params.agent_id:
                    raise ContractValidationError(4004, "Session not found")
            elif not caller.is_owner_local:
                raise ContractValidationError(4003, "Agent selection requires local owner access.", field_path="agent_id")
            elif req_sid or not self._agent_available or not self._agent_available(params.agent_id):
                raise ContractValidationError(4004, "Select an available agent for a fresh chat.", field_path="agent_id")
        row = self._store.get_session(req_sid) if req_sid else None
        if row is None:
            meta: dict[str, Any] | None = None
            if req_sid and req_sid.startswith("sess_bot_"):
                bot_id = req_sid[len("sess_bot_") :].strip().lower()
                meta = {"kind": "bot_dm", "bot_id": bot_id, "internal": True}
            if params.agent_id:
                meta = {"kind": "agent_chat", "bot_id": params.agent_id}
            if params.model:
                meta = {**(meta or {}), "model": _session_model(params.model)}
            row = self._store.create_session(
                title=params.title or "New Session",
                workspace=self._bind_workspace(caller, params.workspace) if params.workspace else "",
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
        if params.subscribe:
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
        limit = max(1, min(params.limit, 500))
        rows = self._store.list_sessions_with_counts(
            limit=limit + 1, offset=params.offset, search=params.search.strip(),
            include_archived=params.include_archived, include_external=caller.is_owner_local,
            visibility=caller.approvals.sessions,
        )
        return {
            "sessions": [self._session_handle(row, caller=caller) for row in rows[:limit]],
            "next_offset": params.offset + limit if len(rows) > limit else None,
        }

    def _handle_history(self, params: SessionHistoryParams, caller: CallerContext, _subscribe: Any) -> dict[str, Any]:
        if not self._check_session_visible(caller, params.session_id) or not self._store.get_session(params.session_id):
            raise ContractValidationError(4004, "Session not_found", field_path="session_id")
        return read_history(self._store, params, visibility=caller.approvals.sessions)

    def _handle_session_mutate(
        self, params: SessionMutateParams | SessionDeleteParams, caller: CallerContext, _subscribe: Any
    ) -> dict[str, Any]:
        deleting = isinstance(params, SessionDeleteParams)
        self._require_owner(caller, "session.delete" if deleting else "session.mutate")
        sid = params.session_id
        row = self._store.get_session(sid) if self._check_session_visible(caller, sid) else None
        if row is None:
            raise ContractValidationError(4004, "Session not_found", field_path="session_id")
        check_fence(params, self._revision(row), max(self._coordinator.active_generation(sid), self._hub.current_generation(sid)))
        if deleting:
            queue = self._coordinator.queue_state(sid)
            return delete_idle_session(self._store, params, row, busy=bool(queue["active"] or queue["count"]))
        workspace = params.workspace
        if workspace is not None and workspace != row["workspace"]:
            if not caller.is_owner_local:
                raise ContractValidationError(4003, "Changing projects requires a local owner.", field_path="workspace")
            queue = self._coordinator.queue_state(params.session_id)
            if queue["active"] or queue["count"]:
                raise ContractValidationError(4009, "Wait for active and queued work before switching projects.", field_path="workspace")
            if workspace:
                workspace = self._bind_workspace(caller, workspace)
        if params.title is not None and (not params.title.strip() or len(params.title) > 200):
            raise ContractValidationError(4000, "invalid_params: choose a title of 1 to 200 characters.", field_path="title")
        if params.archived is True and sid == self._store.dispatch_id:
            from .dispatch import archive_home

            try:
                if hasattr(self._coordinator, "archive_home"):
                    created = self._coordinator.archive_home(sid)
                else:
                    queue = self._coordinator.queue_state(sid)
                    busy = bool(queue["active"] or queue["count"] or self._coordinator.active_generation(sid) > 0)
                    created = archive_home(self._store, sid, busy=busy)
            except ValueError as exc:
                message = "cannot archive a busy chat" if str(exc) == "busy" else "stale target"
                raise ContractValidationError(4009, message) from exc
            row = self._store.get_session(str(created["session_id"]))
            if row is None:
                raise ContractValidationError(4004, "Session not_found", field_path="session_id")
            handle = self._session_handle(row, caller=caller)
            fields = ("revision", "title", "model", "archived", "pinned", "unread", "workspace", "execution_state")
            self._hub.publish(str(created["session_id"]), "session.updated", {key: handle[key] for key in fields})
            return handle
        updated = self._store.update_session_preferences(
            sid, workspace=workspace, pinned=False if params.archived else params.pinned, unread=params.unread,
            model=_session_model(params.model) if params.model is not None else None,
            title=params.title.strip() if params.title is not None else None,
            archived=params.archived, expected_revision=self._revision(row),
        )
        if not updated:
            raise ContractValidationError(4009, "revision_conflict: refresh this conversation.")
        row = self._store.get_session(sid)
        if row is None:
            raise ContractValidationError(4004, "Session not_found", field_path="session_id")
        handle = self._session_handle(row, caller=caller)
        fields = ("revision", "title", "model", "archived", "pinned", "unread", "workspace", "execution_state")
        self._hub.publish(sid, "session.updated", {key: handle[key] for key in fields})
        return handle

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
        session = self._store.get_session(params.session_id)
        if session is None or not self._check_session_visible(caller, params.session_id):
            return self._refuse_submit(params, "session_not_found")
        metadata = session.get("metadata") or {}
        saved_model = metadata.get("model") or None
        raw_agent_id = (
            metadata.get("bot_id")
            if metadata.get("kind") == "agent_chat"
            else (
                metadata.get("agent_id")
                if metadata.get("kind") != "group"
                and str(metadata.get("agent_id") or "").strip().lower() not in ("", "jaeger", "default")
                else None
            )
        )
        agent_id = str(raw_agent_id).strip() if raw_agent_id else None
        if agent_id and not self._phone_specialist(caller, agent_id) and (
            not caller.is_owner_local or not self._agent_available or not self._agent_available(agent_id)
        ):
            return self._refuse_submit(params, "agent_unavailable")
        try:
            if session.get("workspace"):
                workbench_project(self._tool_workspace, session["workspace"])
            validated = validate_canonical_submission(
                prompt=params.prompt,
                attachments=params.attachments,
                images=params.images,
                model=params.model if params.model is not None else saved_model,
                offline_only=params.offline_only,
            )
        except ValueError as exc:
            return self._refuse_submit(params, str(exc))

        cursor_before_submit = self._hub.latest_seq(params.session_id)
        try:
            rid, _fut, replayed = self._coordinator.submit_with_receipt(
                params.session_id,
                validated.admission_prompt,
                request_id=params.input_id,
                multitask_strategy=params.multitask_strategy,
                owner_schedule_proposal_allowed=caller.is_owner_local,
                owner_authenticated=caller.is_owner,
                client_controls=validated.client_controls,
                agent_id=agent_id,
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
        is_active = bool(qstate.get("active"))
        queued = (rid in q_ids) and (is_active or q_ids.index(rid) > 0)
        queue_position = (q_ids.index(rid) + 1) if (is_active and rid in q_ids) else (q_ids.index(rid) if queued else 0)
        gen = max(self._coordinator.active_generation(params.session_id), self._hub.current_generation(params.session_id))
        return {
            "admitted": True,
            "session_id": params.session_id,
            "input_id": params.input_id,
            "request_id": rid,
            "execution_generation": gen,
            "queued": queued,
            "queue_position": queue_position,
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
        res = self._coordinator.cancel_active(params.session_id, reason="Stopped via canonical RPC", expected_generation=params.execution_generation)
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
        if params.execution_generation is not None and params.execution_generation != active_gen:
            return {
                "ok": False,
                "session_id": params.session_id,
                "execution_generation": active_gen,
                "detail": f"stale_generation: expected {active_gen}, got {params.execution_generation}",
            }
        target_gen = params.execution_generation if params.execution_generation is not None else active_gen
        res = self._coordinator.steer(params.session_id, params.text, existing_only=True, expected_generation=target_gen)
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
        if not caller.approvals.allowed:
            raise ContractValidationError(4003, "request.respond requires approval authority.")
        if params.prompt_id.startswith("clarify_"):
            return respond_to_clarification(self._store, self._coordinator, params, owner_local=caller.is_owner_local)
        existing = self._store.get_approval(params.prompt_id)
        if existing is None or str(existing.get("status") or "") != "pending":
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        is_schedule = str(existing.get("tool_name") or "") == "schedule-proposal"
        if not caller.approvals.accepts(existing):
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
        if self._approval_guard is not None:
            problem = self._approval_guard(existing, decision)
            if problem:
                return {"ok": False, "prompt_id": params.prompt_id, "status": problem}
        always = (not is_schedule) and decision in ("allow_always", "always")
        session_grant = (not is_schedule) and decision in ("allow_session", "session")
        note = str(params.payload.get("note") or ("approved_always" if always else ("approved_session" if session_grant else "")))
        row = self._store.resolve_approval(
            params.prompt_id,
            decision="approve" if (always or session_grant) else decision,
            note=note,
            allow_schedule_approval=caller.is_owner_local,
        )
        if row is None:
            return {"ok": False, "prompt_id": params.prompt_id, "status": "not_found"}
        approved = row.get("status") == "approved"
        notify_dec = (
            "allow_always" if (always and approved)
            else ("allow_session" if (session_grant and approved) else str(row.get("status") or decision))
        )
        if self._on_approval_resolved is not None:
            self._on_approval_resolved(params.prompt_id, notify_dec, approval_sid)
        self._hub.publish(
            approval_sid,
            "approval.resolved",
            {"approval_id": params.prompt_id, "decision": notify_dec, "execution_generation": expected_gen,
             "tool_name": existing["tool_name"]},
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
            "session.history": self._handle_history,
            "session.delete": self._handle_session_mutate,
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


class _PhoneWsContext:
    """Closure state shared by the phone RPC and canonical WS helpers."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


async def _resolve_phone_prompt_media_and_links(app: web.Application, params: dict[str, Any]) -> dict[str, Any]:
    """Resolve uploaded `attachment_id:` references and enrich public URLs in phone prompt.submit."""
    import base64
    from .link_context import enrich_prompt_with_links, extract_http_urls

    out = dict(params)
    images = list(out.get("images") or [])
    raw_atts = list(out.get("attachments") or [])
    pstate = app.get(PHONE_BRIDGE_STATE_KEY)
    ws_atts = (pstate.get_section("ws_attachments") or {}) if pstate is not None else {}
    kept_atts: list[dict[str, Any]] = []
    for att in raw_atts:
        if not isinstance(att, dict):
            continue
        raw_path = str(att.get("path") or "")
        if raw_path.startswith("attachment_id:"):
            att_id = raw_path.split(":", 1)[1].strip()
            rec = ws_atts.get(att_id)
            if isinstance(rec, dict) and rec.get("path"):
                fpath = Path(str(rec["path"]))
                if fpath.is_file():
                    raw_b = await asyncio.to_thread(fpath.read_bytes)
                    b64 = base64.b64encode(raw_b).decode("ascii")
                    mime = str(rec.get("mime_type") or att.get("mime_type") or "application/octet-stream")
                    if mime.lower().startswith("image/"):
                        images.append(f"data:{mime};base64,{b64}")
                    else:
                        kept_atts.append({"name": str(rec.get("name") or fpath.name), "mime_type": mime, "data_base64": b64})
            continue
        kept_atts.append(att)
    if images:
        out["images"] = images
    if kept_atts:
        out["attachments"] = kept_atts
    elif "attachments" in out:
        out.pop("attachments", None)
    prompt_str = str(out.get("prompt") or "")
    if prompt_str and extract_http_urls(prompt_str):
        out["prompt"] = await asyncio.to_thread(enrich_prompt_with_links, prompt_str)
    return out


def _session_effort_info(app: web.Application, session_id: str, active_model: str) -> dict[str, Any]:
    """Build Hermes-compatible reasoning/fast/approval fields for `session.resume` / `session.create`."""
    from jaeger_models import clamp_reasoning_effort, normalize_reasoning_effort

    state = app.get(PHONE_BRIDGE_STATE_KEY)
    rprov = app.get(PHONE_ROUTING_PROVIDER_KEY)
    em_get = app.get(PHONE_EXECUTION_MODE_GETTER_KEY)

    effort = None
    if state is not None and session_id:
        effort = (state.get_section("session_reasoning") or {}).get(session_id)
    if not effort and callable(rprov):
        try:
            snap = rprov() or {}
            routing = snap.get("routing") if isinstance(snap.get("routing"), dict) else snap
            if isinstance(routing, dict):
                effort = routing.get("reasoning_effort")
        except Exception:  # noqa: BLE001
            logger.debug("Could not read routing_effort in _session_effort_info", exc_info=True)
            effort = None
    if not effort and state is not None:
        effort = (state.get_section("config_overrides") or {}).get("reasoning_effort")
    norm_effort = normalize_reasoning_effort(effort, default="medium") or "medium"

    prov_slug, _, bare_model = str(active_model or "").partition(":")
    if not bare_model:
        prov_slug, bare_model = "", str(active_model or "")
    wire = "" if norm_effort == "none" else (clamp_reasoning_effort(norm_effort, provider=prov_slug, model=bare_model) or norm_effort)

    tier = None
    if state is not None and session_id:
        tier = (state.get_section("session_service_tier") or {}).get(session_id)
    if not tier and state is not None:
        tier = (state.get_section("config_overrides") or {}).get("service_tier")
    tier_val = str(tier or "").strip().lower()
    if tier_val == "normal":
        tier_val = ""
    is_fast = tier_val in ("fast", "priority", "ultrafast")

    approval_mode = None
    if callable(em_get):
        try:
            raw_exec = em_get()
            em = str(raw_exec.get("autonomy_mode") if isinstance(raw_exec, dict) else raw_exec or "").strip().lower()
            if em:
                approval_mode = "off" if em == "full_access" else ("manual" if em in ("ask_on_write", "supervised") else "smart")
        except Exception:  # noqa: BLE001
            logger.debug("Could not read execution mode in _session_effort_info", exc_info=True)
            approval_mode = None
    if not approval_mode and state is not None and session_id:
        approval_mode = (state.get_section("session_approval_mode") or {}).get(session_id)
    if not approval_mode and state is not None:
        approval_mode = (state.get_section("config_overrides") or {}).get("approval_mode")
    approval_val = str(approval_mode or "smart").strip().lower()
    return {
        "reasoning_effort": norm_effort,
        "reasoning_effort_wire": wire,
        "service_tier": tier_val,
        "fast": is_fast,
        "approval_mode": approval_val,
        "yolo": approval_val == "off",
    }


def _extract_group_send_text(params: Mapping[str, Any]) -> str:
    raw_payload = params.get("payload") if isinstance(params.get("payload"), Mapping) else {}
    return str(
        raw_payload.get("text")
        or raw_payload.get("content")
        or raw_payload.get("message")
        or params.get("text")
        or params.get("content")
        or params.get("message")
        or ""
    ).strip()


def _record_group_member_reply(
    state: Any,
    gid: str,
    reply_text: str,
    *,
    authority_gateway_id: str,
    member: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Append a Hermes-compatible `message.member` reply event into the group log & messages."""
    from .compat.hermes.phone_ws_rpc_groups_ops import _room_event
    from .compat.hermes.phone_ws_rpc_groups_relay import format_hermes_room

    text = str(reply_text or "").strip()
    if not text or state is None:
        return None
    groups = state.get_section("groups") or {}
    grp = groups.get(gid)
    if not isinstance(grp, dict):
        return None
    members = grp.get("members") or []
    chosen = dict(member) if isinstance(member, Mapping) else (dict(members[0]) if members and isinstance(members[0], Mapping) else {})
    profile = str(chosen.get("profile") or "default").strip() or "default"
    member_id = str(chosen.get("member_id") or profile).strip() or "jaeger"
    display_name = str(chosen.get("display_name") or ("Jaeger" if profile in ("default", "jaeger") else profile))
    now = time.time()
    next_seq = int(grp.get("latest_seq") or len(grp.get("messages") or [])) + 1
    msg = {
        "id": f"gmsg_{uuid.uuid4().hex[:8]}",
        "seq": next_seq,
        "sender": member_id,
        "text": text[:16384],
        "ts": now,
    }
    actor = {
        "kind": "member",
        "id": member_id,
        "profile": profile,
        "display_name": display_name,
    }
    ev = _room_event(
        gid,
        next_seq,
        "message.member",
        {"text": msg["text"], "message_id": msg["id"], "member_id": member_id, "profile": profile},
        actor=actor,
        authority_epoch=int(grp.get("authority_epoch") or 1),
    )
    updated = state.update_section(
        "groups",
        lambda s: {
            **s,
            gid: {
                **s[gid],
                "messages": [*(s[gid].get("messages") or [])[-199:], msg],
                "log": [*(s[gid].get("log") or [])[-499:], ev],
                "latest_seq": next_seq,
                "revision": int(s[gid].get("revision") or 1) + 1,
                "status": "idle",
                "updated_at": now,
            },
        },
    )
    return {
        "room_id": gid,
        "event": ev,
        "room": format_hermes_room(updated[gid], authority_gateway_id=authority_gateway_id),
    }


async def _relay_group_turn_reply(
    *,
    gid: str,
    group_sid: str,
    baseline_count: int,
    store: Any,
    state: Any,
    authority: Any,
    subscriptions: Any,
    authority_gateway_id: str,
    timeout_s: float = 120.0,
) -> None:
    """Wait for the assistant reply on `sess_group_<gid>`, persist `message.member`, and push `groups.changed`."""
    deadline = time.monotonic() + timeout_s
    reply_text = ""
    while time.monotonic() < deadline:
        try:
            rows = await asyncio.to_thread(store.list_messages, group_sid)
        except Exception:
            logger.debug("Stopped polling group session %s", group_sid, exc_info=True)
            break
        if isinstance(rows, list) and len(rows) > baseline_count:
            for row in reversed(rows[baseline_count:]):
                if isinstance(row, Mapping) and str(row.get("role") or "").lower() == "assistant":
                    candidate = str(row.get("content") or "").strip()
                    if candidate:
                        reply_text = candidate
                        break
            if reply_text:
                break
        await asyncio.sleep(0.25)
    if not reply_text:
        return
    recorded = _record_group_member_reply(state, gid, reply_text, authority_gateway_id=authority_gateway_id)
    if recorded is None or subscriptions is None:
        return
    try:
        await subscriptions.send({
            "jsonrpc": "2.0",
            "method": "event",
            "params": {
                "event": "groups.changed",
                "type": "groups.changed",
                "authority_epoch": getattr(authority, "authority_epoch", 1),
                "timestamp_ms": _now_ms(),
                "payload": {
                    "room_ids": [gid],
                    "room_id": gid,
                    "action": "message.member",
                    "event": recorded["event"],
                    "room": recorded["room"],
                },
            },
        })
    except Exception:
        logger.debug("Could not push groups.changed after member reply for %s", gid, exc_info=True)


_GROUP_RELAY_TASKS: set[asyncio.Task[Any]] = set()


def _dispatch_group_send_turn(
    ext: Mapping[str, Any],
    params: Mapping[str, Any],
    *,
    store: Any,
    authority: Any,
    caller: Any,
    pending: list[tuple[str, int]],
    state: Any = None,
    subscriptions: Any = None,
    authority_gateway_id: str = "jaeger-local",
) -> None:
    """Dispatch a `groups.send` message into its dedicated sanitized `sess_group_*` session and relay its reply."""
    if ext.get("replayed") or params.get("no_reply") or store is None:
        return
    gid = str(ext.get("room_id") or ext.get("group_id") or "").strip()
    user_text = _extract_group_send_text(params)
    if not gid or not user_text:
        return
    safe_gid = "".join(c if (c.isalnum() or c in "-_") else "_" for c in gid).strip("_") or "default"
    grp = ((state.get_section("groups") or {}).get(gid) if state is not None else None)
    linked_sid = str(grp.get("session_id") or "").strip() if isinstance(grp, Mapping) else ""
    group_sid = linked_sid if (linked_sid and not linked_sid.startswith("group:")) else f"sess_group_{safe_gid}"
    idem = str(params.get("idempotency_key") or params.get("event_id") or "").strip()
    input_id = f"grp_{safe_gid}_{idem[:32]}" if idem else f"grp_{uuid.uuid4().hex[:10]}"
    try:
        member_ids = [
            str(m.get("member_id") or m.get("profile") or "").strip()
            for m in ((grp.get("members") or ()) if isinstance(grp, Mapping) else ())
            if isinstance(m, Mapping) and str(m.get("member_id") or m.get("profile") or "").strip()
        ] or ["jaeger"]
        if hasattr(store, "get_session") and hasattr(store, "create_session") and store.get_session(group_sid) is None:
            store.create_session(
                title=str((grp.get("title") or grp.get("name") or f"Group · {gid}") if isinstance(grp, Mapping) else f"Group · {gid}"),
                session_id=group_sid,
                metadata={"kind": "group", "group_id": gid, "agent_ids": member_ids},
            )
        baseline_count = len(store.list_messages(group_sid) or []) if hasattr(store, "list_messages") else 0
        prompt_prefix = ""
        if isinstance(grp, Mapping):
            ctx = grp.get("context") if isinstance(grp.get("context"), Mapping) else {}
            purpose = str(ctx.get("purpose") or "").strip()
            notes = str(ctx.get("notes") or "").strip()
            if purpose or notes:
                bits = [b for b in (f"Purpose: {purpose}" if purpose else "", f"Notes: {notes}" if notes else "") if b]
                prompt_prefix = f"[Group {gid} | {' ; '.join(bits)}] "
        sub = authority.dispatch(
            "prompt.submit",
            {
                "input_id": input_id,
                "session_id": group_sid,
                "prompt": f"{prompt_prefix}{user_text}",
            },
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
        if isinstance(sub, Mapping) and sub.get("admitted") is False:
            logging.getLogger(__name__).warning(
                "groups.send prompt.submit refused for %s: %s",
                gid,
                sub.get("refusal_reason"),
            )
            return
        if state is not None and hasattr(store, "list_messages"):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                relay_task = loop.create_task(
                    _relay_group_turn_reply(
                        gid=gid,
                        group_sid=group_sid,
                        baseline_count=baseline_count,
                        store=store,
                        state=state,
                        authority=authority,
                        subscriptions=subscriptions,
                        authority_gateway_id=authority_gateway_id,
                    )
                )
                _GROUP_RELAY_TASKS.add(relay_task)
                relay_task.add_done_callback(_GROUP_RELAY_TASKS.discard)
    except Exception:
        logging.getLogger(__name__).warning("Could not dispatch group turn for %s", gid, exc_info=True)


async def _phone_model_options(listener, directory, caller, profile, params, phone_model, method, *, app=None):
    has_specialist = "phone:specialist" in caller.scopes
    inv = None
    if has_specialist and hasattr(listener, "model_inventory"):
        inv = await listener.model_inventory()
    elif caller.is_owner and app is not None:
        mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
        if callable(mprov):
            inv = await asyncio.to_thread(mprov)
    if not isinstance(inv, dict) or not inv.get("models"):
        if not has_specialist:
            return model_options(phone_model())
        inv = inv if isinstance(inv, dict) else {}
    from .compat.hermes.phone_catalog import picker
    selected = phone_model()
    if params.get("session_id"):
        row = directory.require_session(caller, params["session_id"], profile)
        selected = (row.get("metadata") or {}).get("model") or selected
    if not selected or str(selected).strip().lower() == "default":
        selected = str(inv.get("active") or inv.get("selected_model") or "")
    include_unconfigured = bool(params.get("include_unconfigured"))
    picked = picker(inv, selected, include_unconfigured=include_unconfigured)
    if method == "models.list":
        from .compat.hermes.phone_catalog import listed_models
        return {**picked, "active": inv.get("active") or selected, "models": listed_models(inv)}
    return picked


def _phone_clarify_rpc(method, params, app, store, authority, caller, pending):
    if method == "clarify.lock":
        sid = str(params.get("session_id") or "")
        rid = str(params.get("request_id") or params.get("clarify_id") or "default")
        if not sid:
            raise ContractValidationError(4000, "session_id is required", field_path="session_id")
        locks = app.setdefault("_phone_clarify_locks", {})
        key = f"{sid}:{rid}"
        owner = str(getattr(caller, "actor_id", "") or "phone")
        existing = locks.get(key)
        if existing and existing != owner:
            raise ContractValidationError(4009, f"Clarify lock already held by {existing}")
        if params.get("unlock") is True:
            locks.pop(key, None)
            return {"ok": True, "locked": False, "session_id": sid, "request_id": rid}
        locks[key] = owner
        return {"ok": True, "locked": True, "session_id": sid, "request_id": rid, "owner": owner}
    sid = str(params.get("session_id") or "")
    rid = str(params.get("prompt_id") or params.get("request_id") or params.get("clarify_id") or "")
    (app.get("_phone_clarify_locks") or {}).pop(f"{sid}:{rid or 'default'}", None)
    row = store.clarifications.get(rid) if (store is not None and rid) else None
    if not sid and row is not None:
        sid = str(row.get("session_id") or "")
    raw_gen = params.get("execution_generation")
    gen = int(raw_gen) if isinstance(raw_gen, int) and raw_gen > 0 else int((row or {}).get("generation") or 1)
    raw_payload = params.get("payload")
    if isinstance(raw_payload, dict):
        resp_payload = dict(raw_payload)
    else:
        sel = params.get("selected_ids")
        selected_ids = [str(x) for x in sel if str(x).strip()] if isinstance(sel, (list, tuple)) else []
        text_ans = params.get("freeform_text")
        if text_ans is None:
            text_ans = params.get("response") if "response" in params else params.get("answer", "")
        if isinstance(text_ans, dict):
            selected_ids = [str(x) for x in (text_ans.get("selected_ids") or selected_ids) if str(x).strip()]
            text_ans = text_ans.get("freeform_text") or text_ans.get("text") or ""
        resp_payload = {"selected_ids": selected_ids, "freeform_text": str(text_ans or "")}
    return authority.dispatch(
        "request.respond",
        {"prompt_id": rid, "session_id": sid, "execution_generation": max(1, gen), "payload": resp_payload},
        lambda s, c: pending.append((s, c)),
        caller=caller,
    )


async def _phone_rpc(ctx, listener, device_id, method, params, caller, subscriptions, pending, profile):
    directory = ctx.directory
    authority = ctx.authority
    phone_model = ctx.phone_model
    phone_message_count = ctx.phone_message_count
    app = ctx.app
    specialist_methods = ctx.specialist_methods
    store = ctx.store
    if method == "session.list":
        listing = directory.listing(caller, profile, params)
        return phone_result(method, listing, hermes_wire=subscriptions.hermes_wire)
    if method == "client.capabilities":
        subscriptions.hermes_wire = True
        subscriptions.jaeger_extensions = params.get("jaeger_extensions") is True
    elif method == "client.hello" and not subscriptions.hermes_wire and "capabilities" not in (params if isinstance(params, dict) else {}):
        subscriptions.hermes_wire = False
    if method == "session.activate":
        act = authority.dispatch(
            "session.resume",
            dict(session_id=params.get("session_id"), include_messages=False, subscribe=True),
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
        act_model = (act.get("handle") or {}).get("model") or phone_model()
        resp = phone_result(
            "session.resume",
            act,
            model=phone_model(),
            hermes_wire=subscriptions.hermes_wire,
            effort_info=_session_effort_info(app, str((act.get("handle") or {}).get("session_id") or ""), act_model),
        )
        resp["info"]["profile"] = profile
        return resp
    if method == "approval.respond":
        return authority.dispatch("request.respond", params, lambda s, c: pending.append((s, c)), caller=caller)
    if method == "prompt.replace_queued":
        return authority.dispatch(
            "prompt.queue_replace",
            {
                "session_id": params.get("session_id"),
                "input_id": params.get("input_id") or params.get("queue_id") or "",
                "text": params.get("text") if "text" in params else params.get("prompt", ""),
            },
            lambda s, c: pending.append((s, c)),
            caller=caller,
        )
    if method in ("clarify.lock", "clarify.respond"):
        return _phone_clarify_rpc(method, params, app, store, authority, caller, pending)
    if method == "session.close":
        # The phone releases only its own subscription. A Mac can still be following the turn.
        return await subscriptions.detach(params.get("session_id"))
    if method in CHAT_READS:
        model = phone_model()
        if params.get("session_id") is not None or method not in {"commands.catalog", "config.get"}:
            snapshot = authority.dispatch("session.resume", dict(session_id=params.get("session_id"),
                                          include_messages=False, subscribe=False), lambda *_: None, caller=caller)
            model = snapshot["handle"].get("model") or model
        if method == "config.get" and params.get("key") == "provider" and "phone:specialist" in caller.scopes:
            from .compat.hermes.phone_catalog import picker, provider_config
            return provider_config(picker(await listener.model_inventory(), model))
        return chat_read(
            method,
            params,
            model,
            state=app.get(PHONE_BRIDGE_STATE_KEY),
            store=store,
            workspace_root=app.get(PHONE_WORKSPACE_ROOT_KEY),
            routing_provider=app.get(PHONE_ROUTING_PROVIDER_KEY),
            execution_mode_getter=app.get(PHONE_EXECUTION_MODE_GETTER_KEY),
        )
    if method in ("session.title", "session.archive"):
        from .compat.hermes.phone_mutations import mutate
        return mutate(directory, caller, method, params, profile)
    if method == "config.set":
        from .compat.hermes.phone_switch import switch_local
        res = switch_local(
            directory,
            caller,
            profile,
            params,
            await listener.model_inventory(),
            state=app.get(PHONE_BRIDGE_STATE_KEY),
            routing_provider=app.get(PHONE_ROUTING_PROVIDER_KEY),
            routing_updater=app.get(PHONE_ROUTING_UPDATER_KEY),
            model_selector=app.get(PHONE_MODEL_SELECTOR_KEY),
            execution_mode_getter=app.get(PHONE_EXECUTION_MODE_GETTER_KEY),
            execution_mode_setter=app.get(PHONE_EXECUTION_MODE_SETTER_KEY),
        )
        if isinstance(res, dict) and res.get("autonomy_mode"):
            from .routes_nexus_v1 import sync_approval_mode_from_autonomy

            sdir = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
            sync_approval_mode_from_autonomy(app, sdir, str(res["autonomy_mode"]))
        push = post_rpc_push_event(method, res, params if isinstance(params, dict) else {})
        if push is not None:
            ev_name, ev_payload = push
            await subscriptions.send({
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "event": ev_name,
                    "type": ev_name,
                    "authority_epoch": authority.authority_epoch,
                    "timestamp_ms": _now_ms(),
                    "payload": ev_payload,
                },
            })
        return res
    if method in ("model.options", "models.list"):
        return await _phone_model_options(listener, directory, caller, profile, params, phone_model, method, app=app)
    if method == "session.active_list":
        listing = directory.listing(caller, profile, {"limit": 100, "include_hidden": True})
        return active_sessions(listing["sessions"], params.get("current_session_id"),
                               subscriptions.attached(), phone_model())
    if method == "profiles.list":
        include = params.get("include_sessions", True) not in (False, "false", "0")
        return await listener.profile_listing(device_id, include_sessions=include)
    if method in EXTENDED_PHONE_WS_METHODS:
        _pstate = app.get(PHONE_BRIDGE_STATE_KEY) or PhoneBridgeState()
        _ws_root = app.get(PHONE_WORKSPACE_ROOT_KEY) or Path.cwd()
        _tprov = app.get(PHONE_TOOLS_PROVIDER_KEY)
        _mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
        ext = dispatch_extended_phone_ws_rpc(
            method,
            params,
            store=store,
            authority=authority,
            caller=caller,
            state=_pstate,
            workspace_root=_ws_root,
            tools_provider=_tprov if callable(_tprov) else None,
            models_provider=_mprov if callable(_mprov) else None,
            install_id=str(app.get(PHONE_INSTALL_ID_KEY) or getattr(listener, "install_id", "") or ""),
            runtime=app.get(PHONE_RUNTIME_KEY),
            subscribe=lambda s, c: pending.append((s, c)),
        )
        if ext is not None:
            if method == "groups.send" and isinstance(params, Mapping):
                _dispatch_group_send_turn(
                    ext,
                    params,
                    store=store,
                    authority=authority,
                    caller=caller,
                    pending=pending,
                    state=_pstate,
                    subscriptions=subscriptions,
                    authority_gateway_id=str(app.get(PHONE_INSTALL_ID_KEY) or getattr(listener, "install_id", "") or "jaeger-local"),
                )
            push = post_rpc_push_event(method, ext, params if isinstance(params, dict) else {})
            if push is not None:
                ev_name, ev_payload = push
                await subscriptions.send({
                    "jsonrpc": "2.0",
                    "method": "event",
                    "params": {
                        "event": ev_name,
                        "type": ev_name,
                        "authority_epoch": authority.authority_epoch,
                        "timestamp_ms": _now_ms(),
                        "payload": ev_payload,
                    },
                })
            return ext
    result = phone_probe(method)
    if result is not None:
        return result
    if method in ("prompt.stop", "prompt.steer") and isinstance(params, Mapping) and not params.get("execution_generation"):
        from .compat.hermes.phone_prompt_truncation import dispatch_phone_prompt_control

        return dispatch_phone_prompt_control(authority, caller, method, params, pending)
    trunc_fields: dict[str, Any] = {}
    if method == "prompt.submit" and isinstance(params, dict):
        params = dict(params)
        trunc_spec = params.pop("_phone_truncation", None)
        if isinstance(trunc_spec, Mapping):
            from .compat.hermes.phone_prompt_truncation import apply_phone_prompt_truncation

            trunc_fields = await asyncio.to_thread(
                apply_phone_prompt_truncation,
                store,
                authority._coordinator,  # noqa: SLF001
                str(params.get("session_id") or ""),
                trunc_spec,
            )
        params = await _resolve_phone_prompt_media_and_links(app, params)
    result = authority.dispatch(method, params, lambda s, c: pending.append((s, c)), caller=caller)
    if method == "runtime.describe":
        allowed = PHONE_METHODS | specialist_methods if "phone:specialist" in caller.scopes else PHONE_METHODS
        sorted_allowed = sorted(allowed)
        return {
            **result,
            "profile_id": profile,
            "capabilities": sorted_allowed,
            "session_create": {
                "sources": ["web", "phone", "cli"],
                "parameters": ["title", "cwd", "model", "profile"],
            },
            "methods": sorted_allowed,
        }
    if method == "session.resume" and params.get("include_messages") is False:
        # A deferred resume still needs the visible count for its transcript.
        handle = result["handle"]
        handle["message_count"] = phone_message_count(caller, handle["session_id"])
        result["messages_omitted"] = True
    model = phone_model() if method in ("session.create", "session.resume") else ""
    effort_info = None
    if method in ("session.create", "session.resume"):
        handle = result.get("handle") or {}
        effort_info = _session_effort_info(
            app,
            str(handle.get("session_id") or ""),
            str(handle.get("model") or model),
        )
    response = phone_result(method, result, model=model, hermes_wire=subscriptions.hermes_wire, effort_info=effort_info)
    if trunc_fields and isinstance(response, dict):
        response = {**response, **trunc_fields}
    if method in ("session.create", "session.resume"):
        response["info"]["profile"] = profile
    return response


async def _canonical_ws(ctx, request: web.Request) -> web.WebSocketResponse:
    hub = ctx.hub
    authority = ctx.authority
    phone_rpc = ctx.phone_rpc
    directory = ctx.directory
    store = ctx.store
    app = ctx.app
    specialist_methods = ctx.specialist_methods
    phone = request.get(PHONE)
    # aiohttp's 4 MiB default closes the socket before a 6 MiB JPEG (about 8 MiB once base64-encoded)
    # can be admitted. WebKit also drops large sends when permessage-deflate is negotiated.
    ws = web.WebSocketResponse(
        heartbeat=20.0,
        protocols=("hermes-gateway-v1",) if phone else (),
        max_msg_size=12 * 1024 * 1024,
        compress=False,
    )
    await ws.prepare(request)
    caller = _caller_from_request(request)
    if phone and getattr(phone[0], "specialist_access", False):
        caller = CallerContext(caller.actor, caller.scopes | {"phone:specialist"}, caller.is_owner, False)
    subscriber = PhoneSubscriptions if phone else SocketSubscriptions
    subscriptions = subscriber(ws, hub, caller=caller, authority_epoch=authority.authority_epoch)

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
    await subscriptions.send(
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

    guard = asyncio.create_task(phone[0].guard(ws, phone[1])) if phone else None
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
                raw_id = frame.get("id")
                # Native clients correlate numeric request IDs, including zero, by type.
                req_id = raw_id if phone and type(raw_id) in (int, float) else str(raw_id or "")
                method = str(frame.get("method") or "")
                params = frame.get("params") if frame.get("params") is not None else {}
                pending_subs: list[tuple[str, int]] = []
                if phone:
                    extended = method in specialist_methods and "phone:specialist" in caller.scopes
                    if method not in PHONE_METHODS and not extended:
                        raise ContractValidationError(4003, "Not available on the paired phone.")
                    try:
                        device_id = await phone[0].authenticated(phone[1])
                    except web.HTTPUnauthorized:
                        await ws.close(code=1008)
                        break
                    bound = request.query.get("profile")
                    if "phone:specialist" not in caller.scopes:
                        if bound not in (None, "", "default"):
                            raise ContractValidationError(4004, "Profile unavailable")
                        bound = "default"
                    if bound and isinstance(params, dict):
                        if params.get("profile") not in (None, "", bound):
                            raise ContractValidationError(4004, "Profile mismatch")
                        params = {**params, "profile": bound}
                    initial_model = None
                    if (method == "session.create" and isinstance(params, dict)
                            and params.get("model") is not None and caller.is_owner
                            and "phone:specialist" in caller.scopes):
                        from .compat.hermes.phone_catalog import parse_choice
                        try:
                            initial_model = parse_choice(await phone[0].model_inventory(), {
                                "value": params["model"], "provider": params.get("provider")})
                        except ValueError as exc:
                            raise ContractValidationError(4003, "Choose an available local model and provider.") from exc
                        params = {k: v for k, v in params.items() if k not in ("model", "provider")}
                    profile, params = prepare(directory, caller, method, params, device_id)
                    if initial_model:
                        params["model"] = initial_model
                    if profile != "default" and "phone:specialist" not in caller.scopes:
                        raise ContractValidationError(4003, "Profile unavailable on this pairing")
                    result = await phone_rpc(phone[0], device_id, method, params, caller, subscriptions, pending_subs, profile)
                    if subscriptions.hermes_wire and not subscriptions.jaeger_extensions:
                        result = strict_hermes_result(method, result)
                    if method in ("profiles.list", "session.list", "session.create", "session.resume", "session.active_list", "command.dispatch", "slash.exec"):
                        cnt = len(result.get("sessions") or result.get("profiles") or []) if isinstance(result, dict) else 0
                        logger.warning("[phone-ws] ok method=%s profile=%s pkeys=%s count=%d",
                                       method, profile, sorted(params.keys()) if isinstance(params, dict) else [], cnt)
                else:
                    if method in EXTENDED_PHONE_WS_METHODS:
                        _pstate = app.get(PHONE_BRIDGE_STATE_KEY) or PhoneBridgeState()
                        _ws_root = app.get(PHONE_WORKSPACE_ROOT_KEY) or Path.cwd()
                        _tprov = app.get(PHONE_TOOLS_PROVIDER_KEY)
                        _mprov = app.get(PHONE_MODELS_PROVIDER_KEY)
                        result = dispatch_extended_phone_ws_rpc(
                            method,
                            params,
                            store=store,
                            authority=authority,
                            caller=caller,
                            state=_pstate,
                            workspace_root=_ws_root,
                            tools_provider=_tprov if callable(_tprov) else None,
                            models_provider=_mprov if callable(_mprov) else None,
                            install_id=str(app.get(PHONE_INSTALL_ID_KEY) or ""),
                            runtime=app.get(PHONE_RUNTIME_KEY),
                            subscribe=lambda s, c, _ps=pending_subs: _ps.append((s, c)),
                        )
                        if method == "groups.send" and isinstance(result, Mapping) and isinstance(params, Mapping):
                            _dispatch_group_send_turn(
                                result,
                                params,
                                store=store,
                                authority=authority,
                                caller=caller,
                                pending=pending_subs,
                                state=_pstate,
                                subscriptions=subscriptions,
                                authority_gateway_id=str(app.get(PHONE_INSTALL_ID_KEY) or "jaeger-local"),
                            )
                    else:
                        result = authority.dispatch(method, params, lambda s, c, _ps=pending_subs: _ps.append((s, c)), caller=caller)
                await subscriptions.send({"jsonrpc": "2.0", "id": req_id, "result": result})
                for sub_sid, sub_cursor in pending_subs:
                    subscriptions.subscribe(sub_sid, sub_cursor)
            except ConnectionResetError:
                # A phone can leave Direct mode while a reply is in flight.
                # Sending a second RPC error on the closing socket also fails.
                break
            except json.JSONDecodeError as exc:
                await subscriptions.send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32700, "message": f"Invalid JSON: {exc.msg}"},
                    }
                )
            except ContractValidationError as exc:
                if phone:
                    logger.warning("[phone-ws] err method=%s code=%s msg=%s pkeys=%s",
                                   method, exc.code, str(exc), sorted(params.keys()) if isinstance(params, dict) else [])
                err_obj: dict[str, Any] = {"code": exc.code, "message": str(exc)}
                if exc.field_path:
                    err_obj["field_path"] = exc.field_path
                await subscriptions.send({"jsonrpc": "2.0", "id": req_id, "error": err_obj})
            except Exception as exc:
                logger.exception("Unhandled canonical WS RPC error for id=%s", req_id)
                await subscriptions.send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32603, "message": f"Internal error: {type(exc).__name__}"},
                    }
                )
    finally:
        if guard:
            guard.cancel()
            await asyncio.gather(guard, return_exceptions=True)
        await subscriptions.close()
    return ws


def register_canonical_ws_routes(
    app: web.Application,
    *,
    store: GatewayStore,
    coordinator: RunCoordinator,
    hub: SessionEventHub,
    runtime_info: Callable[[], Mapping[str, Any]] | None = None,
    approval_guard: Callable[[Mapping[str, Any], str], str | None] | None = None,
    on_approval_resolved: Callable[[str, str, str], None] | None = None,
    subsystem_supervisor: Any = None,
    extensions_provider: Callable[[], list[dict]] | None = None,
    agent_available: Callable[[str], bool] | None = None,
    tool_workspace: ToolWorkspace | None = None,
    routing_provider: Callable[[], Mapping[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None,
    model_selector: Callable[[str], Any] | None = None,
    execution_mode_getter: Callable[[], Any] | None = None,
    execution_mode_setter: Callable[..., Any] | None = None,
) -> CanonicalRpcAuthority:
    """Mount `/v1/rpc/ws` canonical JSON-RPC WebSocket transport onto ``app``."""
    if routing_provider is not None:
        app[PHONE_ROUTING_PROVIDER_KEY] = routing_provider
    if routing_updater is not None:
        app[PHONE_ROUTING_UPDATER_KEY] = routing_updater
    if model_selector is not None:
        app[PHONE_MODEL_SELECTOR_KEY] = model_selector
    if execution_mode_getter is not None:
        app[PHONE_EXECUTION_MODE_GETTER_KEY] = execution_mode_getter
    if execution_mode_setter is not None:
        app[PHONE_EXECUTION_MODE_SETTER_KEY] = execution_mode_setter
    authority = CanonicalRpcAuthority(
        store=store,
        coordinator=coordinator,
        hub=hub,
        runtime_info=runtime_info,
        approval_guard=approval_guard,
        on_approval_resolved=on_approval_resolved,
        subsystem_supervisor=subsystem_supervisor,
        extensions_provider=extensions_provider,
        agent_available=agent_available,
        tool_workspace=tool_workspace,
    )

    def phone_model():
        info = runtime_info() if callable(runtime_info) else {}
        return str(info.get("model") or info.get("default_model") or "")

    directory = PhoneDirectory(store, authority, lambda: model_options(phone_model()))

    def phone_message_count(caller, session_id):
        page = authority.dispatch("session.history", {"session_id": session_id, "limit": 1},
                                  lambda _s, _c: None, caller=caller)
        return page["total"]

    specialist_methods = frozenset({"session.title", "session.archive", "config.set"})

    ctx = _PhoneWsContext(
        app=app, authority=authority, directory=directory, store=store, hub=hub,
        phone_model=phone_model, phone_message_count=phone_message_count,
        specialist_methods=specialist_methods,
    )
    async def phone_rpc(listener, device_id, method, params, caller, subscriptions, pending, profile):
        return await _phone_rpc(ctx, listener, device_id, method, params, caller, subscriptions, pending, profile)

    ctx.phone_rpc = phone_rpc

    async def canonical_ws(request: web.Request) -> web.WebSocketResponse:
        return await _canonical_ws(ctx, request)

    def phone_sessions(device_id: str, method: str, params: dict):
        caller = CallerContext("owner:phone:" + device_id, frozenset({"chat", "phone:approve"}), True, False)
        if method == "phone.home":
            profile = directory.select(params)
            hid = home_id(profile, store)
            info = model_options(phone_model())
            home = dict(model=info["model"], provider=info["provider"], chat=None)
            if profile == "default":
                # Same as the pre-profile behavior: the default home is the stable main chat,
                # created on first lookup so profiles report canonical_session.
                store.main_chat_session()
            row = store.get_session(hid)
            if row and authority._check_session_visible(caller, hid) and session_profile(row) == profile:
                directory.require_session(caller, hid, profile)
                handle = authority._session_handle(row, caller=caller)
                if not handle["archived"]:
                    home["chat"] = dict(handle, message_count=phone_message_count(caller, hid))
            return home
        if method not in ("session.list", "session.history", "session.resume"):
            raise ContractValidationError(4003, "Only chat history is available.")
        profile, params = prepare(directory, caller, method, params, device_id)
        if method == "session.list":
            return directory.listing(caller, profile, params)
        result = authority.dispatch(method, params, lambda _sid, _cursor: None, caller=caller)
        return {**result, "profile": profile}

    phone_sessions.directory = directory
    app[PHONE_SESSIONS] = phone_sessions
    app[CHAT_WS] = canonical_ws
    app.router.add_get(CANONICAL_WS_PATH, canonical_ws)
    return authority


__all__ = ["CallerContext", "CanonicalRpcAuthority", "register_canonical_ws_routes"]
