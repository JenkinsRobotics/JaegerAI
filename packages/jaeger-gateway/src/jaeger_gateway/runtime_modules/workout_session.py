"""Owner/profile-scoped single-authority workout session service for Project Presence.

Reuses the existing GatewayStore SQLite WAL database (no separate database) to
enforce one active workout timer, one cue emitter lease, monotonic-clock elapsed
time, optimistic concurrency revisions, idempotent action retries, strict
cross-owner/cross-profile isolation, restart recovery to paused with camera off,
and opt-in preference retention.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from ..store import GatewayStore

logger = logging.getLogger(__name__)

VALID_PHASES: frozenset[str] = frozenset({"proposed", "ready", "active", "paused", "ended", "cancelled"})
TERMINAL_PHASES: frozenset[str] = frozenset({"ended", "cancelled"})
VALID_CUE_MODES: frozenset[str] = frozenset({"quiet", "normal"})
VALID_ACTIONS: frozenset[str] = frozenset({"ready", "start", "pause", "resume", "finish", "cancel"})

_ALLOWED_TRANSITIONS: dict[str, tuple[frozenset[str], str]] = {
    "ready": (frozenset({"proposed"}), "ready"),
    "start": (frozenset({"ready"}), "active"),
    "pause": (frozenset({"active"}), "paused"),
    "resume": (frozenset({"paused"}), "active"),
    "finish": (frozenset({"active", "paused"}), "ended"),
    "cancel": (frozenset({"proposed", "ready", "active", "paused"}), "cancelled"),
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

WORKOUT_SCHEMA = """
CREATE TABLE IF NOT EXISTS workout_sessions (
    workout_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    profile TEXT NOT NULL,
    session_id TEXT NOT NULL,
    title TEXT NOT NULL,
    duration_s REAL NOT NULL,
    remaining_s REAL NOT NULL,
    elapsed_s REAL NOT NULL DEFAULT 0.0,
    next_rest_s REAL NOT NULL DEFAULT 60.0,
    cue_mode TEXT NOT NULL DEFAULT 'normal',
    camera_enabled INTEGER NOT NULL DEFAULT 0 CHECK(camera_enabled IN (0, 1)),
    save_memory_authorized INTEGER NOT NULL DEFAULT 0 CHECK(save_memory_authorized IN (0, 1)),
    phase TEXT NOT NULL DEFAULT 'proposed',
    revision INTEGER NOT NULL DEFAULT 1,
    active_cue_emitter TEXT,
    emitter_surface TEXT,
    emitter_lease_rev INTEGER NOT NULL DEFAULT 0,
    started_mono REAL,
    external_playback_json TEXT NOT NULL DEFAULT '{}',
    approved_preferences_json TEXT NOT NULL DEFAULT '{}',
    summary_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    ended_at REAL
);
CREATE INDEX IF NOT EXISTS idx_workout_sessions_owner_profile
    ON workout_sessions(owner_id, profile, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_workout_sessions_title
    ON workout_sessions(title COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS workout_actions (
    owner_id TEXT NOT NULL,
    profile TEXT NOT NULL,
    workout_id TEXT NOT NULL,
    action_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    result_revision INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (owner_id, workout_id, action_id),
    FOREIGN KEY(workout_id) REFERENCES workout_sessions(workout_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS workout_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    profile TEXT NOT NULL,
    revision INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    surface TEXT NOT NULL DEFAULT 'gateway',
    audio_cue INTEGER NOT NULL DEFAULT 0 CHECK(audio_cue IN (0, 1)),
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    FOREIGN KEY(workout_id) REFERENCES workout_sessions(workout_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_workout_events_workout_rev
    ON workout_events(workout_id, revision, seq);
"""


class WorkoutConflictError(RuntimeError):
    """Raised on stale revision, illegal phase transition, or conflicting action retry."""


class WorkoutNotFoundError(LookupError):
    """Raised when a workout_id does not exist."""


def _clean_ident(value: Any, *, field: str, default: str | None = None) -> str:
    raw = str(value if value is not None else (default or "")).strip()
    if not raw or not _SAFE_ID_RE.fullmatch(raw):
        raise ValueError(f"Invalid {field}: {value!r}")
    return raw


def _clean_title(value: Any) -> str:
    title = str(value or "").strip()
    if not title or len(title) > 120:
        raise ValueError("title must be 1..120 characters")
    return title


def _clean_seconds(value: Any, *, field: str, minimum: float = 0.0, maximum: float = 14400.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    num = float(value)
    if num < minimum or num > maximum:
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return round(num, 3)


def _clean_cue_mode(value: Any) -> str:
    mode = str(value or "normal").strip().lower()
    if mode not in VALID_CUE_MODES:
        raise ValueError("cue_mode must be 'quiet' or 'normal'")
    return mode


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return dict(parsed) if isinstance(parsed, Mapping) else {}
        except ValueError as exc:
            logger.debug("Ignoring malformed workout JSON field: %s", exc)
            return {}
    return {}


def _build_finish_summary(
    row: sqlite3.Row,
    *,
    workout_id: str,
    elapsed_s: float,
    remaining_s: float,
    approved_preferences: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], str]:
    ext_dict = _safe_json_dict(row["external_playback_json"])
    save_ok = bool(row["save_memory_authorized"])
    saved_prefs: dict[str, Any] = {}
    if save_ok:
        saved_prefs = {"cue_mode": str(row["cue_mode"]), "next_rest_s": float(row["next_rest_s"])}
        if isinstance(approved_preferences, Mapping):
            for k, v in approved_preferences.items():
                if isinstance(k, str) and k.strip():
                    saved_prefs[k.strip()] = v
    approved_json = json.dumps(saved_prefs, sort_keys=True) if save_ok else "{}"
    summary = {
        "workout_id": workout_id,
        "title": str(row["title"]),
        "phase": "ended",
        "planned_duration_s": float(row["duration_s"]),
        "elapsed_s": elapsed_s,
        "remaining_s": remaining_s,
        "cue_mode": str(row["cue_mode"]),
        "next_rest_s": float(row["next_rest_s"]),
        "camera_used": bool(row["camera_enabled"]),
        "apple_workout_recorded": bool(ext_dict.get("apple_workout_recorded", False)),
        "external_playback": ext_dict,
        "memory_saved": save_ok,
        "saved_preferences": saved_prefs,
        "reminders_created": 0,
    }
    return summary, approved_json


def _resolve_active_emitter(
    row: sqlite3.Row,
    *,
    emitter_id: str | None,
    surface: str,
) -> tuple[str | None, str | None, int]:
    active_emitter = row["active_cue_emitter"]
    emitter_surface = row["emitter_surface"]
    lease_rev = int(row["emitter_lease_rev"])
    if emitter_id:
        clean_em = _clean_ident(emitter_id, field="emitter_id")
        if active_emitter != clean_em:
            return clean_em, surface, lease_rev + 1
        return active_emitter, emitter_surface, lease_rev
    if not active_emitter:
        return f"emitter:{surface}", surface, lease_rev + 1
    return active_emitter, emitter_surface, lease_rev


class WorkoutSessionService:
    """Single Gateway authority for workout sessions backed by GatewayStore SQLite WAL."""

    def __init__(
        self,
        store: GatewayStore,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._db = store._db  # noqa: SLF001 - intentional shared WAL connection
        self._lock = store._lock  # noqa: SLF001 - intentional shared write lock
        self._clock = clock
        self._wall_clock = wall_clock
        with self._lock, self._db.connect() as conn:
            conn.executescript(WORKOUT_SCHEMA)

    def _compute_live_timing(self, row: sqlite3.Row) -> tuple[float, float]:
        duration_s = float(row["duration_s"])
        stored_remaining = float(row["remaining_s"])
        stored_elapsed = float(row["elapsed_s"])
        if str(row["phase"]) != "active" or row["started_mono"] is None:
            return round(stored_remaining, 3), round(stored_elapsed, 3)
        delta = max(0.0, float(self._clock()) - float(row["started_mono"]))
        return round(max(0.0, stored_remaining - delta), 3), round(min(duration_s, stored_elapsed + delta), 3)

    def _serialize(self, row: sqlite3.Row) -> dict[str, Any]:
        remaining_s, elapsed_s = self._compute_live_timing(row)
        save_ok = bool(row["save_memory_authorized"])
        return {
            "workout_id": str(row["workout_id"]),
            "owner_id": str(row["owner_id"]),
            "profile": str(row["profile"]),
            "session_id": str(row["session_id"]),
            "title": str(row["title"]),
            "duration_s": float(row["duration_s"]),
            "remaining_s": remaining_s,
            "elapsed_s": elapsed_s,
            "next_rest_s": float(row["next_rest_s"]),
            "cue_mode": str(row["cue_mode"]),
            "camera_enabled": bool(row["camera_enabled"]),
            "save_memory_authorized": save_ok,
            "phase": str(row["phase"]),
            "revision": int(row["revision"]),
            "active_cue_emitter": row["active_cue_emitter"],
            "emitter_surface": row["emitter_surface"],
            "emitter_lease_rev": int(row["emitter_lease_rev"]),
            "external_playback": _safe_json_dict(row["external_playback_json"]),
            "approved_preferences": _safe_json_dict(row["approved_preferences_json"]) if save_ok else {},
            "summary": _safe_json_dict(row["summary_json"]) if row["summary_json"] else None,
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
            "ended_at": float(row["ended_at"]) if row["ended_at"] is not None else None,
        }

    def _load_owned_row(self, conn: sqlite3.Connection, workout_id: str, *, owner_id: str, profile: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM workout_sessions WHERE workout_id = ?", (workout_id,)).fetchone()
        if row is None:
            raise WorkoutNotFoundError(f"Workout {workout_id!r} not found")
        if str(row["owner_id"]) != owner_id or str(row["profile"]) != profile:
            raise PermissionError("Workout belongs to a different owner or profile")
        return row

    def _record_event(
        self,
        conn: sqlite3.Connection,
        *,
        workout_id: str,
        owner_id: str,
        profile: str,
        revision: int,
        event_type: str,
        surface: str,
        audio_cue: bool,
        payload: Mapping[str, Any],
        now: float,
    ) -> None:
        conn.execute(
            """INSERT INTO workout_events(
                workout_id, owner_id, profile, revision, event_type, surface, audio_cue, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (workout_id, owner_id, profile, int(revision), event_type, surface or "gateway", 1 if audio_cue else 0, json.dumps(dict(payload), sort_keys=True), now),
        )

    def _replay_action_if_seen(
        self, conn: sqlite3.Connection, *, owner_id: str, workout_id: str, action_id: str | None, action: str
    ) -> dict[str, Any] | None:
        if action_id is None:
            return None
        prior = conn.execute(
            "SELECT action_type, response_json FROM workout_actions WHERE owner_id = ? AND workout_id = ? AND action_id = ?",
            (owner_id, workout_id, action_id),
        ).fetchone()
        if prior is None:
            return None
        if str(prior["action_type"]) != action:
            raise WorkoutConflictError(
                f"action_id {action_id!r} already committed for {prior['action_type']!r}, not {action!r}"
            )
        cached = json.loads(str(prior["response_json"]))
        cached["idempotent_replay"] = True
        cached["emitted_cue"] = False
        return cached

    def create_workout(
        self,
        *,
        owner_id: str,
        profile: str = "default",
        session_id: str,
        title: str,
        duration_s: float,
        next_rest_s: float = 60.0,
        cue_mode: str = "normal",
        camera_enabled: bool = False,
        save_memory_authorized: bool = False,
        external_playback: Mapping[str, Any] | None = None,
        surface: str = "gateway",
        workout_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new owner/profile-scoped workout in ``proposed`` phase (camera defaults off)."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        sid = _clean_ident(session_id, field="session_id")
        clean_title = _clean_title(title)
        dur = _clean_seconds(duration_s, field="duration_s", minimum=1.0)
        rest = _clean_seconds(next_rest_s, field="next_rest_s", minimum=0.0, maximum=3600.0)
        mode = _clean_cue_mode(cue_mode)
        if type(camera_enabled) is not bool or type(save_memory_authorized) is not bool:
            raise ValueError("camera_enabled and save_memory_authorized must be booleans")
        wid = _clean_ident(workout_id, field="workout_id") if workout_id else f"wk_{uuid.uuid4().hex[:12]}"
        ext_dict = dict(external_playback) if isinstance(external_playback, Mapping) else {}
        now = float(self._wall_clock())

        with self._lock, self._db.connect() as conn:
            if conn.execute("SELECT 1 FROM workout_sessions WHERE workout_id = ?", (wid,)).fetchone() is not None:
                raise WorkoutConflictError(f"Workout {wid!r} already exists")
            conn.execute(
                """INSERT INTO workout_sessions(
                    workout_id, owner_id, profile, session_id, title,
                    duration_s, remaining_s, elapsed_s, next_rest_s, cue_mode,
                    camera_enabled, save_memory_authorized, phase, revision,
                    active_cue_emitter, emitter_surface, emitter_lease_rev, started_mono,
                    external_playback_json, approved_preferences_json, summary_json,
                    created_at, updated_at, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?, 'proposed', 1, NULL, NULL, 0, NULL, ?, '{}', NULL, ?, ?, NULL)""",
                (wid, oid, prof, sid, clean_title, dur, dur, rest, mode, int(camera_enabled), int(save_memory_authorized), json.dumps(ext_dict, sort_keys=True), now, now),
            )
            self._record_event(
                conn,
                workout_id=wid,
                owner_id=oid,
                profile=prof,
                revision=1,
                event_type="workout.proposed",
                surface=surface,
                audio_cue=False,
                payload={"title": clean_title, "duration_s": dur, "cue_mode": mode, "camera_enabled": camera_enabled},
                now=now,
            )
            return self._serialize(self._load_owned_row(conn, wid, owner_id=oid, profile=prof))

    def get_workout(self, workout_id: str, *, owner_id: str, profile: str = "default") -> dict[str, Any]:
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        with self._lock, self._db.connect() as conn:
            return self._serialize(self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof))

    def find_by_title(self, title: str, *, owner_id: str, profile: str = "default") -> dict[str, Any] | None:
        """Look up latest workout by title; fail closed with PermissionError if title belongs to another profile."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        clean_title = _clean_title(title)
        with self._lock, self._db.connect() as conn:
            own = conn.execute(
                "SELECT * FROM workout_sessions WHERE owner_id = ? AND profile = ? AND lower(title) = lower(?) ORDER BY updated_at DESC LIMIT 1",
                (oid, prof, clean_title),
            ).fetchone()
            if own is not None:
                return self._serialize(own)
            other = conn.execute(
                "SELECT 1 FROM workout_sessions WHERE lower(title) = lower(?) LIMIT 1", (clean_title,)
            ).fetchone()
            if other is not None:
                raise PermissionError("Workout belongs to a different owner or profile")
            return None

    def list_workouts(
        self,
        *,
        owner_id: str,
        profile: str = "default",
        session_id: str | None = None,
        include_terminal: bool = True,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        clauses = ["owner_id = ?", "profile = ?"]
        params: list[Any] = [oid, prof]
        if session_id:
            clauses.append("session_id = ?")
            params.append(str(session_id).strip())
        if not include_terminal:
            clauses.append("phase NOT IN ('ended', 'cancelled')")
        params.append(max(1, min(int(limit), 200)))
        sql = f"SELECT * FROM workout_sessions WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?"
        with self._lock, self._db.connect() as conn:
            return [self._serialize(r) for r in conn.execute(sql, params).fetchall()]

    def update_workout(
        self,
        workout_id: str,
        *,
        owner_id: str,
        profile: str = "default",
        expected_revision: int,
        next_rest_s: float | None = None,
        cue_mode: str | None = None,
        save_memory_authorized: bool | None = None,
        camera_enabled: bool | None = None,
        external_playback: Mapping[str, Any] | None = None,
        surface: str = "gateway",
    ) -> dict[str, Any]:
        """Optimistically update workout fields, rejecting stale revisions with WorkoutConflictError."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
            raise ValueError("expected_revision must be a positive integer")
        if save_memory_authorized is not None and type(save_memory_authorized) is not bool:
            raise ValueError("save_memory_authorized must be a boolean")
        if camera_enabled is not None and type(camera_enabled) is not bool:
            raise ValueError("camera_enabled must be a boolean")
        if external_playback is not None and not isinstance(external_playback, Mapping):
            raise ValueError("external_playback must be an object")

        with self._lock, self._db.connect() as conn:
            row = self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof)
            if str(row["phase"]) in TERMINAL_PHASES:
                raise WorkoutConflictError(f"Workout {workout_id!r} is terminal ({row['phase']})")
            cur_rev = int(row["revision"])
            if cur_rev != expected_revision:
                raise WorkoutConflictError(f"Stale revision: expected {expected_revision}, current is {cur_rev}")

            new_rest = float(row["next_rest_s"]) if next_rest_s is None else _clean_seconds(next_rest_s, field="next_rest_s", minimum=0.0, maximum=3600.0)
            new_mode = str(row["cue_mode"]) if cue_mode is None else _clean_cue_mode(cue_mode)
            new_save = bool(row["save_memory_authorized"]) if save_memory_authorized is None else save_memory_authorized
            new_cam = bool(row["camera_enabled"]) if camera_enabled is None else camera_enabled
            ext_dict = _safe_json_dict(row["external_playback_json"])
            if external_playback is not None:
                ext_dict = {**ext_dict, **dict(external_playback)}

            approved_json = row["approved_preferences_json"] if new_save else "{}"
            next_rev = cur_rev + 1
            now = float(self._wall_clock())
            conn.execute(
                """UPDATE workout_sessions
                   SET next_rest_s = ?, cue_mode = ?, save_memory_authorized = ?,
                       camera_enabled = ?, external_playback_json = ?,
                       approved_preferences_json = ?, revision = ?, updated_at = ?
                   WHERE workout_id = ? AND revision = ?""",
                (new_rest, new_mode, int(new_save), int(new_cam), json.dumps(ext_dict, sort_keys=True), approved_json, next_rev, now, workout_id, cur_rev),
            )
            self._record_event(
                conn,
                workout_id=workout_id,
                owner_id=oid,
                profile=prof,
                revision=next_rev,
                event_type="workout.updated",
                surface=surface,
                audio_cue=False,
                payload={"next_rest_s": new_rest, "cue_mode": new_mode, "save_memory_authorized": new_save, "camera_enabled": new_cam, "external_playback": ext_dict},
                now=now,
            )
            return self._serialize(self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof))

    def transition(
        self,
        workout_id: str,
        *,
        owner_id: str,
        profile: str = "default",
        action: str,
        action_id: str | None = None,
        expected_revision: int | None = None,
        emitter_id: str | None = None,
        surface: str = "gateway",
        approved_preferences: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a validated state transition with idempotent action_id handling."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        act = str(action or "").strip().lower()
        if act not in VALID_ACTIONS:
            raise ValueError(f"Unsupported transition action: {action!r}")
        aid = _clean_ident(action_id, field="action_id") if action_id else None

        with self._lock, self._db.connect() as conn:
            row = self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof)
            replayed = self._replay_action_if_seen(conn, owner_id=oid, workout_id=workout_id, action_id=aid, action=act)
            if replayed is not None:
                return replayed

            cur_rev = int(row["revision"])
            if expected_revision is not None and cur_rev != expected_revision:
                raise WorkoutConflictError(f"Stale revision: expected {expected_revision}, current is {cur_rev}")

            allowed_from, target_phase = _ALLOWED_TRANSITIONS[act]
            if str(row["phase"]) not in allowed_from:
                raise WorkoutConflictError(f"Cannot {act!r} workout in phase {row['phase']!r}")

            remaining_s, elapsed_s = self._compute_live_timing(row)
            started_mono: float | None = float(self._clock()) if target_phase == "active" else None
            now = float(self._wall_clock())
            next_rev = cur_rev + 1
            active_emitter = row["active_cue_emitter"]
            emitter_surface = row["emitter_surface"]
            lease_rev = int(row["emitter_lease_rev"])
            cam_enabled = int(bool(row["camera_enabled"]))
            ended_at: float | None = row["ended_at"]
            summary: dict[str, Any] | None = None
            approved_json = str(row["approved_preferences_json"] or "{}")

            if target_phase == "active":
                active_emitter, emitter_surface, lease_rev = _resolve_active_emitter(row, emitter_id=emitter_id, surface=surface)
            elif target_phase == "ended":
                active_emitter, emitter_surface, cam_enabled, ended_at = None, None, 0, now
                summary, approved_json = _build_finish_summary(
                    row, workout_id=workout_id, elapsed_s=elapsed_s, remaining_s=remaining_s, approved_preferences=approved_preferences
                )
            elif target_phase == "cancelled":
                active_emitter, emitter_surface, cam_enabled, ended_at, approved_json = None, None, 0, now, "{}"

            conn.execute(
                """UPDATE workout_sessions
                   SET phase = ?, remaining_s = ?, elapsed_s = ?, started_mono = ?,
                       revision = ?, active_cue_emitter = ?, emitter_surface = ?,
                       emitter_lease_rev = ?, camera_enabled = ?, approved_preferences_json = ?,
                       summary_json = ?, updated_at = ?, ended_at = ?
                   WHERE workout_id = ? AND revision = ?""",
                (
                    target_phase, remaining_s, elapsed_s, started_mono, next_rev,
                    active_emitter, emitter_surface, lease_rev, cam_enabled, approved_json,
                    json.dumps(summary, sort_keys=True) if summary is not None else row["summary_json"],
                    now, ended_at, workout_id, cur_rev,
                ),
            )
            emitted_cue = target_phase == "active"
            self._record_event(
                conn,
                workout_id=workout_id,
                owner_id=oid,
                profile=prof,
                revision=next_rev,
                event_type=f"workout.{act}",
                surface=surface,
                audio_cue=False,
                payload={"phase": target_phase, "remaining_s": remaining_s, "active_cue_emitter": active_emitter},
                now=now,
            )
            if emitted_cue:
                cue_text = (
                    f"{row['title']} active." if str(row["cue_mode"]) == "quiet"
                    else f"Starting {row['title']} with {int(round(remaining_s))} seconds remaining."
                )
                self._record_event(
                    conn,
                    workout_id=workout_id,
                    owner_id=oid,
                    profile=prof,
                    revision=next_rev,
                    event_type="workout.audio_cue",
                    surface=surface,
                    audio_cue=True,
                    payload={"text": cue_text, "cue_mode": str(row["cue_mode"]), "emitter_id": active_emitter},
                    now=now,
                )

            fresh = self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof)
            result: dict[str, Any] = {
                "ok": True,
                "action": act,
                "idempotent_replay": False,
                "emitted_cue": emitted_cue,
                "workout": self._serialize(fresh),
            }
            if summary is not None:
                result["summary"] = summary
            if aid is not None:
                conn.execute(
                    """INSERT INTO workout_actions(
                        owner_id, profile, workout_id, action_id, action_type, result_revision, response_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (oid, prof, workout_id, aid, act, next_rev, json.dumps(result, sort_keys=True), now),
                )
            return result

    def acquire_emitter(
        self,
        workout_id: str,
        *,
        owner_id: str,
        profile: str = "default",
        emitter_id: str | None = None,
        surface: str = "gateway",
        since_revision: int | None = None,
        release: bool = False,
    ) -> dict[str, Any]:
        """Claim/transfer or release the single cue emitter lease and reconnect without replaying audio cues."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        clean_em = _clean_ident(emitter_id, field="emitter_id") if emitter_id else None

        with self._lock, self._db.connect() as conn:
            row = self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof)
            previous_emitter = row["active_cue_emitter"]
            next_emitter = previous_emitter
            next_surface = row["emitter_surface"]
            lease_rev = int(row["emitter_lease_rev"])
            now = float(self._wall_clock())

            if release and previous_emitter is not None and (clean_em is None or previous_emitter == clean_em):
                next_emitter, next_surface, lease_rev = None, None, lease_rev + 1
                conn.execute(
                    "UPDATE workout_sessions SET active_cue_emitter = NULL, emitter_surface = NULL, emitter_lease_rev = ?, updated_at = ? WHERE workout_id = ?",
                    (lease_rev, now, workout_id),
                )
            elif not release and clean_em is not None and str(row["phase"]) not in TERMINAL_PHASES:
                if previous_emitter != clean_em or next_surface != surface:
                    next_emitter, next_surface, lease_rev = clean_em, surface, lease_rev + 1
                    conn.execute(
                        "UPDATE workout_sessions SET active_cue_emitter = ?, emitter_surface = ?, emitter_lease_rev = ?, updated_at = ? WHERE workout_id = ?",
                        (next_emitter, next_surface, lease_rev, now, workout_id),
                    )

            events: list[dict[str, Any]] = []
            if since_revision is not None:
                ev_rows = conn.execute(
                    """SELECT seq, revision, event_type, surface, payload_json, created_at
                       FROM workout_events
                       WHERE workout_id = ? AND owner_id = ? AND profile = ? AND revision > ? AND audio_cue = 0
                       ORDER BY seq ASC""",
                    (workout_id, oid, prof, int(since_revision)),
                ).fetchall()
                events = [
                    {
                        "seq": int(ev["seq"]),
                        "revision": int(ev["revision"]),
                        "event_type": str(ev["event_type"]),
                        "surface": str(ev["surface"]),
                        "payload": _safe_json_dict(ev["payload_json"]),
                        "created_at": float(ev["created_at"]),
                    }
                    for ev in ev_rows
                ]

            return {
                "ok": True,
                "active_cue_emitter": next_emitter,
                "previous_emitter": previous_emitter,
                "emitter_lease_rev": lease_rev,
                "since_revision": since_revision,
                "state_events": events,
                "replayed_audio_cues": [],
                "workout": self._serialize(self._load_owned_row(conn, workout_id, owner_id=oid, profile=prof)),
            }

    def recover_on_restart(self) -> list[str]:
        """Recover open workouts on Gateway restart: active->paused, emitter cleared, camera forced off."""
        recovered: list[str] = []
        now = float(self._wall_clock())
        with self._lock, self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM workout_sessions WHERE phase = 'active' OR camera_enabled = 1 OR active_cue_emitter IS NOT NULL"
            ).fetchall()
            for row in rows:
                wid, oid, prof, phase = str(row["workout_id"]), str(row["owner_id"]), str(row["profile"]), str(row["phase"])
                duration_s = float(row["duration_s"])
                stored_rem = max(0.0, min(duration_s, float(row["remaining_s"])))
                stored_el = max(0.0, min(duration_s, float(row["elapsed_s"])))
                if phase == "active" and row["started_mono"] is not None:
                    raw_delta = float(self._clock()) - float(row["started_mono"])
                    if 0.0 <= raw_delta <= duration_s:
                        stored_rem = round(max(0.0, stored_rem - raw_delta), 3)
                        stored_el = round(min(duration_s, stored_el + raw_delta), 3)
                new_phase = "paused" if phase == "active" else phase
                next_rev = int(row["revision"]) + 1
                conn.execute(
                    """UPDATE workout_sessions
                       SET phase = ?, remaining_s = ?, elapsed_s = ?, started_mono = NULL,
                           active_cue_emitter = NULL, emitter_surface = NULL,
                           camera_enabled = 0, revision = ?, updated_at = ?
                       WHERE workout_id = ?""",
                    (new_phase, stored_rem, stored_el, next_rev, now, wid),
                )
                self._record_event(
                    conn,
                    workout_id=wid,
                    owner_id=oid,
                    profile=prof,
                    revision=next_rev,
                    event_type="workout.restart_recovered",
                    surface="gateway",
                    audio_cue=False,
                    payload={"previous_phase": phase, "phase": new_phase, "camera_enabled": False},
                    now=now,
                )
                recovered.append(wid)
        return recovered

    def recall_approved_preferences(self, *, owner_id: str, profile: str = "default") -> dict[str, Any]:
        """Return only explicitly authorized coaching preferences for the caller's (owner_id, profile)."""
        oid = _clean_ident(owner_id, field="owner_id")
        prof = _clean_ident(profile, field="profile", default="default")
        with self._lock, self._db.connect() as conn:
            rows = conn.execute(
                """SELECT workout_id, title, approved_preferences_json
                   FROM workout_sessions
                   WHERE owner_id = ? AND profile = ? AND save_memory_authorized = 1 AND phase = 'ended'
                   ORDER BY ended_at DESC, updated_at DESC LIMIT 10""",
                (oid, prof),
            ).fetchall()
            merged: dict[str, Any] = {}
            sources: list[dict[str, Any]] = []
            for row in reversed(rows):
                prefs = _safe_json_dict(row["approved_preferences_json"])
                if prefs:
                    merged.update(prefs)
                    sources.append({"workout_id": str(row["workout_id"]), "title": str(row["title"]), "preferences": prefs})
            return {"owner_id": oid, "profile": prof, "preferences": merged, "sources": sources}


__all__ = [
    "TERMINAL_PHASES",
    "VALID_ACTIONS",
    "VALID_CUE_MODES",
    "VALID_PHASES",
    "WORKOUT_SCHEMA",
    "WorkoutConflictError",
    "WorkoutNotFoundError",
    "WorkoutSessionService",
]
