"""TaskBoard state constants, ledger normalization, message links, and TaskBoardItem model."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)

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
    findings: list[str] = field(default_factory=list)
    waiting_on: str = ""
    completion: dict[str, Any] = field(default_factory=dict)
    verification: dict[str, Any] = field(default_factory=dict)
    priority: int = 2
    labels: dict[str, str] = field(default_factory=dict)
    goal_id: str = ""
    task_key: str = ""
    active_run_id: str = ""
    message_links: list[dict[str, str]] = field(default_factory=list)
    created_by: str = "owner"
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def ledger_status(self) -> str:
        """Grok Bot canonical ledger status: queued | in_progress | for_review | done | canceled."""
        return BOARD_STATE_TO_LEDGER_STATUS.get(self.state, "canceled")

    @property
    def execution_state(self) -> str:
        """Truthful execution state distinguishing blocked/paused/failed from active work."""
        if self.state in ("waiting", "ready"):
            return "queued"
        if self.state == "working":
            return "paused" if self.later_at is not None else "executing"
        if self.state == "needs_person":
            return "blocked"
        if self.state == "for_review":
            return "paused"
        if self.state == "done":
            return "completed"
        if self.state == "failed":
            return "failed"
        return "cancelled"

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
            return "Failed"
        return "Cancelled"

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        d = asdict(self)
        d["human_status"] = self.human_status(now=now)
        d["ledger_status"] = self.ledger_status
        d["execution_state"] = self.execution_state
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
        findings=json.loads(row["findings_json"] or "[]") if "findings_json" in row.keys() else [],
        waiting_on=str(row["waiting_on"] or "") if "waiting_on" in row.keys() and row["waiting_on"] is not None else "",
        completion=json.loads(row["completion_json"] or "{}"),
        verification=json.loads(row["verification_json"] or "{}"),
        priority=int(row["priority"] or 2),
        labels=json.loads(row["labels_json"] or "{}"),
        goal_id=str(row["goal_id"]),
        task_key=str(row["task_key"]) if "task_key" in row.keys() and row["task_key"] is not None else "",
        active_run_id=str(row["active_run_id"]) if "active_run_id" in row.keys() and row["active_run_id"] is not None else "",
        message_links=json.loads(row["message_links_json"] or "[]") if "message_links_json" in row.keys() else [],
        created_by=str(row["created_by"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
    )




def init_task_board_schema(board: Any) -> None:
    with board._lock, board._connect() as conn:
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
                findings_json TEXT NOT NULL DEFAULT '[]',
                waiting_on TEXT NOT NULL DEFAULT '',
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
            CREATE TABLE IF NOT EXISTS step_run_links (
                run_id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                agent TEXT NOT NULL DEFAULT '',
                session_id TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'subagent',
                status TEXT NOT NULL DEFAULT 'running',
                linked_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_step_run_links_step ON step_run_links(step_id, status);
            CREATE INDEX IF NOT EXISTS idx_step_run_links_plan ON step_run_links(plan_id, status);
            CREATE TABLE IF NOT EXISTS plan_artifacts (
                plan_id TEXT NOT NULL,
                artifact_type TEXT NOT NULL CHECK(artifact_type IN ('implementation_plan','task_list','walkthrough')),
                title TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                content_json TEXT NOT NULL DEFAULT '{}',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                revision INTEGER NOT NULL DEFAULT 1,
                updated_by TEXT NOT NULL DEFAULT 'agent',
                updated_at REAL NOT NULL,
                PRIMARY KEY (plan_id, artifact_type)
            );
            CREATE INDEX IF NOT EXISTS idx_plan_artifacts_plan ON plan_artifacts(plan_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS plan_supervision_events (
                event_id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN ('approve','steer','pause','resume','reject')),
                actor TEXT NOT NULL DEFAULT 'owner',
                directive TEXT NOT NULL DEFAULT '',
                target_step_id TEXT NOT NULL DEFAULT '',
                target_agent TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_plan_supervision_plan ON plan_supervision_events(plan_id, created_at DESC);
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
            ("active_run_id", "''"),
        ):
            if column not in columns:
                conn.execute(f"ALTER TABLE board_items ADD COLUMN {column} TEXT NOT NULL DEFAULT {default_sql}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_board_items_task_key ON board_items(task_key)")
        plan_columns = {r["name"] for r in conn.execute("PRAGMA table_info(work_plans)")}
        for column, sql_type in (
            ("first_decision", "TEXT"),
            ("first_decision_at", "REAL"),
            ("supervision_state", "TEXT NOT NULL DEFAULT 'pending'"),
            ("approved_by", "TEXT NOT NULL DEFAULT ''"),
            ("approved_at", "REAL"),
            ("steer_directive", "TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in plan_columns:
                conn.execute(f"ALTER TABLE work_plans ADD COLUMN {column} {sql_type}")

