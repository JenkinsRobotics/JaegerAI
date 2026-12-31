"""Recurring Worker -> Teammate promotion proposals and owner-only manual promotion."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .assignment_models import AssignmentRecord
from .assignment_states import has_completion_evidence

logger = logging.getLogger(__name__)

MIN_PASSING_JOBS = 3
MIN_DISTINCT_DAYS = 2
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_task_class(title: str) -> str:
    """Normalize a task title/brief into a stable job-class slug (stripping trailing numbers)."""
    tokens = [t for t in _TOKEN_RE.findall(str(title or "").lower()) if not t.isdigit()]
    return "_".join(tokens[:6]) or "general"


def job_signature(role_preset: str, title: str) -> str:
    """Build the §2.1 job signature: preset role + normalized task class."""
    role = re.sub(r"[^a-z0-9_-]+", "_", str(role_preset or "worker").strip().lower()) or "worker"
    return f"{role}:{normalize_task_class(title)}"


def _tool_scope_key(rec: AssignmentRecord) -> tuple[str, ...]:
    ev = rec.evidence if isinstance(rec.evidence, Mapping) else {}
    raw = ev.get("allowed_tools") or ev.get("tool_scope") or ()
    if isinstance(raw, str):
        return (raw.strip().lower(),) if raw.strip() else ()
    return tuple(sorted({str(x).strip().lower() for x in raw if str(x).strip()}))


def _role_for(rec: AssignmentRecord) -> str:
    ev = rec.evidence if isinstance(rec.evidence, Mapping) else {}
    return str(ev.get("role_preset") or rec.assignee or rec.mode or "worker").strip().lower() or "worker"


@dataclass
class PromotionProposal:
    proposal_id: str
    signature: str
    role_preset: str
    suggested_name: str
    tool_scope: list[str] = field(default_factory=list)
    assignment_ids: list[str] = field(default_factory=list)
    passing_jobs: int = 0
    distinct_days: int = 0
    status: str = "pending"  # pending | approved | dismissed
    approved_by: str = ""
    teammate_id: str = ""
    reason: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class WorkerPromotionService:
    """Evaluates recurring Workers for promotion and executes owner-only promotions."""

    def __init__(
        self,
        assignments: Any,
        *,
        register_teammate: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        existing_roles_fn: Callable[[], Iterable[str]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._assignments = assignments
        self._register_teammate = register_teammate
        self._existing_roles_fn = existing_roles_fn
        self._clock = clock
        self._lock = threading.RLock()
        self._db: Path = Path(assignments._db)
        self._init_table()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_table(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS worker_promotion_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    signature TEXT NOT NULL,
                    role_preset TEXT NOT NULL,
                    suggested_name TEXT NOT NULL,
                    tool_scope_json TEXT NOT NULL DEFAULT '[]',
                    assignment_ids_json TEXT NOT NULL DEFAULT '[]',
                    passing_jobs INTEGER NOT NULL DEFAULT 0,
                    distinct_days INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    approved_by TEXT NOT NULL DEFAULT '',
                    teammate_id TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wpp_sig_status
                    ON worker_promotion_proposals(signature, status);
                """
            )

    @staticmethod
    def _row_to_proposal(row: sqlite3.Row) -> PromotionProposal:
        return PromotionProposal(
            proposal_id=str(row["proposal_id"]),
            signature=str(row["signature"]),
            role_preset=str(row["role_preset"]),
            suggested_name=str(row["suggested_name"]),
            tool_scope=json.loads(row["tool_scope_json"] or "[]"),
            assignment_ids=json.loads(row["assignment_ids_json"] or "[]"),
            passing_jobs=int(row["passing_jobs"] or 0),
            distinct_days=int(row["distinct_days"] or 0),
            status=str(row["status"]),
            approved_by=str(row["approved_by"] or ""),
            teammate_id=str(row["teammate_id"] or ""),
            reason=str(row["reason"] or ""),
            created_at=float(row["created_at"] or 0.0),
            updated_at=float(row["updated_at"] or 0.0),
        )

    def _existing_roles(self) -> set[str]:
        if self._existing_roles_fn is None:
            return set()
        return {str(r).strip().lower() for r in self._existing_roles_fn() if str(r).strip()}

    def evaluate_candidates(self) -> list[PromotionProposal]:
        """Scan completed evidenced assignments and create proposals meeting §2.1 criteria."""
        records: list[AssignmentRecord] = list(self._assignments.list_assignments(status="completed", limit=500))
        grouped: dict[str, list[AssignmentRecord]] = {}
        for rec in records:
            if not has_completion_evidence(rec.evidence, rec.result):
                continue
            sig = job_signature(_role_for(rec), rec.title)
            grouped.setdefault(sig, []).append(rec)

        existing_roles = self._existing_roles()
        now = float(self._clock())
        created: list[PromotionProposal] = []
        with self._lock, self._connect() as conn:
            for sig, items in grouped.items():
                if len(items) < MIN_PASSING_JOBS:
                    continue
                days = {
                    datetime.fromtimestamp(float(r.finished_at or r.updated_at or r.created_at), tz=timezone.utc).date()
                    for r in items
                }
                if len(days) < MIN_DISTINCT_DAYS:
                    continue
                scopes = {_tool_scope_key(r) for r in items}
                if len(scopes) > 1:
                    continue
                role_preset = _role_for(items[0])
                if role_preset in existing_roles:
                    continue
                existing = conn.execute(
                    "SELECT 1 FROM worker_promotion_proposals WHERE signature = ? AND status IN ('pending', 'approved')",
                    (sig,),
                ).fetchone()
                if existing is not None:
                    continue
                pid = f"prop_{uuid.uuid4().hex[:10]}"
                scope_list = list(next(iter(scopes)))
                aids = [r.assignment_id for r in items]
                suggested = role_preset.replace("_", " ").title()
                conn.execute(
                    """INSERT INTO worker_promotion_proposals(
                           proposal_id, signature, role_preset, suggested_name,
                           tool_scope_json, assignment_ids_json, passing_jobs, distinct_days,
                           status, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                    (
                        pid, sig, role_preset, suggested,
                        json.dumps(scope_list), json.dumps(aids), len(items), len(days),
                        now, now,
                    ),
                )
                row = conn.execute("SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (pid,)).fetchone()
                if row is not None:
                    created.append(self._row_to_proposal(row))
        return created

    def list_proposals(self, *, status: str | None = None, evaluate: bool = True) -> list[dict[str, Any]]:
        if evaluate:
            self.evaluate_candidates()
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM worker_promotion_proposals WHERE status = ? ORDER BY created_at DESC",
                    (str(status).strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM worker_promotion_proposals ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_proposal(r).to_dict() for r in rows]

    def _build_teammate_record(
        self,
        *,
        name: str,
        role: str,
        tool_scope: list[str],
        linked_assignments: list[str],
        approved_by: str,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Teammate name is required for promotion.")
        bot_id = re.sub(r"[^a-z0-9_-]+", "_", clean_name.lower()).strip("_") or f"teammate_{uuid.uuid4().hex[:6]}"
        spec = {
            "bot_id": bot_id,
            "name": clean_name,
            "role": str(role or bot_id).strip(),
            "allowed_tools": list(tool_scope),
            "linked_assignments": list(linked_assignments),
            "approved_by": str(approved_by or "owner"),
            "credentials_copied": False,
        }
        if self._register_teammate is not None:
            registered = self._register_teammate(spec)
            if isinstance(registered, Mapping):
                spec = {**spec, **dict(registered), "credentials_copied": False}
        return spec

    def approve_proposal(
        self,
        proposal_id: str,
        *,
        actor: str = "owner",
        owner_authenticated: bool = False,
        name: str = "",
        role: str = "",
    ) -> dict[str, Any]:
        if not owner_authenticated:
            raise PermissionError("Only the owner may approve Worker promotion proposals.")
        now = float(self._clock())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown promotion proposal: {proposal_id}")
            prop = self._row_to_proposal(row)
            if prop.status != "pending":
                raise ValueError(f"Proposal {proposal_id} is already {prop.status}")
            teammate = self._build_teammate_record(
                name=name or prop.suggested_name,
                role=role or prop.role_preset,
                tool_scope=prop.tool_scope,
                linked_assignments=prop.assignment_ids,
                approved_by=actor,
            )
            conn.execute(
                """UPDATE worker_promotion_proposals
                   SET status = 'approved', approved_by = ?, teammate_id = ?, updated_at = ?
                   WHERE proposal_id = ?""",
                (str(actor), str(teammate["bot_id"]), now, prop.proposal_id),
            )
            updated = self._row_to_proposal(
                conn.execute("SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (prop.proposal_id,)).fetchone()
            )
        return {"ok": True, "proposal": updated.to_dict(), "teammate": teammate}

    def dismiss_proposal(
        self,
        proposal_id: str,
        *,
        actor: str = "owner",
        owner_authenticated: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        if not owner_authenticated:
            raise PermissionError("Only the owner may dismiss Worker promotion proposals.")
        now = float(self._clock())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown promotion proposal: {proposal_id}")
            conn.execute(
                """UPDATE worker_promotion_proposals
                   SET status = 'dismissed', approved_by = ?, reason = ?, updated_at = ?
                   WHERE proposal_id = ?""",
                (str(actor), str(reason or "dismissed_by_owner")[:300], now, str(proposal_id)),
            )
            updated = self._row_to_proposal(
                conn.execute("SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (str(proposal_id),)).fetchone()
            )
        return {"ok": True, "proposal": updated.to_dict()}

    def manual_promote(
        self,
        assignment_id: str,
        *,
        name: str,
        role: str = "",
        actor: str = "owner",
        owner_authenticated: bool = False,
    ) -> dict[str, Any]:
        """Owner-only manual promotion of any assignment into a named Teammate regardless of threshold."""
        if not owner_authenticated:
            raise PermissionError("Only the owner may manually promote a Worker.")
        rec = self._assignments.get(assignment_id)
        if rec is None:
            raise KeyError(f"Unknown assignment: {assignment_id}")
        now = float(self._clock())
        role_preset = str(role or _role_for(rec)).strip()
        sig = job_signature(role_preset, rec.title)
        scope = list(_tool_scope_key(rec))
        teammate = self._build_teammate_record(
            name=name,
            role=role_preset,
            tool_scope=scope,
            linked_assignments=[rec.assignment_id],
            approved_by=actor,
        )
        pid = f"prop_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO worker_promotion_proposals(
                       proposal_id, signature, role_preset, suggested_name,
                       tool_scope_json, assignment_ids_json, passing_jobs, distinct_days,
                       status, approved_by, teammate_id, reason, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, 1, 1, 'approved', ?, ?, 'manual_owner_promotion', ?, ?)""",
                (
                    pid, sig, role_preset, str(name).strip(),
                    json.dumps(scope), json.dumps([rec.assignment_id]),
                    str(actor), str(teammate["bot_id"]), now, now,
                ),
            )
            prop = self._row_to_proposal(
                conn.execute("SELECT * FROM worker_promotion_proposals WHERE proposal_id = ?", (pid,)).fetchone()
            )
        return {"ok": True, "proposal": prop.to_dict(), "teammate": teammate}
