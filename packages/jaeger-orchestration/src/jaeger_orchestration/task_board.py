"""Event-driven DAG Task Board, Dispatcher & CheckBackStore (OpenMausBot team-board + check_back pattern).

States:
    waiting -> ready -> working -> done | failed | cancelled
                          |  +-> needs_person (question for owner) -> working / ready
                          +-> working (with later_at) -> wakes automatically at due time!

Key guarantees:
- Cycle-checked `needs` dependencies: completing an item automatically unlocks waiting dependents.
- Forced settlement: workers must move taken items to `done`, `failed`, `ask`, `later`, or `release`.
  A worker whose turn ends without settling loses its lease (`release`, or `failed` at 3rd attempt).
- Event-driven `poke()`: adding items, answering questions, or finishing a worker immediately wakes
  the dispatcher with zero artificial 5-minute sleep.
- `CheckBackStore`: lightweight SQLite-backed delayed checks ("in 10m", "in 2h", "tomorrow 9am")
  that survive restarts and never spin an LLM loop while waiting on long builds/renders.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from jaeger_contracts.completion import normalize_completion

__all__ = [
    "BOARD_OPEN_STATES",
    "BOARD_REVIEW_STATUSES",
    "BOARD_STATE_TO_LEDGER_STATUS",
    "BOARD_TERMINAL_STATES",
    "BoardError",
    "CheckBackItem",
    "CheckBackStore",
    "LEDGER_STATUSES",
    "TaskBoard",
    "TaskBoardDispatcher",
    "TaskBoardItem",
    "ledger_status_to_states",
    "normalize_ledger_status",
    "normalize_message_links",
    "parse_check_back_when",
]

from .task_board_activity import TaskBoardActivityMixin
from .task_board_models import (
    init_task_board_schema,
    BOARD_COMMENT_KINDS,
    BOARD_NOTIFY_STATES,
    BOARD_OPEN_STATES,
    BOARD_REVIEW_STATUSES,
    BOARD_STATE_TO_LEDGER_STATUS,
    BOARD_TERMINAL_STATES,
    BoardError,
    LEDGER_STATUSES,
    TaskBoardItem,
    _LEDGER_STATUS_ALIASES,
    _MAX_LATER,
    _MAX_MESSAGE_LINKS,
    _MAX_NEEDS,
    _MAX_TRIES,
    _normalize_single_message_link,
    _row_to_item,
    ledger_status_to_states,
    normalize_ledger_status,
    normalize_message_links,
)
from .task_board_plans import TaskBoardPlansMixin
from .task_board_reviews import TaskBoardReviewsMixin


class TaskBoard(TaskBoardPlansMixin, TaskBoardActivityMixin, TaskBoardReviewsMixin):
    """SQLite WAL DAG Task Board with cycle checks, automatic dependency unlocking, and `later` wakeups."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "task_board.sqlite3"
        self._lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        init_task_board_schema(self)

    def on_change(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _emit_change(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except (RuntimeError, ValueError, TypeError, OSError) as exc:
                logger.warning("TaskBoard change listener failed: %s", exc)

    def _all_items_unlocked(self, conn: sqlite3.Connection) -> dict[str, TaskBoardItem]:
        rows = conn.execute("SELECT * FROM board_items").fetchall()
        return {str(r["item_id"]): _row_to_item(r) for r in rows}

    @staticmethod
    def _closes_cycle(by_id: Mapping[str, TaskBoardItem], self_id: str, needs: Sequence[str]) -> bool:
        seen: set[str] = set()
        stack = list(needs)
        while stack:
            nid = stack.pop()
            if nid == self_id:
                return True
            if nid in seen:
                continue
            seen.add(nid)
            other = by_id.get(nid)
            if other is not None:
                stack.extend(other.needs)
        return False

    @staticmethod
    def _needs_met(needs: Sequence[str], by_id: Mapping[str, TaskBoardItem]) -> bool:
        for nid in needs:
            other = by_id.get(nid)
            if other is None or other.state != "done":
                return False
        return True

    def _require_dependencies(self, conn: sqlite3.Connection, item: TaskBoardItem) -> None:
        if item.needs and not self._needs_met(item.needs, self._all_items_unlocked(conn)):
            raise BoardError("board_dependencies_pending", "Dependencies are not complete.")

    def _unlock_dependents(self, conn: sqlite3.Connection, now: float) -> list[str]:
        by_id = self._all_items_unlocked(conn)
        # Keep a blocked worker identifiable for release/failure reports, but
        # revoke its lease before restored inputs can be used for completion.
        interrupted = {r[0] for r in conn.execute(
            "SELECT item_id FROM board_items WHERE dependency_review = 'interrupted'"
        )}
        unlocked: list[str] = []
        for item in by_id.values():
            if item.item_id in interrupted and item.state in ("working", "waiting"):
                if self._needs_met(item.needs, by_id):
                    conn.execute(
                        """UPDATE board_items SET state='ready', holder='', holder_since=0,
                           dependency_review='required', updated_at=? WHERE item_id=?""",
                        (now, item.item_id),
                    )
                    unlocked.append(item.item_id)
                continue
            if item.state == "waiting" and self._needs_met(item.needs, by_id):
                conn.execute(
                    "UPDATE board_items SET state = 'ready', updated_at = ? WHERE item_id = ?",
                    (now, item.item_id),
                )
                unlocked.append(item.item_id)
        return unlocked

    def add_batch(
        self,
        specs: Sequence[Mapping[str, Any]],
        *,
        created_by: str = "owner",
    ) -> list[TaskBoardItem]:
        """Atomically add 1..15 items (supporting symbolic `key` references inside `needs`)."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            staged = self._add_batch_locked(conn, specs, created_by=created_by)
        self._emit_change()
        return staged

    def _add_batch_locked(
        self, conn: sqlite3.Connection, specs: Sequence[Mapping[str, Any]], *, created_by: str,
        work_plan_id: str = "",
    ) -> list[TaskBoardItem]:
        if not specs:
            raise BoardError("board_bad_input", "Provide at least one task item.", status=400)
        if len(specs) > 15:
            raise BoardError("board_bad_input", "At most 15 items per batch.", status=400)

        now = time.time()
        existing = self._all_items_unlocked(conn)
        open_count = sum(1 for x in existing.values() if x.state in BOARD_OPEN_STATES)
        if open_count + len(specs) > 200:
            raise BoardError("board_full", "Board has reached its 200 open-item limit.", status=409)

        # First pass: validate titles & allocate IDs so symbolic keys can cross-reference each other
        key_to_id: dict[str, str] = {}
        allocated: list[tuple[str, Mapping[str, Any]]] = []
        for idx, raw in enumerate(specs):
            title = " ".join(str(raw.get("title") or "").split()).strip()
            if not title:
                raise BoardError("board_bad_input", f"Item #{idx + 1} needs a title.", status=400)
            if len(title) > 140:
                title = title[:140]
            iid = f"tb_{uuid.uuid4().hex[:8]}"
            sym_key = str(raw.get("key") or "").strip()
            if sym_key:
                if sym_key in key_to_id:
                    raise BoardError("board_bad_input", f"Duplicate batch key: {sym_key}", status=400)
                key_to_id[sym_key] = iid
            allocated.append((iid, raw))

        # Build provisional map for cycle & dependency validation
        provisional = dict(existing)
        open_task_keys = {
            x.task_key for x in existing.values() if x.task_key and x.state in BOARD_OPEN_STATES
        }
        staged: list[TaskBoardItem] = []
        for iid, raw in allocated:
            title = " ".join(str(raw.get("title") or "").split()).strip()[:140]
            brief = str(raw.get("brief") or title).strip()[:3000]
            for_bot = str(raw.get("for_bot") or raw.get("for") or "").strip()[:64]
            prio = max(1, min(int(raw.get("priority") or 2), 3))
            goal_id = work_plan_id or str(raw.get("goal_id") or "").strip()[:80]
            if not work_plan_id and goal_id.startswith("plan_"):
                raise BoardError("board_bad_input", "Only the approved plan can queue steps under its ID.", status=400)
            raw_labels = raw.get("labels") if isinstance(raw.get("labels"), Mapping) else {}
            labels = {str(k)[:32]: str(v)[:80] for k, v in list(raw_labels.items())[:12]}
            task_key = str(raw.get("task_key") or raw.get("ledger_key") or raw.get("dedupe_key") or "").strip()[:120]
            if task_key:
                if task_key in open_task_keys:
                    raise BoardError("board_duplicate_key", f"An open task already exists for key: {task_key}", status=409)
                open_task_keys.add(task_key)
            message_links = normalize_message_links(raw.get("message_links"))
            try:
                completion = normalize_completion(raw["completion"]) if "completion" in raw else {}
            except ValueError as exc:
                raise BoardError("board_bad_input", str(exc), status=400) from exc
            raw_needs = raw.get("needs") or []
            if not isinstance(raw_needs, (list, tuple)):
                raise BoardError("board_bad_input", "needs must be a list of item ids or batch keys.", status=400)
            resolved_needs: list[str] = []
            for n in raw_needs:
                nstr = str(n or "").strip()
                if not nstr:
                    continue
                target_id = key_to_id.get(nstr, nstr)
                if target_id == iid:
                    raise BoardError("board_bad_input", "An item cannot depend on itself.", status=400)
                if target_id not in provisional and target_id not in key_to_id.values():
                    raise BoardError("board_bad_input", f"Unknown dependency in needs: {nstr}", status=400)
                if target_id not in resolved_needs:
                    resolved_needs.append(target_id)
            if len(resolved_needs) > _MAX_NEEDS:
                raise BoardError("board_bad_input", f"An item can have at most {_MAX_NEEDS} needs.", status=400)
            item = TaskBoardItem(
                item_id=iid,
                title=title,
                brief=brief,
                state="ready",
                needs=resolved_needs,
                for_bot=for_bot,
                priority=prio,
                labels=labels,
                completion=completion,
                goal_id=goal_id,
                task_key=task_key,
                message_links=message_links,
                created_by=str(created_by or "owner")[:80],
                created_at=now,
                updated_at=now,
            )
            provisional[iid] = item
            staged.append(item)

        for item in staged:
            if self._closes_cycle(provisional, item.item_id, item.needs):
                raise BoardError("board_cycle", "Those needs would create a dependency cycle.", status=409)
            item.state = "ready" if self._needs_met(item.needs, provisional) else "waiting"

        for item in staged:
            conn.execute(
                """INSERT INTO board_items(
                       item_id, title, brief, state, needs_json, for_bot, holder, holder_since,
                       attempts, question, later_at, later_note, later_count, result, priority,
                       labels_json, goal_id, task_key, message_links_json, created_by, created_at, updated_at, completion_json
                   ) VALUES (?, ?, ?, ?, ?, ?, '', 0.0, 0, '', NULL, '', 0, '', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.item_id,
                    item.title,
                    item.brief,
                    item.state,
                    json.dumps(item.needs),
                    item.for_bot,
                    item.priority,
                    json.dumps(item.labels),
                    item.goal_id,
                    item.task_key,
                    json.dumps(item.message_links),
                    item.created_by,
                    item.created_at,
                    item.updated_at,
                    json.dumps(item.completion),
                ),
            )
            self._record_event_locked(
                conn,
                item_id=item.item_id,
                event_type="created",
                actor=item.created_by,
                summary=f"Created task: {item.title}"[:240],
                payload={"state": item.state, "task_key": item.task_key, "for_bot": item.for_bot},
                now=now,
            )

        return staged

    def add_item(
        self,
        *,
        title: str,
        brief: str = "",
        needs: Sequence[str] = (),
        for_bot: str = "",
        priority: int = 2,
        labels: Mapping[str, str] | None = None,
        goal_id: str = "",
        task_key: str = "",
        message_links: Sequence[Mapping[str, Any]] = (),
        created_by: str = "owner",
    ) -> TaskBoardItem:
        return self.add_batch(
            [{
                "title": title,
                "brief": brief or title,
                "needs": list(needs),
                "for_bot": for_bot,
                "priority": priority,
                "labels": dict(labels or {}),
                "goal_id": goal_id,
                "task_key": task_key,
                "message_links": list(message_links),
            }],
            created_by=created_by,
        )[0]

    @staticmethod
    def _guard_review_completion(conn: sqlite3.Connection, item: TaskBoardItem, is_owner: bool, now: float) -> None:
        # A decision already closes the item atomically. A still-open item cannot
        # reuse that decision after reopen, release or a request for changes.
        explicit = conn.execute("SELECT 1 FROM board_reviews WHERE item_id = ? LIMIT 1", (item.item_id,)).fetchone()
        if not explicit and item.state == "for_review" and is_owner:
            # Preserve legacy manual acceptance, but never count it as independent QA.
            conn.execute(
                """INSERT INTO board_reviews(review_id,item_id,status,requested_by,reviewer,
                       summary,decided_by,created_at,decided_at)
                   VALUES (?,?,'approved',?,'owner','Legacy owner acceptance (not independent)',
                           'owner',?,?)""",
                (f"rev_{uuid.uuid4().hex[:10]}", item.item_id, item.created_by, now, now),
            )
            return
        if explicit or item.state == "for_review" or conn.execute(
            """SELECT 1 FROM board_events WHERE item_id = ? AND event_type = 'moved'
               AND json_extract(payload_json, '$.to_state') = 'for_review' LIMIT 1""",
            (item.item_id,),
        ).fetchone():
            raise BoardError("board_review_required", "Resolve the outstanding review before completion.", status=409)

    def _reopen_item_locked(self, conn: sqlite3.Connection, item: TaskBoardItem, now: float) -> None:
        if item.state in BOARD_OPEN_STATES:
            raise BoardError("board_bad_move", "Item is already open.")
        by_id = self._all_items_unlocked(conn)
        new_state = "ready" if self._needs_met(item.needs, by_id) else "waiting"
        for child in by_id.values():
            if item.item_id not in child.needs:
                continue
            pending = conn.execute(
                """UPDATE board_reviews SET status='superseded', decided_at=?
                   WHERE item_id=? AND status='pending'""", (now, child.item_id),
            ).rowcount
            if child.state in ("working", "needs_person", "for_review") or (
                pending and child.state in ("ready", "waiting")
            ):
                conn.execute(
                    """UPDATE board_items SET dependency_review='interrupted',
                       state=CASE WHEN state='working' THEN 'working' ELSE 'waiting' END,
                       holder=CASE WHEN state='working' THEN holder ELSE '' END,
                       holder_since=CASE WHEN state='working' THEN holder_since ELSE 0 END,
                       later_at=NULL, later_note='', question='', result='', verification_json='{}',
                       updated_at=? WHERE item_id=?""", (now, child.item_id),
                )
            elif child.state == "ready":
                conn.execute(
                    "UPDATE board_items SET state = 'waiting', updated_at = ? WHERE item_id = ?",
                    (now, child.item_id),
                )
        conn.execute(
            """UPDATE board_items
               SET state = ?, holder = '', holder_since = 0.0, attempts = 0,
                   later_at = NULL, later_note = '', later_count = 0, question = '',
                   result = '', verification_json = '{}', updated_at = ?
               WHERE item_id = ?""",
            (new_state, now, item.item_id),
        )

    def move(
        self,
        item_id: str,
        action: str,
        *,
        actor_kind: str = "dispatcher",  # owner | bot | dispatcher
        actor_id: str = "",
        bot_id: str = "",
        text: str = "",
        minutes: float | None = None,
        verification: Mapping[str, Any] | None = None,
        expected_attempt: int | None = None,
        now: float | None = None,
    ) -> TaskBoardItem:
        """Apply a validated state transition (OpenMausBot `applyMove` semantics)."""
        act = str(action or "").strip().lower()
        now = time.time() if now is None else float(now)
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Board item not found: {item_id}. Call task_board_list first to verify real tb_* IDs; do not pass markdown defect-register IDs.", status=404)
            item = _row_to_item(row)
            if expected_attempt is not None and item.attempts != int(expected_attempt):
                raise BoardError("board_stale_attempt", f"Stale attempt {expected_attempt} does not match current attempt {item.attempts}.", status=409)
            is_owner = actor_kind == "owner"
            is_disp = actor_kind == "dispatcher"
            is_holder = actor_kind == "bot" and bool(actor_id) and item.holder == actor_id

            if item.goal_id.startswith("plan_") and act in ("answer", "cancel", "reopen") and not is_owner:
                raise BoardError("board_bad_move", "Only the owner can answer, cancel, or reopen plan steps.")
            if item.goal_id and conn.execute(
                "SELECT 1 FROM plan_cancellations WHERE plan_id = ?", (item.goal_id,)
            ).fetchone():
                raise BoardError("board_bad_move", "This plan was cancelled.")
            if act in ("take", "wake") and item.goal_id:
                plan = conn.execute("SELECT state FROM work_plans WHERE plan_id = ?", (item.goal_id,)).fetchone()
                if plan is not None and plan["state"] != "active":
                    raise BoardError("board_plan_paused", "This plan is paused.")

            if act not in ("cancel", "reopen", "release", "failed", "request_changes"):
                self._require_dependencies(conn, item)
            if act == "take":
                if not is_disp or item.state != "ready":
                    raise BoardError("board_bad_move", f"Cannot take item in state {item.state}")
                who = str(bot_id or actor_id or "coder").strip()
                conn.execute(
                    """UPDATE board_items
                       SET state = 'working', holder = ?, holder_since = ?, attempts = attempts + 1,
                           dependency_review = CASE WHEN dependency_review = 'interrupted'
                                                    THEN 'required' ELSE dependency_review END,
                           question = '', later_at = NULL, later_note = '', updated_at = ?
                       WHERE item_id = ?""",
                    (who, now, now, item_id),
                )
            elif act == "done":
                if item.state not in BOARD_OPEN_STATES:
                    raise BoardError("board_bad_move", f"Item is already {item.state}")
                if not (is_owner or is_disp or is_holder):
                    raise BoardError("board_bad_move", "Only the owner or holding worker can mark done.")
                if row["dependency_review"]:
                    raise BoardError("board_review_required", "Changed dependencies require fresh review.")
                self._guard_review_completion(conn, item, is_owner, now)
                check = dict(verification or {"status": "not_requested"})
                if item.completion and (is_holder or check.get("status") != "verified"):
                    raise BoardError("board_unverified", "The work owner must verify the required files before completion.")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'done', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, verification_json = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or item.result)[:2000], json.dumps(check), now, item_id),
                )
                self._unlock_dependents(conn, now)
            elif act == "failed":
                if item.state != "working" or not (is_disp or is_holder or is_owner):
                    raise BoardError("board_bad_move", f"Cannot fail item in state {item.state}")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'failed', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, verification_json = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or "Stopped")[:2000], json.dumps(dict(verification or {})), now, item_id),
                )
            elif act == "ask":
                if item.state != "working" or not (is_holder or is_disp):
                    raise BoardError("board_bad_move", f"Cannot ask question in state {item.state}")
                q = str(text or "").strip()[:1000]
                if not q:
                    raise BoardError("board_bad_input", "Provide the question to ask the owner.", status=400)
                conn.execute(
                    """UPDATE board_items
                       SET state = 'needs_person', question = ?, later_at = NULL, later_note = '', updated_at = ?
                       WHERE item_id = ?""",
                    (q, now, item_id),
                )
            elif act == "answer":
                if item.state != "needs_person":
                    raise BoardError("board_bad_move", f"Item is {item.state}, not waiting on a question.")
                ans = str(text or "").strip()[:1000]
                if not ans:
                    raise BoardError("board_bad_input", "Provide an answer.", status=400)
                updated_brief = f"{item.brief}\n\n[Owner answered]: {ans}".strip()[:3000]
                # Return to ready with preferred holder preserved via for_bot so it dispatches immediately
                conn.execute(
                    """UPDATE board_items
                       SET state = 'ready', brief = ?, question = '', holder = '', holder_since = 0.0,
                           for_bot = COALESCE(NULLIF(for_bot, ''), ?), updated_at = ?
                       WHERE item_id = ?""",
                    (updated_brief, item.holder, now, item_id),
                )
            elif act == "later":
                if item.state != "working" or not (is_holder or is_disp):
                    raise BoardError("board_bad_move", f"Cannot set aside item in state {item.state}")
                note = str(text or "").strip()[:1000]
                if not note:
                    raise BoardError("board_bad_input", "Say what to check when waking up.", status=400)
                mins = float(minutes if minutes is not None else 5.0)
                mins = max(0.5, min(mins, 1440.0))
                if item.later_count >= _MAX_LATER:
                    conn.execute(
                        """UPDATE board_items
                           SET state = 'failed', holder = '', holder_since = 0.0, later_at = NULL,
                               result = ?, updated_at = ?
                           WHERE item_id = ?""",
                        (f"Stopped after setting aside {_MAX_LATER} times without finishing.", now, item_id),
                    )
                else:
                    wake_at = now + mins * 60.0
                    conn.execute(
                        """UPDATE board_items
                           SET state = 'working', later_at = ?, later_note = ?,
                               later_count = later_count + 1, updated_at = ?
                           WHERE item_id = ?""",
                        (wake_at, note, now, item_id),
                    )
            elif act == "wake":
                if item.state != "working" or item.later_at is None or not is_disp:
                    raise BoardError("board_bad_move", "Item is not scheduled for check-back.")
                who = str(bot_id or item.holder).strip()
                conn.execute(
                    """UPDATE board_items
                       SET later_at = NULL, holder = ?, holder_since = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (who, now, now, item_id),
                )
            elif act in ("submit_review", "for_review", "request_review"):
                if item.state == "working":
                    if not (is_holder or is_disp or is_owner):
                        raise BoardError("board_bad_move", "Only the owner or holding worker can submit for review.")
                elif item.state == "ready":
                    if not is_owner:
                        raise BoardError("board_bad_move", "Only the owner can move a ready item directly to review.")
                else:
                    raise BoardError("board_bad_move", f"Cannot submit item for review from state {item.state}")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'for_review', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or item.result)[:2000], now, item_id),
                )
            elif act in ("request_changes", "changes_requested"):
                if item.state != "for_review":
                    raise BoardError("board_bad_move", f"Item is {item.state}, not waiting for review.")
                if not (is_owner or is_disp):
                    raise BoardError("board_bad_move", "Only the owner or dispatcher can request changes.")
                feedback = str(text or "").strip()[:1000]
                updated_brief = (
                    f"{item.brief}\n\n[Review feedback]: {feedback}".strip()[:3000]
                    if feedback
                    else item.brief
                )
                conn.execute(
                    """UPDATE board_items
                       SET state = 'ready', brief = ?, holder = '', holder_since = 0.0,
                           question = '', later_at = NULL, later_note = '', updated_at = ?
                       WHERE item_id = ?""",
                    (updated_brief, now, item_id),
                )
            elif act == "release":
                if item.state not in ("working", "needs_person", "for_review"):
                    raise BoardError("board_bad_move", f"Cannot release item in state {item.state}")
                if item.state == "working" and item.attempts >= _MAX_TRIES:
                    conn.execute(
                        """UPDATE board_items
                           SET state = 'failed', holder = '', holder_since = 0.0, later_at = NULL,
                               result = ?, updated_at = ?
                           WHERE item_id = ?""",
                        (str(text or f"Stopped after {_MAX_TRIES} tries without settling."), now, item_id),
                    )
                else:
                    met = self._needs_met(item.needs, self._all_items_unlocked(conn))
                    conn.execute(
                        """UPDATE board_items
                           SET state = ?, holder = '', holder_since = 0.0, question = '',
                               later_at = NULL, later_note = '', updated_at = ?
                           WHERE item_id = ?""",
                        ("ready" if met else "waiting", now, item_id),
                    )
            elif act == "cancel":
                dismiss_failure = is_owner and item.state == "failed"
                if item.state not in BOARD_OPEN_STATES and not dismiss_failure:
                    raise BoardError("board_bad_move", f"Item is already {item.state}")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'cancelled', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (item.result if dismiss_failure else str(text or "Cancelled")[:1000], now, item_id),
                )
            elif act == "reopen":
                self._reopen_item_locked(conn, item, now)
            else:
                raise BoardError("board_bad_input", f"Unknown board move: {act}", status=400)

            updated = _row_to_item(
                conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            )
            move_actor = str(actor_id or bot_id or actor_kind or "owner").strip() or "owner"
            notify_title, notify_body = self._format_move_notification(item, updated, text)
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="moved",
                actor=move_actor,
                summary=f"Moved {item.state} -> {updated.state} ({act})"[:240],
                payload={
                    "action": act,
                    "from_state": item.state,
                    "to_state": updated.state,
                    "ledger_status": updated.ledger_status,
                    "text": str(text or "")[:400],
                },
                now=now,
                notify_title=notify_title,
                notify_body=notify_body,
            )
        self._emit_change()
        return updated

    @staticmethod
    def _format_move_notification(item: TaskBoardItem, updated: TaskBoardItem, text: str) -> tuple[str, str]:
        if updated.state == item.state or updated.state not in BOARD_NOTIFY_STATES:
            return "", ""
        labels = {
            "done": "done",
            "failed": "failed",
            "cancelled": "canceled",
            "needs_person": "blocked (needs input)",
            "for_review": "ready for review",
        }
        state_label = labels.get(updated.state, updated.ledger_status)
        return (
            f"Task {state_label}: {updated.title}"[:200],
            str(text or updated.question or updated.result or "")[:400],
        )

    def list_dependency_blocked_items(self, *, goal_id: str | None = None) -> list[dict[str, Any]]:
        """Return `waiting` items whose prerequisite in `needs` failed or was cancelled."""
        with self._lock, self._connect() as conn:
            by_id = self._all_items_unlocked(conn)
        blocked: list[dict[str, Any]] = []
        for it in by_id.values():
            if it.state != "waiting":
                continue
            if goal_id is not None and it.goal_id != goal_id:
                continue
            failed_deps = [
                dep_id
                for dep_id in it.needs
                if (dep := by_id.get(dep_id)) is None or dep.state in ("failed", "cancelled")
            ]
            if failed_deps:
                blocked.append({
                    "item_id": it.item_id,
                    "title": it.title,
                    "goal_id": it.goal_id,
                    "blocked_by": failed_deps,
                })
        return blocked

    def get(self, item_id: str) -> TaskBoardItem | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row is not None else None

    def get_by_key(self, task_key: str, *, include_closed: bool = True) -> TaskBoardItem | None:
        key = str(task_key or "").strip()
        if not key:
            return None
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM board_items WHERE task_key = ? ORDER BY updated_at DESC, created_at DESC",
                (key,),
            ).fetchall()
        items = [_row_to_item(r) for r in rows]
        for item in items:
            if item.state in BOARD_OPEN_STATES:
                return item
        return items[0] if (include_closed and items) else None

    def link_message(self, item_id: str, link: Mapping[str, Any]) -> TaskBoardItem:
        normalized = _normalize_single_message_link(link)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise BoardError(
                    "board_not_found",
                    f"Board item not found: {item_id}. Call task_board_list first to verify real tb_* IDs; do not pass markdown defect-register IDs.",
                    status=404,
                )
            item = _row_to_item(row)
            merged = normalize_message_links([*item.message_links, normalized])
            conn.execute(
                "UPDATE board_items SET message_links_json = ?, updated_at = ? WHERE item_id = ?",
                (json.dumps(merged), now, item_id),
            )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="message_linked",
                actor="owner",
                summary=f"Linked message ({normalized.get('channel') or 'chat'})"[:240],
                payload=dict(normalized),
                now=now,
            )
            updated = _row_to_item(
                conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            )
        self._emit_change()
        return updated


from .task_board_dispatch import (
    CheckBackItem,
    CheckBackStore,
    TaskBoardDispatcher,
    _BACKOFF_FLOORS_S,
    _HEX_OR_UUID_RE,
    _NUM_TOKEN_RE,
    _POLL_PREFIX_RE,
    _REL_RE,
    _TOMORROW_RE,
    _URL_HOST_RE,
    _compute_check_back_key,
    parse_check_back_when,
)
