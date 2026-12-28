"""Local companion lifecycle. No scheduler, inference, or tool authority."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from uuid import UUID

from . import awake_journal, awake_policy, awake_review, awake_soul

if TYPE_CHECKING:
    from .store_db import StoreDatabase

# The current owner has one default identity per state directory. A profile or
# an interchangeable inference backend must not silently give it a new birthday.
AGENT = "default"
DISPLAY_CHOICES = {"size": list(range(60, 141, 10)), "opacity": list(range(10, 101, 10))}
DEFAULTS = {
    **awake_policy.DEFAULTS,
    "menu": True,
    "menu_size": 100,
    "menu_opacity": 100,
    "desktop": False,
    "desktop_size": 100,
    "desktop_opacity": 90,
    "workspace": True,
    "workspace_size": 100,
    "workspace_opacity": 20,
    "motion": True,
    "low_power": False,
    "journal_work": False,
    "soul_learning": False,
    "chat_recall": True,
    "turn_reflection": True,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS awake_state (
    agent TEXT PRIMARY KEY, first_wake REAL, state TEXT NOT NULL,
    revision INTEGER NOT NULL, settings TEXT NOT NULL, custom INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS awake_operations (
    agent TEXT NOT NULL, operation_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    receipt TEXT NOT NULL, PRIMARY KEY(agent, operation_id)
);
CREATE TABLE IF NOT EXISTS awake_work (
    agent TEXT NOT NULL, request_id TEXT NOT NULL REFERENCES requests(request_id) ON DELETE CASCADE,
    recorded_at REAL NOT NULL, PRIMARY KEY(agent, request_id)
);
CREATE INDEX IF NOT EXISTS awake_recent ON awake_work(agent, recorded_at DESC);
""" + awake_policy.SCHEMA + awake_review.SCHEMA


class AwakeConflict(ValueError):
    """Refresh before applying a command to a newer revision."""


def record_outcome(conn: sqlite3.Connection, request_id: str) -> None:
    """Link to evidence in its own transaction. Never copy project or conversation text."""
    awake_journal.capture(conn, AGENT, request_id)


def _validate(command: dict[str, Any]) -> str:
    action = command.get("action")
    if action not in ("configure", "custom", "defaults", "reset_custom", "wake", "sleep"):
        raise ValueError("Unknown Awake action")
    fields = {"revision", "operation_id", "action"}
    if action == "configure":
        fields.add("settings")
        settings = command.get("settings")
        if (
            not isinstance(settings, dict)
            or not settings
            or settings.keys() - DEFAULTS.keys()
        ):
            raise ValueError("Expected one or more supported Awake settings")
        for key, value in settings.items():
            if key in awake_policy.CHOICES:
                if type(value) is not type(DEFAULTS[key]) or value not in awake_policy.CHOICES[key]:
                    raise ValueError(f"Unsupported value for {key}")
                continue
            choices = DISPLAY_CHOICES.get(key.rsplit("_", 1)[-1])
            if choices is not None:
                if type(value) is not int or value not in choices:
                    raise ValueError(f"{key} must be a percentage from {choices[0]} to {choices[-1]} in steps of 10")
            elif type(value) is not bool:
                raise ValueError(f"Expected a boolean for {key}")
    if (
        set(command) != fields
        or type(command.get("revision")) is not int
        or command["revision"] < 0
        or not isinstance(command.get("operation_id"), str)
    ):
        raise ValueError("Expected an Awake revision and operation ID")
    return str(UUID(command["operation_id"]))


def _read(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM awake_state WHERE agent = ?", (AGENT,)).fetchone()
    if row is None:
        return {
            "agent": AGENT,
            "state": "asleep",
            "first_wake": None,
            "revision": 0,
            "custom": False,
            "settings": DEFAULTS.copy(),
            "saved_custom": None,
        }
    effective = json.loads(row["settings"])
    saved = effective.pop("_saved_custom", None)
    return {
        **dict(row),
        "settings": {**DEFAULTS, **effective},
        "custom": bool(row["custom"]),
        "saved_custom": {**DEFAULTS, **saved} if saved is not None else None,
    }


def _apply_settings(state: dict[str, Any], command: dict[str, Any]) -> None:
    action = command["action"]
    match action:
        case "wake":
            if state["first_wake"] is None:
                state["first_wake"] = time.time()
            state["state"] = "awake"
        case "sleep":
            state["state"] = "asleep"
        case "configure":
            if state["saved_custom"] is not None:
                # Mac quick controls may change a scene on top of Default.
                # Never implicitly restore journal consent or erase Custom.
                if command["settings"].keys() - {"menu", "desktop", "workspace"}:
                    raise AwakeConflict("Select Custom before editing its saved preferences.")
            else:
                state["custom"] = True
            state["settings"].update(command["settings"])
        case "custom":
            state.update(
                settings=state["saved_custom"] or state["settings"],
                custom=True,
                saved_custom=None,
            )
        case "defaults" | "reset_custom":
            if action == "reset_custom":
                state["saved_custom"] = None
            elif state["custom"]:
                state["saved_custom"] = state["settings"]
            # A display reset must not silently opt an owner back into recall or reflection.
            privacy = {key: state["settings"][key] for key in ("chat_recall", "turn_reflection")}
            state.update(settings={**DEFAULTS, **privacy}, custom=False)
    state["revision"] += 1


class AwakeRepository:
    def __init__(self, db: StoreDatabase):
        self._db = db
        self.on_change: Callable[[bool], None] | None = None

    def apply(self, command: dict[str, Any]) -> dict[str, Any]:
        op = _validate(command)
        fingerprint = hashlib.sha256(
            json.dumps(command, sort_keys=True).encode()
        ).hexdigest()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT * FROM awake_operations WHERE agent=? AND operation_id=?",
                (AGENT, op),
            ).fetchone()
            if prior is not None:
                if prior["fingerprint"] != fingerprint:
                    raise AwakeConflict("This operation ID was already used")
                return json.loads(prior["receipt"])
            state = _read(conn)
            if state["revision"] != command["revision"]:
                raise AwakeConflict(
                    "Awake changed on another surface. Refresh and try again."
                )
            waking = state["state"] == "asleep" and command["action"] == "wake"
            _apply_settings(state, command)
            if command["action"] != "configure" or command["settings"].keys() & awake_policy.DEFAULTS.keys():
                awake_review.reset(conn, AGENT, state, time.time())
            # Keep effective keys at the top level for existing journal readers.
            settings = state["settings"].copy()
            if state["saved_custom"] is not None:
                settings["_saved_custom"] = state["saved_custom"]
            conn.execute(
                """INSERT INTO awake_state(agent, first_wake, state, revision, settings, custom)
                   VALUES (:agent, :first_wake, :state, :revision, :settings, :custom)
                   ON CONFLICT(agent) DO UPDATE SET first_wake=coalesce(awake_state.first_wake, excluded.first_wake),
                   state=excluded.state, revision=excluded.revision, settings=excluded.settings, custom=excluded.custom""",
                {**state, "settings": json.dumps(settings)},
            )
            conn.execute(
                "INSERT INTO awake_operations VALUES (?,?,?,?)",
                (AGENT, op, fingerprint, json.dumps(state)),
            )
        if self.on_change:
            self.on_change(waking)
        return state

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        instant = time.time() if now is None else now
        with self._db.connect() as conn:
            state = _read(conn)
            state["recent_checks"] = awake_policy.recent(conn, AGENT, instant)
            state["review_timing"] = awake_review.timing(conn, AGENT, instant)
            state["approvals"] = conn.execute(
                "SELECT count(*) FROM approvals WHERE status='pending'"
            ).fetchone()[0]
        born = state["first_wake"]
        state["lifetime_s"] = max(0.0, instant - born) if born is not None else 0.0
        state["display_choices"] = DISPLAY_CHOICES
        state["recommendation"] = DEFAULTS.copy()
        return state

    def reserve_check(self, revision: int, trigger: str, started: float) -> str | None:
        """Recheck mutable state under the writer lock. A crash still costs a slot."""
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = _read(conn)
            if state["revision"] != revision or state["state"] != "awake":
                return "changed"
            if conn.execute("SELECT 1 FROM approvals WHERE status='pending' LIMIT 1").fetchone():
                return "approval"
            state["recent_checks"] = awake_policy.recent(conn, AGENT, started)
            state["review_timing"] = awake_review.timing(conn, AGENT, started)
            if reason := awake_policy.budget_reason(state, trigger, started):
                return reason
            conn.execute("DELETE FROM awake_checks WHERE agent=? AND started<=?", (AGENT, started - 3600))
            conn.execute("INSERT INTO awake_checks VALUES (?,?,?,?)",
                         (AGENT, started, state["settings"]["idle_activity"], "admitted"))
        return None

    def finish_check(self, started: float, decision: str) -> None:
        with self._db._lock, self._db.connect() as conn:
            updated = conn.execute(
                """UPDATE awake_checks SET decision=? WHERE agent=? AND started=? AND decision='admitted'""",
                (decision, AGENT, started),
            )
            if updated.rowcount:
                awake_review.evaluate(conn, AGENT, started, decision)

    def menu_rows(self) -> list[dict[str, Any]]:
        """Show current work and recent receipts without persisting a second task list."""
        with self._db.connect() as conn:
            rows = conn.execute(
                """WITH pending AS (
                     SELECT DISTINCT session_id FROM approvals WHERE status='pending'
                   ), recent AS (
                     SELECT s.session_id, s.updated_at, s.status, p.session_id IS NOT NULL AS waiting
                     FROM sessions s LEFT JOIN pending p ON s.session_id=p.session_id
                     WHERE s.status!='archived' AND (p.session_id IS NOT NULL OR EXISTS (
                       SELECT 1 FROM requests r WHERE r.session_id=s.session_id
                     ))
                     ORDER BY waiting DESC, s.status IN ('running','queued') DESC, s.updated_at DESC LIMIT 10
                   )
                   SELECT s.session_id, s.updated_at, r.request_id,
                     CASE
                       WHEN s.waiting THEN 'waiting'
                       WHEN r.status='running' THEN 'working'
                       WHEN r.status='queued' THEN 'queued'
                       WHEN r.status IN ('interrupted','cancelled')
                         OR json_extract(r.result_json,'$.verdict') IN ('interrupted','cancelled') THEN 'stopped'
                       WHEN json_extract(r.result_json,'$.verdict')='incomplete' THEN 'incomplete'
                       WHEN r.status='failed' THEN 'failed'
                       WHEN r.status='completed' AND result_json_is_complete(r.result_json) THEN 'finished'
                       ELSE 'incomplete'
                     END AS state,
                     CASE WHEN json_type(r.result_json,'$.model_id')='text'
                       THEN substr(json_extract(r.result_json,'$.model_id'),1,120)
                     END AS served_model
                   FROM recent s LEFT JOIN requests r ON r.rowid=coalesce(
                     (SELECT rowid FROM requests WHERE session_id=s.session_id AND s.status='running'
                      AND status='running' ORDER BY updated_at DESC LIMIT 1),
                     (SELECT rowid FROM requests WHERE session_id=s.session_id ORDER BY updated_at DESC LIMIT 1)
                   )
                   ORDER BY s.waiting DESC, s.status IN ('running','queued') DESC, s.updated_at DESC"""
            )
            return [dict(row) for row in rows]

    def chat_settings(self) -> dict[str, Any]:
        with self._db.connect() as conn:
            return _read(conn)["settings"]

    def soul(self, *, now: float | None = None) -> dict[str, Any]:
        with self._db.connect() as conn:
            conn.execute("BEGIN")
            if _read(conn)["settings"]["soul_learning"] is not True:
                return {"enabled": False, "traits": []}
            return awake_soul.project(conn, AGENT, time.time() if now is None else now)

    def journal(self) -> list[dict[str, Any]]:
        return self.journal_page()["entries"]

    def journal_page(self, **filters: Any) -> dict[str, Any]:
        with self._db.connect() as conn:
            return awake_journal.page(conn, AGENT, **filters)

    def change_journal(self, command: dict[str, Any]) -> bool:
        with self._db._lock, self._db.connect() as conn:
            return awake_journal.change(conn, AGENT, command)
