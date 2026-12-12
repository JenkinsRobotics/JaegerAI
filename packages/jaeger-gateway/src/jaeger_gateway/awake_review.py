"""A reversible trial for the frequency of local goal review. No tool permissions."""

from __future__ import annotations

import sqlite3
from typing import Any

# The single active trial is derived from public check codes, never goal text.
SCHEMA = """
CREATE TABLE IF NOT EXISTS awake_review_trial (
    agent TEXT PRIMARY KEY, since REAL NOT NULL, evaluated REAL NOT NULL,
    baseline INTEGER NOT NULL, candidate INTEGER NOT NULL,
    accepted INTEGER NOT NULL, reason TEXT NOT NULL, saved_checks INTEGER NOT NULL
);
"""


def reset(
    conn: sqlite3.Connection, agent: str, state: dict[str, Any], now: float
) -> None:
    conn.execute("DELETE FROM awake_review_trial WHERE agent=?", (agent,))
    settings = state["settings"]
    if (
        state["state"] == "awake"
        and not settings["background_paused"]
        and settings["intelligence"] == "continuous"
        and settings["idle_activity"] == "reflect"
        and settings["checks_per_hour"] > 0
        and settings["max_review_minutes"] > 1
    ):
        # Try one change. Owner permissions and the original rolling cap are immutable.
        conn.execute(
            """INSERT INTO awake_review_trial VALUES (?,?,?,60,?,0,'collecting',0)""",
            (agent, now, now, min(120, settings["max_review_minutes"] * 60)),
        )


def timing(conn: sqlite3.Connection, agent: str, now: float) -> dict[str, Any] | None:
    trial = conn.execute(
        "SELECT * FROM awake_review_trial WHERE agent=?", (agent,)
    ).fetchone()
    if not trial:
        return None
    expired = not 0 <= now - trial["evaluated"] < 3600
    active = trial["accepted"] and not expired
    return {
        "baseline_s": trial["baseline"],
        "effective_s": trial["candidate"] if active else trial["baseline"],
        "reason": "expired" if expired else trial["reason"],
        "evaluated_at": trial["evaluated"],
        "saved_checks": trial["saved_checks"] if active else 0,
    }


def evaluate(
    conn: sqlite3.Connection, agent: str, started: float, outcome: str
) -> None:
    trial = conn.execute(
        "SELECT * FROM awake_review_trial WHERE agent=?", (agent,)
    ).fetchone()
    if not trial or started < trial["since"]:
        return
    reason = "activity" if outcome == "review_available" else "inconclusive"
    accepted = saved = 0
    since = max(trial["since"], started - 3600)
    if outcome == "nothing_to_review":
        if trial["accepted"] and 0 <= started - trial["evaluated"] < 3600:
            return
        rows = conn.execute(
            """SELECT started, decision FROM awake_checks WHERE agent=? AND activity='reflect'
            AND started>=? AND started<=? ORDER BY started DESC LIMIT 4""",
            (agent, since, started),
        ).fetchall()
        if len(rows) < 4 or any(row["decision"] != "nothing_to_review" for row in rows):
            return
        # The first pair suggests a slower cadence. Replay it on two later observations
        # that did not select the candidate, with the original rate as baseline.
        first, second, third, fourth = (row["started"] for row in reversed(rows))
        if (
            trial["baseline"] <= second - first < trial["candidate"]
            and trial["baseline"] <= fourth - third < trial["candidate"]
        ):
            accepted, saved, reason = 1, 1, "quiet"
    conn.execute(
        """UPDATE awake_review_trial SET accepted=?, reason=?, saved_checks=?, evaluated=?,
           since=? WHERE agent=?""",
        (accepted, reason, saved, started, since if accepted else started, agent),
    )
