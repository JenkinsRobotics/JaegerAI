"""Memory 2.0: SQLite WAL Persistent Learning Stores, Adaptive Recall, Multi-Day Goals & Cascading Forget.

Synthesizes production patterns into a zero-external-daemon SQLite WAL store
designed for a 32 GB 24/7 single-machine AI business team & persistent droid:
- **Agno `LearningMachine` + `Curator`**: Scoped stores (`user_profile`, `business`,
  `project`, `entity`, `learned_knowledge`, `decision_log`, `goal`, `episodic`).
- **CrewAI `RecallFlow` + `MemoryScope`**: Multi-factor recall scoring
  (BM25/token overlap + recency decay + importance + recall reinforcement).
- **AutoGPT `recall_cascade` + `recall_stamp` + `dream`**: Provenance-linked
  cascading forget (forgetting a source fact automatically retracts derived
  memories!), 30-day recall-protected consolidation, and persistent multi-day
  goals (business pipelines AND idle Minecraft persistence).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")

VALID_SCOPES = frozenset(
    {
        "user_profile",
        "business",
        "project",
        "entity",
        "learned_knowledge",
        "decision_log",
        "goal",
        "episodic",
    }
)


@dataclass(frozen=True)
class LearningEntry:
    entry_id: str
    scope: str
    subject: str
    content: str
    importance: float
    tags: tuple[str, ...] = ()
    parent_ids: tuple[str, ...] = ()
    recall_count: int = 0
    share_across_projects: bool = False
    generalized: bool = False
    last_recalled_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "scope": self.scope,
            "subject": self.subject,
            "content": self.content,
            "importance": self.importance,
            "tags": list(self.tags),
            "parent_ids": list(self.parent_ids),
            "recall_count": self.recall_count,
            "share_across_projects": self.share_across_projects,
            "generalized": self.generalized,
            "last_recalled_at": self.last_recalled_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class PersistentGoal:
    goal_id: str
    domain: str  # "business" | "youtube" | "engineering" | "minecraft" | "droid"
    title: str
    status: str  # "active" | "paused" | "completed" | "abandoned"
    priority: int
    checkpoint: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "domain": self.domain,
            "title": self.title,
            "status": self.status,
            "priority": self.priority,
            "checkpoint": dict(self.checkpoint),
            "notes": self.notes,
            "updated_at": self.updated_at,
        }


def _goal_from_row(row: tuple) -> PersistentGoal:
    return PersistentGoal(
        goal_id=row[0], domain=row[1], title=row[2], status=row[3], priority=int(row[4]),
        checkpoint=json.loads(row[5] or "{}"), notes=row[6], updated_at=float(row[7]),
    )


class PersistentLearningStore:
    """SQLite WAL learning, adaptive recall, cascading-forget, and multi-day goal store."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._dir / "learning_memory.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS learning_entries (
                    entry_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    content TEXT NOT NULL,
                    importance REAL NOT NULL DEFAULT 0.5,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    parent_ids_json TEXT NOT NULL DEFAULT '[]',
                    recall_count INTEGER NOT NULL DEFAULT 0,
                    last_recalled_at REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_learning_scope ON learning_entries(scope, updated_at DESC);

                CREATE TABLE IF NOT EXISTS persistent_goals (
                    goal_id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    priority INTEGER NOT NULL DEFAULT 2,
                    checkpoint_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_goals_domain_status ON persistent_goals(domain, status, priority);
                """
            )

            # Existing rows lack source boundaries. They remain available for explicit
            # owner review, but cannot enter another prompt or proposal automatically.
            columns = {row[1] for row in conn.execute("PRAGMA table_info(learning_entries)")}
            if "share_across_projects" not in columns:
                conn.execute("ALTER TABLE learning_entries ADD COLUMN share_across_projects INTEGER NOT NULL DEFAULT 0")
            if "generalized" not in columns:
                conn.execute("ALTER TABLE learning_entries ADD COLUMN generalized INTEGER NOT NULL DEFAULT 0")

    def set_sharing(self, entry_id: str, *, enabled: bool) -> bool:
        if type(enabled) is not bool:
            raise ValueError("Sharing must be a boolean")
        with self._lock, self._connect() as conn:
            return conn.execute(
                "UPDATE learning_entries SET share_across_projects = ? WHERE entry_id = ?",
                (enabled, entry_id),
            ).rowcount == 1

    def add(
        self,
        *,
        scope: str,
        content: str,
        subject: str = "owner",
        importance: float = 0.6,
        tags: Sequence[str] = (),
        parent_ids: Sequence[str] = (),
        entry_id: str | None = None,
        generalized: bool = False,
    ) -> LearningEntry:
        clean_scope = scope if scope in VALID_SCOPES else "learned_knowledge"
        clean_subject = subject.strip() or "owner"
        clean_content = content.strip()
        norm_content = " ".join(clean_content.lower().split())
        now = time.time()
        norm_tags = tuple(dict.fromkeys(str(t).strip().lower() for t in tags if str(t).strip()))
        norm_parents = tuple(dict.fromkeys(str(p).strip() for p in parent_ids if str(p).strip()))
        imp = max(0.0, min(1.0, float(importance)))
        with self._lock, self._connect() as conn:
            if entry_id is None and norm_content:
                existing_rows = conn.execute(
                    "SELECT * FROM learning_entries WHERE scope = ? AND subject = ?",
                    (clean_scope, clean_subject),
                ).fetchall()
                for row in existing_rows:
                    existing = self._row_to_entry(row)
                    if " ".join(existing.content.strip().lower().split()) == norm_content:
                        merged_tags = tuple(dict.fromkeys([*existing.tags, *norm_tags]))
                        merged_parents = tuple(dict.fromkeys([*existing.parent_ids, *norm_parents]))
                        merged_imp = max(existing.importance, imp)
                        merged_shared = bool(existing.share_across_projects or generalized)
                        merged_gen = bool(existing.generalized or generalized)
                        conn.execute(
                            """
                            UPDATE learning_entries
                            SET content = ?, importance = ?, tags_json = ?, parent_ids_json = ?,
                                updated_at = ?, share_across_projects = ?, generalized = ?
                            WHERE entry_id = ?
                            """,
                            (
                                clean_content,
                                merged_imp,
                                json.dumps(list(merged_tags)),
                                json.dumps(list(merged_parents)),
                                now,
                                merged_shared,
                                merged_gen,
                                existing.entry_id,
                            ),
                        )
                        return LearningEntry(
                            entry_id=existing.entry_id,
                            scope=clean_scope,
                            subject=clean_subject,
                            content=clean_content,
                            importance=merged_imp,
                            tags=merged_tags,
                            parent_ids=merged_parents,
                            recall_count=existing.recall_count,
                            share_across_projects=merged_shared,
                            generalized=merged_gen,
                            last_recalled_at=existing.last_recalled_at,
                            created_at=existing.created_at,
                            updated_at=now,
                        )
            eid = entry_id or f"mem_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT OR REPLACE INTO learning_entries
                (entry_id, scope, subject, content, importance, tags_json, parent_ids_json,
                 recall_count, last_recalled_at, created_at, updated_at, share_across_projects, generalized)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0.0, ?, ?, ?, ?)
                """,
                (
                    eid,
                    clean_scope,
                    clean_subject,
                    clean_content,
                    imp,
                    json.dumps(list(norm_tags)),
                    json.dumps(list(norm_parents)),
                    now,
                    now,
                    generalized,
                    generalized,
                ),
            )
        return LearningEntry(
            entry_id=eid,
            scope=clean_scope,
            subject=clean_subject,
            content=clean_content,
            importance=imp,
            tags=norm_tags,
            parent_ids=norm_parents,
            share_across_projects=generalized,
            generalized=generalized,
            created_at=now,
            updated_at=now,
        )

    def record(
        self,
        *,
        kind: str = "learned_knowledge",
        summary: str,
        tags: Sequence[str] = (),
        confidence: float = 0.75,
        subject: str = "owner",
        parent_ids: Sequence[str] = (),
        generalized: bool = False,
    ) -> LearningEntry:
        """High-level reflection adapter mapping semantic reflection kinds onto scoped learning entries."""
        kind_low = str(kind or "learned_knowledge").strip().lower()
        scope_map = {
            "owner_correction": "user_profile",
            "preference": "user_profile",
            "failure_reflection": "decision_log",
            "loop_halted": "decision_log",
            "decision": "decision_log",
            "workflow_reflection": "learned_knowledge",
            "skill_captured": "learned_knowledge",
        }
        scope = scope_map.get(kind_low, kind_low if kind_low in VALID_SCOPES else "learned_knowledge")
        all_tags = list(dict.fromkeys([kind_low, *[str(t) for t in tags if str(t).strip()]]))
        return self.add(
            scope=scope,
            content=summary,
            subject=subject,
            importance=max(0.1, min(1.0, float(confidence))),
            tags=all_tags,
            parent_ids=parent_ids,
            generalized=generalized,
        )

    @staticmethod
    def _row_to_entry(row: tuple[Any, ...]) -> LearningEntry:
        return LearningEntry(
            entry_id=row[0],
            scope=row[1],
            subject=row[2],
            content=row[3],
            importance=float(row[4]),
            tags=tuple(json.loads(row[5] or "[]")),
            parent_ids=tuple(json.loads(row[6] or "[]")),
            recall_count=int(row[7] or 0),
            last_recalled_at=float(row[8] or 0.0),
            created_at=float(row[9] or 0.0),
            updated_at=float(row[10] or 0.0),
            share_across_projects=bool(row[11]),
            generalized=bool(row[12]),
        )

    def generalized_entries(self, *, scope: str, limit: int) -> list[LearningEntry]:
        """Only fixed-vocabulary lessons may feed unattended skill synthesis."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM learning_entries WHERE scope = ? AND generalized = 1
                   AND share_across_projects = 1 ORDER BY updated_at DESC LIMIT ?""",
                (scope, max(1, int(limit))),
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def entry_count(self) -> int:
        """Return a diagnostic count without reading or changing private content."""
        with self._lock, self._connect() as conn:
            return int(conn.execute("SELECT count(*) FROM learning_entries").fetchone()[0])

    def list_entries(self, *, scope: str | None = None, limit: int = 100, offset: int = 0) -> list[LearningEntry]:
        with self._lock, self._connect() as conn:
            if scope:
                rows = conn.execute(
                    "SELECT * FROM learning_entries WHERE scope = ? ORDER BY updated_at DESC, entry_id LIMIT ? OFFSET ?",
                    (scope, max(1, int(limit)), max(0, int(offset))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM learning_entries ORDER BY updated_at DESC, entry_id LIMIT ? OFFSET ?",
                    (max(1, int(limit)), max(0, int(offset))),
                ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def recall(
        self,
        query: str,
        *,
        scopes: Sequence[str] | None = None,
        limit: int = 8,
        stamp_recall: bool = True,
        shared_only: bool = False,
    ) -> list[LearningEntry]:
        """Adaptive multi-factor recall (token overlap + recency + importance + recall boost)."""
        q_tokens = set(_TOKEN_RE.findall((query or "").lower()))
        # Apply consent before ranking, limiting or stamping recall history.
        sql = "SELECT * FROM learning_entries WHERE 1"
        if shared_only:
            sql += " AND share_across_projects = 1"
        if scopes:
            sql += " AND scope IN (" + ",".join("?" for _ in scopes) + ")"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, tuple(scopes or ())).fetchall()

        now = time.time()
        scored: list[tuple[float, LearningEntry]] = []
        for row in rows:
            entry = self._row_to_entry(row)
            doc_tokens = set(_TOKEN_RE.findall(f"{entry.subject} {entry.content} {' '.join(entry.tags)}".lower()))
            overlap = (len(q_tokens & doc_tokens) / max(1, len(q_tokens))) if q_tokens else 0.25
            if q_tokens and overlap == 0.0:
                continue
            age_days = max(0.0, (now - entry.updated_at) / 86400.0)
            recency = math.exp(-age_days / 30.0)
            reinforcement = min(0.3, entry.recall_count * 0.05)
            score = (0.55 * overlap) + (0.25 * entry.importance) + (0.20 * recency) + reinforcement
            scored.append((score, entry))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        top = [e for _, e in scored[: max(1, int(limit))]]
        if stamp_recall and top:
            with self._lock, self._connect() as conn:
                for e in top:
                    conn.execute(
                        "UPDATE learning_entries SET recall_count = recall_count + 1, last_recalled_at = ? WHERE entry_id = ?",
                        (now, e.entry_id),
                    )
        return top

    def forget(self, entry_id: str, *, cascade: bool = True) -> list[str]:
        """Forget an entry and (when ``cascade=True``) recursively retract all derived memories."""
        removed: list[str] = []
        with self._lock, self._connect() as conn:
            all_rows = conn.execute("SELECT entry_id, parent_ids_json FROM learning_entries").fetchall()
            children_map: dict[str, list[str]] = {}
            existing_ids: set[str] = set()
            for eid, pjson in all_rows:
                existing_ids.add(eid)
                for pid in json.loads(pjson or "[]"):
                    children_map.setdefault(str(pid), []).append(eid)

            if entry_id not in existing_ids:
                return []

            queue = [entry_id]
            seen: set[str] = set()
            while queue:
                cur = queue.pop(0)
                if cur in seen:
                    continue
                seen.add(cur)
                removed.append(cur)
                if cascade:
                    queue.extend(children_map.get(cur, ()))

            placeholders = ",".join("?" for _ in removed)
            conn.execute(f"DELETE FROM learning_entries WHERE entry_id IN ({placeholders})", tuple(removed))
        return removed

    def consolidate(self, *, max_age_days: float = 30.0, min_importance: float = 0.25) -> int:
        """Prune stale low-importance memories while sparing anything recalled within ``max_age_days``."""
        cutoff = time.time() - (max_age_days * 86400.0)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM learning_entries
                WHERE importance < ?
                  AND updated_at < ?
                  AND (last_recalled_at = 0.0 OR last_recalled_at < ?)
                """,
                (min_importance, cutoff, cutoff),
            )
            return int(cur.rowcount or 0)

    # --- Persistent Multi-Day Goals (Business Pipelines + Idle Minecraft / Droid Life) ---

    def upsert_goal(
        self,
        *,
        domain: str,
        title: str,
        status: str = "active",
        priority: int = 2,
        checkpoint: Mapping[str, Any] | None = None,
        notes: str = "",
        goal_id: str | None = None,
    ) -> PersistentGoal:
        gid = goal_id or f"goal_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            if checkpoint is None and goal_id:
                prev = conn.execute(
                    "SELECT checkpoint_json FROM persistent_goals WHERE goal_id = ?",
                    (gid,),
                ).fetchone()
                try:
                    cp = dict(json.loads(prev[0] or "{}")) if prev and prev[0] else {}
                except (ValueError, TypeError):
                    cp = {}
            else:
                cp = dict(checkpoint or {})
            conn.execute(
                """
                INSERT OR REPLACE INTO persistent_goals
                (goal_id, domain, title, status, priority, checkpoint_json, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (gid, domain.strip().lower(), title.strip(), status, int(priority), json.dumps(cp), notes, now),
            )
        return PersistentGoal(
            goal_id=gid,
            domain=domain.strip().lower(),
            title=title.strip(),
            status=status,
            priority=int(priority),
            checkpoint=cp,
            notes=notes,
            updated_at=now,
        )

    def edit_goal(
        self, goal_id: str, *, title: str | None = None, status: str | None = None,
        notes: str | None = None,
    ) -> PersistentGoal | None:
        with self._lock, self._connect() as conn:
            changed = conn.execute(
                """UPDATE persistent_goals SET title = COALESCE(?, title),
                   status = COALESCE(?, status), notes = COALESCE(?, notes), updated_at = ?
                   WHERE goal_id = ?""",
                (title, status, notes, time.time(), goal_id),
            )
            if not changed.rowcount:
                return None
            row = conn.execute(
                "SELECT goal_id, domain, title, status, priority, checkpoint_json, notes, updated_at "
                "FROM persistent_goals WHERE goal_id = ?",
                (goal_id,),
            ).fetchone()
            return _goal_from_row(row)

    def list_goals(self, *, domain: str | None = None, status: str | None = None) -> list[PersistentGoal]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(domain.strip().lower())
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT goal_id, domain, title, status, priority, checkpoint_json, notes, updated_at "
                f"FROM persistent_goals {where} ORDER BY priority ASC, updated_at DESC",
                tuple(params),
            ).fetchall()
        return [_goal_from_row(row) for row in rows]


__all__ = ["LearningEntry", "PersistentGoal", "PersistentLearningStore", "VALID_SCOPES"]
