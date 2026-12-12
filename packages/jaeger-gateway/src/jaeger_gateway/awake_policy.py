"""Owner-controlled admission for personal activity on the existing life loop."""

from __future__ import annotations

import sqlite3
from typing import Any

DEFAULTS = {
    "intelligence": "power_saving",
    "checks_per_hour": 4,
    "idle_activity": "reflect",
    "background_paused": False,
    "max_review_minutes": 0,
}
INTERVAL = {"power_saving": 0, "balanced": 900, "continuous": 60}
CHOICES = {
    "max_review_minutes": (0, 2),
    "intelligence": tuple(INTERVAL),
    "checks_per_hour": (0, 1, 4, 12, 30, 60),
    "idle_activity": ("reflect", "goals", "explore", "adaptive", "configured"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS awake_checks (
    agent TEXT NOT NULL, started REAL NOT NULL, activity TEXT NOT NULL,
    decision TEXT NOT NULL, PRIMARY KEY (agent, started)
);
"""


def pause_reason(state: dict[str, Any], resources: dict[str, Any]) -> str | None:
    if state["state"] != "awake":
        return "asleep"
    if resources.get("estop_active"):
        return "emergency_stop"
    if state["approvals"]:
        return "approval"
    if (
        state.get("running")
        or state.get("queued")
        or resources.get("active_owner_runs")
    ):
        return "work"
    if state["settings"]["background_paused"]:
        return "manual"
    if not state["settings"]["checks_per_hour"]:
        return "disabled"
    if not resources.get("idle_life_allowed_now", True):
        return "resources"
    return None


def recent(conn: sqlite3.Connection, agent: str, now: float) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in conn.execute(
            """SELECT started, activity, decision FROM awake_checks WHERE agent=? AND started>?
           ORDER BY started DESC LIMIT 60""",
            (agent, now - 3600),
        )
    ]


def budget_reason(state: dict[str, Any], trigger: str, now: float) -> str | None:
    settings = state["settings"]
    profile = settings["intelligence"]
    if profile == "power_saving" and not trigger.startswith("perception:"):
        return "event_only"
    checks = state["recent_checks"]
    if len(checks) >= settings["checks_per_hour"]:
        return "hourly_budget"
    # A clock rollback must not create a new allowance.
    if checks and now <= checks[0]["started"]:
        return "clock"
    trial = state.get("review_timing")
    interval = trial["effective_s"] if trial else INTERVAL[profile]
    if checks and now - checks[0]["started"] < interval:
        return "interval"
    return None
