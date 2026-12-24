"""Multi-week & quarterly Roadmap / Milestone SQLite WAL planner above 1-15 step ObjectivePlans.

Sits above `ObjectivePlan` (`objective_planner.py`) to coordinate multi-week and quarterly
initiatives with durable SQLite WAL storage, cycle-checked milestone dependencies,
critical-path analysis, schedule drift detection, and cascading re-plan application.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .objective_planner import ObjectivePlan
from .roadmap_drift import (
    MILESTONE_STATUSES,
    MILESTONE_TERMINAL,
    ROADMAP_STATUSES,
    SECONDS_PER_DAY,
    DriftReport,
    Milestone,
    ReplanRecommendation,
    Roadmap,
    RoadmapError,
    ScheduleDriftItem,
    analyze_roadmap_drift,
    build_children_map,
    compute_critical_path,
    compute_topological_order,
    downstream_dependents,
    validate_milestone_dag,
)


class RoadmapStore:
    """SQLite WAL store and schedule-drift planner for multi-week & quarterly roadmaps."""

    def __init__(self, db_path: Path | str) -> None:
        p = Path(db_path).expanduser().resolve()
        if p.suffix != ".sqlite3":
            p.mkdir(parents=True, exist_ok=True)
            p = p / "roadmaps.sqlite3"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
        self._db = p
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS roadmaps (
                    roadmap_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    horizon TEXT NOT NULL DEFAULT 'quarterly',
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    start_at REAL NOT NULL,
                    end_at REAL NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS milestones (
                    milestone_id TEXT PRIMARY KEY,
                    roadmap_id TEXT NOT NULL REFERENCES roadmaps(roadmap_id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    owner TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'planned',
                    target_start_at REAL NOT NULL,
                    target_due_at REAL NOT NULL,
                    actual_start_at REAL,
                    actual_completed_at REAL,
                    progress_pct REAL NOT NULL DEFAULT 0.0,
                    priority INTEGER NOT NULL DEFAULT 2,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS milestone_dependencies (
                    roadmap_id TEXT NOT NULL,
                    milestone_id TEXT NOT NULL REFERENCES milestones(milestone_id) ON DELETE CASCADE,
                    depends_on_id TEXT NOT NULL REFERENCES milestones(milestone_id) ON DELETE CASCADE,
                    PRIMARY KEY (milestone_id, depends_on_id)
                );
                CREATE TABLE IF NOT EXISTS milestone_objectives (
                    roadmap_id TEXT NOT NULL,
                    milestone_id TEXT NOT NULL REFERENCES milestones(milestone_id) ON DELETE CASCADE,
                    objective_id TEXT NOT NULL,
                    objective_title TEXT NOT NULL DEFAULT '',
                    step_count INTEGER NOT NULL DEFAULT 1,
                    plan_json TEXT NOT NULL DEFAULT '{}',
                    linked_at REAL NOT NULL,
                    PRIMARY KEY (milestone_id, objective_id)
                );
                CREATE INDEX IF NOT EXISTS idx_milestones_roadmap
                    ON milestones(roadmap_id, target_due_at ASC);
                """
            )

    def create_roadmap(
        self,
        title: str,
        *,
        horizon: str = "quarterly",
        start_at: float | None = None,
        end_at: float | None = None,
        description: str = "",
        status: str = "active",
        roadmap_id: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> Roadmap:
        clean_title = " ".join(str(title or "").split()).strip()
        if not clean_title:
            raise RoadmapError("invalid_title", "Roadmap title must not be empty.")
        if status not in ROADMAP_STATUSES:
            raise RoadmapError("invalid_status", f"Unsupported roadmap status: {status!r}")
        now = time.time()
        s_at = float(start_at if start_at is not None else now)
        e_at = float(end_at if end_at is not None else (s_at + 90.0 * SECONDS_PER_DAY))
        if e_at < s_at:
            raise RoadmapError("invalid_window", "Roadmap end_at must be >= start_at.")

        rid = str(roadmap_id or "").strip() or f"rm_{uuid.uuid4().hex[:10]}"
        meta = dict(metadata or {})
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO roadmaps (roadmap_id, title, horizon, description, status, "
                "start_at, end_at, metadata_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, clean_title, str(horizon or "quarterly"), str(description or ""), status, s_at, e_at, json.dumps(meta), now, now),
            )
        return Roadmap(rid, clean_title, str(horizon or "quarterly"), str(description or ""), status, s_at, e_at, (), meta, now, now)

    def _hydrate_milestones(self, conn: sqlite3.Connection, roadmap_id: str) -> list[Milestone]:
        rows = conn.execute(
            "SELECT * FROM milestones WHERE roadmap_id = ? ORDER BY target_start_at ASC, target_due_at ASC, milestone_id ASC",
            (roadmap_id,),
        ).fetchall()
        deps: dict[str, list[str]] = {}
        for d in conn.execute(
            "SELECT milestone_id, depends_on_id FROM milestone_dependencies WHERE roadmap_id = ? ORDER BY depends_on_id ASC",
            (roadmap_id,),
        ).fetchall():
            deps.setdefault(str(d["milestone_id"]), []).append(str(d["depends_on_id"]))
        objs: dict[str, list[str]] = {}
        for o in conn.execute(
            "SELECT milestone_id, objective_id FROM milestone_objectives WHERE roadmap_id = ? ORDER BY linked_at ASC",
            (roadmap_id,),
        ).fetchall():
            objs.setdefault(str(o["milestone_id"]), []).append(str(o["objective_id"]))

        return [
            Milestone(
                milestone_id=str(r["milestone_id"]),
                roadmap_id=str(r["roadmap_id"]),
                title=str(r["title"]),
                description=str(r["description"]),
                owner=str(r["owner"]),
                status=str(r["status"]),
                target_start_at=float(r["target_start_at"]),
                target_due_at=float(r["target_due_at"]),
                actual_start_at=float(r["actual_start_at"]) if r["actual_start_at"] is not None else None,
                actual_completed_at=float(r["actual_completed_at"]) if r["actual_completed_at"] is not None else None,
                depends_on=tuple(deps.get(str(r["milestone_id"]), ())),
                objective_ids=tuple(objs.get(str(r["milestone_id"]), ())),
                progress_pct=float(r["progress_pct"]),
                priority=int(r["priority"]),
                metadata=json.loads(r["metadata_json"] or "{}"),
                created_at=float(r["created_at"]),
                updated_at=float(r["updated_at"]),
            )
            for r in rows
        ]

    def get_roadmap(self, roadmap_id: str) -> Roadmap | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM roadmaps WHERE roadmap_id = ?", (roadmap_id,)).fetchone()
            if row is None:
                return None
            milestones = tuple(self._hydrate_milestones(conn, roadmap_id))
        return Roadmap(
            str(row["roadmap_id"]), str(row["title"]), str(row["horizon"]), str(row["description"]),
            str(row["status"]), float(row["start_at"]), float(row["end_at"]), milestones,
            json.loads(row["metadata_json"] or "{}"), float(row["created_at"]), float(row["updated_at"]),
        )

    def list_roadmaps(self, *, status: str | None = None, limit: int = 50) -> list[Roadmap]:
        cap = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            sql = "SELECT roadmap_id FROM roadmaps "
            params: tuple[Any, ...] = (cap,)
            if status:
                sql += "WHERE status = ? "
                params = (status, cap)
            rows = conn.execute(sql + "ORDER BY updated_at DESC LIMIT ?", params).fetchall()
        return [rm for r in rows if (rm := self.get_roadmap(str(r["roadmap_id"]))) is not None]

    def add_milestone(
        self,
        roadmap_id: str,
        title: str,
        *,
        target_start_at: float,
        target_due_at: float,
        depends_on: Sequence[str] = (),
        description: str = "",
        owner: str = "",
        status: str = "planned",
        priority: int = 2,
        milestone_id: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> Milestone:
        clean_title = " ".join(str(title or "").split()).strip()
        if not clean_title:
            raise RoadmapError("invalid_title", "Milestone title must not be empty.")
        if status not in MILESTONE_STATUSES:
            raise RoadmapError("invalid_status", f"Unsupported milestone status: {status!r}")
        if float(target_due_at) < float(target_start_at):
            raise RoadmapError("invalid_window", "Milestone target_due_at must be >= target_start_at.")

        mid = str(milestone_id or "").strip() or f"ms_{uuid.uuid4().hex[:10]}"
        clean_deps = tuple(dict.fromkeys(str(d).strip() for d in depends_on if str(d).strip()))
        now = time.time()
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT 1 FROM roadmaps WHERE roadmap_id = ?", (roadmap_id,)).fetchone() is None:
                raise RoadmapError("unknown_roadmap", f"Roadmap not found: {roadmap_id}")
            dep_map = {m.milestone_id: list(m.depends_on) for m in self._hydrate_milestones(conn, roadmap_id)}
            dep_map[mid] = list(clean_deps)
            validate_milestone_dag(dep_map)

            conn.execute(
                "INSERT INTO milestones (milestone_id, roadmap_id, title, description, owner, status, "
                "target_start_at, target_due_at, progress_pct, priority, metadata_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?)",
                (
                    mid, roadmap_id, clean_title, str(description or ""), str(owner or ""), status,
                    float(target_start_at), float(target_due_at), max(1, min(3, int(priority))),
                    json.dumps(dict(metadata or {})), now, now,
                ),
            )
            for dep_id in clean_deps:
                conn.execute(
                    "INSERT INTO milestone_dependencies (roadmap_id, milestone_id, depends_on_id) VALUES (?, ?, ?)",
                    (roadmap_id, mid, dep_id),
                )
            conn.execute("UPDATE roadmaps SET updated_at = ? WHERE roadmap_id = ?", (now, roadmap_id))
            refreshed = self._hydrate_milestones(conn, roadmap_id)
        return next(m for m in refreshed if m.milestone_id == mid)

    def update_milestone(
        self,
        milestone_id: str,
        *,
        status: str | None = None,
        progress_pct: float | None = None,
        target_start_at: float | None = None,
        target_due_at: float | None = None,
        actual_start_at: float | None = None,
        actual_completed_at: float | None = None,
        depends_on: Sequence[str] | None = None,
    ) -> Milestone:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM milestones WHERE milestone_id = ?", (milestone_id,)).fetchone()
            if row is None:
                raise RoadmapError("unknown_milestone", f"Milestone not found: {milestone_id}")
            roadmap_id = str(row["roadmap_id"])
            new_status = str(status if status is not None else row["status"])
            if new_status not in MILESTONE_STATUSES:
                raise RoadmapError("invalid_status", f"Unsupported milestone status: {new_status!r}")

            new_start = float(target_start_at if target_start_at is not None else row["target_start_at"])
            new_due = float(target_due_at if target_due_at is not None else row["target_due_at"])
            if new_due < new_start:
                raise RoadmapError("invalid_window", "Milestone target_due_at must be >= target_start_at.")

            new_prog = max(0.0, min(100.0, float(progress_pct if progress_pct is not None else row["progress_pct"])))
            act_start = actual_start_at if actual_start_at is not None else row["actual_start_at"]
            act_done = actual_completed_at if actual_completed_at is not None else row["actual_completed_at"]
            if new_status == "completed":
                new_prog = 100.0 if progress_pct is None else new_prog
                act_done = now if act_done is None else act_done

            if depends_on is not None:
                clean_deps = tuple(dict.fromkeys(str(d).strip() for d in depends_on if str(d).strip()))
                dep_map = {m.milestone_id: list(m.depends_on) for m in self._hydrate_milestones(conn, roadmap_id)}
                dep_map[milestone_id] = list(clean_deps)
                validate_milestone_dag(dep_map)
                conn.execute("DELETE FROM milestone_dependencies WHERE milestone_id = ?", (milestone_id,))
                for dep_id in clean_deps:
                    conn.execute(
                        "INSERT INTO milestone_dependencies (roadmap_id, milestone_id, depends_on_id) VALUES (?, ?, ?)",
                        (roadmap_id, milestone_id, dep_id),
                    )

            conn.execute(
                "UPDATE milestones SET status = ?, target_start_at = ?, target_due_at = ?, "
                "actual_start_at = ?, actual_completed_at = ?, progress_pct = ?, updated_at = ? "
                "WHERE milestone_id = ?",
                (new_status, new_start, new_due, act_start, act_done, new_prog, now, milestone_id),
            )
            conn.execute("UPDATE roadmaps SET updated_at = ? WHERE roadmap_id = ?", (now, roadmap_id))
            refreshed = self._hydrate_milestones(conn, roadmap_id)
        return next(m for m in refreshed if m.milestone_id == milestone_id)

    def attach_objective_plan(self, milestone_id: str, plan: ObjectivePlan) -> Milestone:
        """Link a validated 1-15 step `ObjectivePlan` beneath a roadmap milestone."""
        if not (1 <= len(plan.steps) <= 15):
            raise RoadmapError("invalid_objective_plan", f"ObjectivePlan must contain 1..15 steps (got {len(plan.steps)}).")
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT roadmap_id FROM milestones WHERE milestone_id = ?", (milestone_id,)).fetchone()
            if row is None:
                raise RoadmapError("unknown_milestone", f"Milestone not found: {milestone_id}")
            roadmap_id = str(row["roadmap_id"])
            conn.execute(
                "INSERT INTO milestone_objectives (roadmap_id, milestone_id, objective_id, objective_title, "
                "step_count, plan_json, linked_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(milestone_id, objective_id) DO UPDATE SET objective_title = excluded.objective_title, "
                "step_count = excluded.step_count, plan_json = excluded.plan_json, linked_at = excluded.linked_at",
                (roadmap_id, milestone_id, plan.objective_id, plan.title, len(plan.steps), json.dumps(plan.to_dict()), now),
            )
            conn.execute("UPDATE milestones SET updated_at = ? WHERE milestone_id = ?", (now, milestone_id))
            refreshed = self._hydrate_milestones(conn, roadmap_id)
        return next(m for m in refreshed if m.milestone_id == milestone_id)

    def sync_milestone_from_rollups(self, milestone_id: str, rollups: Mapping[str, Mapping[str, Any]]) -> Milestone:
        """Roll up progress across linked `ObjectivePlan` status rollups into milestone progress/status."""
        with self._lock, self._connect() as conn:
            if conn.execute("SELECT 1 FROM milestones WHERE milestone_id = ?", (milestone_id,)).fetchone() is None:
                raise RoadmapError("unknown_milestone", f"Milestone not found: {milestone_id}")
            obj_rows = conn.execute("SELECT objective_id FROM milestone_objectives WHERE milestone_id = ?", (milestone_id,)).fetchall()
        linked_ids = [str(r["objective_id"]) for r in obj_rows]
        if not linked_ids:
            return self.update_milestone(milestone_id)
        total = sum(int(((rollups.get(oid) or {}).get("counts") or {}).get("total") or 0) for oid in linked_ids)
        done = sum(int(((rollups.get(oid) or {}).get("counts") or {}).get("done") or 0) for oid in linked_ids)
        failed = any(int(((rollups.get(oid) or {}).get("counts") or {}).get("failed") or 0) > 0 for oid in linked_ids)
        pct = round((done / total) * 100.0, 2) if total > 0 else 0.0
        status = "completed" if (total > 0 and done >= total) else ("blocked" if failed else "in_progress")
        return self.update_milestone(milestone_id, status=status, progress_pct=pct)

    def _require_roadmap(self, roadmap_id: str) -> Roadmap:
        rm = self.get_roadmap(roadmap_id)
        if rm is None:
            raise RoadmapError("unknown_roadmap", f"Roadmap not found: {roadmap_id}")
        return rm

    def topological_order(self, roadmap_id: str) -> list[Milestone]:
        return compute_topological_order(self._require_roadmap(roadmap_id).milestones)

    def ready_milestones(self, roadmap_id: str) -> list[Milestone]:
        rm = self._require_roadmap(roadmap_id)
        done = {m.milestone_id for m in rm.milestones if m.status == "completed"}
        return [m for m in rm.milestones if m.status not in MILESTONE_TERMINAL and all(d in done for d in m.depends_on)]

    def critical_path(self, roadmap_id: str) -> list[str]:
        return compute_critical_path(self._require_roadmap(roadmap_id).milestones)

    def detect_schedule_drift(
        self,
        roadmap_id: str,
        *,
        now: float | None = None,
        minor_gap_pct: float = 15.0,
        major_gap_pct: float = 35.0,
    ) -> DriftReport:
        return analyze_roadmap_drift(
            self._require_roadmap(roadmap_id), now=now, minor_gap_pct=minor_gap_pct, major_gap_pct=major_gap_pct
        )

    def apply_date_shift_replan(
        self,
        roadmap_id: str,
        milestone_id: str,
        shift_days: float,
        *,
        cascade_dependents: bool = True,
    ) -> list[Milestone]:
        """Shift a milestone's target dates by `shift_days` and optionally cascade to downstream dependents."""
        rm = self._require_roadmap(roadmap_id)
        by_id = {m.milestone_id: m for m in rm.milestones}
        if milestone_id not in by_id:
            raise RoadmapError("unknown_milestone", f"Milestone '{milestone_id}' not in roadmap '{roadmap_id}'.")
        targets = [milestone_id]
        if cascade_dependents:
            targets.extend(downstream_dependents(milestone_id, build_children_map(rm.milestones)))
        delta_s = float(shift_days) * SECONDS_PER_DAY
        return [
            self.update_milestone(mid, target_start_at=by_id[mid].target_start_at + delta_s, target_due_at=by_id[mid].target_due_at + delta_s)
            for mid in targets
            if by_id[mid].status not in MILESTONE_TERMINAL
        ]


__all__ = [
    "MILESTONE_STATUSES",
    "MILESTONE_TERMINAL",
    "ROADMAP_STATUSES",
    "DriftReport",
    "Milestone",
    "ReplanRecommendation",
    "Roadmap",
    "RoadmapError",
    "RoadmapStore",
    "ScheduleDriftItem",
]
