"""Assignment data models, state constants, row deserialization, and deliverable reconciler."""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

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


