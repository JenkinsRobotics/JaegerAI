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

import asyncio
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
from typing import Any, Callable, Iterator, Mapping, Sequence

__all__ = [
    "BOARD_OPEN_STATES",
    "BOARD_TERMINAL_STATES",
    "BoardError",
    "CheckBackItem",
    "CheckBackStore",
    "TaskBoard",
    "TaskBoardDispatcher",
    "TaskBoardItem",
    "parse_check_back_when",
]

BOARD_OPEN_STATES = frozenset({"waiting", "ready", "working", "needs_person"})
BOARD_TERMINAL_STATES = frozenset({"done", "failed", "cancelled"})
_MAX_NEEDS = 10
_MAX_TRIES = 3
_MAX_LATER = 20


class BoardError(ValueError):
    """Structured board rule violation (400 bad_input / 404 not_found / 409 bad_move / 409 cycle)."""

    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class TaskBoardItem:
    item_id: str
    title: str
    brief: str = ""
    state: str = "ready"  # waiting | ready | working | needs_person | done | failed | cancelled
    needs: list[str] = field(default_factory=list)
    for_bot: str = ""
    holder: str = ""
    holder_since: float = 0.0
    attempts: int = 0
    question: str = ""
    later_at: float | None = None
    later_note: str = ""
    later_count: int = 0
    result: str = ""
    priority: int = 2
    labels: dict[str, str] = field(default_factory=dict)
    goal_id: str = ""
    created_by: str = "owner"
    created_at: float = 0.0
    updated_at: float = 0.0

    def human_status(self, *, now: float | None = None) -> str:
        """Plain-English status pill (OpenMausBot DESIGN.md style)."""
        if self.state in ("waiting", "ready"):
            return "Up next"
        if self.state == "working":
            if self.later_at is not None:
                t = now if now is not None else time.time()
                rem_min = max(1, int(round((self.later_at - t) / 60.0)))
                return f"Check back in {rem_min}m"
            who = self.holder.replace("_", " ").title() if self.holder else "Worker"
            return f"{who} working"
        if self.state == "needs_person":
            return "Needs you"
        if self.state == "done":
            return "Done"
        if self.state == "failed":
            return "Stopped"
        return "Cancelled"

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        d = asdict(self)
        d["human_status"] = self.human_status(now=now)
        return d


def _row_to_item(row: sqlite3.Row) -> TaskBoardItem:
    return TaskBoardItem(
        item_id=str(row["item_id"]),
        title=str(row["title"]),
        brief=str(row["brief"]),
        state=str(row["state"]),
        needs=json.loads(row["needs_json"] or "[]"),
        for_bot=str(row["for_bot"]),
        holder=str(row["holder"]),
        holder_since=float(row["holder_since"] or 0.0),
        attempts=int(row["attempts"] or 0),
        question=str(row["question"]),
        later_at=float(row["later_at"]) if row["later_at"] is not None else None,
        later_note=str(row["later_note"]),
        later_count=int(row["later_count"] or 0),
        result=str(row["result"]),
        priority=int(row["priority"] or 2),
        labels=json.loads(row["labels_json"] or "{}"),
        goal_id=str(row["goal_id"]),
        created_by=str(row["created_by"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )


class TaskBoard:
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
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS board_items (
                    item_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    brief TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'ready',
                    needs_json TEXT NOT NULL DEFAULT '[]',
                    for_bot TEXT NOT NULL DEFAULT '',
                    holder TEXT NOT NULL DEFAULT '',
                    holder_since REAL NOT NULL DEFAULT 0.0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    question TEXT NOT NULL DEFAULT '',
                    later_at REAL,
                    later_note TEXT NOT NULL DEFAULT '',
                    later_count INTEGER NOT NULL DEFAULT 0,
                    result TEXT NOT NULL DEFAULT '',
                    priority INTEGER NOT NULL DEFAULT 2,
                    labels_json TEXT NOT NULL DEFAULT '{}',
                    goal_id TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL DEFAULT 'owner',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_items_state ON board_items(state, priority ASC, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_board_items_goal ON board_items(goal_id);
                """
            )

    def on_change(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _emit_change(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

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

    def _unlock_dependents(self, conn: sqlite3.Connection, now: float) -> list[str]:
        by_id = self._all_items_unlocked(conn)
        unlocked: list[str] = []
        for item in by_id.values():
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
        if not specs:
            raise BoardError("board_bad_input", "Provide at least one task item.", status=400)
        if len(specs) > 15:
            raise BoardError("board_bad_input", "At most 15 items per batch.", status=400)

        now = time.time()
        with self._lock, self._connect() as conn:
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
            staged: list[TaskBoardItem] = []
            for iid, raw in allocated:
                title = " ".join(str(raw.get("title") or "").split()).strip()[:140]
                brief = str(raw.get("brief") or title).strip()[:3000]
                for_bot = str(raw.get("for_bot") or raw.get("for") or "").strip()[:64]
                prio = max(1, min(int(raw.get("priority") or 2), 3))
                goal_id = str(raw.get("goal_id") or "").strip()[:80]
                raw_labels = raw.get("labels") if isinstance(raw.get("labels"), Mapping) else {}
                labels = {str(k)[:32]: str(v)[:80] for k, v in list(raw_labels.items())[:12]}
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
                    goal_id=goal_id,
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
                           labels_json, goal_id, created_by, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, '', 0.0, 0, '', NULL, '', 0, '', ?, ?, ?, ?, ?, ?)""",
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
                        item.created_by,
                        item.created_at,
                        item.updated_at,
                    ),
                )

        self._emit_change()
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
            }],
            created_by=created_by,
        )[0]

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
    ) -> TaskBoardItem:
        """Apply a validated state transition (OpenMausBot `applyMove` semantics)."""
        act = str(action or "").strip().lower()
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Board item not found: {item_id}", status=404)
            item = _row_to_item(row)
            is_owner = actor_kind == "owner"
            is_disp = actor_kind == "dispatcher"
            is_holder = actor_kind == "bot" and bool(actor_id) and item.holder == actor_id

            if act == "take":
                if not is_disp or item.state != "ready":
                    raise BoardError("board_bad_move", f"Cannot take item in state {item.state}")
                who = str(bot_id or actor_id or "coder").strip()
                conn.execute(
                    """UPDATE board_items
                       SET state = 'working', holder = ?, holder_since = ?, attempts = attempts + 1,
                           question = '', later_at = NULL, later_note = '', updated_at = ?
                       WHERE item_id = ?""",
                    (who, now, now, item_id),
                )
            elif act == "done":
                if item.state not in BOARD_OPEN_STATES:
                    raise BoardError("board_bad_move", f"Item is already {item.state}")
                if not (is_owner or is_disp or is_holder):
                    raise BoardError("board_bad_move", "Only the owner or holding worker can mark done.")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'done', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or item.result)[:2000], now, item_id),
                )
                self._unlock_dependents(conn, now)
            elif act == "failed":
                if item.state != "working" or not (is_disp or is_holder or is_owner):
                    raise BoardError("board_bad_move", f"Cannot fail item in state {item.state}")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'failed', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or "Stopped")[:2000], now, item_id),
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
                conn.execute(
                    """UPDATE board_items
                       SET later_at = NULL, holder_since = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (now, now, item_id),
                )
            elif act == "release":
                if item.state not in ("working", "needs_person"):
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
                    conn.execute(
                        """UPDATE board_items
                           SET state = 'ready', holder = '', holder_since = 0.0, question = '',
                               later_at = NULL, later_note = '', updated_at = ?
                           WHERE item_id = ?""",
                        (now, item_id),
                    )
            elif act == "cancel":
                if item.state not in BOARD_OPEN_STATES:
                    raise BoardError("board_bad_move", f"Item is already {item.state}")
                conn.execute(
                    """UPDATE board_items
                       SET state = 'cancelled', holder = '', holder_since = 0.0, question = '',
                           later_at = NULL, later_note = '', result = ?, updated_at = ?
                       WHERE item_id = ?""",
                    (str(text or "Cancelled")[:1000], now, item_id),
                )
            elif act == "reopen":
                if item.state in BOARD_OPEN_STATES:
                    raise BoardError("board_bad_move", "Item is already open.")
                by_id = self._all_items_unlocked(conn)
                new_state = "ready" if self._needs_met(item.needs, by_id) else "waiting"
                conn.execute(
                    """UPDATE board_items
                       SET state = ?, holder = '', holder_since = 0.0, attempts = 0,
                           later_at = NULL, later_note = '', later_count = 0, question = '',
                           result = '', updated_at = ?
                       WHERE item_id = ?""",
                    (new_state, now, item_id),
                )
            else:
                raise BoardError("board_bad_input", f"Unknown board move: {act}", status=400)

            updated = _row_to_item(
                conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            )
        self._emit_change()
        return updated

    def get(self, item_id: str) -> TaskBoardItem | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row is not None else None

    def list_items(
        self,
        *,
        state: str | Sequence[str] | None = None,
        goal_id: str | None = None,
        limit: int = 80,
    ) -> list[TaskBoardItem]:
        clauses: list[str] = []
        params: list[Any] = []
        if state is not None:
            if isinstance(state, str):
                clauses.append("state = ?")
                params.append(state)
            else:
                sts = [str(s) for s in state if str(s)]
                if sts:
                    clauses.append(f"state IN ({','.join('?' for _ in sts)})")
                    params.extend(sts)
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 250)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM board_items {where} ORDER BY priority ASC, created_at ASC LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_item(r) for r in rows]


class TaskBoardDispatcher:
    """Event-driven dispatcher: pokes immediately on changes, wakes `later` items, enforces leases."""

    def __init__(
        self,
        *,
        board: TaskBoard,
        list_bots: Callable[[], Sequence[str]],
        is_bot_free: Callable[[str], bool],
        is_item_active: Callable[[str], bool],
        start_item: Callable[[TaskBoardItem, str, str], bool],
        can_dispatch: Callable[[], bool] | None = None,
        max_concurrent: int = 2,
        lease_grace_s: float = 25.0,
        poll_interval_s: float = 10.0,
    ) -> None:
        self._board = board
        self._list_bots = list_bots
        self._is_bot_free = is_bot_free
        self._is_item_active = is_item_active
        self._start_item = start_item
        self._can_dispatch = can_dispatch or (lambda: True)
        self._max_concurrent = max(1, int(max_concurrent))
        self._lease_grace_s = max(5.0, float(lease_grace_s))
        self._poll_interval_s = max(2.0, float(poll_interval_s))
        self._lock = threading.RLock()
        self._running = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._board.on_change(self.poke)

    def poke(self) -> None:
        """Request an immediate dispatch check (safe from any thread)."""
        loop = self._loop
        ev = self._wake_event
        if loop is not None and ev is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def tick_once(self, *, now: float | None = None) -> dict[str, Any]:
        """Single synchronous dispatch pass (safe for tests and asyncio.to_thread)."""
        with self._lock:
            t = now if now is not None else time.time()
            reconciled = 0
            woken = 0
            started = 0

            # 1. Reconcile working items whose turn died without settling (lease expired)
            for item in self._board.list_items(state="working"):
                if item.later_at is not None:
                    continue
                if (t - item.holder_since) < self._lease_grace_s:
                    continue
                if self._is_item_active(item.item_id):
                    continue
                try:
                    self._board.move(item.item_id, "release", actor_kind="dispatcher")
                    reconciled += 1
                except BoardError:
                    pass

            if not self._can_dispatch():
                return {"reconciled": reconciled, "woken": 0, "started": 0, "paused": True}

            working_now = [
                it for it in self._board.list_items(state="working")
                if it.later_at is None and self._is_item_active(it.item_id)
            ]
            active_slots = len(working_now)
            busy_bots = {it.holder for it in working_now if it.holder}
            all_bots = list(self._list_bots())

            # 2. Wake due `later` items back to their holder
            for item in self._board.list_items(state="working"):
                if active_slots >= self._max_concurrent:
                    break
                if item.later_at is None or item.later_at > t:
                    continue
                bot = item.holder if (item.holder and item.holder in all_bots) else (all_bots[0] if all_bots else "")
                if not bot or bot in busy_bots or not self._is_bot_free(bot):
                    continue
                note = item.later_note or "Scheduled check-back is due."
                try:
                    woken_item = self._board.move(item.item_id, "wake", actor_kind="dispatcher")
                except BoardError:
                    continue
                if self._start_item(woken_item, bot, note):
                    woken += 1
                    active_slots += 1
                    busy_bots.add(bot)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher")
                    except BoardError:
                        pass

            # 3. Dispatch `ready` items to free bots (priority ASC, oldest first)
            for item in self._board.list_items(state="ready"):
                if active_slots >= self._max_concurrent:
                    break
                if self._is_item_active(item.item_id):
                    continue
                candidates = [item.for_bot] if (item.for_bot and item.for_bot in all_bots) else all_bots
                chosen = ""
                for bot in candidates:
                    if bot not in busy_bots and self._is_bot_free(bot):
                        chosen = bot
                        break
                if not chosen:
                    continue
                try:
                    taken = self._board.move(item.item_id, "take", actor_kind="dispatcher", bot_id=chosen)
                except BoardError:
                    continue
                if self._start_item(taken, chosen, ""):
                    started += 1
                    active_slots += 1
                    busy_bots.add(chosen)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher")
                    except BoardError:
                        pass

            return {"reconciled": reconciled, "woken": woken, "started": started, "active_slots": active_slots}

    async def _run_loop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake_event = asyncio.Event()
        while self._running:
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=self._poll_interval_s)
                self._wake_event.clear()
                await asyncio.sleep(0.15)  # brief debounce for batch adds
            except asyncio.TimeoutError:
                pass
            if not self._running:
                break
            try:
                await asyncio.to_thread(self.tick_once)
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> asyncio.Task[None]:
        if self._task is not None and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="jaeger_task_board_dispatcher")
        return self._task

    async def stop(self) -> None:
        self._running = False
        self.poke()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


@dataclass
class CheckBackItem:
    check_id: str
    session_id: str
    when_text: str
    due_at: float
    note: str
    if_condition: str = ""
    status: str = "pending"  # pending | fired | cancelled
    created_at: float = 0.0
    fired_at: float | None = None
    goal_id: str = ""
    dedupe_key: str = ""
    attempt: int = 1
    max_attempts: int = 5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_HEX_OR_UUID_RE = re.compile(r"\b[0-9a-f]{7,}\b|\b[0-9a-f]{8}-[0-9a-f-]{27}\b", re.IGNORECASE)
_URL_HOST_RE = re.compile(r"https?://([a-zA-Z0-9._-]+(?::\d+)?)(/[a-zA-Z0-9._/-]*)?", re.IGNORECASE)
_NUM_TOKEN_RE = re.compile(r"#?\b\d+\b")
_POLL_PREFIX_RE = re.compile(r"^(?:re-?poll|final\s+poll|poll|check(?:\s+back)?|re-?run|verify|watch)\b[:\s-]*", re.IGNORECASE)
_BACKOFF_FLOORS_S: tuple[float, ...] = (30.0, 300.0, 900.0, 1800.0, 3600.0)


def _compute_check_back_key(note: str, *, goal_id: str = "", dedupe_key: str = "") -> str:
    """Build a stable semantic dedupe key so rephrased polls of the same target collapse together."""
    if dedupe_key and dedupe_key.strip():
        return " ".join(dedupe_key.lower().split())[:120]
    raw = str(note or "").strip()
    urls = _URL_HOST_RE.findall(raw)
    if urls:
        host, path = urls[0]
        base_path = "/" + "/".join(seg for seg in (path or "").split("/")[:2] if seg and not _HEX_OR_UUID_RE.fullmatch(seg))
        prefix = f"goal:{goal_id.strip().lower()}|" if goal_id.strip() else ""
        return f"{prefix}url:{host.lower()}{base_path.lower()}"[:120]
    cleaned = _POLL_PREFIX_RE.sub("", raw)
    cleaned = _HEX_OR_UUID_RE.sub("<id>", cleaned)
    cleaned = _NUM_TOKEN_RE.sub("<n>", cleaned)
    tokens = re.findall(r"[a-z0-9_./:-]{3,}", cleaned.lower())
    stem = " ".join(tokens[:8]) or " ".join(raw.lower().split())[:80]
    if goal_id.strip():
        return f"goal:{goal_id.strip().lower()}|{stem}"[:120]
    return stem[:120]


_REL_RE = re.compile(
    r"^\s*(?:in\s+)?(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\s*$",
    re.IGNORECASE,
)
_TOMORROW_RE = re.compile(r"^\s*tomorrow(?:\s+at)?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.IGNORECASE)


def parse_check_back_when(when: str, *, now: float | None = None) -> float:
    """Parse natural check-back timing ('in 10 minutes', 'in 2h', 'tomorrow 9am', ISO) into epoch seconds."""
    t = now if now is not None else time.time()
    raw = str(when or "").strip()
    if not raw:
        raise ValueError("Provide a check-back time such as 'in 10 minutes' or 'in 2 hours'.")

    m = _REL_RE.match(raw)
    if m:
        val = float(m.group(1))
        unit = m.group(2).lower()
        mult = 1.0 if unit.startswith("s") else (60.0 if unit.startswith("m") else (3600.0 if unit.startswith("h") else 86400.0))
        delta = val * mult
        if delta < 30.0:
            delta = 30.0
        if delta > 90.0 * 86400.0:
            raise ValueError("Check-back cannot be more than 90 days ahead.")
        return t + delta

    tm = _TOMORROW_RE.match(raw)
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        ampm = (tm.group(3) or "").lower()
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        base = datetime.fromtimestamp(t) + timedelta(days=1)
        target = base.replace(hour=min(23, hour), minute=min(59, minute), second=0, microsecond=0)
        return target.timestamp()

    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        ts = dt.timestamp()
        if ts <= t:
            raise ValueError("Check-back time must be in the future.")
        return ts
    except ValueError as exc:
        raise ValueError(f"Unrecognized check-back time '{raw}'. Try 'in 10 minutes', 'in 2 hours', or 'tomorrow 9am'.") from exc


class CheckBackStore:
    """SQLite WAL one-shot check-back reminders for long builds/renders (OpenMausBot check_back pattern)."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "check_backs.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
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
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS check_backs (
                    check_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    when_text TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    note TEXT NOT NULL,
                    if_condition TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    fired_at REAL,
                    goal_id TEXT NOT NULL DEFAULT '',
                    dedupe_key TEXT NOT NULL DEFAULT '',
                    attempt INTEGER NOT NULL DEFAULT 1,
                    max_attempts INTEGER NOT NULL DEFAULT 5
                );
                CREATE INDEX IF NOT EXISTS idx_check_backs_due ON check_backs(status, due_at ASC);
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(check_backs)").fetchall()}
            migrations = (
                ("goal_id", "TEXT NOT NULL DEFAULT ''"),
                ("dedupe_key", "TEXT NOT NULL DEFAULT ''"),
                ("attempt", "INTEGER NOT NULL DEFAULT 1"),
                ("max_attempts", "INTEGER NOT NULL DEFAULT 5"),
            )
            for col_name, col_def in migrations:
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE check_backs ADD COLUMN {col_name} {col_def}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_check_backs_goal ON check_backs(goal_id, status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_check_backs_key ON check_backs(dedupe_key, status, fired_at DESC)")

    def schedule(
        self,
        *,
        when: str,
        note: str,
        session_id: str = "sess_jaeger_chat",
        if_condition: str = "",
        goal_id: str = "",
        dedupe_key: str = "",
        max_attempts: int = 5,
        now: float | None = None,
    ) -> CheckBackItem:
        clean_note = str(note or "").strip()[:1000]
        if not clean_note:
            raise ValueError("note is required for check_back")
        t = now if now is not None else time.time()
        due_at = parse_check_back_when(when, now=t)
        clean_goal = str(goal_id or "").strip()[:100]
        dkey = _compute_check_back_key(clean_note, goal_id=clean_goal, dedupe_key=dedupe_key)
        cap = max(1, min(int(max_attempts or 5), 10))
        cid = f"cb_{uuid.uuid4().hex[:8]}"
        with self._lock, self._connect() as conn:
            # 1. Semantic dedupe against any existing pending check-back targeting the same resource/goal
            for existing in conn.execute("SELECT * FROM check_backs WHERE status = 'pending'").fetchall():
                ex_dkey = str(existing["dedupe_key"] or "").strip() or _compute_check_back_key(
                    str(existing["note"] or ""),
                    goal_id=str(existing["goal_id"] or ""),
                )
                if ex_dkey == dkey:
                    ex_attempt = max(1, int(existing["attempt"] or 1))
                    floor_s = _BACKOFF_FLOORS_S[min(ex_attempt - 1, len(_BACKOFF_FLOORS_S) - 1)]
                    eff_due = max(due_at, t + floor_s)
                    conn.execute(
                        """UPDATE check_backs
                           SET when_text = ?, due_at = ?, note = ?, if_condition = ?,
                               goal_id = COALESCE(NULLIF(?, ''), goal_id), dedupe_key = ?
                           WHERE check_id = ?""",
                        (str(when).strip()[:80], eff_due, clean_note, str(if_condition or "")[:300], clean_goal, dkey, str(existing["check_id"])),
                    )
                    row = conn.execute("SELECT * FROM check_backs WHERE check_id = ?", (str(existing["check_id"]),)).fetchone()
                    return self._row_to_item(row)

            # 2. Chain retry cap & exponential backoff over recent fired check-backs (last 2 hours)
            window_start = t - 7200.0
            recent_fired = int(
                conn.execute(
                    """SELECT COUNT(*) AS c FROM check_backs
                       WHERE status = 'fired' AND fired_at >= ? AND dedupe_key = ?""",
                    (window_start, dkey),
                ).fetchone()["c"]
            )
            attempt = recent_fired + 1
            if attempt > cap:
                raise ValueError(
                    f"Check-back chain cap reached ({cap} attempts in 2h for '{dkey[:60]}'). "
                    "Escalate to owner or pause the goal instead of polling again."
                )
            floor_s = _BACKOFF_FLOORS_S[min(attempt - 1, len(_BACKOFF_FLOORS_S) - 1)]
            eff_due = max(due_at, t + floor_s)

            pending = int(
                conn.execute("SELECT COUNT(*) AS c FROM check_backs WHERE status = 'pending'").fetchone()["c"]
            )
            if pending >= 15:
                raise ValueError("At most 15 pending check-backs are allowed.")
            conn.execute(
                """INSERT INTO check_backs(
                       check_id, session_id, when_text, due_at, note, if_condition,
                       status, created_at, goal_id, dedupe_key, attempt, max_attempts
                   ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)""",
                (
                    cid,
                    str(session_id or "sess_jaeger_chat"),
                    str(when).strip()[:80],
                    eff_due,
                    clean_note,
                    str(if_condition or "")[:300],
                    t,
                    clean_goal,
                    dkey,
                    attempt,
                    cap,
                ),
            )
            row = conn.execute("SELECT * FROM check_backs WHERE check_id = ?", (cid,)).fetchone()
        return self._row_to_item(row)

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> CheckBackItem:
        keys = set(row.keys())
        return CheckBackItem(
            check_id=str(row["check_id"]),
            session_id=str(row["session_id"]),
            when_text=str(row["when_text"]),
            due_at=float(row["due_at"]),
            note=str(row["note"]),
            if_condition=str(row["if_condition"]),
            status=str(row["status"]),
            created_at=float(row["created_at"]),
            fired_at=float(row["fired_at"]) if row["fired_at"] is not None else None,
            goal_id=str(row["goal_id"]) if "goal_id" in keys and row["goal_id"] is not None else "",
            dedupe_key=str(row["dedupe_key"]) if "dedupe_key" in keys and row["dedupe_key"] is not None else "",
            attempt=int(row["attempt"]) if "attempt" in keys and row["attempt"] is not None else 1,
            max_attempts=int(row["max_attempts"]) if "max_attempts" in keys and row["max_attempts"] is not None else 5,
        )

    def claim_due(self, *, now: float | None = None, limit: int = 5) -> list[CheckBackItem]:
        t = now if now is not None else time.time()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM check_backs WHERE status = 'pending' AND due_at <= ? ORDER BY due_at ASC LIMIT ?",
                (t, max(1, min(int(limit), 20))),
            ).fetchall()
            claimed: list[CheckBackItem] = []
            for r in rows:
                conn.execute(
                    "UPDATE check_backs SET status = 'fired', fired_at = ? WHERE check_id = ?",
                    (t, str(r["check_id"])),
                )
                item = self._row_to_item(r)
                item.status = "fired"
                item.fired_at = t
                claimed.append(item)
        return claimed

    def cancel(self, check_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE check_backs SET status = 'cancelled' WHERE check_id = ? AND status = 'pending'",
                (check_id,),
            )
            return cur.rowcount > 0

    def cancel_for_goal(self, goal_id: str) -> int:
        """Cancel all pending check-backs linked to a goal_id."""
        clean = str(goal_id or "").strip()
        if not clean:
            return 0
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE check_backs SET status = 'cancelled' WHERE status = 'pending' AND goal_id = ?",
                (clean,),
            )
            return int(cur.rowcount or 0)

    def cancel_all_pending(self) -> int:
        """Cancel every pending check-back (used by emergency stop / owner halt)."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE check_backs SET status = 'cancelled' WHERE status = 'pending'")
            return int(cur.rowcount or 0)

    def list_items(self, *, status: str | None = "pending", limit: int = 30) -> list[CheckBackItem]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM check_backs WHERE status = ? ORDER BY due_at ASC LIMIT ?",
                    (status, max(1, min(int(limit), 100))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM check_backs ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(int(limit), 100))),
                ).fetchall()
        return [self._row_to_item(r) for r in rows]
