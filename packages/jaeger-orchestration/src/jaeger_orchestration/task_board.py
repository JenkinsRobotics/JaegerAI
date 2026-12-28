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

BOARD_OPEN_STATES = frozenset({"waiting", "ready", "working", "needs_person", "for_review"})
BOARD_COMMENT_KINDS = frozenset({"comment", "review", "status", "system"})
BOARD_REVIEW_STATUSES = frozenset({"pending", "approved", "changes_requested", "superseded"})
BOARD_NOTIFY_STATES = frozenset({"for_review", "needs_person", "done", "failed", "cancelled"})
BOARD_TERMINAL_STATES = frozenset({"done", "failed", "cancelled"})
LEDGER_STATUSES: tuple[str, ...] = ("queued", "in_progress", "for_review", "done", "canceled")
BOARD_STATE_TO_LEDGER_STATUS: dict[str, str] = {
    "waiting": "queued",
    "ready": "queued",
    "working": "in_progress",
    "needs_person": "in_progress",
    "for_review": "for_review",
    "done": "done",
    "failed": "canceled",
    "cancelled": "canceled",
}
_LEDGER_STATUS_ALIASES: dict[str, str] = {
    "queued": "queued",
    "waiting": "queued",
    "ready": "queued",
    "in_progress": "in_progress",
    "in-progress": "in_progress",
    "working": "in_progress",
    "for_review": "for_review",
    "for-review": "for_review",
    "review": "for_review",
    "done": "done",
    "canceled": "canceled",
    "cancelled": "canceled",
}
_MAX_MESSAGE_LINKS = 20


def normalize_ledger_status(raw: str) -> str:
    norm = str(raw or "").strip().lower()
    mapped = _LEDGER_STATUS_ALIASES.get(norm)
    if mapped is None:
        raise BoardError(
            "board_bad_input",
            f"Unsupported ledger status '{raw}'. Expected one of: {', '.join(LEDGER_STATUSES)}.",
            status=400,
        )
    return mapped


def ledger_status_to_states(ledger_status: str) -> tuple[str, ...]:
    canonical = normalize_ledger_status(ledger_status)
    return tuple(state for state, status in BOARD_STATE_TO_LEDGER_STATUS.items() if status == canonical)


def _normalize_single_message_link(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise BoardError("board_bad_input", "Each message link must be an object.", status=400)
    session_id = str(raw.get("session_id") or "").strip()[:120]
    message_id = str(raw.get("message_id") or "").strip()[:120]
    channel = str(raw.get("channel") or "").strip()[:64]
    label = str(raw.get("label") or "").strip()[:140]
    url = str(raw.get("url") or "").strip()[:500]
    if not (session_id or message_id or url):
        raise BoardError(
            "board_bad_input",
            "Message link requires at least one of session_id, message_id, or url.",
            status=400,
        )
    entry: dict[str, str] = {}
    if session_id:
        entry["session_id"] = session_id
    if message_id:
        entry["message_id"] = message_id
    if channel:
        entry["channel"] = channel
    if label:
        entry["label"] = label
    if url:
        entry["url"] = url
    return entry


def normalize_message_links(raw_links: Any) -> list[dict[str, str]]:
    if raw_links is None:
        return []
    if not isinstance(raw_links, (list, tuple)):
        raise BoardError("board_bad_input", "message_links must be a list of link objects.", status=400)
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in raw_links:
        link = _normalize_single_message_link(raw)
        sig = (link.get("session_id", ""), link.get("message_id", ""), link.get("url", ""))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(link)
        if len(out) >= _MAX_MESSAGE_LINKS:
            break
    return out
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
    completion: dict[str, Any] = field(default_factory=dict)
    verification: dict[str, Any] = field(default_factory=dict)
    priority: int = 2
    labels: dict[str, str] = field(default_factory=dict)
    goal_id: str = ""
    task_key: str = ""
    message_links: list[dict[str, str]] = field(default_factory=list)
    created_by: str = "owner"
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def ledger_status(self) -> str:
        """Grok Bot canonical ledger status: queued | in_progress | for_review | done | canceled."""
        return BOARD_STATE_TO_LEDGER_STATUS.get(self.state, "canceled")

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
        if self.state == "for_review":
            return "For review"
        if self.state == "done":
            return "Done"
        if self.state == "failed":
            return "Stopped"
        return "Cancelled"

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        d = asdict(self)
        d["human_status"] = self.human_status(now=now)
        d["ledger_status"] = self.ledger_status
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
        completion=json.loads(row["completion_json"] or "{}"),
        verification=json.loads(row["verification_json"] or "{}"),
        priority=int(row["priority"] or 2),
        labels=json.loads(row["labels_json"] or "{}"),
        goal_id=str(row["goal_id"]),
        task_key=str(row["task_key"]) if "task_key" in row.keys() and row["task_key"] is not None else "",
        message_links=json.loads(row["message_links_json"] or "[]") if "message_links_json" in row.keys() else [],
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
                    completion_json TEXT NOT NULL DEFAULT '{}',
                    verification_json TEXT NOT NULL DEFAULT '{}',
                    priority INTEGER NOT NULL DEFAULT 2,
                    labels_json TEXT NOT NULL DEFAULT '{}',
                    goal_id TEXT NOT NULL DEFAULT '',
                    task_key TEXT NOT NULL DEFAULT '',
                    message_links_json TEXT NOT NULL DEFAULT '[]',
                    created_by TEXT NOT NULL DEFAULT 'owner',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_items_state ON board_items(state, priority ASC, created_at ASC);
                CREATE INDEX IF NOT EXISTS idx_board_items_goal ON board_items(goal_id);
                CREATE TABLE IF NOT EXISTS work_plans (
                    plan_id TEXT PRIMARY KEY,
                    source_json TEXT NOT NULL,
                    title TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    specs_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('suggested','active','paused','dismissed')),
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    first_decision TEXT,
                    first_decision_at REAL
                );
                CREATE TABLE IF NOT EXISTS plan_cancellations (
                    plan_id TEXT PRIMARY KEY, cancelled_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plan_scan (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    last_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS board_templates (
                    template_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    items_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS board_comments (
                    comment_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT 'owner',
                    body TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'comment',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_comments_item ON board_comments(item_id, created_at ASC);
                CREATE TABLE IF NOT EXISTS board_attachments (
                    attachment_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    url TEXT NOT NULL DEFAULT '',
                    path TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    added_by TEXT NOT NULL DEFAULT 'owner',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_attachments_item ON board_attachments(item_id, created_at ASC);
                CREATE TABLE IF NOT EXISTS board_events (
                    event_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'owner',
                    summary TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_events_item ON board_events(item_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_board_events_time ON board_events(created_at DESC);
                CREATE TABLE IF NOT EXISTS board_notifications (
                    notification_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    event_id TEXT NOT NULL DEFAULT '',
                    recipient TEXT NOT NULL DEFAULT 'owner',
                    event_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    read_at REAL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_board_notifications_inbox ON board_notifications(recipient, read_at, created_at DESC);
                CREATE TABLE IF NOT EXISTS board_reviews (
                    review_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    requested_by TEXT NOT NULL DEFAULT 'owner',
                    reviewer TEXT NOT NULL DEFAULT 'owner',
                    summary TEXT NOT NULL DEFAULT '',
                    checklist_json TEXT NOT NULL DEFAULT '[]',
                    feedback TEXT NOT NULL DEFAULT '',
                    decided_by TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    decided_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_board_reviews_item ON board_reviews(item_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_board_reviews_status ON board_reviews(status, created_at DESC);
                """
            )
            conn.execute("BEGIN IMMEDIATE")
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(board_items)")}
            for column, default_sql in (
                ("dependency_review", "''"),
                ("completion_json", "'{}'"),
                ("verification_json", "'{}'"),
                ("task_key", "''"),
                ("message_links_json", "'[]'"),
            ):
                if column not in columns:
                    conn.execute(f"ALTER TABLE board_items ADD COLUMN {column} TEXT NOT NULL DEFAULT {default_sql}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_board_items_task_key ON board_items(task_key)")
            plan_columns = {r["name"] for r in conn.execute("PRAGMA table_info(work_plans)")}
            for column, sql_type in (("first_decision", "TEXT"), ("first_decision_at", "REAL")):
                if column not in plan_columns:
                    conn.execute(f"ALTER TABLE work_plans ADD COLUMN {column} {sql_type}")

    def on_change(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _validate_local_dag(self, items: list[dict[str, Any]]) -> None:
        if not isinstance(items, list) or not 1 <= len(items) <= 15:
            raise BoardError("board_bad_input", "Provide one to fifteen template items.", status=400)
        graph: dict[str, TaskBoardItem] = {}
        for raw in items:
            if not isinstance(raw, dict) or set(raw) - {"key", "title", "brief", "needs", "for_bot", "priority", "completion", "labels"}:
                raise BoardError("board_bad_input", "Unsupported template item fields.", status=400)
            key = raw.get("key")
            title = raw.get("title")
            needs = raw.get("needs", [])
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key) or key in graph:
                raise BoardError("board_bad_input", "Every template item needs a unique simple key.", status=400)
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140:
                raise BoardError("board_bad_input", "Every template item needs a title.", status=400)
            if not isinstance(needs, list) or len(needs) > _MAX_NEEDS or any(not isinstance(n, str) for n in needs):
                raise BoardError("board_bad_input", "Template needs must be a short list of template item keys.", status=400)
            for field_name, cap in (("brief", 3000), ("for_bot", 64)):
                value = raw.get(field_name, "")
                if not isinstance(value, str) or len(value) > cap:
                    raise BoardError("board_bad_input", f"Invalid template {field_name}.", status=400)
            priority = raw.get("priority", 2)
            if type(priority) is not int or not 1 <= priority <= 3:
                raise BoardError("board_bad_input", "Template priority must be 1, 2 or 3.", status=400)
            if "completion" in raw:
                try:
                    normalize_completion(raw["completion"])
                except ValueError as exc:
                    raise BoardError("board_bad_input", str(exc), status=400) from exc
            graph[key] = TaskBoardItem(key, title, needs=needs)
        for item in graph.values():
            if any(n not in graph for n in item.needs) or self._closes_cycle(graph, item.item_id, item.needs):
                raise BoardError("board_bad_input", "Template needs must form an acyclic graph of local keys.", status=400)

    def save_template(self, template_id: str, name: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Save a reusable, self-contained board DAG without starting any workers."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", template_id) or not 1 <= len(name.strip()) <= 100:
            raise BoardError("board_bad_input", "Provide a valid template ID and name.", status=400)
        self._validate_local_dag(items)
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO board_templates(template_id, name, items_json) VALUES (?, ?, ?)
                   ON CONFLICT(template_id) DO UPDATE SET name = excluded.name, items_json = excluded.items_json""",
                (template_id, name.strip(), json.dumps(items)),
            )
        return {"id": template_id, "name": name.strip(), "items": items}

    def run_template(self, template_id: str) -> list[TaskBoardItem]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT items_json FROM board_templates WHERE template_id = ?", (template_id,)).fetchone()
        if row is None:
            raise BoardError("board_not_found", "No such task template.", status=404)
        return self.add_batch(json.loads(row["items_json"]), created_by="owner")

    def list_templates(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT template_id, name, items_json FROM board_templates ORDER BY name LIMIT 100").fetchall()
        return [{"id": row["template_id"], "name": row["name"], "items": json.loads(row["items_json"])} for row in rows]

    @staticmethod
    def _plan_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        plan_id = row["plan_id"]
        states = {r["item_id"]: r["state"] for r in conn.execute(
            "SELECT item_id, state FROM board_items WHERE goal_id = ? ORDER BY rowid", (plan_id,),
        )}
        state = row["state"]
        if conn.execute("SELECT 1 FROM plan_cancellations WHERE plan_id = ?", (plan_id,)).fetchone():
            state = "cancelled"
        elif states and all(value in BOARD_TERMINAL_STATES for value in states.values()):
            state = "done" if all(value == "done" for value in states.values()) else "blocked"
        elif state == "active" and any(value in ("failed", "cancelled", "needs_person") for value in states.values()):
            state = "blocked"
        return {
            "id": plan_id, "title": row["title"], "reason": row["reason"], "state": state,
            "source": json.loads(row["source_json"]), "items": json.loads(row["specs_json"]),
            "item_ids": list(states), "item_states": states, "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def suggest_plan(
        self, *, source: Mapping[str, Any], title: str, reason: str, items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Record an inert, immutable proposal. Retries cannot re-open a dismissed plan."""
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140:
            raise BoardError("board_bad_input", "Provide a plan title (1–140 characters).", status=400)
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
            raise BoardError("board_bad_input", "Explain the evidence for the proposed plan.", status=400)
        kind = source.get("kind")
        if kind in ("requested", "inferred"):
            if not source.get("session_id") or not source.get("request_id") or not source.get("message_id"):
                raise BoardError("board_bad_input", "A chat plan needs a durable source message.", status=400)
            identity = ["chat", source["session_id"], source["message_id"]]
        elif kind == "legacy_card" and source.get("card_id"):
            identity = [kind, source["card_id"]]
        elif kind == "project" and source.get("project_id"):
            identity = [kind, str(source["project_id"]).strip(), str(source.get("plan_key") or title).strip()]
        else:
            raise BoardError("board_bad_input", "Unsupported plan source.", status=400)
        self._validate_local_dag(items)
        if any(not item.get("completion") or not str(item.get("brief") or "").strip() for item in items):
            raise BoardError("board_bad_input", "Every step needs a concrete brief and file deliverable.", status=400)
        outputs = [path for step in items for path in step["completion"]["artifacts"]]
        if len({p.casefold() for p in outputs}) != len(outputs):
            raise BoardError("board_bad_input", "Each plan artifact must belong to exactly one producing step.", status=400)
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        plan_id = f"plan_{fingerprint}"
        now = time.time()
        specs = json.dumps(items, allow_nan=False)
        if len(specs) > 65536:
            raise BoardError("board_bad_input", "The plan is too large.", status=400)
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            if row is None:
                pending = conn.execute("SELECT COUNT(*) FROM work_plans WHERE state = 'suggested'").fetchone()[0]
                if pending >= 30:
                    raise BoardError("board_full", "Review existing suggestions before adding another.")
                conn.execute(
                    """INSERT INTO work_plans(plan_id, source_json, title, reason, specs_json, state, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 'suggested', ?, ?)""",
                    (plan_id, json.dumps(dict(source)), title.strip(), reason.strip(), specs, now, now),
                )
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            return self._plan_view(conn, row)

    def linked_plan_states(self, prefix: str) -> list[dict[str, str]]:
        """Read projections, including dismissed plans beyond the recent list window."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_plans WHERE json_extract(source_json, '$.kind') = 'legacy_card' "
                "AND substr(json_extract(source_json, '$.card_id'), 1, ?) = ?",
                (len(prefix), prefix),
            ).fetchall()
            return [
                {"card": plan["source"]["card_id"][len(prefix):], "id": plan["id"],
                 "state": plan["state"], "revision": plan["source"].get("revision", "")}
                for plan in (self._plan_view(conn, row) for row in rows)
            ]

    def list_plans(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM work_plans
                   ORDER BY (state = 'dismissed'), updated_at DESC LIMIT ?""",
                (max(1, min(limit, 60)),),
            ).fetchall()
            return [self._plan_view(conn, row) for row in rows]

    def list_items_for_goals(self, goal_ids: Sequence[str]) -> dict[str, list[TaskBoardItem]]:
        """Return all board items grouped by goal_id without the global list_items cap."""
        ids = [str(g).strip() for g in goal_ids if str(g).strip()]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._lock, self._connect() as conn:
            plan_to_parent: dict[str, str] = {}
            for prow in conn.execute(
                f"SELECT plan_id, json_extract(source_json, '$.goal_id') AS parent_gid "
                f"FROM work_plans WHERE json_extract(source_json, '$.goal_id') IN ({placeholders})",
                tuple(ids),
            ).fetchall():
                if prow["plan_id"] and prow["parent_gid"]:
                    plan_to_parent[str(prow["plan_id"])] = str(prow["parent_gid"])
            query_ids = sorted(set(ids) | set(plan_to_parent.keys()))
            q_placeholders = ",".join("?" for _ in query_ids)
            rows = conn.execute(
                f"SELECT * FROM board_items WHERE goal_id IN ({q_placeholders}) ORDER BY created_at ASC",
                tuple(query_ids),
            ).fetchall()
        grouped: dict[str, list[TaskBoardItem]] = {g: [] for g in ids}
        for row in rows:
            item = _row_to_item(row)
            if item.goal_id in grouped:
                grouped[item.goal_id].append(item)
            parent = plan_to_parent.get(item.goal_id)
            if parent and parent in grouped:
                grouped[parent].append(item)
        return grouped

    def list_all_working_items(self) -> list[TaskBoardItem]:
        """Return all currently working board items without the global list_items cap."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM board_items WHERE state = 'working' ORDER BY holder_since ASC"
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def list_authorized_plan_ids(self) -> list[str]:
        """Return active (owner-authorized) plan ids that were not cancelled, without a row cap."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT plan_id FROM work_plans
                   WHERE state = 'active'
                     AND plan_id NOT IN (SELECT plan_id FROM plan_cancellations)
                   ORDER BY created_at ASC"""
            ).fetchall()
        return [str(r["plan_id"]) for r in rows]

    def record_orphan_blocker(self, goal_id: str, reason: str, *, now: float | None = None) -> bool:
        """Record an owner-visible board notification for an orphaned goal.

        Deduped against the latest orphan event for this goal, including after the owner reads it.
        A new notification is written only when the blocker reason changes, or after the blocker
        was resolved and later returned.
        """
        gid = str(goal_id or "").strip()
        if not gid:
            return False
        ts = float(time.time() if now is None else now)
        marker_item_id = f"goal:{gid}"
        body = str(reason or "Open goal has no actionable execution route.")
        with self._lock, self._connect() as conn:
            latest = conn.execute(
                """SELECT event_type, body FROM board_notifications
                   WHERE item_id = ? AND event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                   ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (marker_item_id,),
            ).fetchone()
            if latest is not None and latest["event_type"] == "goal.orphaned_blocker" and latest["body"] == body:
                return False
            conn.execute(
                """INSERT INTO board_notifications
                   (notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at)
                   VALUES (?, ?, '', 'owner', 'goal.orphaned_blocker', ?, ?, NULL, ?)""",
                (
                    f"bn_{uuid.uuid4().hex[:12]}",
                    marker_item_id,
                    f"Orphaned goal blocker: {gid}",
                    body,
                    ts,
                ),
            )
            conn.commit()
        return True

    def resolve_cleared_orphan_blockers(self, still_orphaned: Iterable[str], *, now: float | None = None) -> list[str]:
        """Mark previously notified orphan blockers resolved once the goal is no longer stranded."""
        current = {str(x) for x in still_orphaned}
        ts = float(time.time() if now is None else now)
        resolved: list[str] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT item_id FROM board_notifications
                   WHERE event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                   GROUP BY item_id"""
            ).fetchall()
            for row in rows:
                marker = str(row["item_id"])
                if not marker.startswith("goal:"):
                    continue
                gid = marker[5:]
                if gid in current:
                    continue
                latest = conn.execute(
                    """SELECT event_type FROM board_notifications
                       WHERE item_id = ? AND event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                       ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                    (marker,),
                ).fetchone()
                if latest is None or latest["event_type"] != "goal.orphaned_blocker":
                    continue
                conn.execute(
                    """INSERT INTO board_notifications
                       (notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at)
                       VALUES (?, ?, '', 'owner', 'goal.orphaned_resolved', ?, ?, ?, ?)""",
                    (
                        f"bn_{uuid.uuid4().hex[:12]}",
                        marker,
                        f"Orphaned goal resolved: {gid}",
                        "Goal is no longer stranded.",
                        ts,
                        ts,
                    ),
                )
                resolved.append(gid)
            conn.commit()
        return resolved

    def list_plans_for_project(self, project_id: str) -> list[dict[str, Any]]:
        pid = str(project_id or "").strip()
        if not pid:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_plans WHERE json_extract(source_json, '$.project_id') = ? ORDER BY updated_at DESC",
                (pid,),
            ).fetchall()
            return [self._plan_view(conn, row) for row in rows]

    def settled_goal_id(self, link: str) -> str | None:
        """Check direct and sibling plan items together, without UI pagination."""
        with self._lock, self._connect() as conn:
            row = conn.execute("""
                WITH target(gid) AS (
                    SELECT CASE WHEN substr(:link, 1, 5) = 'plan_' THEN
                        (SELECT json_extract(source_json, '$.goal_id') FROM work_plans WHERE plan_id=:link)
                        ELSE :link END
                )
                SELECT gid FROM target JOIN board_items b ON b.goal_id = gid OR b.goal_id IN (
                    SELECT plan_id FROM work_plans WHERE json_extract(source_json, '$.goal_id') = gid
                )
                GROUP BY gid HAVING count(*) = sum(CASE WHEN b.state='done' THEN 1 ELSE 0 END)
                    AND sum(CASE WHEN b.goal_id=:link THEN 1 ELSE 0 END) > 0
            """, {"link": link}).fetchone()
            return str(row[0]) if row and row[0] else None

    def list_open_goal_ids(self) -> set[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("""SELECT DISTINCT goal_id FROM board_items
                WHERE goal_id != '' AND state IN ('waiting', 'ready', 'working', 'needs_person', 'for_review')""").fetchall()
            out = {str(row[0]) for row in rows if row[0]}
            plan_ids = [gid for gid in out if gid.startswith("plan_")]
            if plan_ids:
                placeholders = ",".join("?" for _ in plan_ids)
                for prow in conn.execute(
                    f"SELECT json_extract(source_json, '$.goal_id') FROM work_plans WHERE plan_id IN ({placeholders})",
                    plan_ids,
                ).fetchall():
                    if prow[0]:
                        out.add(str(prow[0]))
            return out

    def plan_review_outcomes(self, *, now: float | None = None) -> dict[str, int]:
        """Use completed forecast windows only. Late decisions count as no decision within 24h."""
        now = time.time() if now is None else now
        horizon = 86400
        with self._lock, self._connect() as conn:
            rows = conn.execute("""SELECT created_at, first_decision, first_decision_at FROM work_plans
                   WHERE created_at > ? AND created_at <= ? AND json_extract(source_json, '$.kind') = 'inferred'
                   AND (state = 'suggested' OR first_decision_at IS NOT NULL)
                   ORDER BY created_at DESC LIMIT 120""", (now - 90 * horizon, now - horizon)).fetchall()
        counts = {"approve": 0, "dismiss": 0, "no_decision": 0}
        for row in rows:
            decision = row["first_decision"]
            if decision in ("approve", "dismiss") and row["first_decision_at"] <= row["created_at"] + horizon:
                counts[decision] += 1
            else:
                counts["no_decision"] += 1
        return counts

    def is_plan_paused(self, plan_id: str) -> bool:
        if not plan_id.startswith("plan_"):
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT state FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
        return row is not None and row["state"] == "paused"

    def paused_plan_ids(self) -> frozenset[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT plan_id FROM work_plans WHERE state = 'paused' AND plan_id NOT IN (SELECT plan_id FROM plan_cancellations)").fetchall()
        return frozenset(str(r["plan_id"]) for r in rows)

    def reserve_plan_scan(self, *, now: float, interval_s: float) -> bool:
        """Bound lightweight idle discovery across restarts and concurrent ticks."""
        with self._lock, self._connect() as conn:
            result = conn.execute(
                """INSERT INTO plan_scan VALUES (1, ?)
                   ON CONFLICT(id) DO UPDATE SET last_at = excluded.last_at
                   WHERE plan_scan.last_at <= excluded.last_at - ?""",
                (now, interval_s),
            )
            return result.rowcount == 1

    def move_plan(self, plan_id: str, action: str, *, is_owner: bool = False) -> dict[str, Any]:
        """Owner interaction only. Approval and enqueue are a single SQLite transaction."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", "No such work plan.", status=404)
            state = row["state"]
            if action == "cancel" and not is_owner:
                raise BoardError("board_forbidden", "Only the owner can cancel a plan.", status=403)
            if conn.execute("SELECT 1 FROM plan_cancellations WHERE plan_id = ?", (plan_id,)).fetchone():
                if action == "cancel":
                    return self._plan_view(conn, row)
                raise BoardError("board_bad_move", "This plan was cancelled.")
            if action == "cancel":
                if state not in ("active", "paused"):
                    raise BoardError("board_bad_move", "Only approved plans can be cancelled.")
                now = time.time()
                changed = conn.execute("""UPDATE board_items SET state='cancelled', holder='', holder_since=0,
                    question='', later_at=NULL, later_note='', result='Plan cancelled by owner', updated_at=?
                    WHERE goal_id=? AND state IN ('waiting','ready','working','needs_person','for_review')""",
                    (now, plan_id)).rowcount
                if not changed:
                    raise BoardError("board_bad_move", "All plan steps have already stopped.")
                conn.execute("INSERT INTO plan_cancellations VALUES (?, ?)", (plan_id, now))
                # Use the existing non-runnable state for compatibility with older dispatchers.
                conn.execute("UPDATE work_plans SET state='paused', updated_at=? WHERE plan_id=?", (now, plan_id))
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id=?", (plan_id,)).fetchone()
                state = 'paused'
            target = {"cancel": "paused", "run": "active", "pause": "paused", "resume": "active", "dismiss": "dismissed"}.get(action)
            allowed = {"run": "suggested", "pause": "active", "resume": "paused", "dismiss": "suggested"}.get(action)
            if target is None or state not in (target, allowed):
                raise BoardError("board_bad_move", "That action is unavailable for this plan.")
            if action == "pause":
                item_states = [
                    r["state"] for r in conn.execute("SELECT state FROM board_items WHERE goal_id = ?", (plan_id,))
                ]
                if item_states and all(v in BOARD_TERMINAL_STATES for v in item_states):
                    raise BoardError("board_bad_move", "Completed or stopped plans cannot be paused.")
            if state != target:
                if action == "run":
                    specs = json.loads(row["specs_json"])
                    planned = {p.casefold() for step in specs for p in step["completion"]["artifacts"]}
                    claimed = {
                        p.casefold() for existing in conn.execute("""SELECT specs_json FROM work_plans AS p
                            WHERE p.state IN ('active', 'paused') AND EXISTS (
                                SELECT 1 FROM board_items WHERE goal_id = p.plan_id
                                AND state IN ('waiting', 'ready', 'working', 'needs_person', 'for_review'))""")
                        for step in json.loads(existing["specs_json"]) for p in step["completion"]["artifacts"]
                    }
                    if planned & claimed:
                        raise BoardError("board_conflict", "Another open plan already owns one of these deliverables.")
                    self._add_batch_locked(conn, specs, created_by="owner", work_plan_id=plan_id)
                now = time.time()
                if action in ("run", "dismiss"):
                    conn.execute("""UPDATE work_plans SET state = ?, updated_at = ?, first_decision = ?,
                                 first_decision_at = ? WHERE plan_id = ?""",
                                 (target, now, "approve" if action == "run" else "dismiss", now, plan_id))
                else:
                    conn.execute("UPDATE work_plans SET state = ?, updated_at = ? WHERE plan_id = ?",
                                 (target, now, plan_id))
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            view = self._plan_view(conn, row)
        self._emit_change()
        return view

    def _emit_change(self) -> None:
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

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
                self._reopen_item_locked(conn, item, now)
            else:
                raise BoardError("board_bad_input", f"Unknown board move: {act}", status=400)

            updated = _row_to_item(
                conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            )
            move_actor = str(actor_id or bot_id or actor_kind or "owner").strip() or "owner"
            notify_title = ""
            notify_body = ""
            if updated.state != item.state and updated.state in BOARD_NOTIFY_STATES:
                notify_title = f"Task {updated.ledger_status}: {updated.title}"[:200]
                notify_body = str(text or updated.question or updated.result or "")[:400]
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

    def _require_item_unlocked(self, conn: sqlite3.Connection, item_id: str) -> TaskBoardItem:
        row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise BoardError("board_not_found", f"Unknown board item: {item_id}", status=404)
        return _row_to_item(row)

    def _record_event_locked(
        self,
        conn: sqlite3.Connection,
        *,
        item_id: str,
        event_type: str,
        actor: str = "owner",
        summary: str = "",
        payload: Mapping[str, Any] | None = None,
        now: float | None = None,
        notify_title: str = "",
        notify_body: str = "",
        notify_recipient: str = "owner",
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        event_id = f"evt_{uuid.uuid4().hex[:10]}"
        clean_actor = str(actor or "owner").strip()[:80] or "owner"
        clean_type = str(event_type or "updated").strip()[:60] or "updated"
        clean_summary = str(summary or "").strip()[:300]
        clean_payload = dict(payload or {})
        conn.execute(
            """INSERT INTO board_events(event_id, item_id, event_type, actor, summary, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (event_id, item_id, clean_type, clean_actor, clean_summary, json.dumps(clean_payload), ts),
        )
        if notify_title:
            notif_id = f"ntf_{uuid.uuid4().hex[:10]}"
            recip = str(notify_recipient or "owner").strip()[:80] or "owner"
            conn.execute(
                """INSERT INTO board_notifications(
                       notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
                (
                    notif_id,
                    item_id,
                    event_id,
                    recip,
                    clean_type,
                    str(notify_title).strip()[:200],
                    str(notify_body or "").strip()[:500],
                    ts,
                ),
            )
        return {
            "event_id": event_id,
            "item_id": item_id,
            "event_type": clean_type,
            "actor": clean_actor,
            "summary": clean_summary,
            "payload": clean_payload,
            "created_at": ts,
        }

    def add_comment(
        self,
        item_id: str,
        body: str,
        *,
        author: str = "owner",
        kind: str = "comment",
    ) -> dict[str, Any]:
        clean_body = str(body or "").strip()
        if not clean_body:
            raise BoardError("board_bad_input", "Comment body is required.", status=400)
        clean_kind = str(kind or "comment").strip().lower()
        if clean_kind not in BOARD_COMMENT_KINDS:
            raise BoardError(
                "board_bad_input",
                f"Invalid comment kind {clean_kind!r}; expected one of {sorted(BOARD_COMMENT_KINDS)}.",
                status=400,
            )
        clean_author = str(author or "owner").strip()[:80] or "owner"
        now = time.time()
        comment_id = f"cmt_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            conn.execute(
                """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (comment_id, item_id, clean_author, clean_body[:4000], clean_kind, now),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            notify_title = ""
            notify_body = ""
            if clean_author != "owner" or clean_kind == "review":
                notify_title = f"New {clean_kind} on {item.title}"[:200]
                notify_body = f"{clean_author}: {clean_body}"[:400]
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="comment_added",
                actor=clean_author,
                summary=f"{clean_author} added {clean_kind}"[:240],
                payload={"comment_id": comment_id, "kind": clean_kind, "excerpt": clean_body[:200]},
                now=now,
                notify_title=notify_title,
                notify_body=notify_body,
            )
        self._emit_change()
        return {
            "comment_id": comment_id,
            "item_id": item_id,
            "author": clean_author,
            "body": clean_body[:4000],
            "kind": clean_kind,
            "created_at": now,
        }

    def list_comments(self, item_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        with self._lock, self._connect() as conn:
            self._require_item_unlocked(conn, item_id)
            rows = conn.execute(
                """SELECT comment_id, item_id, author, body, kind, created_at
                   FROM board_comments
                   WHERE item_id = ?
                   ORDER BY created_at ASC
                   LIMIT ?""",
                (item_id, lim),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_attachment(
        self,
        item_id: str,
        *,
        name: str,
        url: str = "",
        path: str = "",
        mime_type: str = "application/octet-stream",
        size_bytes: int = 0,
        note: str = "",
        added_by: str = "owner",
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()[:200]
        clean_url = str(url or "").strip()[:1000]
        clean_path = str(path or "").strip()[:1000]
        if not clean_name:
            raise BoardError("board_bad_input", "Attachment name is required.", status=400)
        if not clean_url and not clean_path:
            raise BoardError("board_bad_input", "Attachment requires a url or path.", status=400)
        if clean_url and not (clean_url.startswith("https://") or clean_url.startswith("http://")):
            raise BoardError("board_bad_input", "Attachment url must use http:// or https://.", status=400)
        if any(ord(ch) < 32 for ch in clean_path):
            raise BoardError("board_bad_input", "Attachment path contains invalid control characters.", status=400)
        clean_mime = str(mime_type or "application/octet-stream").strip()[:120] or "application/octet-stream"
        clean_note = str(note or "").strip()[:500]
        clean_actor = str(added_by or "owner").strip()[:80] or "owner"
        try:
            clean_size = max(0, int(size_bytes or 0))
        except (TypeError, ValueError) as exc:
            raise BoardError("board_bad_input", "Attachment size_bytes must be an integer.", status=400) from exc
        now = time.time()
        attachment_id = f"att_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_item_unlocked(conn, item_id)
            conn.execute(
                """INSERT INTO board_attachments(
                       attachment_id, item_id, name, mime_type, url, path, size_bytes, note, added_by, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (attachment_id, item_id, clean_name, clean_mime, clean_url, clean_path, clean_size, clean_note, clean_actor, now),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="attachment_added",
                actor=clean_actor,
                summary=f"Attached {clean_name}"[:240],
                payload={"attachment_id": attachment_id, "name": clean_name, "mime_type": clean_mime},
                now=now,
            )
        self._emit_change()
        return {
            "attachment_id": attachment_id,
            "item_id": item_id,
            "name": clean_name,
            "mime_type": clean_mime,
            "url": clean_url,
            "path": clean_path,
            "size_bytes": clean_size,
            "note": clean_note,
            "added_by": clean_actor,
            "created_at": now,
        }

    def list_attachments(self, item_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        with self._lock, self._connect() as conn:
            self._require_item_unlocked(conn, item_id)
            rows = conn.execute(
                """SELECT attachment_id, item_id, name, mime_type, url, path, size_bytes, note, added_by, created_at
                   FROM board_attachments
                   WHERE item_id = ?
                   ORDER BY created_at ASC
                   LIMIT ?""",
                (item_id, lim),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_attachment(self, item_id: str, attachment_id: str, *, actor: str = "owner") -> dict[str, Any]:
        clean_actor = str(actor or "owner").strip()[:80] or "owner"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_item_unlocked(conn, item_id)
            row = conn.execute(
                "SELECT attachment_id, name FROM board_attachments WHERE item_id = ? AND attachment_id = ?",
                (item_id, attachment_id),
            ).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Unknown attachment: {attachment_id}", status=404)
            conn.execute(
                "DELETE FROM board_attachments WHERE item_id = ? AND attachment_id = ?",
                (item_id, attachment_id),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="attachment_deleted",
                actor=clean_actor,
                summary=f"Removed attachment {row['name']}"[:240],
                payload={"attachment_id": attachment_id, "name": row["name"]},
                now=now,
            )
        self._emit_change()
        return {"attachment_id": attachment_id, "item_id": item_id, "deleted": True}

    def list_events(
        self,
        *,
        item_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[Any] = []
        with self._lock, self._connect() as conn:
            if item_id:
                self._require_item_unlocked(conn, item_id)
                clauses.append("item_id = ?")
                params.append(item_id)
            if event_type:
                clauses.append("event_type = ?")
                params.append(str(event_type).strip())
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""SELECT event_id, item_id, event_type, actor, summary, payload_json, created_at
                    FROM board_events
                    {where}
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?""",
                (*params, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                payload = json.loads(r["payload_json"] or "{}")
            except Exception:
                logger.debug("task board payload_json unreadable; using empty payload", exc_info=True)
                payload = {}
            out.append(
                {
                    "event_id": r["event_id"],
                    "item_id": r["item_id"],
                    "event_type": r["event_type"],
                    "actor": r["actor"],
                    "summary": r["summary"],
                    "payload": payload if isinstance(payload, dict) else {},
                    "created_at": r["created_at"],
                }
            )
        return out

    def list_notifications(
        self,
        *,
        recipient: str | None = None,
        unread_only: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[Any] = []
        if recipient:
            clauses.append("recipient = ?")
            params.append(str(recipient).strip())
        if unread_only:
            clauses.append("read_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""SELECT notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at
                    FROM board_notifications
                    {where}
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?""",
                (*params, lim),
            ).fetchall()
        return [
            {
                "notification_id": r["notification_id"],
                "item_id": r["item_id"],
                "event_id": r["event_id"],
                "recipient": r["recipient"],
                "event_type": r["event_type"],
                "title": r["title"],
                "body": r["body"],
                "read": r["read_at"] is not None,
                "read_at": r["read_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def ack_notification(self, notification_id: str) -> dict[str, Any]:
        nid = str(notification_id or "").strip()
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM board_notifications WHERE notification_id = ?",
                (nid,),
            ).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Unknown notification: {nid}", status=404)
            read_at = row["read_at"] if row["read_at"] is not None else now
            if row["read_at"] is None:
                conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE notification_id = ?",
                    (read_at, nid),
                )
        return {
            "notification_id": row["notification_id"],
            "item_id": row["item_id"],
            "event_id": row["event_id"],
            "recipient": row["recipient"],
            "event_type": row["event_type"],
            "title": row["title"],
            "body": row["body"],
            "read": True,
            "read_at": read_at,
            "created_at": row["created_at"],
        }

    def ack_all_notifications(self, *, recipient: str | None = None) -> int:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if recipient:
                cur = conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE read_at IS NULL AND recipient = ?",
                    (now, str(recipient).strip()),
                )
            else:
                cur = conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE read_at IS NULL",
                    (now,),
                )
            return int(cur.rowcount or 0)

    @staticmethod
    def _normalize_review_checklist(raw_checklist: Any) -> list[dict[str, Any]]:
        if raw_checklist is None:
            return []
        if not isinstance(raw_checklist, (list, tuple)):
            raise BoardError("board_bad_input", "checklist must be a list of strings or objects.", status=400)
        out: list[dict[str, Any]] = []
        for entry in raw_checklist[:30]:
            if isinstance(entry, str):
                label = entry.strip()[:200]
                if label:
                    out.append({"label": label, "passed": False})
            elif isinstance(entry, Mapping):
                label = str(entry.get("label") or entry.get("item") or "").strip()[:200]
                if not label:
                    raise BoardError("board_bad_input", "Each checklist object requires a non-empty label.", status=400)
                out.append({"label": label, "passed": bool(entry.get("passed", False))})
            else:
                raise BoardError("board_bad_input", "Each checklist entry must be a string or object.", status=400)
        return out

    @staticmethod
    def _review_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d: dict[str, Any] = {
            "review_id": str(row["review_id"]),
            "item_id": str(row["item_id"]),
            "status": str(row["status"]),
            "requested_by": str(row["requested_by"]),
            "reviewer": str(row["reviewer"]),
            "summary": str(row["summary"]),
            "checklist": json.loads(row["checklist_json"] or "[]"),
            "feedback": str(row["feedback"]),
            "decided_by": str(row["decided_by"]),
            "created_at": float(row["created_at"]),
            "decided_at": float(row["decided_at"]) if row["decided_at"] is not None else None,
        }
        keys = row.keys()
        if "item_title" in keys:
            d["item_title"] = str(row["item_title"])
        if "item_state" in keys:
            item_state = str(row["item_state"])
            d["item_state"] = item_state
            d["item_ledger_status"] = BOARD_STATE_TO_LEDGER_STATUS.get(item_state, "canceled")
        if "item_task_key" in keys:
            d["item_task_key"] = str(row["item_task_key"] or "")
        return d

    def request_review(
        self,
        item_id: str,
        *,
        requested_by: str = "owner",
        reviewer: str = "owner",
        summary: str = "",
        checklist: Any = None,
    ) -> dict[str, Any]:
        clean_req = str(requested_by or "owner").strip()[:80] or "owner"
        clean_rev = str(reviewer or "owner").strip()[:80] or "owner"
        clean_summary = str(summary or "").strip()[:2000]
        clean_checklist = self._normalize_review_checklist(checklist)
        now = time.time()
        review_id = f"rev_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            self._require_dependencies(conn, item)
            if item.state in BOARD_TERMINAL_STATES:
                raise BoardError(
                    "board_bad_move",
                    f"Cannot request review for item in terminal state '{item.state}'. Reopen it first.",
                    status=409,
                )
            conn.execute(
                """UPDATE board_reviews
                   SET status = 'superseded', decided_at = ?
                   WHERE item_id = ? AND status = 'pending'""",
                (now, item_id),
            )
            new_result = clean_summary if (clean_summary and not item.result) else item.result
            conn.execute(
                """UPDATE board_items
                   SET state = 'for_review',
                       holder = '',
                       holder_since = 0.0,
                       question = '',
                       later_at = NULL,
                       later_note = '',
                       result = ?,
                       updated_at = ?
                   WHERE item_id = ?""",
                (new_result, now, item_id),
            )
            conn.execute(
                """INSERT INTO board_reviews(
                       review_id, item_id, status, requested_by, reviewer,
                       summary, checklist_json, feedback, decided_by, created_at, decided_at
                   ) VALUES (?, ?, 'pending', ?, ?, ?, ?, '', '', ?, NULL)""",
                (
                    review_id,
                    item_id,
                    clean_req,
                    clean_rev,
                    clean_summary,
                    json.dumps(clean_checklist),
                    now,
                ),
            )
            if clean_summary:
                conn.execute(
                    """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                       VALUES (?, ?, ?, ?, 'review', ?)""",
                    (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_req, f"Review requested: {clean_summary}", now),
                )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="review_requested",
                actor=clean_req,
                summary=clean_summary or f"Review requested from {clean_rev}",
                payload={
                    "review_id": review_id,
                    "reviewer": clean_rev,
                    "from_state": item.state,
                    "to_state": "for_review",
                },
                now=now,
                notify_title=f"Review requested: {item.title}",
                notify_body=clean_summary or f"{clean_req} requested review from {clean_rev}.",
                notify_recipient=clean_rev,
            )
            updated = self._require_item_unlocked(conn, item_id)
            rev_row = conn.execute(
                """SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                   FROM board_reviews r
                   JOIN board_items i ON i.item_id = r.item_id
                   WHERE r.review_id = ?""",
                (review_id,),
            ).fetchone()
            assert rev_row is not None
            review_dict = self._review_row_to_dict(rev_row)
        self._emit_change()
        return {"review": review_dict, "item": updated.to_dict(now=now)}

    def decide_review(
        self,
        item_id: str,
        *,
        decision: str,
        decided_by: str = "owner",
        feedback: str = "",
        review_id: str = "",
        target_state: str = "",
    ) -> dict[str, Any]:
        norm_dec = str(decision or "").strip().lower()
        if norm_dec in ("approve", "approved"):
            final_status = "approved"
        elif norm_dec in ("request_changes", "changes_requested", "reject", "rejected"):
            final_status = "changes_requested"
        else:
            raise BoardError(
                "board_bad_input",
                f"Unsupported review decision '{decision}'. Expected 'approve' or 'request_changes'.",
                status=400,
            )
        clean_actor = str(decided_by or "owner").strip()[:80] or "owner"
        clean_feedback = str(feedback or "").strip()[:2000]
        if final_status == "changes_requested" and not clean_feedback:
            raise BoardError(
                "board_bad_input",
                "Feedback is required when requesting changes.",
                status=400,
            )
        clean_target = str(target_state or "").strip().lower()
        if final_status == "changes_requested":
            if clean_target and clean_target not in ("ready", "working"):
                raise BoardError(
                    "board_bad_input",
                    "target_state for request_changes must be 'ready' or 'working'.",
                    status=400,
                )
            next_state = clean_target or "ready"
        else:
            next_state = "done"

        now = time.time()
        unlocked: list[str] = []
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            if final_status == "approved":
                self._require_dependencies(conn, item)
            clean_rev_id = str(review_id or "").strip()
            # An item-only callback could belong to a superseded submission.
            if not clean_rev_id and conn.execute(
                "SELECT 1 FROM board_items WHERE item_id=? AND dependency_review != ''", (item_id,)
            ).fetchone():
                raise BoardError("board_review_required", "Specify the current review ID for this decision.")
            rev_row: sqlite3.Row | None = None
            if clean_rev_id:
                rev_row = conn.execute(
                    "SELECT * FROM board_reviews WHERE review_id = ? AND item_id = ?",
                    (clean_rev_id, item_id),
                ).fetchone()
                if rev_row is None:
                    raise BoardError("board_not_found", f"Unknown review '{clean_rev_id}' for item '{item_id}'.", status=404)
                if str(rev_row["status"]) != "pending":
                    raise BoardError(
                        "board_bad_move",
                        f"Review '{clean_rev_id}' is already '{rev_row['status']}'.",
                        status=409,
                    )
            else:
                rev_row = conn.execute(
                    """SELECT * FROM board_reviews
                       WHERE item_id = ? AND status = 'pending'
                       ORDER BY created_at DESC LIMIT 1""",
                    (item_id,),
                ).fetchone()

            if rev_row is not None and item.state != "for_review":
                raise BoardError("board_bad_move", "Item is no longer awaiting review.", status=409)
            if rev_row is None:
                if item.state != "for_review":
                    raise BoardError(
                        "board_bad_move",
                        f"Item '{item_id}' has no pending review and is in state '{item.state}'.",
                        status=409,
                    )
                resolved_id = f"rev_{uuid.uuid4().hex[:10]}"
                requested_by = item.created_by or "owner"
                conn.execute(
                    """INSERT INTO board_reviews(
                           review_id, item_id, status, requested_by, reviewer,
                           summary, checklist_json, feedback, decided_by, created_at, decided_at
                       ) VALUES (?, ?, ?, ?, ?, '', '[]', ?, ?, ?, ?)""",
                    (
                        resolved_id,
                        item_id,
                        final_status,
                        requested_by,
                        clean_actor,
                        clean_feedback,
                        clean_actor,
                        now,
                        now,
                    ),
                )
            else:
                resolved_id = str(rev_row["review_id"])
                requested_by = str(rev_row["requested_by"] or item.created_by or "owner")
                conn.execute(
                    """UPDATE board_reviews
                       SET status = ?, feedback = ?, decided_by = ?, decided_at = ?
                       WHERE review_id = ?""",
                    (final_status, clean_feedback, clean_actor, now, resolved_id),
                )

            if final_status == "approved":
                new_result = clean_feedback if (clean_feedback and not item.result) else item.result
                conn.execute(
                    """UPDATE board_items
                       SET state = 'done', dependency_review = '',
                           holder = '',
                           holder_since = 0.0,
                           question = '',
                           later_at = NULL,
                           later_note = '',
                           result = ?,
                           updated_at = ?
                       WHERE item_id = ?""",
                    (new_result, now, item_id),
                )
                unlocked = self._unlock_dependents(conn, now)
                if clean_feedback:
                    conn.execute(
                        """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                           VALUES (?, ?, ?, ?, 'review', ?)""",
                        (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_actor, f"Approved: {clean_feedback}", now),
                    )
                self._record_event_locked(
                    conn,
                    item_id=item_id,
                    event_type="review_approved",
                    actor=clean_actor,
                    summary=clean_feedback or f"Review approved by {clean_actor}",
                    payload={
                        "review_id": resolved_id,
                        "decision": "approved",
                        "to_state": "done",
                        "unlocked": unlocked,
                    },
                    now=now,
                    notify_title=f"Review approved: {item.title}",
                    notify_body=clean_feedback or f"Approved by {clean_actor}.",
                    notify_recipient=requested_by,
                )
            else:
                conn.execute(
                    """UPDATE board_items
                       SET state = ?,
                           holder = CASE WHEN ? = 'ready' THEN '' ELSE holder END,
                           holder_since = CASE WHEN ? = 'ready' THEN 0.0 ELSE holder_since END,
                           question = '',
                           later_at = NULL,
                           later_note = '',
                           updated_at = ?
                       WHERE item_id = ?""",
                    (next_state, next_state, next_state, now, item_id),
                )
                conn.execute(
                    """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                       VALUES (?, ?, ?, ?, 'review', ?)""",
                    (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_actor, f"Changes requested: {clean_feedback}", now),
                )
                self._record_event_locked(
                    conn,
                    item_id=item_id,
                    event_type="review_changes_requested",
                    actor=clean_actor,
                    summary=clean_feedback,
                    payload={
                        "review_id": resolved_id,
                        "decision": "changes_requested",
                        "to_state": next_state,
                    },
                    now=now,
                    notify_title=f"Changes requested: {item.title}",
                    notify_body=clean_feedback,
                    notify_recipient=requested_by,
                )

            updated = self._require_item_unlocked(conn, item_id)
            out_row = conn.execute(
                """SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                   FROM board_reviews r
                   JOIN board_items i ON i.item_id = r.item_id
                   WHERE r.review_id = ?""",
                (resolved_id,),
            ).fetchone()
            assert out_row is not None
            review_dict = self._review_row_to_dict(out_row)
        self._emit_change()
        return {"review": review_dict, "item": updated.to_dict(now=now), "unlocked": unlocked}

    def list_reviews(
        self,
        *,
        item_id: str | None = None,
        status: str | None = None,
        reviewer: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if item_id:
            clauses.append("r.item_id = ?")
            params.append(str(item_id).strip())
        if status:
            norm_status = str(status).strip().lower()
            if norm_status not in BOARD_REVIEW_STATUSES:
                raise BoardError(
                    "board_bad_input",
                    f"Unsupported review status '{status}'. Expected one of: {', '.join(sorted(BOARD_REVIEW_STATUSES))}.",
                    status=400,
                )
            clauses.append("r.status = ?")
            params.append(norm_status)
        if reviewer:
            clauses.append("r.reviewer = ?")
            params.append(str(reviewer).strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(capped)
        with self._lock, self._connect() as conn:
            if item_id:
                self._require_item_unlocked(conn, str(item_id).strip())
            rows = conn.execute(
                f"""SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                    FROM board_reviews r
                    JOIN board_items i ON i.item_id = r.item_id
                    {where}
                    ORDER BY r.created_at DESC
                    LIMIT ?""",
                tuple(params),
            ).fetchall()
        return [self._review_row_to_dict(r) for r in rows]

    def reassign_item(
        self,
        item_id: str,
        for_bot: str | None = None,
        *,
        priority: int | None = None,
        title: str | None = None,
        brief: str | None = None,
    ) -> TaskBoardItem:
        """Update mutable routing/metadata fields (`for_bot`, `priority`, `title`, `brief`) on an item."""
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"No such board item: {item_id}", status=404)
            new_bot = str(for_bot).strip()[:64] if for_bot is not None else str(row["for_bot"])
            new_prio = max(1, min(int(priority), 3)) if priority is not None else int(row["priority"] or 2)
            new_title = (" ".join(str(title).split()).strip()[:140] or str(row["title"])) if title is not None else str(row["title"])
            new_brief = str(brief).strip()[:3000] if brief is not None else str(row["brief"])
            conn.execute(
                "UPDATE board_items SET for_bot = ?, priority = ?, title = ?, brief = ?, updated_at = ? WHERE item_id = ?",
                (new_bot, new_prio, new_title, new_brief, now, item_id),
            )
            updated_row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            item = _row_to_item(updated_row)
        self._emit_change()
        return item

    def list_items(
        self,
        *,
        state: str | Sequence[str] | None = None,
        ledger_status: str | Sequence[str] | None = None,
        goal_id: str | None = None,
        task_key: str | None = None,
        limit: int = 80,
    ) -> list[TaskBoardItem]:
        clauses: list[str] = []
        params: list[Any] = []
        effective_states: list[str] = []
        if state is not None:
            raw_states = [state] if isinstance(state, str) else list(state)
            effective_states.extend(str(s).strip() for s in raw_states if str(s).strip())
        if ledger_status is not None:
            raw_ls = [ledger_status] if isinstance(ledger_status, str) else list(ledger_status)
            ls_states: list[str] = []
            for ls in raw_ls:
                if str(ls or "").strip():
                    ls_states.extend(ledger_status_to_states(str(ls)))
            if effective_states:
                effective_states = [s for s in effective_states if s in ls_states]
                if not effective_states:
                    return []
            else:
                effective_states = ls_states
        if effective_states:
            deduped = list(dict.fromkeys(effective_states))
            clauses.append(f"state IN ({','.join('?' for _ in deduped)})")
            params.extend(deduped)
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        if task_key:
            clauses.append("task_key = ?")
            params.append(str(task_key).strip())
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
                pass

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
                    continue
                if self._start_item(woken_item, bot, note):
                    woken += 1
                    active_slots += 1
                    busy_bots.add(bot)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher", expected_attempt=woken_item.attempts, now=t)
                    except BoardError:
                        pass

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
                    continue
                if self._start_item(taken, chosen, ""):
                    started += 1
                    active_slots += 1
                    busy_bots.add(chosen)
                else:
                    try:
                        self._board.move(item.item_id, "release", actor_kind="dispatcher", expected_attempt=taken.attempts, now=t)
                    except BoardError:
                        pass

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
                    pass
                if not self._running:
                    break
                try:
                    await asyncio.to_thread(self.tick_once)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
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
                pass
            self._task = None
            return
        if not task.done():
            if task_loop.is_running():
                try:
                    task_loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    pass
                stopped_ev = getattr(self, "_stopped_event", None)
                if stopped_ev is not None:
                    await asyncio.to_thread(stopped_ev.wait, 5.0)
            else:
                try:
                    task.cancel()
                except RuntimeError:
                    pass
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
