"""Reactive parent-turn wakeup coordinator and unexecuted prose-diff verifier.

Wakes Jaeger automatically (zero polling) when background subagents, root assignments,
or linked TaskBoard plan/goal batches finish, while enforcing:
- Sibling barrier (wait until all active workers for that session/group settle)
- Short debounce window (coalesces simultaneous completions into a single wake)
- Strict recursion depth cap (``MAX_REACTIVE_WAKE_DEPTH = 12``)
- Durable ``system_wake=True`` enqueue submit (never dropped into a dying ``TurnMailbox`` or injected into an active owner turn)
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from typing import Any

from ..store import resolve_dispatch_session_id

logger = logging.getLogger(__name__)

MAX_REACTIVE_WAKE_DEPTH = 12
MAX_PEER_REPLY_DEPTH = 3
DEFAULT_DEBOUNCE_S = 0.25

_UNIFIED_DIFF_RE = re.compile(
    r"(?:^|\n)(?:diff --git a/\S+\s+b/\S+|---\s+a/\S+\r?\n\+\+\+\s+b/\S+\r?\n@@\s+-\d+)",
)
_PROPOSED_OR_BLOCKED_DIFF_RE = re.compile(
    r"\b(?:proposed diff|suggested diff|example diff|illustrative diff|blocked|permission denied|needs input|could not write)\b",
    re.IGNORECASE,
)


def detect_unexecuted_prose_diff(
    content: str,
    *,
    read_only: bool,
    mutating_tool_calls: int,
    worktree_has_changes: bool = False,
) -> str | None:
    """Reject fabricated git diffs printed in prose when zero mutating tools or worktree edits ran."""
    if read_only or mutating_tool_calls > 0 or worktree_has_changes:
        return None
    text = str(content or "").strip()
    if not text or not _UNIFIED_DIFF_RE.search(text):
        return None
    if _PROPOSED_OR_BLOCKED_DIFF_RE.search(text):
        return None
    return "Rejected unexecuted prose diff: worker emitted a git diff in text with 0 mutating tool calls."


class ReactiveWakeCoordinator:
    """Event-driven wakeup barrier that resumes Jaeger once background workers settle."""

    def __init__(self, rt: Any, *, debounce_s: float = DEFAULT_DEBOUNCE_S) -> None:
        from .worker_reviews import ReviewJournal
        self.reviews = ReviewJournal(rt)
        self._rt = rt
        self._debounce_s = max(0.05, float(debounce_s))
        self._lock = threading.Lock()
        self._closed = False
        self._depths: dict[str, int] = {}
        self._pending_notes: dict[str, list[tuple[str, str]]] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._timer_seqs: dict[str, int] = {}
        self._delivered_keys: set[str] = set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            timers = list(self._timers.values())
            self._timers.clear()
            self._timer_seqs.clear()
            self._pending_notes.clear()
        for timer in timers:
            timer.cancel()

    def note_turn_started(self, session_id: str, *, is_reactive: bool) -> None:
        """Reset recursion depth on real owner turns; preserve incremented depth on reactive turns."""
        if not session_id:
            return
        with self._lock:
            if not is_reactive:
                self._depths[session_id] = 0

    def current_depth(self, session_id: str) -> int:
        with self._lock:
            return int(self._depths.get(session_id, 0))

    def _can_wake(self, session_id: str) -> bool:
        if not session_id:
            return False
        with self._lock:
            if self._closed:
                return False
            if self._depths.get(session_id, 0) >= MAX_REACTIVE_WAKE_DEPTH:
                logger.info("Reactive wake suppressed for %s (depth cap=%d)", session_id, MAX_REACTIVE_WAKE_DEPTH)
                return False
        rt = self._rt
        if getattr(rt, "_closed", False):
            return False
        try:
            if rt.governor.snapshot().get("estop_active"):
                return False
        except Exception:
            logger.debug("Governor snapshot unavailable in reactive wake check", exc_info=True)
            return False
        coord = rt.__dict__.get("coordinator")
        if coord is None or getattr(coord, "_closed", False):
            return False
        return rt.store.get_session(session_id) is not None

    def _has_running_siblings_for_session(self, session_id: str, *, exclude_agent_id: str = "") -> bool:
        rt = self._rt
        subagents = rt.__dict__.get("subagents")
        if subagents is None:
            return False
        meta_map = getattr(rt, "_subagent_meta", {}) or {}
        for rec in subagents.list_agents(include_completed=False, limit=32):
            aid = str(rec.get("agent_id") or "")
            if not aid or aid == exclude_agent_id or rec.get("status") != "running":
                continue
            meta = meta_map.get(aid) or {}
            if meta.get("origin_session") == session_id and meta.get("spawn_request_id"):
                return True
        return False

    def restore_reviews(self):
        from .restart_resume_service import _auto_resume_enabled
        if not _auto_resume_enabled():
            return
        rows = self.reviews.pending()
        with self._lock:
            for row in rows:
                sid = row["session"]
                self._depths[sid] = max(self._depths.get(sid, 0), row["depth"])
        for row in rows:
            if self.current_depth(row["session"]) >= MAX_REACTIVE_WAKE_DEPTH:
                self.reviews.drop([row["key"]])
                continue
            self._enqueue_note(row["session"], dedup_key=row["key"], note=row["note"], barrier_fn=lambda: True)

    def on_subagent_settled(
        self,
        *,
        origin_session: str,
        origin: Any,
        spawn_request_id: str,
        agent_id: str,
        role: str,
        title: str,
        status: str,
        verdict: str,
        steps: int,
        summary: str,
    ) -> bool:
        """Schedule a reactive parent wake when an interactive turn's background subagents finish."""
        if not spawn_request_id or not origin_session:
            return False
        if origin is not None and not origin.matches(self._rt):
            return False
        meta = getattr(self._rt, "_subagent_meta", {}).get(agent_id, {})
        if status == "cancelled" or meta.get("parent_stopped"):
            # Release reports already waiting at the barrier when the last sibling is cancelled.
            with self._lock:
                if self._pending_notes.get(origin_session):
                    self._schedule(origin_session, lambda: not self._has_running_siblings_for_session(
                        origin_session, exclude_agent_id=agent_id))
            return False
        dedup_key = f"subagent:{agent_id}"
        note = f"- @{role} (`{agent_id}`, {status}/{verdict}, {steps} steps) on *{title}*: {summary[:500]}"
        receipt = meta.get("execution") or {}
        if receipt:
            proof = (receipt.get("contract") or {}).get("status", "not requested")
            usage = receipt.get("usage") or {}
            note += (f" Model: {receipt.get('served_model') or 'unconfirmed'}, "
                     f"calls: {usage.get('model_calls', 0)}, output contract: {proof}.")
        return self._enqueue_note(
            origin_session,
            review=(spawn_request_id, meta.get("planner_model", ""), meta.get("review_anchor")),
            dedup_key=dedup_key,
            note=note,
            barrier_fn=lambda: not self._has_running_siblings_for_session(origin_session, exclude_agent_id=agent_id),
        )

    def admit_chief_result(self, request_id: str, message: str) -> bool:
        """Persist a turn before acknowledging the outbox. Never steer unrelated owner work."""
        sid = resolve_dispatch_session_id(self._rt)
        if not self._can_wake(sid):
            return False
        with self._lock:
            depth = self._depths.get(sid, 0)
            if self._closed or depth >= MAX_REACTIVE_WAKE_DEPTH:
                return False
            self._depths[sid] = depth + 1
        try:
            self._rt.coordinator.submit(
                sid, message, request_id=request_id, multitask_strategy="enqueue",
                owner_schedule_proposal_allowed=False, owner_authenticated=False, system_wake=True,
            )
        except Exception:
            with self._lock:
                self._depths[sid] = max(0, self._depths.get(sid, 0) - 1)
            raise
        return True

    def reserve_peer_reply(
        self,
        *,
        session_id: str | None,
        dedup_key: str,
        replying_to: str = "",
    ) -> tuple[bool, str, tuple[str, tuple[str, ...]] | None]:
        """Atomically check eligibility and reserve wake depth/dedup keys before card persistence."""
        sid = session_id or resolve_dispatch_session_id(self._rt)
        keys = [f"peer_reply:{dedup_key}"]
        reply_ref = str(replying_to or "").strip()
        if reply_ref:
            keys.append(f"peer_reply_to:{reply_ref}")
        with self._lock:
            if self._closed:
                return False, "closed", None
            if any(key in self._delivered_keys for key in keys):
                return False, "duplicate", None
            if self._depths.get(sid, 0) >= MAX_PEER_REPLY_DEPTH:
                return False, "depth", None
        if not self._can_wake(sid):
            return False, "blocked", None
        with self._lock:
            if self._closed:
                return False, "closed", None
            if any(key in self._delivered_keys for key in keys):
                return False, "duplicate", None
            depth = self._depths.get(sid, 0)
            if depth >= MAX_PEER_REPLY_DEPTH:
                return False, "depth", None
            self._depths[sid] = depth + 1
            self._delivered_keys.update(keys)
            if len(self._delivered_keys) > 2048:
                self._delivered_keys.clear()
                self._delivered_keys.update(keys)
        return True, "", (sid, tuple(keys))

    def release_peer_reply(self, reservation: tuple[str, tuple[str, ...]] | None) -> None:
        """Release a previously reserved peer-reply wake slot on failure or abort."""
        if reservation is None:
            return
        sid, keys = reservation
        with self._lock:
            self._depths[sid] = max(0, self._depths.get(sid, 0) - 1)
            self._delivered_keys.difference_update(keys)

    def commit_peer_reply(
        self,
        reservation: tuple[str, tuple[str, ...]],
        *,
        message: str,
    ) -> tuple[bool, str]:
        """Submit a previously reserved peer-reply wake to the coordinator."""
        sid, keys = reservation
        wake_digest = hashlib.sha256(f"{sid}\0{keys[0]}".encode("utf-8")).hexdigest()[:16]
        request_id = f"rwake_{wake_digest}"
        try:
            self._rt.coordinator.submit(
                sid,
                message,
                request_id=request_id,
                multitask_strategy="enqueue",
                owner_schedule_proposal_allowed=False,
                owner_authenticated=False,
                system_wake=True,
            )
        except Exception:
            self.release_peer_reply(reservation)
            raise
        return True, ""

    def admit_peer_reply(
        self,
        *,
        session_id: str | None,
        dedup_key: str,
        message: str,
        replying_to: str = "",
        check_only: bool = False,
    ) -> tuple[bool, str]:
        """Enqueue a coordinator wake for a settled peer exchange with dedup and depth cap.

        check_only reports eligibility without recording keys or submitting.
        A non-empty replying_to is also deduplicated, so two exchanges that
        answer the same ask wake the coordinator once.
        """
        if check_only:
            sid = session_id or resolve_dispatch_session_id(self._rt)
            keys = [f"peer_reply:{dedup_key}"]
            reply_ref = str(replying_to or "").strip()
            if reply_ref:
                keys.append(f"peer_reply_to:{reply_ref}")
            with self._lock:
                if self._closed:
                    return False, "closed"
                if any(key in self._delivered_keys for key in keys):
                    return False, "duplicate"
                if self._depths.get(sid, 0) >= MAX_PEER_REPLY_DEPTH:
                    return False, "depth"
            if not self._can_wake(sid):
                return False, "blocked"
            return True, ""
        ok, reason, reservation = self.reserve_peer_reply(
            session_id=session_id,
            dedup_key=dedup_key,
            replying_to=replying_to,
        )
        if not ok or reservation is None:
            return False, reason
        return self.commit_peer_reply(reservation, message=message)

    def on_assignment_wake(self, *, session_id: str | None, summary_lines: list[str], dedup_key: str) -> bool:
        """Wake the dispatch chat when root `coordinate_bots` assignments settle."""
        target_sid = session_id or resolve_dispatch_session_id(self._rt)
        if not summary_lines:
            return False
        return self._enqueue_note(
            target_sid,
            dedup_key=f"assignment:{dedup_key}",
            note="\n".join(summary_lines)[:1600],
            barrier_fn=lambda: True,
        )

    def on_board_group_settled(self, *, goal_id: str, item_id: str, title: str, state: str, summary: str) -> bool:
        """Notify dispatch session when a TaskBoard goal/plan settles or becomes dependency-blocked."""
        if not goal_id:
            return False
        rt = self._rt
        items = rt.task_board.list_items(goal_id=goal_id, limit=100)
        if not items:
            return False
        if any(it.state in ("ready", "working", "for_review") for it in items):
            return False
        by_id = {it.item_id: it for it in items}
        waiting_items = [it for it in items if it.state == "waiting"]
        blocked_items: list[Any] = []
        for wit in waiting_items:
            deps = list(getattr(wit, "needs", ()) or ())
            if deps and any(
                (dep := by_id.get(dep_id)) is None or dep.state in ("failed", "cancelled")
                for dep_id in deps
            ):
                blocked_items.append(wit)
            else:
                # Still has a non-failed/non-cancelled waiting dependency path
                return False
        target_sid = resolve_dispatch_session_id(rt)
        done_cnt = sum(1 for it in items if it.state == "done")
        fail_cnt = sum(1 for it in items if it.state == "failed")
        ask_cnt = sum(1 for it in items if it.state == "needs_person")
        blocked_cnt = len(blocked_items)
        blocked_suffix = f", {blocked_cnt} dependency-blocked" if blocked_cnt else ""
        note = (
            f"- TaskBoard group `{goal_id}` settled ({done_cnt} done, {fail_cnt} failed, {ask_cnt} needs input{blocked_suffix}). "
            f"Latest `{item_id}` (*{title}* -> {state}): {summary[:400]}"
        )
        return self._enqueue_note(
            target_sid,
            dedup_key=f"board_group:{goal_id}:{len(items)}:{done_cnt}:{fail_cnt}:{ask_cnt}:{blocked_cnt}",
            note=note,
            barrier_fn=lambda: True,
        )

    def _enqueue_note(
        self,
        session_id: str,
        *,
        dedup_key: str,
        note: str,
        barrier_fn: Any,
        review=None,
    ) -> bool:
        if not self._can_wake(session_id):
            return False
        with self._lock:
            if self._closed or dedup_key in self._delivered_keys:
                return False
            if review:
                parent, model, anchor = review
                depth = self._depths.get(session_id, 0)
                if depth >= MAX_REACTIVE_WAKE_DEPTH:
                    return False
                self.reviews.add(session_id, dedup_key, parent, model, note, depth=depth, anchor=anchor)
                meta = getattr(self._rt, "_subagent_meta", {}).get(dedup_key.removeprefix("subagent:"))
                if meta is not None:
                    meta["review_pending"] = True
            self._delivered_keys.add(dedup_key)
            if len(self._delivered_keys) > 2048:
                self._delivered_keys.clear()
                self._delivered_keys.add(dedup_key)
            self._pending_notes.setdefault(session_id, []).append((dedup_key, note))
            return self._schedule(session_id, barrier_fn)

    def _schedule(self, session_id, barrier_fn):
        # Caller holds the coordinator lock.
        old_timer = self._timers.pop(session_id, None)
        if old_timer is not None:
            old_timer.cancel()
        seq = self._timer_seqs.get(session_id, 0) + 1
        self._timer_seqs[session_id] = seq
        if not barrier_fn():
            return False
        timer = threading.Timer(self._debounce_s, self._fire_session_wake, args=(session_id, barrier_fn, seq))
        timer.daemon = True
        self._timers[session_id] = timer
        timer.start()
        return True

    def _fire_session_wake(self, session_id: str, barrier_fn: Any, timer_seq: int | None = None) -> None:
        can_wake = self._can_wake(session_id)
        with self._lock:
            if timer_seq is not None and self._timer_seqs.get(session_id) != timer_seq:
                return
            self._timers.pop(session_id, None)
            if not can_wake:
                dropped = self._pending_notes.pop(session_id, ())
                if self._depths.get(session_id, 0) >= MAX_REACTIVE_WAKE_DEPTH:
                    self.reviews.drop([key for key, _ in dropped])
                self._delivered_keys.difference_update(key for key, _ in dropped)
                return
            if self._closed or not barrier_fn():
                return
            depth = self._depths.get(session_id, 0)
            if depth >= MAX_REACTIVE_WAKE_DEPTH:
                dropped = self._pending_notes.pop(session_id, ())
                if self._depths.get(session_id, 0) >= MAX_REACTIVE_WAKE_DEPTH:
                    self.reviews.drop([key for key, _ in dropped])
                self._delivered_keys.difference_update(key for key, _ in dropped)
                return
            batch = list(self._pending_notes.pop(session_id, ()))
            if not batch:
                return
            self._depths[session_id] = depth + 1
        groups = self.reviews.group(batch)
        if not groups:
            with self._lock:
                self._depths[session_id] = depth
            return
        batch, *later = groups
        if later:
            with self._lock:
                self._pending_notes.setdefault(session_id, []).extend(entry for group in later for entry in group)
                self._schedule(session_id, barrier_fn)
        batch_keys = [key for key, _ in batch]
        wake_body = "\n".join(note for _, note in batch)
        wake_prompt = (
            "[Reactive Worker Settlement — background workers finished]\n"
            f"{wake_body}\n\n"
            "Do NOT stop with only 'Next step: ...' prose while active goals still have open work. "
            "Treat worker reports as unverified. Check receipts for this task before accepting claims, then dispatch the next specialist or Task Board item "
            "(or schedule a check_back with made_progress=true if waiting on a long run), or explicitly mark the goal completed/blocked. "
            "Do NOT re-run work that already succeeded. Keep your owner update concise."
        )
        coord = self._rt.coordinator
        wake_digest = hashlib.sha256(
            f"{session_id}\0{'|'.join(sorted(batch_keys))}".encode("utf-8")
        ).hexdigest()[:16]
        wake_request_id = f"rwake_{wake_digest}"
        try:
            worker_keys = [key for key in batch_keys if key.startswith("subagent:")]
            options = self.reviews.prepare(worker_keys, wake_request_id)
            if options is None:
                self.reviews.drop(worker_keys)
                self._review_state(worker_keys, "")
                with self._lock:
                    self._depths[session_id] = max(0, self._depths.get(session_id, 0) - 1)
                return
            coord.submit(
                session_id,
                wake_prompt,
                request_id=wake_request_id, **options,
                multitask_strategy="enqueue",
                owner_schedule_proposal_allowed=False,
                owner_authenticated=False,
                system_wake=True,
            )
        except Exception:
            with self._lock:
                self._delivered_keys.difference_update(batch_keys)
                self._depths[session_id] = max(0, self._depths.get(session_id, 0) - 1)
            logger.debug("Reactive wake dispatch skipped for %s", session_id, exc_info=True)
        else:
            self.reviews.drop(worker_keys)
            self._review_state(worker_keys, wake_request_id)

    def _review_state(self, keys, rid):
        for key in keys:
            meta = getattr(self._rt, "_subagent_meta", {}).get(key.removeprefix("subagent:"))
            if meta is not None:
                meta.update(review_pending=False, review_request=rid)
