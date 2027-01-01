"""OpenCode single-fiber RunCoordinator with doorbell wake and zombie-fenced event publishing."""
from __future__ import annotations
import inspect
import sqlite3
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future
from contextvars import ContextVar
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable, Mapping
if TYPE_CHECKING:
    from .idle_restart import IdleRestartController
from jaeger_authority import redact_text
from jaeger_loop.primitives import MailPriority, TurnMailbox
from .event_journal_repo import unknown_tool_outcome
from .queued_run import QueuedRun as _QueuedRun
from .store import GatewayStore
from .stream import SessionEventHub, StaleWriterError
from .visuals import extract_reply_visuals, merge_reply_media
import logging
logger = logging.getLogger(__name__)
RunExecutor = Callable[[str, str, int, SessionEventHub, list[str]], Mapping[str, Any]]
OWNER_SCHEDULE_PROPOSAL_ALLOWED: ContextVar[bool] = ContextVar("owner_schedule_proposal_allowed", default=False)
ACTIVE_RUN_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("active_run_context", default=None)
class SubmissionMaterializationError(RuntimeError):
    """Raised when materializing a newly admitted submission fails (or replays that recorded failure)."""
    def __init__(self, message: str, *, replayed: bool = False) -> None:
        super().__init__(message)
        self.replayed = bool(replayed)

class RunCoordinator:
    """Single-fiber per-session run scheduler with doorbell wake and generation-fenced publishing."""

    def __init__(self, *, store: GatewayStore,
        hub: SessionEventHub,
        executor: RunExecutor,
        worker_count: Callable[[], int] | None = None,
        idle_restart: IdleRestartController | None = None,
        on_stop: Callable[[str, str], None] | None = None,
    ) -> None:
        self._store = store
        self._hub = hub
        if isinstance(store, GatewayStore):
            store.bind_generation_hub(hub)
        self._executor = executor
        self._worker_count = worker_count
        self._on_stop = on_stop
        self._idle_restart = idle_restart
        # Image-aware executors accept the run's images as a 5th positional arg; older ones take 4.
        try:
            self._executor_takes_images = len(inspect.signature(executor).parameters) >= 5
        except (TypeError, ValueError):
            self._executor_takes_images = True
        self._lock = threading.Lock()
        self._doorbell = threading.Condition(self._lock)
        self._queues: dict[str, deque[_QueuedRun]] = {}
        self._live_requests: dict[str, Future[Mapping[str, Any]]] = {}
        self._active_sessions: set[str] = set()
        self._active_requests: dict[str, str] = {}
        self._stop_requests: set[str] = set()
        self._active_generations: dict[str, int] = {}
        self._mailboxes: dict[str, TurnMailbox] = {}
        self._closed = False
        self.recovered_interrupted_runs = self._store.recover_interrupted_runs() or []
        self._fiber = threading.Thread(target=self._loop, name="jaeger-run-coordinator", daemon=True)
        self._fiber.start()

    def activity_counts(self) -> dict[str, int]:
        """Public counts only. Never take the worker lock under the coordinator lock."""
        workers = self._worker_count() if self._worker_count else 0
        with self._doorbell:
            return {"running": len(self._active_sessions) + workers, "running_workers": workers,
                    "queued": sum(map(len, self._queues.values()))}

    def active_runs(self) -> list[dict[str, Any]]:
        """Read-only active runs: session_id, request_id, generation for each active session."""
        with self._doorbell:
            return [
                {
                    "session_id": sid,
                    "request_id": self._active_requests.get(sid, ""),
                    "generation": int(self._active_generations.get(sid, 0)),
                }
                for sid in sorted(self._active_sessions)
            ]

    def active_generation(self, session_id: str) -> int:
        """Return the active execution generation for ``session_id`` (0 when idle)."""
        with self._doorbell:
            if session_id not in self._active_sessions:
                return 0
            return int(self._active_generations.get(session_id, 0))

    def replace_queued(self, session_id: str, request_id: str, new_prompt: str | None) -> bool:
        """Edit a pending queued prompt in place, or cancel it when ``new_prompt`` is None."""
        if new_prompt is None:
            return self.cancel_queued(session_id, request_id)
        cleaned = new_prompt.strip()
        if not cleaned:
            return False
        replaced = False
        with self._doorbell:
            pending = self._queues.get(session_id)
            if pending:
                updated: deque[_QueuedRun] = deque()
                while pending:
                    item = pending.popleft()
                    if not replaced and item.request_id == request_id:
                        updated.append(replace(item, prompt=cleaned))
                        replaced = True
                    else:
                        updated.append(item)
                self._queues[session_id] = updated
        if replaced:
            self._publish_queue_state(session_id)
        return replaced

    def get_active_mailbox(self, session_id: str) -> TurnMailbox | None:
        """Return the live TurnMailbox for an active session run (or None if idle)."""
        with self._doorbell:
            return self._mailboxes.get(session_id)

    def _queue_snapshot_locked(self, session_id: str) -> list[dict[str, Any]]:
        pending = self._queues.get(session_id)
        if not pending:
            return []
        return [{"request_id": i.request_id, "prompt": i.prompt, "enqueued_at": i.enqueued_at} for i in pending]

    def queue_state(self, session_id: str) -> dict[str, Any]:
        """Return active run ID and ordered queued prompts for ``session_id``."""
        with self._doorbell:
            active_rid = self._active_requests.get(session_id)
            queue = self._queue_snapshot_locked(session_id)
            return {"session_id": session_id, "active": session_id in self._active_sessions,
                    "active_request_id": active_rid, "queue": queue, "count": len(queue)}

    def _publish_queue_state(self, session_id: str) -> None:
        snap = self.queue_state(session_id)
        with self._doorbell:
            gen = self._active_generations.get(session_id, 0)
        try:
            self._hub.publish(session_id, "queue.updated", snap, generation=gen)
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)

    def steer(self, session_id: str, prompt: str, *, existing_only: bool = False, expected_generation: int | None = None) -> dict[str, Any]:
        """Inject a live STEER message into the running turn's TurnMailbox.

        If no run is currently active for ``session_id``, seamlessly submits a
        normal turn so the message is never lost.
        """
        cleaned = (prompt or "").strip()
        if not cleaned:
            raise ValueError("prompt is required")
        with self._doorbell:
            mailbox = self._mailboxes.get(session_id)
            active_rid = self._active_requests.get(session_id)
            active_gen = self._active_generations.get(session_id, 0)
            if expected_generation is not None and (active_gen != expected_generation or mailbox is None):
                return {"ok": False, "steered": False, "mode": "stale_generation", "session_id": session_id}
            is_active = session_id in self._active_sessions and mailbox is not None
            if is_active and mailbox is not None:
                if existing_only:
                    receipt = uuid.uuid4().hex
                    def applied():
                        msg_id = self._safe_append_message(session_id, "user", cleaned,
                            metadata={"steered": True, "parent_request_id": active_rid, "receipt_id": receipt})
                        self._hub.publish(session_id, "steer.applied", {
                            "request_id": active_rid,
                            "receipt_id": receipt,
                            "prompt": cleaned,
                            "message_id": msg_id,
                            "created_at": time.time(),
                        }, generation=active_gen)
                    mailbox.post(cleaned, priority=MailPriority.STEER, sender="owner", on_applied=applied)
                    return {"ok": True, "steered": True, "receipt_id": receipt, "session_id": session_id,
                            "active_request_id": active_rid}
                mailbox.steer(cleaned, sender="owner")
        if not is_active or mailbox is None:
            if existing_only:
                return {"ok": True, "steered": False, "mode": "idle", "session_id": session_id}
            rid, _fut = self.submit(session_id, cleaned, multitask_strategy="enqueue")
            return {"ok": True, "mode": "submitted", "steered": False, "request_id": rid, "session_id": session_id}
        msg_id = self._safe_append_message(
            session_id, "user", cleaned, metadata={"steered": True, "parent_request_id": active_rid},
        )
        try:
            self._hub.publish(
                session_id,
                "run.steered",
                {
                    "request_id": active_rid,
                    "prompt": cleaned,
                    "message_id": msg_id,
                    "created_at": time.time(),
                },
                generation=active_gen,
            )
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        return {
            "ok": True,
            "mode": "steered",
            "steered": True,
            "active_request_id": active_rid,
            "message_id": msg_id,
            "session_id": session_id,
        }

    def cancel_queued(self, session_id: str, request_id: str) -> bool:
        """Remove a pending queued run before it starts."""
        removed: _QueuedRun | None = None
        with self._doorbell:
            pending = self._queues.get(session_id)
            if pending:
                kept: deque[_QueuedRun] = deque()
                while pending:
                    item = pending.popleft()
                    if removed is None and item.request_id == request_id:
                        removed = item
                    else:
                        kept.append(item)
                self._queues[session_id] = kept
        if removed is None:
            return False
        self._store.settle_request(
            removed.request_id,
            "cancelled",
            {"ok": False, "verdict": "cancelled", "content": ""},
        )
        if not removed.future.done():
            removed.future.set_result({"ok": False, "verdict": "cancelled", "content": ""})
        self._publish_queue_state(session_id)
        return True

    def promote_queued_to_steer(self, session_id: str, request_id: str) -> dict[str, Any]:
        """Pop a queued prompt and immediately inject it as a live STEER message."""
        removed: _QueuedRun | None = None
        with self._doorbell:
            pending = self._queues.get(session_id)
            if pending:
                if any(item.request_id == request_id and item.client_controls.get("offline_only") for item in pending):
                    return {"ok": False, "error": "An offline request must run as its own turn.", "conflict": True}
                kept: deque[_QueuedRun] = deque()
                while pending:
                    item = pending.popleft()
                    if removed is None and item.request_id == request_id:
                        removed = item
                    else:
                        kept.append(item)
                self._queues[session_id] = kept
        if removed is None:
            return {"ok": False, "error": "queued item not found"}
        self._store.settle_request(
            removed.request_id,
            "steered",
            {"ok": True, "verdict": "steered", "content": ""},
        )
        if not removed.future.done():
            removed.future.set_result({"ok": True, "verdict": "steered", "content": ""})
        self._publish_queue_state(session_id)
        return self.steer(session_id, removed.prompt)

    def cancel_active(
        self, session_id: str, *, reason: str = "Stopped by owner",
        expected_generation: int | None = None, cancel_queued: bool = False,
    ) -> dict[str, Any]:
        """Request graceful abort of the currently running turn (and optionally queued work)."""
        dropped: list[_QueuedRun] = []
        with self._doorbell:
            mailbox = self._mailboxes.get(session_id)
            if expected_generation is not None and self._active_generations.get(session_id) != expected_generation:
                return {"ok": False, "cancelled": False, "message": "stale_generation", "session_id": session_id}
            if cancel_queued and (pending := self._queues.get(session_id)):
                dropped.extend(pending)
                pending.clear()
            active_rid = self._active_requests.get(session_id)
            has_active = bool(active_rid and mailbox is not None and session_id in self._active_sessions)
            if has_active:
                self._stop_requests.add(active_rid)
                mailbox.abort(reason)
        if has_active and active_rid and self._on_stop:
            self._on_stop(session_id, active_rid)
        for item in dropped:
            outcome = {"ok": False, "verdict": "interrupted", "content": ""}
            self._store.settle_request(item.request_id, "interrupted", outcome)
            if not item.future.done():
                item.future.set_result(outcome)
        if dropped:
            self._publish_queue_state(session_id)
        if not has_active and not dropped:
            return {"ok": True, "cancelled": False, "queued_cancelled": 0, "session_id": session_id, "message": "No active run."}
        return {"ok": True, "cancelled": True, "queued_cancelled": len(dropped), "session_id": session_id, "active_request_id": active_rid, "reason": reason}

    def archive_home(self, session_id: str) -> dict[str, Any]:
        """Atomically fence incoming sends against primary-home archival under one session lock."""
        from .dispatch import archive_home as _archive_home

        with self._doorbell:
            busy = bool(session_id in self._active_sessions or bool(self._queues.get(session_id)))
            return _archive_home(self._store, session_id, busy=busy)

    def submit_with_receipt(
        self,
        session_id: str,
        prompt: str,
        *,
        request_id: str | None = None,
        multitask_strategy: str = "enqueue",
        start_guard: Callable[[], bool] | None = None,
        owner_schedule_proposal_allowed: bool = False,
        owner_authenticated: bool | None = None,
        images: list[str] | None = None,
        image_attachments: list[dict[str, Any]] | None = None,
        character_id: str | None = None,
        agent_id: str | None = None,
        embodiment: str | None = None,
        client_controls: dict[str, Any] | None = None,
        voice_mode: bool = False,
        system_wake: bool = False,
        fingerprint_prompt: str | None = None,
        fingerprint_extra: Mapping[str, Any] | None = None,
        materialize_submission: Callable[[str], tuple[str, list[str] | None, list[dict[str, Any]] | None]] | None = None,
    ) -> tuple[str, Future[Mapping[str, Any]], bool]:
        """Admit before queueing. Only new IDs materialize files inside the admission lock."""
        strat = (multitask_strategy or "enqueue").strip().lower()
        dropped_items: list[_QueuedRun] = []
        active_mb_to_abort: TurnMailbox | None = None
        admit_prompt = prompt if fingerprint_prompt is None else fingerprint_prompt
        # Preserve existing fingerprints, but never replay a less restricted request as offline.
        if client_controls and client_controls.get("offline_only") is True:
            fingerprint_extra = {**(fingerprint_extra or {}), "offline_only": True}
        with self._doorbell:
            if self._closed:
                raise RuntimeError("Run coordinator is closed")
            if self._idle_restart is not None and not self._idle_restart.is_accepting_work:
                if not request_id or self._store.get_request(request_id) is None:
                    raise RuntimeError("Gateway is draining for restart; new turns are temporarily paused")
            if not request_id or self._store.get_request(request_id) is None:
                sess_row = self._store.get_session(session_id) if hasattr(self._store, "get_session") else None
                if isinstance(sess_row, Mapping):
                    smeta = sess_row.get("metadata") if isinstance(sess_row.get("metadata"), Mapping) else {}
                    is_archived = str(sess_row.get("status") or "") == "archived" or bool(smeta.get("archived"))
                    if is_archived and not bool(smeta.get("auto_archived")):
                        raise ValueError("Cannot send to an archived conversation; refresh to use the active chat.")
            is_busy = session_id in self._active_sessions or bool(self._queues.get(session_id))
            if strat == "reject" and is_busy and (
                not request_id or self._store.get_request(request_id) is None
            ):
                raise RuntimeError(f"Session {session_id!r} already has an active or queued run")

            req, is_replay = self._store.admit_request(
                session_id,
                admit_prompt,
                request_id=request_id,
                extra=fingerprint_extra,
                journal_eligible=not agent_id and character_id in (None, "", "default"),
            )
            rid = req["request_id"]
            if is_replay:
                live = self._live_requests.get(rid)
                if live is not None:
                    return rid, live, True
                if req["status"] == "admission_failed":
                    recorded_err = str((req.get("result") or {}).get("error") or "submission_materialization_failed")
                    raise SubmissionMaterializationError(recorded_err, replayed=True)
                if req["status"] in ("queued", "running"):
                    raise RuntimeError("Request is recorded but has no live execution; check its status before retrying")
                receipt: Future[Mapping[str, Any]] = Future()
                receipt.set_result(req["result"])
                return rid, receipt, True

            if materialize_submission is not None:
                try:
                    mat_prompt, mat_images, mat_image_atts = materialize_submission(rid)
                except Exception as exc:
                    self._store.settle_request(
                        rid,
                        "admission_failed",
                        {"ok": False, "verdict": "admission_failed", "error": str(exc)},
                    )
                    raise SubmissionMaterializationError(str(exc), replayed=False) from exc
                prompt = mat_prompt
                images = mat_images
                image_attachments = mat_image_atts

            fut: Future[Mapping[str, Any]] = Future()
            # A client detaching from a shared result must not cancel the admitted turn.
            fut.set_running_or_notify_cancel()
            self._live_requests[rid] = fut
            if self._idle_restart is not None:
                self._idle_restart.begin_work("turn", rid, allow_while_draining=True)
            fut.add_done_callback(lambda _done: self._forget_request(rid))
            if strat == "interrupt" and is_busy:
                # Supersede queued work, abort active turn mailbox (Realtime barge-in), and mint a fresh generation
                pending = self._queues.get(session_id)
                if pending:
                    dropped_items.extend(pending)
                    pending.clear()
                if session_id in self._active_sessions:
                    active_mb_to_abort = self._mailboxes.get(session_id)
                self._hub.open_generation(session_id)
            item = _QueuedRun(
                session_id=session_id,
                request_id=rid,
                prompt=prompt,
                future=fut,
                start_guard=start_guard,
                owner_schedule_proposal_allowed=owner_schedule_proposal_allowed,
                owner_authenticated=(
                    bool(owner_authenticated)
                    if owner_authenticated is not None
                    else bool(owner_schedule_proposal_allowed)
                ),
                images=list(images or []),
                image_attachments=[dict(img) for img in (image_attachments or []) if isinstance(img, Mapping)],
                character_id=character_id,
                agent_id=agent_id,
                embodiment=embodiment,
                client_controls=dict(client_controls or {}),
                voice_mode=bool(voice_mode),
                system_wake=bool(system_wake),
            )
            q = self._queues.setdefault(session_id, deque())
            if item.system_wake or not q:
                q.append(item)
            else:
                kept = [x for x in q if not x.system_wake] + [item] + [x for x in q if x.system_wake]
                q.clear()
                q.extend(kept)
            queued_behind = session_id in self._active_sessions
            self._doorbell.notify_all()
        if active_mb_to_abort is not None:
            active_mb_to_abort.abort("Superseded by newer turn")
        for dropped in dropped_items:
            outcome = {"ok": False, "verdict": "interrupted", "content": ""}
            self._store.settle_request(dropped.request_id, "interrupted", outcome)
            dropped.future.set_result(outcome)
        if queued_behind:
            self._publish_queue_state(session_id)
        return rid, fut, False

    def submit(
        self, session_id: str, prompt: str, **kwargs: Any,
    ) -> tuple[str, Future[Mapping[str, Any]]]:
        """Commit before queueing. A replay observes the original turn, never its busy strategy."""
        rid, fut, _replayed = self.submit_with_receipt(session_id, prompt, **kwargs)
        return rid, fut

    @property
    def idle_restart(self) -> IdleRestartController | None:
        return self._idle_restart

    def _forget_request(self, request_id: str) -> None:
        with self._doorbell:
            self._live_requests.pop(request_id, None)
        if self._idle_restart is not None:
            self._idle_restart.end_work("turn", request_id)

    def _safe_append_message(self, session_id: str, role: str, content: str, *, metadata: Mapping[str, Any] | None = None) -> int:
        from .runtime_modules.session_write_fence import check_session_write_fence
        if not check_session_write_fence(self._store, session_id, role=role, metadata=metadata, hub=self._hub).allowed:
            return 0
        try:
            return self._store.append_message(session_id, role, content, metadata=metadata)
        except sqlite3.IntegrityError:
            logger.debug("Skipping append_message for deleted session=%s", session_id)
            return 0

    def _safe_set_status(self, session_id: str, status: str) -> None:
        try:
            self._store.set_session_status(session_id, status)
        except sqlite3.IntegrityError:
            logger.debug("Skipping set_session_status for deleted session=%s", session_id)

    def has_queued_owner_run(self, session_id: str | None = None) -> bool:
        with self._doorbell:
            queues = [self._queues.get(session_id)] if session_id else list(self._queues.values())
            return any(not item.system_wake for q in queues if q for item in q)

    def _pop_next_ready(self) -> _QueuedRun | None:
        for prefer_owner in (True, False):
            for sid, q in self._queues.items():
                if q and sid not in self._active_sessions and (not q[0].system_wake) is prefer_owner:
                    item = q.popleft()
                    mb = TurnMailbox()
                    item.mailbox = mb
                    self._active_sessions.add(sid)
                    self._active_requests[sid] = item.request_id
                    self._mailboxes[sid] = mb
                    return item
        return None

    def _record_turn_start(self, item: _QueuedRun, gen: int, remaining_q: list[dict[str, Any]]) -> int:
        """Persist the owner message before publishing its authoritative ID."""
        self._store.settle_request(item.request_id, "running", {})
        self._store.set_session_status(item.session_id, "running")
        user_metadata: dict[str, Any] = {"request_id": item.request_id}
        if item.system_wake:
            user_metadata["source"] = "subagent_handoff"
            user_metadata["reactive_wake"] = True
        if item.voice_mode:
            user_metadata["channel"] = "voice"
            user_metadata["voice_mode"] = True
        if item.image_attachments:
            user_metadata["images"] = [dict(img) for img in item.image_attachments]
        message_id = self._store.append_message(
            item.session_id, "user", item.prompt, metadata=user_metadata,
        )
        self._hub.publish(
            item.session_id,
            "run.started",
            {"request_id": item.request_id, "generation": gen, "prompt": item.prompt,
             "created_at": time.time(), "message_id": message_id, "queue": remaining_q,
             "voice_mode": bool(item.voice_mode),
             "images": [dict(img) for img in item.image_attachments]},
            generation=gen,
        )
        return message_id

    def _release_run(self, item: _QueuedRun) -> None:
        with self._doorbell:
            self._active_sessions.discard(item.session_id)
            self._active_requests.pop(item.session_id, None)
            self._mailboxes.pop(item.session_id, None)
            self._stop_requests.discard(item.request_id)
            self._doorbell.notify_all()
        if self._idle_restart is not None:
            self._idle_restart.end_work("turn", item.request_id)

    def _run_item(self, item: _QueuedRun) -> None:
        mailbox = item.mailbox or TurnMailbox()
        with self._doorbell:
            if mailbox.abort_event.is_set():
                next_q = self._queue_snapshot_locked(item.session_id)
                aborted_early = True
            else:
                gen = self._hub.open_generation(item.session_id, request_id=item.request_id)
                self._active_requests[item.session_id] = item.request_id
                self._active_generations[item.session_id] = gen
                self._mailboxes[item.session_id] = mailbox
                remaining_q = self._queue_snapshot_locked(item.session_id)
                aborted_early = False
        if aborted_early:
            outcome = {"ok": False, "verdict": "interrupted", "content": ""}
            self._store.settle_request(item.request_id, "interrupted", outcome)
            self._safe_set_status(item.session_id, "queued" if next_q else "idle")
            self._release_run(item)
            if not item.future.done():
                item.future.set_result(outcome)
            return
        run_ctx_data: dict[str, Any] = {}

        def pending_review() -> dict[str, Any] | None:
            record = self._store.get_request(item.request_id)
            return unknown_tool_outcome(record["result"]) if record else None

        def settle(status: str, result: Mapping[str, Any]) -> None:
            self._store.settle_request(
                item.request_id, status, result, journal_excluded=bool(run_ctx_data.get("journal_excluded")),
            )

        try:
            message_id = self._record_turn_start(item, gen, remaining_q)
            # Start guard is evaluated immediately before execution: if it
            # returns False the run settles as a normal non-complete result
            # without invoking the model or any tools.
            run_ctx_data = {
                "session_id": item.session_id,
                "request_id": item.request_id,
                "message_id": message_id,
                "owner_local": item.owner_schedule_proposal_allowed,
                "owner_authenticated": item.owner_authenticated,
                "owner_prompt": item.prompt,
                "generation": gen,
                "hub": self._hub,
                "character_id": item.character_id,
                "agent_id": item.agent_id,
                "embodiment": item.embodiment,
                "client_controls": item.client_controls,
                "voice_mode": bool(item.voice_mode),
                "reactive_wake": bool(item.system_wake),
                "image_attachments": [dict(img) for img in item.image_attachments],
                "outbound_media": [],
            }
            if item.start_guard is not None and not item.start_guard():
                result = {"ok": False, "verdict": "cancelled",
                          "content": "Cancelled by start guard before execution."}
            else:
                token = OWNER_SCHEDULE_PROPOSAL_ALLOWED.set(item.owner_schedule_proposal_allowed)
                ctx_token = ACTIVE_RUN_CONTEXT.set(run_ctx_data)
                try:
                    if self._executor_takes_images:
                        result = dict(self._executor(item.session_id, item.prompt, gen, self._hub, item.images))
                    else:
                        result = dict(self._executor(item.session_id, item.prompt, gen, self._hub))
                except StaleWriterError:
                    raise
                except Exception:
                    with self._doorbell:
                        if item.request_id not in self._stop_requests:
                            self._mailboxes.pop(item.session_id, None)
                            raise
                    result = {}
                finally:
                    ACTIVE_RUN_CONTEXT.reset(ctx_token)
                    OWNER_SCHEDULE_PROPOSAL_ALLOWED.reset(token)
            # Seal input under the same lock as Stop before accepting a provider result.
            with self._doorbell:
                self._mailboxes.pop(item.session_id, None)
                stopped = item.request_id in self._stop_requests
            review = pending_review()
            if review:
                stopped, result = False, review
            elif stopped:
                saved = (self._store.get_request(item.request_id) or {}).get("result") or {}
                kept = ("usage", "tool_calls", "worktree", "agent_id", "model_id", "model_receipt", "group_messages_persisted", "group_replies", "group_id")
                result = {k: result[k] for k in kept if k in result}
                result.update(ok=False, verdict="interrupted", content="Aborted: Gateway shutdown" if self._closed else "Aborted: Stopped by owner",
                              tool_receipts=saved.get("tool_receipts", []))
                run_ctx_data["outbound_media"] = []
            outbound_media = merge_reply_media(run_ctx_data.get("outbound_media"), result.get("media"))
            if outbound_media:
                result["media"] = outbound_media
            content = str(result.get("content") or "")
            was_superseded = mailbox.abort_event.is_set() and ("Superseded by newer turn" in content or "Voice barge-in" in content)
            if was_superseded:
                settle("interrupted", {"ok": False, "verdict": "interrupted", "content": ""})
                with self._doorbell:
                    next_q = self._queue_snapshot_locked(item.session_id)
                self._safe_set_status(item.session_id, "queued" if next_q else "idle")
                if not item.future.done():
                    item.future.set_result({"ok": False, "verdict": "interrupted", "content": ""})
                return
            reply_visuals = extract_reply_visuals(content, outbound_media, result.get("visuals") if isinstance(result.get("visuals"), list) else None)
            if reply_visuals:
                result["visuals"] = reply_visuals
            incomplete = result.get("verdict") in ("outcome_unknown", "incomplete", "loop_halted", "budget_exhausted", "error", "failed")
            if incomplete:
                result["ok"] = False
                result["error"] = result.get("error") or content or "The task stopped before completion."
            presentation = self._hub.transcript_parts(item.session_id, item.request_id, content)
            if review:
                presentation = [{"type": "text", "text": content}]
            if stopped or result.get("verification"):
                # Intermediate candidate answers may have claimed success before a repair.
                presentation = [part for part in presentation if part["type"] != "text"]
                if stopped:
                    for part in presentation:
                        if part["type"] == "tool" and part.get("status") == "running":
                            part.update(status="failed", error="Stopped before a result was confirmed.")
                presentation.append({"type": "text", "text": content})
            asst_metadata: dict[str, Any] = {
                "request_id": item.request_id,
                "verdict": result.get("verdict"),
                "presentation": presentation,
            }
            if result.get("verification"):
                asst_metadata["verification"] = result["verification"]
            if isinstance(result.get("context_receipt"), Mapping) and result["context_receipt"]:
                asst_metadata["context_receipt"] = dict(result["context_receipt"])
            if outbound_media:
                asst_metadata["media"] = outbound_media
            if reply_visuals:
                asst_metadata["visuals"] = reply_visuals
            if isinstance(result.get("worktree"), Mapping) and result["worktree"]:
                asst_metadata["worktree"] = dict(result["worktree"])
            if isinstance(result.get("model_receipt"), Mapping):
                asst_metadata["model_receipt"] = dict(result["model_receipt"])
            if result.get("agent_id"):
                asst_metadata["agent_id"] = str(result["agent_id"])
            if result.get("error"):
                asst_metadata["error"] = str(result["error"])
            from .runtime_modules.task_continuity import build_compact_tool_trace
            compact_trace = build_compact_tool_trace(result.get("tool_calls"))
            if compact_trace:
                asst_metadata["tool_trace"] = compact_trace
            asst_msg_id = 0
            if not result.get("group_messages_persisted"):
                asst_msg_id = self._safe_append_message(item.session_id, "assistant", content, metadata=asst_metadata)
            settle("interrupted" if stopped else "failed" if incomplete else "completed", result)
            with self._doorbell:
                next_q = self._queue_snapshot_locked(item.session_id)
            self._safe_set_status(item.session_id, "queued" if next_q else "idle")
            completed_payload: dict[str, Any] = {
                "request_id": item.request_id, "verdict": result.get("verdict", "complete"),
                "usage": result.get("usage") or {}, "content": content,
                "queue_remaining": len(next_q), "queue": next_q,
                **({"model_receipt": asst_metadata["model_receipt"]} if "model_receipt" in asst_metadata else {}),
                **({"message_id": asst_msg_id} if asst_msg_id > 0 else {}),
                **({"context_receipt": asst_metadata["context_receipt"]} if "context_receipt" in asst_metadata else {}),
            }
            if incomplete:
                completed_payload["error"] = result.get("error") or content
                if isinstance(result.get("retryable"), bool):
                    completed_payload["retryable"] = result["retryable"]
            if result.get("verification"):
                completed_payload["verification"] = result["verification"]
            if outbound_media:
                completed_payload["media"] = outbound_media
            if reply_visuals:
                completed_payload["visuals"] = reply_visuals
            try:
                ev_name = "run.cancelled" if stopped else "run.failed" if incomplete else "run.completed"
                self._hub.publish(item.session_id, ev_name, completed_payload, generation=gen)
            except StaleWriterError:
                logger.debug("Suppressed exception", exc_info=True)
            item.future.set_result(result)
        except StaleWriterError:
            record = self._store.get_request(item.request_id)
            review = unknown_tool_outcome(record["result"]) if record else None
            interruption = review or {"ok": False, "verdict": "interrupted", "content": ""}
            if review and record and record["status"] == "running":
                self._safe_append_message(
                    item.session_id, "assistant", review["content"],
                    metadata={"request_id": item.request_id, "verdict": review["verdict"]},
                )
            settle("interrupted", interruption)
            with self._doorbell:
                next_q = self._queue_snapshot_locked(item.session_id)
            self._safe_set_status(item.session_id, "queued" if next_q else "idle")
            if not item.future.done():
                item.future.set_result(interruption)
        except Exception as exc:  # noqa: BLE001
            error = redact_text(f"{type(exc).__name__}: {exc}")[:1_000]
            review = pending_review()
            if review:
                error = review["error"]
            content = f"Run interrupted. {error}"
            parts = [{"type": "text", "text": content}] if review else self._hub.transcript_parts(item.session_id, item.request_id, content)
            for part in parts:
                if part["type"] == "tool" and part["status"] == "running":
                    part.update(status="failed", error="Interrupted before a result was confirmed.")
            self._safe_append_message(
                item.session_id, "assistant", content,
                metadata={"request_id": item.request_id, "verdict": "outcome_unknown" if review else "failed", "presentation": parts},
            )
            settle("failed", {"ok": False, "error": error, "presentation": parts})
            with self._doorbell:
                next_q = self._queue_snapshot_locked(item.session_id)
            self._safe_set_status(item.session_id, "queued" if next_q else "idle")
            try:
                self._hub.publish(item.session_id, "run.failed", {
                    "request_id": item.request_id, "error": error, "content": content,
                    **({"verdict": review["verdict"]} if review else {}),
                    "queue_remaining": len(next_q), "queue": next_q,
                }, generation=gen)
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
            if not item.future.done():
                item.future.set_result(review) if review else item.future.set_exception(exc)
        finally:
            self._release_run(item)

    def _loop(self) -> None:
        while True:
            with self._doorbell:
                while not self._closed:
                    item = self._pop_next_ready()
                    if item is not None:
                        break
                    self._doorbell.wait(timeout=0.5)
                else:
                    return
            threading.Thread(target=self._run_item, args=(item,), daemon=True).start()

    def close(self) -> None:
        """Stop admission and drain active turns within the existing shutdown budget."""
        deadline = time.monotonic() + 2.0
        with self._doorbell:
            self._closed = True
            for sid, mailbox in self._mailboxes.items():
                if request := self._active_requests.get(sid):
                    self._stop_requests.add(request)
                    mailbox.abort("Gateway shutdown")
            self._doorbell.notify_all()
        self._fiber.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._doorbell:
            if not self._doorbell.wait_for(lambda: not self._active_sessions,
                                          timeout=max(0.0, deadline - time.monotonic())):
                logger.warning("Gateway shutdown timed out waiting for %s active turns", len(self._active_sessions))


__all__ = ["OWNER_SCHEDULE_PROPOSAL_ALLOWED", "RunCoordinator", "RunExecutor", "SubmissionMaterializationError"]
