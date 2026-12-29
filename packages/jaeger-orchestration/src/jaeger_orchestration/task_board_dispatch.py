"""Event-driven TaskBoardDispatcher and SQLite CheckBackStore (extracted from task_board.py)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Sequence

from .task_board_models import BoardError, TaskBoardItem

if TYPE_CHECKING:
    from .task_board import TaskBoard

logger = logging.getLogger(__name__)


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
        preferred_bot: Callable[[TaskBoardItem], str | None] | None = None,
        resolve_bot: Callable[[str], str | None] | None = None,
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
        self._preferred_bot = preferred_bot
        self._resolve_bot = resolve_bot
        self._max_concurrent = max(1, int(max_concurrent))
        self._lease_grace_s = max(5.0, float(lease_grace_s))
        self._poll_interval_s = max(2.0, float(poll_interval_s))
        self._lock = threading.RLock()
        self._running = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._last_continuation_audit: dict[str, Any] = {}
        self._last_unaccounted_goal_ids: frozenset[str] | None = None
        self._board.on_change(self.poke)

    def poke(self) -> None:
        """Request an immediate dispatch check (safe from any thread)."""
        loop = self._loop
        ev = self._wake_event
        if loop is not None and ev is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)

    @property
    def last_continuation_audit(self) -> dict[str, Any]:
        return dict(self._last_continuation_audit)

    def tick_once(self, *, now: float | None = None) -> dict[str, Any]:
        """Single synchronous dispatch pass (safe for tests and asyncio.to_thread)."""
        from .goal_continuation import audit_goal_continuation, reclaim_stale_board_claims

        with self._lock:
            t = now if now is not None else time.time()
            woken = 0
            started = 0

            # 1. Reconcile working items whose turn died without settling (bounded-retry stale-claim reclaim)
            pre_active_ids = [
                it.item_id for it in self._board.list_all_working_items() if self._is_item_active(it.item_id)
            ]
            reclaim_out = reclaim_stale_board_claims(
                self._board,
                active_item_ids=pre_active_ids,
                stale_after_s=self._lease_grace_s,
                now=t,
            )
            reconciled = len(reclaim_out["reclaimed"]) + len(reclaim_out["exhausted"])

            if not self._can_dispatch():
                return {"reconciled": reconciled, "woken": 0, "started": 0, "paused": True}

            working_now = [
                it for it in self._board.list_items(state="working")
                if it.later_at is None and self._is_item_active(it.item_id)
            ]
            active_slots = len(working_now)
            busy_bots = {it.holder for it in working_now if it.holder}
            all_bots = list(self._list_bots())

            def _match_bot(raw_bot: str) -> str:
                clean = str(raw_bot or "").strip()
                if not clean:
                    return ""
                if clean in all_bots:
                    return clean
                if self._resolve_bot is not None:
                    resolved = self._resolve_bot(clean)
                    if resolved and resolved in all_bots:
                        return resolved
                return ""

            # 2. Wake due `later` items back to their holder
            for item in self._board.list_items(state="working"):
                if active_slots >= self._max_concurrent:
                    break
                if item.later_at is None or item.later_at > t:
                    continue
                matched_holder = _match_bot(item.holder)
                bot = matched_holder if matched_holder else (all_bots[0] if all_bots else "")
                if not bot or bot in busy_bots or not self._is_bot_free(bot):
                    continue
                note = item.later_note or "Scheduled check-back is due."
                try:
                    woken_item = self._board.move(item.item_id, "wake", actor_kind="dispatcher", bot_id=bot, now=t)
                except BoardError:
                    logger.debug("Handled exception in task_board_dispatch", exc_info=True)
                    continue
                if self._start_item(woken_item, bot, note):
                    woken += 1
                    active_slots += 1
                    busy_bots.add(bot)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher", expected_attempt=woken_item.attempts, now=t)
                    except BoardError:
                        logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)

            # 3. Dispatch `ready` items to free bots (priority ASC, oldest first)
            for item in self._board.list_items(state="ready"):
                if active_slots >= self._max_concurrent:
                    break
                if self._is_item_active(item.item_id):
                    continue
                pinned = self._preferred_bot(item) if self._preferred_bot is not None else None
                if pinned:
                    matched_pin = _match_bot(pinned)
                    candidates = [matched_pin] if matched_pin else []
                else:
                    matched_for = _match_bot(item.for_bot)
                    candidates = [matched_for] if matched_for else all_bots
                chosen = ""
                for bot in candidates:
                    if bot not in busy_bots and self._is_bot_free(bot):
                        chosen = bot
                        break
                if not chosen:
                    continue
                try:
                    taken = self._board.move(item.item_id, "take", actor_kind="dispatcher", bot_id=chosen, now=t)
                except BoardError:
                    logger.debug("Handled exception in task_board_dispatch", exc_info=True)
                    continue
                if self._start_item(taken, chosen, ""):
                    started += 1
                    active_slots += 1
                    busy_bots.add(chosen)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher", expected_attempt=taken.attempts, now=t)
                    except BoardError:
                        logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)

            active_ids = [
                it.item_id for it in self._board.list_all_working_items() if self._is_item_active(it.item_id)
            ]
            continuation = audit_goal_continuation(
                self._board,
                active_item_ids=active_ids,
                stale_after_s=self._lease_grace_s,
                now=t,
            )
            self._last_continuation_audit = continuation
            orphaned_ids = [blocker["goal_id"] for blocker in continuation.get("orphaned_blockers", ())]
            for blocker in continuation.get("orphaned_blockers", ()):
                self._board.record_orphan_blocker(blocker["goal_id"], blocker["reason"], now=t)
            self._board.resolve_cleared_orphan_blockers(orphaned_ids, now=t)
            unaccounted = frozenset(str(g) for g in continuation.get("unaccounted_goal_ids", ()))
            if unaccounted != (self._last_unaccounted_goal_ids or frozenset()):
                if unaccounted:
                    logger.warning("Goal continuation unaccounted goals: %s", sorted(unaccounted))
                self._last_unaccounted_goal_ids = unaccounted
            return {
                "reconciled": reconciled,
                "reclaimed": reclaim_out["reclaimed"],
                "exhausted": reclaim_out["exhausted"],
                "woken": woken,
                "started": started,
                "active_slots": active_slots,
                "continuation": continuation,
            }

    async def _run_loop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake_event = asyncio.Event()
        stopped_ev = getattr(self, "_stopped_event", None)
        if stopped_ev is None:
            stopped_ev = threading.Event()
            self._stopped_event = stopped_ev
        stopped_ev.clear()
        try:
            while self._running:
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=self._poll_interval_s)
                    for _ in range(4):
                        if not (self._running and self._wake_event.is_set()):
                            break
                        self._wake_event.clear()
                        await asyncio.sleep(0.15)  # bounded trailing-edge debounce for burst transitions
                except asyncio.TimeoutError:
                    logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)
                if not self._running:
                    break
                try:
                    await asyncio.to_thread(self.tick_once)
                except (RuntimeError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
                    logger.warning("TaskBoardDispatcher tick failed: %s", exc)
        finally:
            stopped_ev.set()

    def start(self) -> asyncio.Task[None]:
        if self._task is not None and not self._task.done():
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="jaeger_task_board_dispatcher")
        return self._task

    async def stop(self) -> None:
        self._running = False
        self.poke()
        task = self._task
        if task is None:
            return
        try:
            task_loop = task.get_loop()
        except RuntimeError:
            self._task = None
            return
        current_loop = asyncio.get_running_loop()
        if task_loop is current_loop:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, RuntimeError):
                logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)
            self._task = None
            return
        if not task.done():
            if task_loop.is_running():
                try:
                    task_loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)
                stopped_ev = getattr(self, "_stopped_event", None)
                if stopped_ev is not None:
                    await asyncio.to_thread(stopped_ev.wait, 5.0)
            else:
                try:
                    task.cancel()
                except RuntimeError:
                    logger.debug("Suppressed exception in task_board_dispatch", exc_info=True)
        if task.done() or not task_loop.is_running():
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
    assignee: str = ""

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
                ("delivery_pending", "INTEGER NOT NULL DEFAULT 0"),
                ("assignee", "TEXT NOT NULL DEFAULT ''"),
                ("made_progress", "INTEGER NOT NULL DEFAULT 0"),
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
        assignee: str = "",
        made_progress: bool = False,
        max_attempts: int = 5,
        now: float | None = None,
    ) -> CheckBackItem:
        clean_note = str(note or "").strip()[:1000]
        if not clean_note:
            raise ValueError("note is required for check_back")
        t = now if now is not None else time.time()
        due_at = parse_check_back_when(when, now=t)
        clean_goal = str(goal_id or "").strip()[:100]
        clean_assignee = str(assignee or "").strip()[:80]
        progress_flag = 1 if made_progress else 0
        dkey = _compute_check_back_key(clean_note, goal_id=clean_goal, dedupe_key=dedupe_key)
        cap = max(1, min(int(max_attempts or 5), 10))
        hard_ceiling = max(cap * 4, 24)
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
                    floor_s = _BACKOFF_FLOORS_S[0] if made_progress else _BACKOFF_FLOORS_S[min(ex_attempt - 1, len(_BACKOFF_FLOORS_S) - 1)]
                    eff_due = max(due_at, t + floor_s)
                    conn.execute(
                        """UPDATE check_backs
                           SET when_text = ?, due_at = ?, note = ?, if_condition = ?,
                               session_id = COALESCE(NULLIF(?, ''), session_id),
                               goal_id = COALESCE(NULLIF(?, ''), goal_id), dedupe_key = ?,
                               assignee = COALESCE(NULLIF(?, ''), assignee),
                               made_progress = CASE WHEN ? = 1 THEN 1 ELSE made_progress END
                           WHERE check_id = ?""",
                        (str(when).strip()[:80], eff_due, clean_note, str(if_condition or "")[:300],
                         str(session_id or "").strip(), clean_goal, dkey, clean_assignee, progress_flag, str(existing["check_id"])),
                    )
                    row = conn.execute("SELECT * FROM check_backs WHERE check_id = ?", (str(existing["check_id"]),)).fetchone()
                    return self._row_to_item(row)

            # 2. Progress-aware chain cap & backoff over recent fired check-backs (last 2 hours)
            window_start = t - 7200.0
            recent_rows = conn.execute(
                """SELECT made_progress FROM check_backs
                   WHERE status = 'fired' AND fired_at >= ? AND dedupe_key = ?
                   ORDER BY fired_at DESC""",
                (window_start, dkey),
            ).fetchall()
            if len(recent_rows) >= hard_ceiling:
                raise ValueError(
                    f"Check-back safety ceiling reached ({hard_ceiling} runs in 2h for '{dkey[:60]}'). "
                    "Escalate to owner or pause the goal instead of polling again."
                )
            stalled_streak = 0
            if not made_progress:
                for rr in recent_rows:
                    if int(rr["made_progress"] or 0):
                        break
                    stalled_streak += 1
            attempt = stalled_streak + 1
            if attempt > cap:
                raise ValueError(
                    f"Check-back chain cap reached ({cap} attempts in 2h for '{dkey[:60]}'). "
                    "Escalate to owner or pause the goal instead of polling again."
                )
            floor_s = _BACKOFF_FLOORS_S[0] if made_progress else _BACKOFF_FLOORS_S[min(attempt - 1, len(_BACKOFF_FLOORS_S) - 1)]
            eff_due = max(due_at, t + floor_s)

            pending = int(
                conn.execute("SELECT COUNT(*) AS c FROM check_backs WHERE status = 'pending'").fetchone()["c"]
            )
            if pending >= 15:
                raise ValueError("At most 15 pending check-backs are allowed.")
            conn.execute(
                """INSERT INTO check_backs(
                       check_id, session_id, when_text, due_at, note, if_condition,
                       status, created_at, goal_id, dedupe_key, attempt, max_attempts, assignee, made_progress
                   ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)""",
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
                    clean_assignee,
                    progress_flag,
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
            assignee=str(row["assignee"]) if "assignee" in keys and row["assignee"] is not None else "",
        )

    def claim_due(
        self,
        *,
        now: float | None = None,
        limit: int = 5,
        durable_handoff: bool = False,
        skip_goal_ids: set[str] | frozenset[str] = frozenset(),
    ) -> list[CheckBackItem]:
        t = now if now is not None else time.time()
        cap = max(1, min(int(limit), 20))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM check_backs
                   WHERE (status = 'pending' AND due_at <= ?) OR (status = 'fired' AND delivery_pending = ?)
                   ORDER BY due_at ASC LIMIT ?""",
                (t, 1 if durable_handoff else -1, max(cap, 100) if skip_goal_ids else cap),
            ).fetchall()
            claimed: list[CheckBackItem] = []
            for r in rows:
                if len(claimed) >= cap:
                    break
                item = self._row_to_item(r)
                if item.goal_id and item.goal_id in skip_goal_ids:
                    continue
                if item.status == "pending":
                    conn.execute(
                        "UPDATE check_backs SET status = 'fired', fired_at = ?, delivery_pending = ? WHERE check_id = ?",
                        (t, int(durable_handoff), item.check_id),
                    )
                    item.status = "fired"
                    item.fired_at = t
                claimed.append(item)
        return claimed

    def acknowledge_handoff(self, check_id: str) -> None:
        """The receiving assignment was persisted (or its goal was explicitly stopped)."""
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE check_backs SET delivery_pending = 0 WHERE check_id = ?", (check_id,))

    def cancel(self, check_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """UPDATE check_backs SET status = 'cancelled', delivery_pending = 0
                   WHERE check_id = ? AND (status = 'pending' OR delivery_pending = 1)""",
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
                """UPDATE check_backs SET status = 'cancelled', delivery_pending = 0
                   WHERE (status = 'pending' OR delivery_pending = 1) AND goal_id = ?""",
                (clean,),
            )
            return int(cur.rowcount or 0)

    def cancel_all_pending(self) -> int:
        """Cancel every pending check-back (used by emergency stop / owner halt)."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("""UPDATE check_backs SET status = 'cancelled', delivery_pending = 0
                                  WHERE status = 'pending' OR delivery_pending = 1""")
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
                    (max(1, min(int(limit), 100)),),
                ).fetchall()
        return [self._row_to_item(r) for r in rows]
