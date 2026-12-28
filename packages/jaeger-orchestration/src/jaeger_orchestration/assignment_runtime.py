"""Unified SQLite WAL Job & Subagent Assignment Runtime (OpenMausBot runtime-contract pattern).

One record, one lifecycle, and one wake lane for every piece of delegated or autonomous work:
    queued -> running -> completed | failed | cancelled
                  |  +-> waiting (for children) -> resume -> running
                  +-> needs_input (question for owner/parent) -> queued -> running
                  +-> continue (step cap hit) -> queued (auto-continue with progress loop guard)

Invariants enforced transactionally in SQLite WAL:
- Every state change writes both the `assignments` row and an append-only `assignment_events` row.
- Progress loop guard: 2 consecutive continuations with 0 successful tool calls, or 3 identical
  errors across continuations, automatically settle the assignment as `failed(stalled)`.
- Restart reconciliation: at boot, any `running` assignment that performed no outward actions
  reruns once (`restarts = 1`); any assignment with recorded outward actions settles `failed(interrupted)`
  so irreversible external actions are never executed twice.
- Parent auto-wake: when all children of a `waiting` parent settle, exactly one wake is written
  to the inbox and `on_wake(parent)` is invoked.
"""

from __future__ import annotations

import json
import hashlib
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "ASSIGNMENT_TERMINAL_STATES",
    "AssignmentRecord",
    "AssignmentRuntime",
    "TurnEvidence",
]

ASSIGNMENT_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})
_ACTIVE_STATES = frozenset({"queued", "running", "waiting", "resume", "needs_input", "pausing", "paused"})
_VALID_MODES = frozenset({"work", "consult", "notify"})
_VALID_REPLIES = frozenset({"resume", "poll", "none"})


_READY_OWNER_FIRST_ORDER = (
    "CASE WHEN origin = 'person' AND initiated_by != 'background' THEN 0 ELSE 1 END ASC, created_at ASC"
)
_UPDATED_DESC_ORDER = "updated_at DESC"

@dataclass
class TurnEvidence:
    """Harness-observed evidence from one execution of an assignment (never trusted from model prose alone)."""

    ok_tool_calls: int = 0
    failed_tool_calls: int = 0
    mutating_tool_calls: int = 0
    readonly_poll_only: bool = False
    errors: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    outward_actions: list[str] = field(default_factory=list)
    steps: int = 0
    model_id: str = ""
    verification: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "TurnEvidence":
        d = dict(raw or {})
        return cls(
            ok_tool_calls=int(d.get("ok_tool_calls") or 0),
            failed_tool_calls=int(d.get("failed_tool_calls") or 0),
            mutating_tool_calls=int(d.get("mutating_tool_calls") or 0),
            readonly_poll_only=bool(d.get("readonly_poll_only", False)),
            errors=[str(x)[:240] for x in (d.get("errors") or []) if str(x).strip()][:10],
            artifacts=[str(x)[:240] for x in (d.get("artifacts") or []) if str(x).strip()][:15],
            outward_actions=[str(x)[:120] for x in (d.get("outward_actions") or []) if str(x).strip()][:20],
            steps=int(d.get("steps") or 0),
            model_id=str(d.get("model_id") or "")[:120],
            verification=dict(d["verification"]) if isinstance(d.get("verification"), Mapping) else {},
        )


@dataclass
class AssignmentRecord:
    assignment_id: str
    root_id: str
    parent_id: str
    depth: int
    origin: str  # person | board | routine | check_back
    requester: str
    assignee: str
    title: str
    brief: str
    mode: str = "work"  # work | consult | notify
    reply: str = "resume"  # resume | poll | none
    required_for_parent: bool | None = None  # None retains legacy work/consult semantics
    status: str = "queued"
    outcome: str = ""
    outcome_detail: str = ""
    question: str = ""
    answer: str = ""
    result: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    executions: int = 0
    continuations: int = 0
    no_progress_streak: int = 0
    last_error_text: str = ""
    same_error_streak: int = 0
    restarts: int = 0
    outward_actions: list[str] = field(default_factory=list)
    board_item_id: str = ""
    initiated_by: str = ""  # '' = owner/person, 'background' = system wake or scheduled routine
    goal_id: str = ""
    agent_id: str = ""
    queue_after: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _row_to_record(row: sqlite3.Row) -> AssignmentRecord:
    return AssignmentRecord(
        assignment_id=str(row["assignment_id"]),
        root_id=str(row["root_id"]),
        parent_id=str(row["parent_id"]),
        depth=int(row["depth"]),
        origin=str(row["origin"]),
        requester=str(row["requester"]),
        assignee=str(row["assignee"]),
        title=str(row["title"]),
        brief=str(row["brief"]),
        mode=str(row["mode"]),
        reply=str(row["reply"]),
        required_for_parent=None if row["required_for_parent"] is None else bool(row["required_for_parent"]),
        status=str(row["status"]),
        outcome=str(row["outcome"]),
        outcome_detail=str(row["outcome_detail"]),
        question=str(row["question"]),
        answer=str(row["answer"]),
        result=str(row["result"]),
        evidence=json.loads(row["evidence_json"] or "{}"),
        executions=int(row["executions"]),
        continuations=int(row["continuations"]),
        no_progress_streak=int(row["no_progress_streak"]),
        last_error_text=str(row["last_error_text"]),
        same_error_streak=int(row["same_error_streak"]),
        restarts=int(row["restarts"]),
        outward_actions=json.loads(row["outward_actions_json"] or "[]"),
        board_item_id=str(row["board_item_id"]),
        initiated_by=str(row["initiated_by"] or "") if "initiated_by" in row.keys() else "",
        goal_id=str(row["goal_id"]),
        agent_id=str(row["agent_id"]),
        queue_after=str(row["queue_after"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        started_at=float(row["started_at"]) if row["started_at"] is not None else None,
        finished_at=float(row["finished_at"]) if row["finished_at"] is not None else None,
    )


def resolve_reconcile_workspace(workspace: Path | str | None = None) -> Path:
    """Workspace that holds board deliverables: explicit, else JAEGER_WORKSPACE, else the process cwd."""
    import os

    if workspace is not None and str(workspace).strip():
        return Path(workspace).expanduser().resolve()
    env = str(os.environ.get("JAEGER_WORKSPACE") or "").strip()
    return Path(env or Path.cwd()).expanduser().resolve()


def _json_pointer_get(doc: Any, pointer: str) -> Any:
    if pointer == "":
        return doc
    cur = doc
    for raw in pointer.split("/")[1:]:
        key = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, Mapping):
            if key not in cur:
                raise KeyError(key)
            cur = cur[key]
        elif isinstance(cur, list):
            cur = cur[int(key)]
        else:
            raise KeyError(key)
    return cur


def build_deliverable_reconciler(
    state_dir: Path | str,
    workspace: Path | str | None = None,
) -> Callable[[AssignmentRecord], dict[str, Any] | None]:
    """Reconciler for outward-acted assignments cut by a restart.

    Looks up the assignment's board item (`board_item_id`) and its declared completion
    contract (expected workspace deliverables plus optional JSON checks). Returns
    status "completed" only when every declared deliverable exists as a regular file
    inside the workspace, is non-empty, was modified at or after the assignment started,
    and passes its checks. Never replays or runs anything; read-only on disk.
    """
    board_db = Path(state_dir).expanduser().resolve() / "task_board.sqlite3"

    def _reconcile(rec: AssignmentRecord) -> dict[str, Any] | None:
        from jaeger_contracts.completion import normalize_completion

        board_item_id = str(getattr(rec, "board_item_id", "") or "").strip()
        if not board_item_id:
            return {"status": "unverified", "detail": "no board item, so no declared deliverables to verify"}
        if not board_db.is_file():
            return {"status": "unverified", "detail": "task board not found"}
        try:
            conn = sqlite3.connect(f"file:{board_db}?mode=ro", uri=True, timeout=5.0)
            try:
                row = conn.execute(
                    "SELECT completion_json FROM board_items WHERE item_id = ?", (board_item_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            return {"status": "unverified", "detail": f"task board unreadable: {exc}"[:200]}
        if row is None:
            return {"status": "unverified", "detail": f"board item {board_item_id} not found"}
        try:
            raw = json.loads(row[0] or "{}")
        except ValueError:
            raw = {}
        if not raw:
            return {"status": "unverified", "detail": f"board item {board_item_id} declares no deliverables"}
        try:
            spec = normalize_completion(raw)
        except ValueError as exc:
            return {"status": "unverified", "detail": f"invalid deliverable contract: {exc}"[:200]}

        root = resolve_reconcile_workspace(workspace)
        since = float(rec.started_at or rec.created_at or 0.0)
        verified: list[dict[str, Any]] = []
        for name in spec["artifacts"]:
            target = root / name
            probe = root
            for part in name.split("/"):
                probe = probe / part
                if probe.is_symlink():
                    return {"status": "unverified", "detail": f"deliverable path uses a symlink: {name}"}
            try:
                target.resolve().relative_to(root)
            except ValueError:
                return {"status": "unverified", "detail": f"deliverable escapes the workspace: {name}"}
            if not target.is_file():
                return {"status": "unverified", "detail": f"expected deliverable missing: {name}"}
            st = target.stat()
            if st.st_size <= 0:
                return {"status": "unverified", "detail": f"expected deliverable is empty: {name}"}
            if since and st.st_mtime < since:
                return {
                    "status": "unverified",
                    "detail": f"deliverable {name} was not modified during this assignment",
                }
            for check in spec.get("checks", []):
                if check["path"] != name:
                    continue
                try:
                    doc = json.loads(target.read_text(encoding="utf-8"))
                    actual = _json_pointer_get(doc, check["pointer"])
                except (OSError, ValueError, KeyError, IndexError, TypeError):
                    return {"status": "unverified", "detail": f"deliverable check unreadable: {name}{check['pointer']}"}
                if actual != check["equals"]:
                    return {"status": "unverified", "detail": f"deliverable check failed: {name}{check['pointer']}"}
            verified.append({"path": name, "size": st.st_size, "mtime": st.st_mtime})
        names = ", ".join(v["path"] for v in verified)
        return {
            "status": "completed",
            "result": f"Deliverables verified on disk after restart without replay: {names}",
            "evidence": {
                **dict(rec.evidence or {}),
                "verification": {
                    "status": "verified",
                    "kind": "workspace_files",
                    "board_item_id": board_item_id,
                    "artifacts": verified,
                    "reconciled_after_restart": True,
                },
            },
        }

    return _reconcile


class AssignmentRuntime:
    """SQLite WAL assignment ledger, loop guard, restart reconciler, and parent wake lane."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        max_depth: int = 3,
        max_continuations: int = 4,
        on_wake: Callable[[AssignmentRecord, list[dict[str, Any]]], None] | None = None,
        on_change: Callable[[AssignmentRecord], None] | None = None,
    ) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "runtime.sqlite3"
        self._lock = threading.RLock()
        self._max_depth = max(1, int(max_depth))
        self._max_continuations = max(1, int(max_continuations))
        self._on_wake = on_wake
        self._on_change = on_change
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
                CREATE TABLE IF NOT EXISTS assignments (
                    assignment_id TEXT PRIMARY KEY,
                    root_id TEXT NOT NULL,
                    parent_id TEXT NOT NULL DEFAULT '',
                    depth INTEGER NOT NULL DEFAULT 0,
                    origin TEXT NOT NULL DEFAULT 'person',
                    requester TEXT NOT NULL DEFAULT '',
                    assignee TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    brief TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'work',
                    reply TEXT NOT NULL DEFAULT 'resume',
                    required_for_parent INTEGER,
                    status TEXT NOT NULL DEFAULT 'queued',
                    outcome TEXT NOT NULL DEFAULT '',
                    outcome_detail TEXT NOT NULL DEFAULT '',
                    question TEXT NOT NULL DEFAULT '',
                    answer TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    executions INTEGER NOT NULL DEFAULT 0,
                    continuations INTEGER NOT NULL DEFAULT 0,
                    no_progress_streak INTEGER NOT NULL DEFAULT 0,
                    last_error_text TEXT NOT NULL DEFAULT '',
                    same_error_streak INTEGER NOT NULL DEFAULT 0,
                    restarts INTEGER NOT NULL DEFAULT 0,
                    outward_actions_json TEXT NOT NULL DEFAULT '[]',
                    board_item_id TEXT NOT NULL DEFAULT '',
                    goal_id TEXT NOT NULL DEFAULT '',
                    agent_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_assignments_status ON assignments(status, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_assignments_parent ON assignments(parent_id, status);
                CREATE INDEX IF NOT EXISTS idx_assignments_board ON assignments(board_item_id);

                CREATE TABLE IF NOT EXISTS assignment_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    assignment_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_assignment_events_aid ON assignment_events(assignment_id, event_id);

                CREATE TABLE IF NOT EXISTS assignment_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recipient TEXT NOT NULL,
                    assignment_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_assignment_inbox_rcpt ON assignment_inbox(recipient, delivered, id);
                """
            )
            if "required_for_parent" not in {r["name"] for r in conn.execute("PRAGMA table_info(assignments)")}:
                conn.execute("ALTER TABLE assignments ADD COLUMN required_for_parent INTEGER")
            if "queue_after" not in {r["name"] for r in conn.execute("PRAGMA table_info(assignments)")}:
                conn.execute("ALTER TABLE assignments ADD COLUMN queue_after TEXT NOT NULL DEFAULT ''")
            if "initiated_by" not in {r["name"] for r in conn.execute("PRAGMA table_info(assignments)")}:
                conn.execute("ALTER TABLE assignments ADD COLUMN initiated_by TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_assignments_dispatch_queue ON assignments(requester, assignee, created_at)")

    def _emit_event(self, conn: sqlite3.Connection, assignment_id: str, event: str, detail: str = "") -> None:
        conn.execute(
            "INSERT INTO assignment_events(assignment_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
            (assignment_id, event[:64], detail[:500], time.time()),
        )

    def _notify_change(self, rec: AssignmentRecord) -> None:
        if self._on_change is not None:
            try:
                self._on_change(rec)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

    def enqueue(
        self,
        *,
        assignee: str,
        title: str,
        brief: str,
        requester: str = "sess_jaeger_chat",
        origin: str = "person",
        parent_id: str = "",
        mode: str = "work",
        reply: str = "resume",
        board_item_id: str = "",
        goal_id: str = "",
        rework: bool = False,
        required_for_parent: bool | None = None,
        check_back_id: str = "",
        dispatch_request_id: str = "",
        queue_after: str = "",
        initiated_by: str = "",
    ) -> dict[str, Any]:
        """Enqueue a new assignment. Returns a typed result dict (invariant I10: never throws into a turn)."""
        clean_assignee = str(assignee or "").strip()
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        clean_brief = str(brief or "").strip()
        if not clean_assignee:
            return {"ok": False, "error": "assignee is required"}
        if not clean_brief:
            return {"ok": False, "error": "brief is required"}
        if not clean_title:
            clean_title = clean_brief.splitlines()[0][:140]
        clean_mode = mode if mode in _VALID_MODES else "work"
        clean_reply = reply if reply in _VALID_REPLIES else "resume"
        if clean_mode == "notify":
            clean_reply = "none"
        if required_for_parent is not None and type(required_for_parent) is not bool:
            return {"ok": False, "error": "required_for_parent must be a boolean"}
        if required_for_parent and (not parent_id or clean_reply == "none"):
            return {"ok": False, "error": "A required child must have a parent and return its result"}
        if check_back_id and (origin != "check_back" or parent_id or not check_back_id.startswith("cb_")):
            return {"ok": False, "error": "A check-back identity requires a root check-back assignment"}

        now = time.time()
        aid = ""
        with self._lock, self._connect() as conn:
            if dispatch_request_id:
                if parent_id or origin != "person" or not requester or len(dispatch_request_id) > 128:
                    return {"ok": False, "error": "Invalid Dispatch request identity."}
                stable = hashlib.sha256(f"{requester}\0{clean_assignee}\0{dispatch_request_id}".encode()).hexdigest()[:32]
                aid = f"as_dispatch_{stable}"
                existing = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (aid,)).fetchone()
                if existing:
                    if (existing["brief"], existing["mode"]) != (clean_brief, clean_mode):
                        return {"ok": False, "error": "Request ID already used for different work."}
                    return {"ok": True, "deduped": True, "assignment": _row_to_record(existing).to_dict()}
                active = conn.execute(
                    """SELECT * FROM assignments WHERE requester=? AND assignee=?
                       AND status NOT IN ('completed','failed','cancelled') ORDER BY created_at DESC LIMIT 1""",
                    (requester, clean_assignee),
                ).fetchone()
                if queue_after:
                    target = conn.execute("SELECT requester,assignee FROM assignments WHERE assignment_id=?", (queue_after,)).fetchone()
                    if target is None or (target["requester"], target["assignee"]) != (requester, clean_assignee):
                        return {"ok": False, "error": "Queue target is not in this Dispatch conversation."}
                    if active is not None:
                        queue_after = str(active["assignment_id"])
                elif active is not None:
                    return {"ok": False, "error": "Work is already active in this conversation. Queue or steer it."}
            elif queue_after:
                return {"ok": False, "error": "Queue requires a Dispatch request identity."}
            depth = 0
            root_id = ""
            if parent_id:
                prow = conn.execute(
                    "SELECT * FROM assignments WHERE assignment_id = ?",
                    (parent_id,),
                ).fetchone()
                if prow is None:
                    return {"ok": False, "error": f"Unknown parent assignment: {parent_id}"}
                if str(prow["status"]) in ASSIGNMENT_TERMINAL_STATES:
                    return {"ok": False, "error": f"Parent assignment {parent_id} is already {prow['status']}"}
                depth = int(prow["depth"]) + 1
                root_id = str(prow["root_id"])
                origin = str(prow["origin"])  # origin written once at root, inherited down
                if depth > self._max_depth:
                    return {"ok": False, "error": f"Delegation depth {depth} exceeds max_depth={self._max_depth}"}
                # Dedupe identical active brief to same assignee under same parent unless rework=True
                if not rework:
                    dup = conn.execute(
                        """SELECT assignment_id FROM assignments
                           WHERE parent_id = ? AND assignee = ? AND brief = ? AND required_for_parent IS ?
                             AND status NOT IN ('completed', 'failed', 'cancelled')
                           LIMIT 1""",
                        (parent_id, clean_assignee, clean_brief, required_for_parent),
                    ).fetchone()
                    if dup is not None:
                        existing = self.get(str(dup["assignment_id"]))
                        return {
                            "ok": True,
                            "deduped": True,
                            "assignment": existing.to_dict() if existing else {"assignment_id": str(dup["assignment_id"])},
                        }

            if not dispatch_request_id:
                aid = f"as_{check_back_id}" if check_back_id else f"as_{uuid.uuid4().hex[:10]}"
            if check_back_id:
                existing = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (aid,)).fetchone()
                if existing is not None:
                    return {"ok": True, "deduped": True, "assignment": _row_to_record(existing).to_dict()}
            if not root_id:
                root_id = aid
            conn.execute(
                """INSERT INTO assignments(
                       assignment_id, root_id, parent_id, depth, origin, requester, assignee,
                       title, brief, mode, reply, required_for_parent, status, board_item_id, goal_id, created_at, updated_at, queue_after, initiated_by
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)""",
                (
                    aid,
                    root_id,
                    parent_id,
                    depth,
                    origin,
                    str(requester or "")[:120],
                    clean_assignee[:80],
                    clean_title,
                    clean_brief,
                    clean_mode,
                    clean_reply,
                    required_for_parent,
                    str(board_item_id or "")[:80],
                    str(goal_id or "")[:80],
                    now,
                    now,
                    queue_after,
                    'background' if str(initiated_by or '').strip().lower() == 'background' else '',
                ),
            )
            self._emit_event(conn, aid, "enqueued", f"assignee={clean_assignee} mode={clean_mode}")
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (aid,)).fetchone()
            rec = _row_to_record(row)
        self._notify_change(rec)
        return {"ok": True, "deduped": False, "assignment": rec.to_dict()}

    def start_execution(self, assignment_id: str, *, agent_id: str = "") -> AssignmentRecord | None:
        """Transition queued/resume -> running and increment executions."""
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None:
                return None
            if str(row["status"]) not in ("queued", "resume"):
                return _row_to_record(row)
            if row["queue_after"]:
                previous = conn.execute("SELECT status FROM assignments WHERE assignment_id=?", (row["queue_after"],)).fetchone()
                if previous is None or previous["status"] not in ASSIGNMENT_TERMINAL_STATES:
                    return _row_to_record(row)
            started_at = float(row["started_at"]) if row["started_at"] is not None else now
            conn.execute(
                """UPDATE assignments
                   SET status = 'running', executions = executions + 1,
                       agent_id = COALESCE(NULLIF(?, ''), agent_id),
                       started_at = ?, updated_at = ?
                   WHERE assignment_id = ?""",
                (str(agent_id or ""), started_at, now, assignment_id),
            )
            self._emit_event(conn, assignment_id, "running", f"exec={int(row['executions']) + 1} agent={agent_id}")
            rec = _row_to_record(
                conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            )
        self._notify_change(rec)
        return rec

    def mark_waiting_for_children(self, assignment_id: str) -> AssignmentRecord | None:
        """Parent handed out child work and now waits until children settle."""
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None or str(row["status"]) in ASSIGNMENT_TERMINAL_STATES:
                return _row_to_record(row) if row is not None else None
            conn.execute(
                "UPDATE assignments SET status = 'waiting', updated_at = ? WHERE assignment_id = ?",
                (now, assignment_id),
            )
            self._emit_event(conn, assignment_id, "waiting", "awaiting child assignments")
            rec = _row_to_record(
                conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            )
        self._notify_change(rec)
        return rec

    def record_outward_action(self, assignment_id: str, action_label: str, *, agent_id: str = "") -> bool:
        """Record an irreversible outward action (send/post/push/pay) so restarts never rerun it."""
        label = str(action_label or "").strip()[:120]
        if not label:
            return False
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT outward_actions_json, status, agent_id FROM assignments WHERE assignment_id = ?",
                (assignment_id,),
            ).fetchone()
            if row is None or (agent_id and (row["status"] != "running" or row["agent_id"] != agent_id)):
                return False
            actions = json.loads(row["outward_actions_json"] or "[]")
            if label not in actions:
                actions.append(label)
            conn.execute(
                "UPDATE assignments SET outward_actions_json = ?, updated_at = ? WHERE assignment_id = ?",
                (json.dumps(actions[-20:]), now, assignment_id),
            )
            self._emit_event(conn, assignment_id, "outward_action", label)
        return True

    def record_execution_end(
        self,
        assignment_id: str,
        *,
        verdict: str,
        content: str,
        evidence: TurnEvidence | Mapping[str, Any] | None = None,
        hit_step_cap: bool = False,
        needs_input_question: str = "",
        error: str = "",
    ) -> dict[str, Any]:
        """Settle, park, or auto-continue an execution using OpenMausBot's progress loop guard."""
        ev = evidence if isinstance(evidence, TurnEvidence) else TurnEvidence.from_dict(evidence)
        clean_content = str(content or "").strip()[:4000]
        clean_question = str(needs_input_question or "").strip()[:1000]
        clean_error = str(error or "").strip()[:500]
        verdict = str(verdict or "").strip().lower()
        now = time.time()

        wake_parent: tuple[AssignmentRecord, list[dict[str, Any]]] | None = None

        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None:
                return {"ok": False, "error": f"Unknown assignment: {assignment_id}"}
            cur = _row_to_record(row)
            if cur.status in ASSIGNMENT_TERMINAL_STATES:
                return {"ok": True, "already_terminal": True, "assignment": cur.to_dict()}

            outward = list(cur.outward_actions)
            for act in ev.outward_actions:
                if act not in outward:
                    outward.append(act)

            # 1. Explicit question for owner/requester -> needs_input
            if cur.status == "pausing":
                # A pausing worker cannot decide to complete or retry a task.
                status = "failed" if outward else "paused"
                detail = ("Paused after a possible outward effect. Review before re-running."
                          if outward else cur.outcome_detail)
                conn.execute(
                    """UPDATE assignments SET status = ?, outcome = ?, outcome_detail = ?, result = ?,
                           evidence_json = ?, outward_actions_json = ?, updated_at = ?, finished_at = ?
                           WHERE assignment_id = ?""",
                    (status, "uncertain_effect" if outward else "paused", detail, clean_content or cur.result,
                     json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, now if outward else None, assignment_id),
                )
                self._emit_event(conn, assignment_id, status, detail[:240])
                rec = _row_to_record(conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone())
                if outward:
                    wake_parent = self._settle_and_notify_parent(conn, rec)
            elif clean_question and not clean_error and verdict not in ("error", "failed", "cancelled", "interrupted", "estop"):
                conn.execute(
                    """UPDATE assignments
                       SET status = 'needs_input', question = ?, result = ?, evidence_json = ?,
                           outward_actions_json = ?, no_progress_streak = 0, same_error_streak = 0, updated_at = ?
                       WHERE assignment_id = ?""",
                    (clean_question, clean_content, json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, assignment_id),
                )
                self._emit_event(conn, assignment_id, "needs_input", clean_question[:240])
                rec = _row_to_record(
                    conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                )
                # Interrupt waiting parent with child's question if applicable
                if rec.parent_id and rec.reply != "none":
                    self._enqueue_inbox(
                        conn,
                        recipient=rec.parent_id,
                        assignment_id=rec.assignment_id,
                        kind="child_question",
                        payload={"assignee": rec.assignee, "title": rec.title, "question": clean_question},
                    )
                    wake_parent = self._maybe_prepare_parent_wake(conn, rec.parent_id, interrupt_for_question=True)
            elif verdict == "deferred" and not clean_error:
                conn.execute(
                    """UPDATE assignments SET status = 'queued', outcome = 'deferred', result = ?,
                           evidence_json = ?, outward_actions_json = ?, updated_at = ? WHERE assignment_id = ?""",
                    (clean_content, json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, assignment_id),
                )
                self._emit_event(conn, assignment_id, "deferred", clean_content[:240])
                rec = _row_to_record(conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone())
            # 2. Hard failure / error
            elif clean_error or verdict not in ("complete", "budget_exhausted"):
                detail = clean_error or f"verdict={verdict}"
                conn.execute(
                    """UPDATE assignments
                       SET status = 'failed', outcome = 'error', outcome_detail = ?, result = ?,
                           evidence_json = ?, outward_actions_json = ?, finished_at = ?, updated_at = ?
                       WHERE assignment_id = ?""",
                    (detail, clean_content, json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, now, assignment_id),
                )
                self._emit_event(conn, assignment_id, "failed", detail[:240])
                rec = _row_to_record(
                    conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                )
                wake_parent = self._settle_and_notify_parent(conn, rec)
            # 3. Continuation (hit step cap before finishing) -> apply OpenMausBot progress loop guard!
            elif hit_step_cap or verdict == "budget_exhausted":
                continuations = cur.continuations + 1
                made_real_progress = (
                    ev.ok_tool_calls > 0 and not ev.readonly_poll_only
                ) or ev.verification.get("status") == "verified"
                no_progress = 0 if made_real_progress else cur.no_progress_streak + 1
                err_sig = ev.errors[-1].strip()[:180] if ev.errors else ""
                if err_sig and err_sig == cur.last_error_text:
                    same_err = cur.same_error_streak + 1
                elif err_sig:
                    same_err = 1
                else:
                    same_err = 0

                stall_reason = ""
                if no_progress >= 2:
                    if ev.readonly_poll_only and ev.ok_tool_calls > 0:
                        stall_reason = f"Stopped after {no_progress} read-only polling continuations without state change."
                    else:
                        stall_reason = f"Stopped after {no_progress} continuations without successful tool progress."
                elif same_err >= 3:
                    stall_reason = f"Stopped after {same_err} identical errors: {err_sig}"
                elif continuations > self._max_continuations:
                    stall_reason = f"Stopped after reaching max {self._max_continuations} continuations."

                if stall_reason:
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'failed', outcome = 'stalled', outcome_detail = ?, result = ?,
                               evidence_json = ?, continuations = ?, no_progress_streak = ?,
                               last_error_text = ?, same_error_streak = ?, outward_actions_json = ?,
                               finished_at = ?, updated_at = ?
                           WHERE assignment_id = ?""",
                        (
                            stall_reason,
                            clean_content,
                            json.dumps(ev.to_dict()),
                            continuations,
                            no_progress,
                            err_sig,
                            same_err,
                            json.dumps(outward[-20:]),
                            now,
                            now,
                            assignment_id,
                        ),
                    )
                    self._emit_event(conn, assignment_id, "stalled", stall_reason)
                    rec = _row_to_record(
                        conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                    )
                    wake_parent = self._settle_and_notify_parent(conn, rec)
                else:
                    # Auto-continue in place!
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'queued', outcome = 'continue', outcome_detail = ?, result = ?,
                               evidence_json = ?, continuations = ?, no_progress_streak = ?,
                               last_error_text = ?, same_error_streak = ?, outward_actions_json = ?, updated_at = ?
                           WHERE assignment_id = ?""",
                        (
                            f"Continuing in place (continuation {continuations}/{self._max_continuations})",
                            clean_content,
                            json.dumps(ev.to_dict()),
                            continuations,
                            no_progress,
                            err_sig,
                            same_err,
                            json.dumps(outward[-20:]),
                            now,
                            assignment_id,
                        ),
                    )
                    self._emit_event(conn, assignment_id, "continue", f"cont={continuations} ok_tools={ev.ok_tool_calls}")
                    rec = _row_to_record(
                        conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                    )
            # 4. Normal completion — check if unfinished children exist
            else:
                open_children = conn.execute(
                    """SELECT COUNT(*) AS c FROM assignments
                       WHERE parent_id = ? AND reply != 'none'
                         AND status NOT IN ('completed', 'failed', 'cancelled')""",
                    (assignment_id,),
                ).fetchone()
                if open_children and int(open_children["c"]) > 0:
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'waiting', result = ?, evidence_json = ?,
                               outward_actions_json = ?, no_progress_streak = 0, same_error_streak = 0, updated_at = ?
                           WHERE assignment_id = ?""",
                        (clean_content, json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, assignment_id),
                    )
                    self._emit_event(conn, assignment_id, "waiting", f"waiting on {int(open_children['c'])} child(ren)")
                    rec = _row_to_record(
                        conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                    )
                else:
                    failed_child = conn.execute(
                        """SELECT assignment_id, status FROM assignments
                           WHERE parent_id = ? AND reply != 'none' AND status IN ('failed', 'cancelled')
                             AND COALESCE(required_for_parent, mode = 'work') = 1
                           ORDER BY created_at LIMIT 1""",
                        (assignment_id,),
                    ).fetchone()
                    status = "failed" if failed_child else "completed"
                    outcome = "dependency_failed" if failed_child else "done"
                    detail = (
                        f"Required child {failed_child['assignment_id']} ended {failed_child['status']}."
                        if failed_child else ""
                    )
                    conn.execute(
                        """UPDATE assignments
                           SET status = ?, outcome = ?, outcome_detail = ?, result = ?,
                               evidence_json = ?, outward_actions_json = ?,
                               no_progress_streak = 0, same_error_streak = 0,
                               finished_at = ?, updated_at = ?
                           WHERE assignment_id = ?""",
                        (status, outcome, detail, clean_content, json.dumps(ev.to_dict()), json.dumps(outward[-20:]), now, now, assignment_id),
                    )
                    self._emit_event(conn, assignment_id, status, detail or f"ok_tools={ev.ok_tool_calls} steps={ev.steps}")
                    rec = _row_to_record(
                        conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                    )
                    wake_parent = self._settle_and_notify_parent(conn, rec)

        self._notify_change(rec)
        if wake_parent is not None and self._on_wake is not None:
            parent_rec, inbox_items = wake_parent
            try:
                self._on_wake(parent_rec, inbox_items)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return {"ok": True, "assignment": rec.to_dict(), "woke_parent": wake_parent is not None}

    def answer_question(self, assignment_id: str, answer: str, *, answered_by: str = "owner") -> dict[str, Any]:
        """Answer a parked `needs_input` assignment and re-queue it to resume immediately."""
        clean = str(answer or "").strip()
        if not clean:
            return {"ok": False, "error": "answer text is required"}
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None:
                return {"ok": False, "error": f"Unknown assignment: {assignment_id}"}
            if str(row["status"]) != "needs_input":
                return {"ok": False, "error": f"Assignment {assignment_id} is {row['status']}, not waiting for input"}
            ans_note = f"[{answered_by} answered]: {clean}"
            conn.execute(
                """UPDATE assignments
                   SET status = 'queued', answer = ?, question = '', outcome = 'answered',
                       outcome_detail = ?, updated_at = ?
                   WHERE assignment_id = ?""",
                (ans_note, f"Answered by {answered_by}", now, assignment_id),
            )
            self._emit_event(conn, assignment_id, "answered", f"by={answered_by}")
            rec = _row_to_record(
                conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            )
        self._notify_change(rec)
        return {"ok": True, "assignment": rec.to_dict()}

    def change_pause(self, assignment_id: str, *, pause: bool, note: str = "") -> dict[str, Any]:
        """Park standalone work. A running worker must acknowledge cancellation before resume."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None or row["board_item_id"]:
                return {"ok": False, "error": "Only standalone assignments can be paused with this control"}
            current = row["status"]
            if pause and current in ("queued", "resume", "running"):
                status = "pausing" if current == "running" else "paused"
                outcome = status
            elif not pause and current == "paused":
                status, outcome = "queued", "owner_resume"
            else:
                return {"ok": False, "error": f"Cannot change pause while assignment is {current}"}
            if row["outward_actions_json"] != "[]" and current != "running":
                return {"ok": False, "error": "Review the recorded action before running this assignment again"}
            detail = note.strip()[:500]
            conn.execute(
                "UPDATE assignments SET status = ?, outcome = ?, outcome_detail = ?, updated_at = ? WHERE assignment_id = ?",
                (status, outcome, detail, time.time(), assignment_id),
            )
            self._emit_event(conn, assignment_id, outcome, detail)
            rec = _row_to_record(conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone())
        self._notify_change(rec)
        return {"ok": True, "assignment": rec.to_dict()}

    def cancel(self, assignment_id: str, *, reason: str = "Stopped by owner") -> dict[str, Any]:
        """Cancel an assignment and cascade cancellation to any non-terminal children."""
        now = time.time()
        cancelled_ids: list[str] = []
        wake_parent: tuple[AssignmentRecord, list[dict[str, Any]]] | None = None
        with self._lock, self._connect() as conn:
            root_row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if root_row is None:
                return {"ok": False, "error": f"Unknown assignment: {assignment_id}"}
            stack = [assignment_id]
            while stack:
                cid = stack.pop()
                row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (cid,)).fetchone()
                if row is None or str(row["status"]) in ASSIGNMENT_TERMINAL_STATES:
                    continue
                conn.execute(
                    """UPDATE assignments
                       SET status = 'cancelled', outcome = 'stopped', outcome_detail = ?,
                           finished_at = ?, updated_at = ?
                       WHERE assignment_id = ?""",
                    (str(reason)[:300], now, now, cid),
                )
                self._emit_event(conn, cid, "cancelled", str(reason)[:240])
                cancelled_ids.append(cid)
                for child in conn.execute("SELECT assignment_id FROM assignments WHERE parent_id = ?", (cid,)).fetchall():
                    stack.append(str(child["assignment_id"]))
            rec = _row_to_record(
                conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            )
            if rec.parent_id and assignment_id in cancelled_ids:
                wake_parent = self._settle_and_notify_parent(conn, rec)

        self._notify_change(rec)
        if wake_parent is not None and self._on_wake is not None:
            try:
                self._on_wake(*wake_parent)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return {"ok": True, "cancelled_ids": cancelled_ids, "assignment": rec.to_dict()}

    def cancel_for_goal(self, goal_id: str, *, reason: str = "Goal paused or completed") -> list[str]:
        """Cancel all non-terminal assignments linked to a goal_id."""
        clean = str(goal_id or "").strip()
        if not clean:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT assignment_id FROM assignments
                   WHERE goal_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')""",
                (clean,),
            ).fetchall()
        cancelled: list[str] = []
        for row in rows:
            res = self.cancel(str(row["assignment_id"]), reason=reason)
            if res.get("ok"):
                cancelled.extend(str(cid) for cid in (res.get("cancelled_ids") or []))
        return cancelled

    @staticmethod
    def _summarize_outward_actions(actions: Sequence[str]) -> tuple[list[str], list[str]]:
        """Pair attempt:<tool> with done:<tool>:<ok|err> to separate finished vs in-flight actions."""
        in_flight: list[str] = []
        finished: list[str] = []
        for label in actions:
            text = str(label or "").strip()
            if text.startswith("attempt:"):
                in_flight.append(text.split(":", 1)[1])
            elif text.startswith("done:"):
                parts = text.split(":", 2)
                tool = parts[1] if len(parts) > 1 else ""
                status = parts[2] if len(parts) > 2 else "ok"
                if tool in in_flight:
                    in_flight.remove(tool)
                finished.append(f"{tool}:{status}")
            elif text:
                in_flight.append(text)
        return finished, in_flight

    def reconcile_on_boot(
        self,
        *,
        outward_reconciler: Callable[[AssignmentRecord], Mapping[str, Any] | None] | None = None,
        workspace: Path | str | None = None,
    ) -> dict[str, Any]:
        """OpenMausBot §5 restart policy: rerun clean cut turns once; inspect outward-acted turns without replaying."""
        now = time.time()
        rerun: list[str] = []
        interrupted: list[str] = []
        waiting: list[str] = []
        reconciled: list[str] = []
        wakes_to_fire: list[tuple[AssignmentRecord, list[dict[str, Any]]]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM assignments WHERE status IN ('running', 'pausing')").fetchall()
            for row in rows:
                rec = _row_to_record(row)
                open_children = conn.execute(
                    """SELECT COUNT(*) AS c FROM assignments
                       WHERE parent_id = ? AND reply != 'none'
                         AND status NOT IN ('completed', 'failed', 'cancelled')""",
                    (rec.assignment_id,),
                ).fetchone()
                if rec.status == "pausing" and not rec.outward_actions:
                    conn.execute(
                        "UPDATE assignments SET status = 'paused', outcome = 'paused', updated_at = ? WHERE assignment_id = ?",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "paused", "Restored pause after restart.")
                elif open_children and int(open_children["c"]) > 0 and not rec.outward_actions:
                    conn.execute(
                        "UPDATE assignments SET status = 'waiting', updated_at = ? WHERE assignment_id = ?",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "waiting on children")
                    waiting.append(rec.assignment_id)
                elif rec.outward_actions:
                    if outward_reconciler is None:
                        outward_reconciler = build_deliverable_reconciler(self._dir, workspace)
                    self._reconcile_outward_assignment(
                        conn,
                        rec,
                        now=now,
                        outward_reconciler=outward_reconciler,
                        reconciled=reconciled,
                        interrupted=interrupted,
                        wakes_to_fire=wakes_to_fire,
                    )
                elif rec.restarts < 1:
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'queued', restarts = restarts + 1, outcome = 'restart_rerun',
                               outcome_detail = 'Rerunning once after restart; verify any partial work first.',
                               updated_at = ?
                           WHERE assignment_id = ?""",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "rerun=1")
                    rerun.append(rec.assignment_id)
                else:
                    detail = "Interrupted by restart a second time; stopped."
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'failed', outcome = 'interrupted', outcome_detail = ?,
                               finished_at = ?, updated_at = ?
                           WHERE assignment_id = ?""",
                        (detail, now, now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "failed: cut twice")
                    interrupted.append(rec.assignment_id)
                    self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)
        self._dispatch_wakes(wakes_to_fire)
        return {"rerun": rerun, "interrupted": interrupted, "waiting": waiting, "reconciled": reconciled}

    def _reconcile_outward_assignment(
        self,
        conn: sqlite3.Connection,
        rec: AssignmentRecord,
        *,
        now: float,
        outward_reconciler: Callable[[AssignmentRecord], Mapping[str, Any] | None] | None,
        reconciled: list[str],
        interrupted: list[str],
        wakes_to_fire: list[tuple[AssignmentRecord, list[dict[str, Any]]]],
    ) -> None:
        finished_actions, in_flight_actions = self._summarize_outward_actions(rec.outward_actions)
        probe = None
        if callable(outward_reconciler):
            try:
                probe = outward_reconciler(rec)
            except Exception:
                logger.warning(
                    "outward_reconciler failed for %s during boot reconciliation",
                    rec.assignment_id,
                    exc_info=True,
                )
                probe = None
        if isinstance(probe, Mapping) and str(probe.get("status") or "") == "completed":
            res_text = str(probe.get("result") or "Verified on disk after restart without replay.")
            ev_json = json.dumps(probe.get("evidence") or rec.evidence, ensure_ascii=False)
            conn.execute(
                """UPDATE assignments
                   SET status = 'completed', outcome = 'reconciled_verified',
                       outcome_detail = ?, result = ?, evidence_json = ?,
                       finished_at = ?, updated_at = ?
                   WHERE assignment_id = ?""",
                ("Verified after restart without replaying outward actions.", res_text, ev_json, now, now, rec.assignment_id),
            )
            self._emit_event(conn, rec.assignment_id, "restart_reconciled", "completed: verified without replay")
            reconciled.append(rec.assignment_id)
            self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)
            return
        parts = []
        if finished_actions:
            parts.append(f"completed before cut: {', '.join(finished_actions[:5])}")
        if in_flight_actions:
            parts.append(f"in-flight at cut: {', '.join(in_flight_actions[:5])}")
        probe_note = str(probe.get("detail") or "").strip() if isinstance(probe, Mapping) else ""
        if probe_note:
            parts.append(probe_note)
        summary = "; ".join(parts) if parts else ", ".join(rec.outward_actions[:5])
        detail = (
            f"Interrupted after outward action(s) ({summary}); "
            "side effects were not replayed."
        )
        conn.execute(
            """UPDATE assignments
               SET status = 'failed', outcome = 'interrupted', outcome_detail = ?,
                   finished_at = ?, updated_at = ?
               WHERE assignment_id = ?""",
            (detail, now, now, rec.assignment_id),
        )
        self._emit_event(conn, rec.assignment_id, "restart_reconciled", f"failed: {summary[:120]}")
        interrupted.append(rec.assignment_id)
        self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)

    def _collect_parent_wake(
        self,
        conn: sqlite3.Connection,
        assignment_id: str,
        wakes: list[tuple[AssignmentRecord, list[dict[str, Any]]]],
    ) -> None:
        wake = self._settle_and_notify_parent(conn, _row_to_record(
            conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone(),
        ))
        if wake is not None:
            wakes.append(wake)

    def _dispatch_wakes(self, wakes: list[tuple[AssignmentRecord, list[dict[str, Any]]]]) -> None:
        if self._on_wake is None:
            return
        for parent_rec, inbox_items in wakes:
            try:
                self._on_wake(parent_rec, inbox_items)
            except Exception:  # noqa: BLE001
                logger.warning("reconcile_on_boot parent wake failed for %s", parent_rec.assignment_id, exc_info=True)

    def _enqueue_inbox(
        self,
        conn: sqlite3.Connection,
        *,
        recipient: str,
        assignment_id: str,
        kind: str,
        payload: Mapping[str, Any],
    ) -> None:
        conn.execute(
            """INSERT INTO assignment_inbox(recipient, assignment_id, kind, payload_json, delivered, created_at)
               VALUES (?, ?, ?, ?, 0, ?)""",
            (recipient, assignment_id, kind, json.dumps(dict(payload), default=str), time.time()),
        )

    def _settle_and_notify_parent(
        self,
        conn: sqlite3.Connection,
        child: AssignmentRecord,
    ) -> tuple[AssignmentRecord, list[dict[str, Any]]] | None:
        if child.reply == "none":
            return None
        target = child.parent_id or child.requester
        if not target:
            return None
        self._enqueue_inbox(
            conn,
            recipient=target,
            assignment_id=child.assignment_id,
            kind=("chief_resume" if not child.parent_id and child.requester == "chief"
                  and child.origin == "person" and child.reply == "resume" else "child_settled"),
            payload={
                "assignment_id": child.assignment_id,
                "assignee": child.assignee,
                "title": child.title,
                "status": child.status,
                "outcome": child.outcome,
                "outcome_detail": child.outcome_detail,
                "result": child.result[:2000],
                "evidence": child.evidence,
            },
        )
        if not child.parent_id or child.reply != "resume":
            return None
        return self._maybe_prepare_parent_wake(conn, child.parent_id, interrupt_for_question=False)

    def _maybe_prepare_parent_wake(
        self,
        conn: sqlite3.Connection,
        parent_id: str,
        *,
        interrupt_for_question: bool,
    ) -> tuple[AssignmentRecord, list[dict[str, Any]]] | None:
        prow = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (parent_id,)).fetchone()
        if prow is None or str(prow["status"]) != "waiting":
            return None
        if not interrupt_for_question:
            remaining = conn.execute(
                """SELECT COUNT(*) AS c FROM assignments
                   WHERE parent_id = ? AND reply != 'none'
                     AND status NOT IN ('completed', 'failed', 'cancelled')""",
                (parent_id,),
            ).fetchone()
            if remaining and int(remaining["c"]) > 0:
                return None
        now = time.time()
        conn.execute(
            "UPDATE assignments SET status = 'resume', updated_at = ? WHERE assignment_id = ?",
            (now, parent_id),
        )
        self._emit_event(
            conn,
            parent_id,
            "resume",
            "child asked question" if interrupt_for_question else "all children settled",
        )
        inbox_rows = conn.execute(
            "SELECT * FROM assignment_inbox WHERE recipient = ? AND delivered = 0 ORDER BY id ASC",
            (parent_id,),
        ).fetchall()
        inbox_ids = [int(r["id"]) for r in inbox_rows]
        if inbox_ids:
            conn.execute(
                f"UPDATE assignment_inbox SET delivered = 1 WHERE id IN ({','.join('?' for _ in inbox_ids)})",
                inbox_ids,
            )
        items = [
            {
                "id": int(r["id"]),
                "assignment_id": str(r["assignment_id"]),
                "kind": str(r["kind"]),
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": float(r["created_at"]),
            }
            for r in inbox_rows
        ]
        parent_rec = _row_to_record(
            conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (parent_id,)).fetchone()
        )
        return (parent_rec, items)

    def pending_chief_wakes(self, assignment_id: str = "") -> list[dict[str, Any]]:
        """Only new resume events; never replay pre-upgrade inbox history."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT id, assignment_id, payload_json FROM assignment_inbox
                   WHERE recipient='chief' AND kind='chief_resume' AND delivered=0
                   AND (?='' OR assignment_id=?) ORDER BY id LIMIT 16""",
                (assignment_id, assignment_id),
            ).fetchall()
        return [{"id": row["id"], "assignment_id": row["assignment_id"],
                 "payload": json.loads(row["payload_json"])} for row in rows]

    def acknowledge_chief_wake(self, event_id: int) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute(
                """UPDATE assignment_inbox SET delivered=1 WHERE id=? AND recipient='chief'
                   AND kind='chief_resume' AND delivered=0""", (event_id,),
            ).rowcount == 1

    def drain_inbox(self, recipient: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM assignment_inbox WHERE recipient = ? AND delivered = 0 AND kind != 'chief_resume' ORDER BY id ASC LIMIT ?",
                (recipient, max(1, min(int(limit), 100))),
            ).fetchall()
            ids = [int(r["id"]) for r in rows]
            if ids:
                conn.execute(
                    f"UPDATE assignment_inbox SET delivered = 1 WHERE id IN ({','.join('?' for _ in ids)})",
                    ids,
                )
        return [
            {
                "id": int(r["id"]),
                "assignment_id": str(r["assignment_id"]),
                "kind": str(r["kind"]),
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def get(self, assignment_id: str) -> AssignmentRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
        return _row_to_record(row) if row is not None else None

    def list_assignments(
        self,
        *,
        status: str | Sequence[str] | None = None,
        assignee: str | None = None,
        parent_id: str | None = None,
        board_item_id: str | None = None,
        limit: int = 40,
        requester: str | None = None,
        ready_only: bool = False,
    ) -> list[AssignmentRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            if isinstance(status, str):
                clauses.append("status = ?")
                params.append(status)
            else:
                st_list = [str(s) for s in status if str(s)]
                if st_list:
                    clauses.append(f"status IN ({','.join('?' for _ in st_list)})")
                    params.extend(st_list)
        if assignee:
            clauses.append("assignee = ?")
            params.append(assignee)
        if parent_id is not None:
            clauses.append("parent_id = ?")
            params.append(parent_id)
        if board_item_id is not None:
            clauses.append("board_item_id = ?")
            params.append(board_item_id)
        if requester is not None:
            clauses.append("requester = ?")
            params.append(requester)
        if ready_only:
            clauses.append("""(queue_after='' OR EXISTS (SELECT 1 FROM assignments predecessor
                WHERE predecessor.assignment_id=assignments.queue_after
                AND predecessor.status IN ('completed','failed','cancelled')))""")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 200)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM assignments {where} ORDER BY {_READY_OWNER_FIRST_ORDER if ready_only else _UPDATED_DESC_ORDER} LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def list_events(self, assignment_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM assignment_events WHERE assignment_id = ? ORDER BY event_id ASC LIMIT ?",
                (assignment_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [
            {
                "event_id": int(r["event_id"]),
                "assignment_id": str(r["assignment_id"]),
                "event": str(r["event"]),
                "detail": str(r["detail"]),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def verify_invariants(self) -> list[str]:
        """Verify OpenMausBot runtime invariants (I1/I7); returns list of violation strings (empty = valid)."""
        violations: list[str] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM assignments").fetchall()
            for r in rows:
                aid = str(r["assignment_id"])
                ev_count = int(
                    conn.execute("SELECT COUNT(*) AS c FROM assignment_events WHERE assignment_id = ?", (aid,)).fetchone()["c"]
                )
                if ev_count == 0:
                    violations.append(f"I7: assignment {aid} has zero events")
                if str(r["status"]) in ASSIGNMENT_TERMINAL_STATES and r["finished_at"] is None:
                    violations.append(f"I4: terminal assignment {aid} missing finished_at")
                if str(r["status"]) == "needs_input" and not str(r["question"] or "").strip():
                    violations.append(f"I1: needs_input assignment {aid} missing question")
        return violations
