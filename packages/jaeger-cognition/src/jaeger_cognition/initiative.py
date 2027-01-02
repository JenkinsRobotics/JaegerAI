"""Persistent Autonomous Initiative & Drive Engine for Jaeger's CognitiveLifeLoop.

Gives Jaeger safe, auditable, persistent self-directed actions when idle:
- Persists internal drives (`curiosity`, `goal_momentum`, `social`, `energy`),
  autonomy configuration (`enabled`, `cooldown_s`, `max_actions_per_hour`,
  `active_hours`), and a full SQLite WAL **Initiative Journal** of every decision.
- Strictly yields to `OWNER_WORK`, 32 GB `ResourceGovernor`, and E-Stop.
- Executes safe, bounded self-actions (advancing persistent goals, curating memory/skills,
  or stepping connected idle embodiments like Minecraft) while keeping external side effects
  and physical hardware fail-closed behind owner approvals.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

__all__ = ["InitiativeEngine", "text_overlap_ratio"]

SelfActionExecutor = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]]

_WORD_RE = re.compile(r"[a-z0-9_]{3,}")


def text_overlap_ratio(a: str, b: str) -> float:
    """Jaccard token overlap between two short notes; used to detect Groundhog Day goal stagnation."""
    ta = set(_WORD_RE.findall((a or "").lower()))
    tb = set(_WORD_RE.findall((b or "").lower()))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, len(ta | tb))


class InitiativeEngine:
    """SQLite-backed autonomous drive & self-action engine plugged into CognitiveLifeLoop."""

    def __init__(
        self,
        state_dir: Path,
        *,
        goal_provider: Callable[[], list[dict[str, Any]]] | None = None,
        goal_executor: SelfActionExecutor | None = None,
        agenda_executor: SelfActionExecutor | None = None,
        maintenance_executor: SelfActionExecutor | None = None,
        minecraft_executor: SelfActionExecutor | None = None,
        enabled: bool = True,
        cooldown_s: float = 900.0,
        max_actions_per_hour: int = 4,
        maintenance_interval_s: float = 7200.0,
        auto_goal_mode: str = "balanced",
        auto_goal_cooldown_s: float = 600.0,
        max_active_goals: int = 8,
    ) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "cognition_initiative.sqlite3"
        self._lock = threading.RLock()
        self._goal_provider = goal_provider
        self._goal_executor = goal_executor
        self._agenda_executor = agenda_executor
        self._maintenance_executor = maintenance_executor
        self._minecraft_executor = minecraft_executor
        self._default_enabled = bool(enabled)
        self._default_cooldown_s = max(5.0, float(cooldown_s))
        self._default_max_per_hour = max(1, int(max_actions_per_hour))
        self._maintenance_interval_s = max(60.0, float(maintenance_interval_s))
        self._default_auto_goal_mode = auto_goal_mode if auto_goal_mode in ("proactive", "balanced", "conservative", "manual") else "balanced"
        self._default_auto_goal_cooldown_s = max(60.0, float(auto_goal_cooldown_s))
        self._default_max_active_goals = max(1, min(int(max_active_goals), 30))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS initiative_config (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    enabled INTEGER NOT NULL,
                    cooldown_s REAL NOT NULL,
                    max_actions_per_hour INTEGER NOT NULL,
                    active_start_hour INTEGER NOT NULL DEFAULT 0,
                    active_end_hour INTEGER NOT NULL DEFAULT 24,
                    auto_goal_mode TEXT NOT NULL DEFAULT 'balanced',
                    auto_goal_cooldown_s REAL NOT NULL DEFAULT 600.0,
                    max_active_goals INTEGER NOT NULL DEFAULT 8,
                    maintenance_interval_s REAL NOT NULL DEFAULT 7200.0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS initiative_drives (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    curiosity REAL NOT NULL,
                    goal_momentum REAL NOT NULL,
                    social REAL NOT NULL,
                    energy REAL NOT NULL,
                    last_action_at REAL NOT NULL DEFAULT 0.0,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS initiative_journal (
                    action_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_initiative_journal_created
                    ON initiative_journal(created_at DESC);
                """
            )
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(initiative_config)").fetchall()
            }
            migrations = (
                ("auto_goal_mode", f"TEXT NOT NULL DEFAULT '{self._default_auto_goal_mode}'"),
                ("auto_goal_cooldown_s", f"REAL NOT NULL DEFAULT {self._default_auto_goal_cooldown_s}"),
                ("max_active_goals", f"INTEGER NOT NULL DEFAULT {self._default_max_active_goals}"),
                ("maintenance_interval_s", f"REAL NOT NULL DEFAULT {self._maintenance_interval_s}"),
            )
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE initiative_config ADD COLUMN {col_name} {col_def}")
            conn.execute(
                """INSERT OR IGNORE INTO initiative_config
                   (id, enabled, cooldown_s, max_actions_per_hour, active_start_hour, active_end_hour,
                    auto_goal_mode, auto_goal_cooldown_s, max_active_goals, maintenance_interval_s, updated_at)
                   VALUES (1, ?, ?, ?, 0, 24, ?, ?, ?, ?, ?)""",
                (
                    1 if self._default_enabled else 0,
                    self._default_cooldown_s,
                    self._default_max_per_hour,
                    self._default_auto_goal_mode,
                    self._default_auto_goal_cooldown_s,
                    self._default_max_active_goals,
                    self._maintenance_interval_s,
                    now,
                ),
            )
            conn.execute(
                """INSERT OR IGNORE INTO initiative_drives
                   (id, curiosity, goal_momentum, social, energy, last_action_at, updated_at)
                   VALUES (1, 0.45, 0.55, 0.30, 0.85, 0.0, ?)""",
                (now,),
            )

    def get_config(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM initiative_config WHERE id = 1").fetchone()
        keys = set(row.keys())
        return {
            "enabled": bool(row["enabled"]),
            "cooldown_s": float(row["cooldown_s"]),
            "max_actions_per_hour": int(row["max_actions_per_hour"]),
            "active_start_hour": int(row["active_start_hour"]),
            "active_end_hour": int(row["active_end_hour"]),
            "auto_goal_mode": str(row["auto_goal_mode"]) if "auto_goal_mode" in keys else self._default_auto_goal_mode,
            "auto_goal_cooldown_s": float(row["auto_goal_cooldown_s"]) if "auto_goal_cooldown_s" in keys else self._default_auto_goal_cooldown_s,
            "max_active_goals": int(row["max_active_goals"]) if "max_active_goals" in keys else self._default_max_active_goals,
            "maintenance_interval_s": float(row["maintenance_interval_s"]) if "maintenance_interval_s" in keys else self._maintenance_interval_s,
            "updated_at": float(row["updated_at"]),
        }

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        cooldown_s: float | None = None,
        max_actions_per_hour: int | None = None,
        active_start_hour: int | None = None,
        active_end_hour: int | None = None,
        auto_goal_mode: str | None = None,
        auto_goal_cooldown_s: float | None = None,
        max_active_goals: int | None = None,
        maintenance_interval_s: float | None = None,
    ) -> dict[str, Any]:
        cur = self.get_config()
        new_en = cur["enabled"] if enabled is None else bool(enabled)
        new_cd = cur["cooldown_s"] if cooldown_s is None else max(10.0, min(float(cooldown_s), 86400.0))
        new_max = cur["max_actions_per_hour"] if max_actions_per_hour is None else max(1, min(int(max_actions_per_hour), 60))
        new_sh = cur["active_start_hour"] if active_start_hour is None else max(0, min(int(active_start_hour), 23))
        new_eh = cur["active_end_hour"] if active_end_hour is None else max(1, min(int(active_end_hour), 24))
        valid_modes = ("proactive", "balanced", "conservative", "manual")
        new_mode = cur["auto_goal_mode"] if auto_goal_mode is None else (
            str(auto_goal_mode).strip().lower() if str(auto_goal_mode).strip().lower() in valid_modes else cur["auto_goal_mode"]
        )
        mode_default_cd = {"proactive": 300.0, "balanced": 600.0, "conservative": 1800.0, "manual": 3600.0}
        mode_default_cap = {"proactive": 12, "balanced": 8, "conservative": 5, "manual": 8}
        if auto_goal_cooldown_s is not None:
            new_goal_cd = max(60.0, min(float(auto_goal_cooldown_s), 86400.0))
        elif auto_goal_mode is not None:
            new_goal_cd = mode_default_cd.get(new_mode, cur["auto_goal_cooldown_s"])
        else:
            new_goal_cd = cur["auto_goal_cooldown_s"]
        if max_active_goals is not None:
            new_goal_cap = max(1, min(int(max_active_goals), 30))
        elif auto_goal_mode is not None:
            new_goal_cap = mode_default_cap.get(new_mode, cur["max_active_goals"])
        else:
            new_goal_cap = cur["max_active_goals"]
        new_maint = cur["maintenance_interval_s"] if maintenance_interval_s is None else max(300.0, min(float(maintenance_interval_s), 86400.0))
        with self._lock, self._connect() as conn:
            conn.execute(
                """UPDATE initiative_config
                   SET enabled = ?, cooldown_s = ?, max_actions_per_hour = ?,
                       active_start_hour = ?, active_end_hour = ?,
                       auto_goal_mode = ?, auto_goal_cooldown_s = ?,
                       max_active_goals = ?, maintenance_interval_s = ?, updated_at = ?
                   WHERE id = 1""",
                (new_en and 1 or 0, new_cd, new_max, new_sh, new_eh, new_mode, new_goal_cd, new_goal_cap, new_maint, time.time()),
            )
        return self.get_config()

    def get_drives(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM initiative_drives WHERE id = 1").fetchone()
        return {
            "curiosity": round(float(row["curiosity"]), 3),
            "goal_momentum": round(float(row["goal_momentum"]), 3),
            "social": round(float(row["social"]), 3),
            "energy": round(float(row["energy"]), 3),
            "last_action_at": float(row["last_action_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _update_drives_tick(self, *, acted: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM initiative_drives WHERE id = 1").fetchone()
            dt_min = max(0.0, min((now - float(row["updated_at"])) / 60.0, 60.0))
            curiosity = min(1.0, float(row["curiosity"]) + 0.015 * dt_min)
            momentum = min(1.0, float(row["goal_momentum"]) + 0.02 * dt_min)
            social = min(1.0, float(row["social"]) + 0.005 * dt_min)
            energy = min(1.0, float(row["energy"]) + 0.01 * dt_min)
            last_action_at = float(row["last_action_at"])
            if acted:
                curiosity = max(0.15, curiosity - 0.25)
                momentum = max(0.20, momentum - 0.20)
                energy = max(0.25, energy - 0.12)
                last_action_at = now
            conn.execute(
                """UPDATE initiative_drives
                   SET curiosity = ?, goal_momentum = ?, social = ?, energy = ?, last_action_at = ?, updated_at = ?
                   WHERE id = 1""",
                (curiosity, momentum, social, energy, last_action_at, now),
            )
        return self.get_drives()

    def _actions_in_last_hour(self, now: float) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM initiative_journal WHERE status = 'acted' AND created_at >= ?",
                (now - 3600.0,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def record_action(
        self,
        *,
        kind: str,
        status: str,
        reason: str,
        summary: str,
        detail: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = f"act_{uuid.uuid4().hex[:10]}"
        now = time.time()
        payload = dict(detail or {})
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO initiative_journal(action_id, kind, status, reason, summary, detail_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (aid, kind, status, reason[:300], summary[:1000], json.dumps(payload, default=str), now),
            )
        return {
            "action_id": aid,
            "kind": kind,
            "status": status,
            "reason": reason,
            "summary": summary,
            "detail": payload,
            "created_at": now,
        }

    def list_actions(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM initiative_journal ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [
            {
                "action_id": r["action_id"],
                "kind": r["kind"],
                "status": r["status"],
                "reason": r["reason"],
                "summary": r["summary"],
                "detail": json.loads(r["detail_json"] or "{}"),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def status(self) -> dict[str, Any]:
        now = time.time()
        cfg = self.get_config()
        drives = self.get_drives()
        recent = self.list_actions(limit=5)
        next_eligible_in = max(0.0, (drives["last_action_at"] + cfg["cooldown_s"]) - now) if drives["last_action_at"] > 0 else 0.0
        return {
            "config": cfg,
            "drives": drives,
            "actions_last_hour": self._actions_in_last_hour(now),
            "next_eligible_in_s": round(next_eligible_in, 1),
            "recent_actions": recent,
        }

    @staticmethod
    async def _call(fn: SelfActionExecutor, payload: dict[str, Any]) -> dict[str, Any]:
        # Run synchronous self-action executors (multi-step autonomous agent turns, file/SSH/LLM
        # calls) on a worker thread so they NEVER block the Gateway's asyncio HTTP event loop.
        if inspect.iscoroutinefunction(fn):
            res = await fn(payload)
        else:
            res = await asyncio.to_thread(fn, payload)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res  # type: ignore[misc]
        return dict(res) if isinstance(res, Mapping) else {"acted": False}

    def _last_kind_at(self, kind: str) -> float:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(created_at) AS ts FROM initiative_journal WHERE kind = ? AND status = 'acted'",
                (kind,),
            ).fetchone()
        return float(row["ts"] or 0.0) if row else 0.0

    async def evaluate_tick(
        self, ctx: dict[str, Any], *, force: bool = False, goals_only: bool = False,
    ) -> dict[str, Any]:
        """CognitiveLifeLoop proactive handler: decide and run at most one safe self-action."""
        now = time.time()
        cfg = self.get_config()
        drives = self._update_drives_tick(acted=False)
        if not force:
            if not cfg["enabled"]:
                return {"acted": False, "reason": "autonomy_disabled"}
            hour = datetime.now().hour
            start_h, end_h = cfg["active_start_hour"], cfg["active_end_hour"]
            if start_h < end_h and not (start_h <= hour < end_h):
                return {"acted": False, "reason": "outside_active_hours"}
            if drives["last_action_at"] > 0 and (now - drives["last_action_at"]) < cfg["cooldown_s"]:
                return {"acted": False, "reason": "cooldown"}
            if self._actions_in_last_hour(now) >= cfg["max_actions_per_hour"]:
                return {"acted": False, "reason": "hourly_budget_reached"}

        # 0. Fair-share AutoDream / self-maintenance slot: never let active goals starve memory curation,
        #    and never let maintenance burn hourly slots more frequently than maintenance_interval_s!
        maint_interval = max(60.0, float(cfg.get("maintenance_interval_s") or self._maintenance_interval_s))
        last_maint = self._last_kind_at("self_maintenance")
        # Before the first successful maintenance, age the fair-share slot from
        # the oldest journal entry. Keep idle fallback eligible immediately.
        fair_share_since = last_maint
        if not last_maint and not force and not goals_only and self._maintenance_executor is not None:
            with self._lock, self._connect() as conn:
                first = conn.execute("SELECT MIN(created_at) FROM initiative_journal").fetchone()[0]
            fair_share_since = float(first or now)
        maint_due = (
            not force
            and not goals_only
            and self._maintenance_executor is not None
            and (now - fair_share_since) >= maint_interval
        )
        if maint_due:
            outcome = await self._call(self._maintenance_executor, {"drives": drives, "ctx": ctx})
            if outcome.get("acted"):
                self._update_drives_tick(acted=True)
                rec = self.record_action(
                    kind="self_maintenance",
                    status="acted",
                    reason="fair_share_autodream",
                    summary=str(outcome.get("summary") or "AutoDream consolidation & graph curation"),
                    detail=outcome,
                )
                return {
                    "acted": True,
                    "emotion": "calm",
                    "focus": rec["summary"][:60],
                    "summary": rec["summary"],
                    "action": rec,
                }

        # 1. Active persistent goals & Work Board cards with Weighted Fair-Share Rotation:
        #    - Never let a single P1 goal run >2 consecutive ticks when other active goals/cards wait.
        #    - Brand-new owner-created items (last_auto_at == 0) jump to the front of their tier.
        goals = self._goal_provider() if self._goal_provider is not None else []
        if goals and self._goal_executor is not None:
            recent_goal_reasons = [
                str(a.get("reason") or "")
                for a in self.list_actions(limit=6)
                if a.get("kind") == "goal_step" and a.get("status") == "acted"
            ]
            last_reason = recent_goal_reasons[0] if recent_goal_reasons else ""
            consecutive_same = 0
            for r in recent_goal_reasons:
                if r == last_reason and r:
                    consecutive_same += 1
                else:
                    break

            def _goal_sort_key(g: Mapping[str, Any]) -> tuple[int, int, int, float]:
                reason_tag = f"active_goal:{str(g.get('title') or '')[:80]}"
                prio = int(g.get("priority") or 2)
                cp = g.get("checkpoint") if isinstance(g.get("checkpoint"), Mapping) else {}
                last_at = float(cp.get("last_auto_at") or 0.0)
                # Demote a goal that already ran 2+ consecutive ticks if alternatives exist
                demote = 1 if (len(goals) > 1 and consecutive_same >= 2 and reason_tag == last_reason) else 0
                # Fresh unworked items (last_auto_at == 0) get priority within their priority tier
                is_worked = 1 if last_at > 0.0 else 0
                return (demote, prio, is_worked, last_at)

            ordered_goals = sorted(goals, key=_goal_sort_key)
            top_goal = ordered_goals[0]
            outcome = await self._call(self._goal_executor, {"goal": top_goal, "drives": drives, "ctx": ctx})
            if outcome.get("acted"):
                self._update_drives_tick(acted=True)
                rec = self.record_action(
                    kind="goal_step",
                    status="acted",
                    reason=f"active_goal:{top_goal.get('title', '')[:80]}",
                    summary=str(outcome.get("summary") or "Advanced active goal"),
                    detail=outcome,
                )
                return {
                    "acted": True,
                    "emotion": "focused",
                    "focus": f"Autonomous goal: {top_goal.get('title', '')[:60]}",
                    "summary": rec["summary"],
                    "action": rec,
                }
            if outcome.get("reason") == "goal_stagnated_escalated":
                self.record_action(
                    kind="goal_escalated",
                    status="escalated",
                    reason=f"stagnant_goal:{top_goal.get('title', '')[:80]}",
                    summary=str(outcome.get("summary") or "Paused stagnant goal and escalated to Work board"),
                    detail=outcome,
                )

        if goals_only:
            return {"acted": False, "reason": "no_eligible_goal"}

        # 2. Connected Minecraft embodiment self-action
        if self._minecraft_executor is not None:
            outcome = await self._call(self._minecraft_executor, {"drives": drives, "ctx": ctx})
            if outcome.get("acted"):
                self._update_drives_tick(acted=True)
                rec = self.record_action(
                    kind="minecraft_step",
                    status="acted",
                    reason="minecraft_live_idle",
                    summary=str(outcome.get("summary") or "Stepped Minecraft embodiment"),
                    detail=outcome,
                )
                return {
                    "acted": True,
                    "emotion": "happy",
                    "focus": f"Minecraft: {rec['summary'][:60]}",
                    "summary": rec["summary"],
                    "action": rec,
                }

        # 2b. Standing HEARTBEAT.md checks & high-confidence predictions (cadence-gated)
        if self._agenda_executor is not None:
            outcome = await self._call(self._agenda_executor, {"drives": drives, "ctx": ctx})
            if outcome.get("acted"):
                self._update_drives_tick(acted=True)
                rec = self.record_action(
                    kind="proactive_agenda",
                    status="acted",
                    reason=str(outcome.get("reason") or "heartbeat_agenda"),
                    summary=str(outcome.get("summary") or "Executed proactive agenda item"),
                    detail=outcome,
                )
                return {
                    "acted": True,
                    "emotion": "focused",
                    "focus": rec["summary"][:60],
                    "summary": rec["summary"],
                    "action": rec,
                }

        # 3. Safe self-maintenance / memory curation heartbeat (strictly gated by maintenance_interval_s
        #    so empty goal queues never burn all hourly actions repeating AutoDream every 15 minutes)
        if not maint_due and self._maintenance_executor is not None and (force or last_maint == 0.0 or (now - last_maint) >= maint_interval):
            outcome = await self._call(self._maintenance_executor, {"drives": drives, "ctx": ctx})
            if outcome.get("acted"):
                self._update_drives_tick(acted=True)
                rec = self.record_action(
                    kind="self_maintenance",
                    status="acted",
                    reason="periodic_curation",
                    summary=str(outcome.get("summary") or "Synced memory & world model"),
                    detail=outcome,
                )
                return {
                    "acted": True,
                    "emotion": "calm",
                    "focus": rec["summary"][:60],
                    "summary": rec["summary"],
                    "action": rec,
                }

        return {"acted": False, "reason": "nothing_due"}
