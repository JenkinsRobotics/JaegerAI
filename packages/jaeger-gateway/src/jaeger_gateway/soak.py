"""168-Hour Continuous Stability Soak Monitor & v1.1 Release Readiness Scorecard.

Zero external daemons: persists lightweight periodic health samples in embedded
SQLite WAL (`<state_dir>/soak_monitor.sqlite3`) and evaluates JaegerAI against
v1.1 stabilization acceptance criteria:
  - Continuous runtime without crashes (168h target)
  - Mac Studio unified memory consumption within 32 GB budget
  - Routine turn/model HTTP success rate (>= 99%)
  - Autonomous scheduled job completion rate (>= 95%)
  - Zero stuck queued/claimed tasks
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class SoakMonitor:
    """Embedded SQLite WAL continuous stability soak tracker."""

    DEFAULT_TARGET_HOURS = 168.0
    DEFAULT_RAM_BUDGET_GB = 32.0

    def __init__(
        self,
        state_dir: Path,
        *,
        target_hours: float = DEFAULT_TARGET_HOURS,
        ram_budget_gb: float = DEFAULT_RAM_BUDGET_GB,
    ) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._state_dir / "soak_monitor.sqlite3"
        self._lock = threading.RLock()
        self._boot_id = f"boot_{uuid.uuid4().hex[:10]}"
        self._last_sample_mono = 0.0
        self._default_target_hours = max(1.0, float(target_hours))
        self._default_ram_budget_gb = max(4.0, float(ram_budget_gb))
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def boot_id(self) -> str:
        return self._boot_id

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS soak_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS soak_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    boot_id TEXT NOT NULL,
                    pid INTEGER NOT NULL,
                    git_commit TEXT NOT NULL DEFAULT '',
                    uptime_s REAL NOT NULL DEFAULT 0.0,
                    ram_used_gb REAL NOT NULL DEFAULT 0.0,
                    swap_gb REAL NOT NULL DEFAULT 0.0,
                    running_requests INTEGER NOT NULL DEFAULT 0,
                    queued_requests INTEGER NOT NULL DEFAULT 0,
                    claimed_jobs INTEGER NOT NULL DEFAULT 0,
                    model_calls_24h INTEGER NOT NULL DEFAULT 0,
                    model_errors_24h INTEGER NOT NULL DEFAULT 0,
                    p50_latency_ms REAL NOT NULL DEFAULT 0.0,
                    p95_latency_ms REAL NOT NULL DEFAULT 0.0,
                    jobs_done_24h INTEGER NOT NULL DEFAULT 0,
                    jobs_failed_24h INTEGER NOT NULL DEFAULT 0,
                    all_green INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS idx_soak_samples_ts ON soak_samples(ts DESC);
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO soak_meta(key, value) VALUES ('window_started_at', ?)",
                (str(now),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO soak_meta(key, value) VALUES ('target_hours', ?)",
                (str(self._default_target_hours),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO soak_meta(key, value) VALUES ('ram_budget_gb', ?)",
                (str(self._default_ram_budget_gb),),
            )

    def reset_window(self, *, target_hours: float | None = None) -> dict[str, Any]:
        """Start a fresh 168-hour continuous stability soak window."""
        now = time.time()
        th = max(1.0, float(target_hours)) if target_hours is not None else self._default_target_hours
        with self._lock, self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO soak_meta(key, value) VALUES ('window_started_at', ?)", (str(now),))
            conn.execute("INSERT OR REPLACE INTO soak_meta(key, value) VALUES ('target_hours', ?)", (str(th),))
            conn.execute("DELETE FROM soak_samples")
        self._last_sample_mono = 0.0
        return {"ok": True, "window_started_at": now, "target_hours": th, "boot_id": self._boot_id}

    def record_sample(
        self,
        *,
        git_commit: str = "",
        uptime_s: float = 0.0,
        ram_used_gb: float = 0.0,
        swap_gb: float = 0.0,
        running_requests: int = 0,
        queued_requests: int = 0,
        claimed_jobs: int = 0,
        model_calls_24h: int = 0,
        model_errors_24h: int = 0,
        p50_latency_ms: float = 0.0,
        p95_latency_ms: float = 0.0,
        jobs_done_24h: int = 0,
        jobs_failed_24h: int = 0,
        all_green: bool = True,
        min_interval_s: float = 0.0,
    ) -> bool:
        """Record one soak telemetry sample; returns False if throttled by ``min_interval_s``."""
        now_mono = time.monotonic()
        if min_interval_s > 0 and self._last_sample_mono > 0 and (now_mono - self._last_sample_mono) < min_interval_s:
            return False
        now = time.time()
        cutoff = now - 30.0 * 86400.0
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO soak_samples (
                    ts, boot_id, pid, git_commit, uptime_s, ram_used_gb, swap_gb,
                    running_requests, queued_requests, claimed_jobs,
                    model_calls_24h, model_errors_24h, p50_latency_ms, p95_latency_ms,
                    jobs_done_24h, jobs_failed_24h, all_green
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    now,
                    self._boot_id,
                    os.getpid(),
                    str(git_commit or "")[:40],
                    round(max(0.0, float(uptime_s)), 1),
                    round(max(0.0, float(ram_used_gb)), 2),
                    round(max(0.0, float(swap_gb)), 2),
                    max(0, int(running_requests)),
                    max(0, int(queued_requests)),
                    max(0, int(claimed_jobs)),
                    max(0, int(model_calls_24h)),
                    max(0, int(model_errors_24h)),
                    round(max(0.0, float(p50_latency_ms)), 1),
                    round(max(0.0, float(p95_latency_ms)), 1),
                    max(0, int(jobs_done_24h)),
                    max(0, int(jobs_failed_24h)),
                    1 if all_green else 0,
                ),
            )
            conn.execute("DELETE FROM soak_samples WHERE ts < ?", (cutoff,))
        self._last_sample_mono = now_mono
        return True

    def report(self, *, recent_limit: int = 24) -> dict[str, Any]:
        """Compute the live 168-hour soak & v1.1 release readiness scorecard."""
        now = time.time()
        with self._lock, self._connect() as conn:
            meta_rows = {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM soak_meta").fetchall()}
            window_started_at = float(meta_rows.get("window_started_at") or now)
            target_hours = max(1.0, float(meta_rows.get("target_hours") or self._default_target_hours))
            ram_budget_gb = max(4.0, float(meta_rows.get("ram_budget_gb") or self._default_ram_budget_gb))

            agg = conn.execute(
                """SELECT
                    COUNT(*) AS samples,
                    COUNT(DISTINCT boot_id) AS distinct_boots,
                    MAX(ram_used_gb) AS peak_ram_gb,
                    MAX(swap_gb) AS peak_swap_gb,
                    MAX(queued_requests + claimed_jobs) AS max_stuck_tasks,
                    MIN(all_green) AS min_all_green,
                    MIN(ram_used_gb) AS min_ram,
                    COUNT(DISTINCT git_commit) AS builds,
                    MIN(git_commit) AS build,
                    MIN(ts) AS first_ts, MAX(ts) AS last_ts,
                    MAX(sample_gap) AS max_gap
                FROM (
                    SELECT *, ts - LAG(ts) OVER (ORDER BY ts) AS sample_gap
                    FROM soak_samples WHERE ts >= ?
                )""",
                (window_started_at,),
            ).fetchone()
            recent_rows = conn.execute(
                "SELECT * FROM soak_samples WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (window_started_at, max(1, min(int(recent_limit), 200))),
            ).fetchall()

        samples = int(agg["samples"] or 0) if agg else 0
        distinct_boots = int(agg["distinct_boots"] or 0) if agg else 0
        peak_ram_gb = round(float(agg["peak_ram_gb"] or 0.0), 2) if agg else 0.0
        peak_swap_gb = round(float(agg["peak_swap_gb"] or 0.0), 2) if agg else 0.0
        max_stuck = int(agg["max_stuck_tasks"] or 0) if agg else 0
        latest = dict(recent_rows[0]) if recent_rows else {}

        elapsed_hours = round(max(0.0, (now - window_started_at) / 3600.0), 2)
        observed = max(0.0, float(agg["last_ts"] or 0) - float(agg["first_ts"] or 0))
        progress_pct = round(min(100.0, 100.0 * observed / (target_hours * 3600)), 1)
        # The Gateway samples every five minutes. Allow one missed tick, but
        # never bridge an unobserved outage with time spent offline.
        max_gap = max(float(agg["max_gap"] or 0), now - float(agg["last_ts"] or now))
        same_boot = distinct_boots == 1 and latest.get("boot_id") == self._boot_id
        same_build = agg["builds"] == 1 and bool(str(agg["build"] or "").strip())
        coverage_ok = bool(same_boot and same_build and max_gap <= 600 and latest["ts"] <= now)
        restarts = max(0, distinct_boots - 1)

        calls = int(latest.get("model_calls_24h") or 0)
        errors = int(latest.get("model_errors_24h") or 0)
        turn_success_pct = round(((calls - errors) / calls) * 100.0, 2) if calls > 0 else None

        jobs_done = int(latest.get("jobs_done_24h") or 0)
        jobs_failed = int(latest.get("jobs_failed_24h") or 0)
        jobs_total = jobs_done + jobs_failed
        job_success_pct = round((jobs_done / jobs_total) * 100.0, 2) if jobs_total > 0 else None

        current_ram_gb = round(float(latest.get("ram_used_gb") or 0.0), 2)
        current_stuck = int(latest.get("queued_requests") or 0) + int(latest.get("claimed_jobs") or 0)
        ram_ok = 0 < float(agg["min_ram"] or 0) and peak_ram_gb <= ram_budget_gb
        turn_ok = calls > 0 and 100 * errors <= calls
        job_ok = jobs_total > 0 and 100 * jobs_done >= 95 * jobs_total
        stuck_ok = current_stuck == 0
        uptime_complete = coverage_ok and observed >= target_hours * 3600

        gates = {
            "ram_within_32gb": {"ok": ram_ok, "current_gb": current_ram_gb, "peak_gb": peak_ram_gb, "budget_gb": ram_budget_gb},
            "turn_success_99pct": {"ok": turn_ok, "rate_pct": turn_success_pct, "calls_24h": calls, "errors_24h": errors},
            "job_completion_95pct": {"ok": job_ok, "rate_pct": job_success_pct, "done_24h": jobs_done, "failed_24h": jobs_failed},
            "zero_stuck_tasks": {"ok": stuck_ok, "current_stuck": current_stuck, "peak_stuck": max_stuck},
            "continuous_168h": {
                "ok": uptime_complete,
                "observed_hours": round(observed / 3600, 3),
                "max_gap_s": round(max_gap, 1),
                "same_boot": same_boot,
                "same_build": same_build,
                "all_green": bool(agg["min_all_green"]),
                "elapsed_hours": elapsed_hours,
                "target_hours": target_hours,
                "progress_pct": progress_pct,
                "restarts_observed": restarts,
            },
        }
        pending = []
        if not calls:
            pending.append("turn_success_99pct")
        if not jobs_total:
            pending.append("job_completion_95pct")
        if not peak_ram_gb:
            pending.append("ram_within_32gb")
        failing_gates = [
            name for name, gate in gates.items()
            if name != "continuous_168h" and not gate["ok"] and name not in pending
        ]
        if samples and not same_boot:
            failing_gates.append("restarts_observed")
        if samples and not agg["min_all_green"]:
            failing_gates.append("unhealthy_sample")
        if samples and (max_gap > 600 or latest["ts"] > now):
            failing_gates.append("sample_gap")
        if samples and not same_build:
            pending.append("build_identity")
        if failing_gates:
            verdict = "ATTENTION_NEEDED"
        elif uptime_complete and not pending:
            verdict = "PASS"
        else:
            verdict = "SOAKING"

        return {
            "ok": True,
            "verdict": verdict,
            "failing_gates": failing_gates,
            "pending_gates": pending,
            "boot_id": self._boot_id,
            "window_started_at": window_started_at,
            "elapsed_hours": elapsed_hours,
            "target_hours": target_hours,
            "progress_pct": progress_pct,
            "samples": samples,
            "distinct_boots": distinct_boots,
            "restarts_observed": restarts,
            "ram_current_gb": current_ram_gb,
            "ram_peak_gb": peak_ram_gb,
            "ram_budget_gb": ram_budget_gb,
            "swap_peak_gb": peak_swap_gb,
            "p50_latency_ms": float(latest.get("p50_latency_ms") or 0.0),
            "p95_latency_ms": float(latest.get("p95_latency_ms") or 0.0),
            "gates": gates,
            "recent_samples": [dict(r) for r in recent_rows[:12]],
        }


__all__ = ["SoakMonitor"]
