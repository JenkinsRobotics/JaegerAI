"""Local-first passive routine, timeline, and bi-temporal habit learning.

Inspired by ActivityWatch (heartbeat-compressed AFK/app buckets),
nichtlegacy/screentime (read-only macOS/iCloud knowledgeC.db ingestion),
OwnTracks/Dawarich (geofence transitions & visit duration), and
Graphiti/Mem0 (bi-temporal validity windows with superseding updates).

Zero external daemons: stores everything in embedded SQLite WAL under
``state_dir / "owner_timeline.sqlite3"``. Never hardcodes personal names,
places, or schedules, and never triggers external side effects.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from .owner_model import OwnerModel

_APPLE_EPOCH_OFFSET = 978307200  # 2001-01-01T00:00:00Z in Unix epoch seconds
_HID_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')

_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS activity_buckets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key TEXT UNIQUE,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT 'local',
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    duration_s REAL NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_activity_buckets_time
    ON activity_buckets(started_at DESC, ended_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_buckets_kind_time
    ON activity_buckets(kind, started_at DESC);

CREATE TABLE IF NOT EXISTS place_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place TEXT NOT NULL,
    event_type TEXT NOT NULL,
    lat REAL,
    lon REAL,
    accuracy_m REAL,
    source TEXT NOT NULL DEFAULT 'webhook',
    occurred_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_place_transitions_time
    ON place_transitions(occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_place_transitions_place
    ON place_transitions(place, occurred_at DESC);

CREATE TABLE IF NOT EXISTS routine_hypotheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    routine_key TEXT NOT NULL,
    category TEXT NOT NULL,
    label TEXT NOT NULL,
    day_group TEXT NOT NULL DEFAULT 'all',
    typical_minute INTEGER NOT NULL,
    spread_minutes INTEGER NOT NULL DEFAULT 0,
    sample_count INTEGER NOT NULL DEFAULT 0,
    consistency REAL NOT NULL DEFAULT 0.0,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    valid_from REAL NOT NULL,
    valid_until REAL,
    status TEXT NOT NULL DEFAULT 'active',
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_routine_hypotheses_active
    ON routine_hypotheses(routine_key, status);
"""


def _fmt_minute(minute_of_day: int) -> str:
    minute_of_day = max(0, min(1439, int(round(minute_of_day))))
    hour, minute = divmod(minute_of_day, 60)
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12}:{minute:02d} {suffix}"


def _local_dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts).astimezone()


def _day_bucket(dt: datetime) -> str:
    return "weekend" if dt.weekday() >= 5 else "weekday"


def read_macos_hid_idle_seconds() -> float | None:
    """Return macOS HID idle time in seconds (works even when Amphetamine blocks sleep)."""
    if sys.platform != "darwin":
        return None
    try:
        proc = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem"],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _HID_IDLE_RE.search(proc.stdout or "")
    if not match:
        return None
    try:
        return max(0.0, int(match.group(1)) / 1_000_000_000.0)
    except ValueError:
        return None


def read_macos_frontmost_app() -> str:
    """Return the frontmost macOS application name without inspecting window contents."""
    if sys.platform != "darwin":
        return ""
    try:
        proc = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of first application process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()[:120]
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


class RoutineLearningStore:
    """Embedded SQLite WAL passive timeline + bi-temporal routine synthesizer."""

    def __init__(self, state_dir: Path, *, owner_model: OwnerModel | None = None) -> None:
        self.state_dir = Path(state_dir)
        self.db_path = self.state_dir / "owner_timeline.sqlite3"
        self.owner_model = owner_model
        self._lock = threading.RLock()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------
    # ActivityWatch-style heartbeat-compressed buckets
    # ------------------------------------------------------------------

    def record_heartbeat(
        self,
        *,
        source: str,
        kind: str,
        label: str,
        detail: str = "",
        device: str = "mac",
        timestamp: float | None = None,
        pulse_window_s: float = 180.0,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a passive activity heartbeat, merging into the active bucket when contiguous."""
        now = float(timestamp if timestamp is not None else time.time())
        clean_source = str(source or "passive").strip()[:64]
        clean_kind = str(kind or "presence").strip()[:64]
        clean_label = str(label or "active").strip()[:160]
        clean_detail = str(detail or "").strip()[:240]
        clean_device = str(device or "mac").strip()[:64]
        meta_json = json.dumps(dict(metadata or {}), ensure_ascii=False)

        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, started_at, ended_at FROM activity_buckets
                WHERE source = ? AND kind = ? AND label = ? AND device = ? AND dedup_key IS NULL
                ORDER BY ended_at DESC LIMIT 1
                """,
                (clean_source, clean_kind, clean_label, clean_device),
            ).fetchone()
            if row and row["ended_at"] <= now <= row["ended_at"] + max(1.0, float(pulse_window_s)):
                new_end = max(float(row["ended_at"]), now)
                new_dur = max(0.0, new_end - float(row["started_at"]))
                conn.execute(
                    """
                    UPDATE activity_buckets
                    SET ended_at = ?, duration_s = ?, detail = ?, metadata_json = ?
                    WHERE id = ?
                    """,
                    (new_end, new_dur, clean_detail, meta_json, int(row["id"])),
                )
                return {
                    "ok": True,
                    "merged": True,
                    "id": int(row["id"]),
                    "started_at": float(row["started_at"]),
                    "ended_at": new_end,
                    "duration_s": round(new_dur, 1),
                }
            cur = conn.execute(
                """
                INSERT INTO activity_buckets
                    (source, kind, label, detail, device, started_at, ended_at, duration_s, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?)
                """,
                (clean_source, clean_kind, clean_label, clean_detail, clean_device, now, now, meta_json),
            )
            return {
                "ok": True,
                "merged": False,
                "id": int(cur.lastrowid or 0),
                "started_at": now,
                "ended_at": now,
                "duration_s": 0.0,
            }

    def sample_macos_presence(
        self,
        *,
        afk_threshold_s: float = 180.0,
        pulse_window_s: float = 240.0,
        idle_s: float | None = None,
        frontmost_app: str | None = None,
        timestamp: float | None = None,
    ) -> dict[str, Any]:
        """Capture one macOS HIDIdleTime + frontmost app heartbeat (immune to Amphetamine)."""
        now = float(timestamp if timestamp is not None else time.time())
        measured_idle = idle_s if idle_s is not None else read_macos_hid_idle_seconds()
        if measured_idle is None:
            return {"ok": False, "error": "macOS HID idle sensor unavailable on this platform"}
        status = "afk" if measured_idle >= afk_threshold_s else "active"
        presence = self.record_heartbeat(
            source="macos_hid",
            kind="presence",
            label=status,
            detail=f"idle={int(measured_idle)}s",
            device="mac",
            timestamp=now,
            pulse_window_s=pulse_window_s,
            metadata={"idle_s": round(measured_idle, 1)},
        )
        app_bucket = None
        if status == "active":
            app_name = frontmost_app if frontmost_app is not None else read_macos_frontmost_app()
            if app_name:
                app_bucket = self.record_heartbeat(
                    source="macos_window",
                    kind="app_focus",
                    label=app_name,
                    device="mac",
                    timestamp=now,
                    pulse_window_s=pulse_window_s,
                )
        return {
            "ok": True,
            "status": status,
            "idle_s": round(measured_idle, 1),
            "presence": presence,
            "app_focus": app_bucket,
        }

    # ------------------------------------------------------------------
    # Apple knowledgeC.db Screen Time reader (Mac + iCloud-synced iPhone)
    # ------------------------------------------------------------------

    def import_screentime_knowledgec(
        self,
        *,
        days: int = 7,
        db_path: Path | None = None,
        limit: int = 2000,
    ) -> dict[str, Any]:
        """Read-only import of Mac + iCloud-synced iPhone app usage from Apple knowledgeC.db."""
        target = (
            Path(db_path).expanduser()
            if db_path is not None
            else Path.home() / "Library/Application Support/Knowledge/knowledgeC.db"
        )
        if not target.exists():
            return {
                "ok": False,
                "imported": 0,
                "reason": "not_found",
                "error": f"Apple Screen Time store not found at {target}",
            }
        cutoff_apple = (time.time() - max(1, int(days)) * 86400) - _APPLE_EPOCH_OFFSET
        try:
            src = sqlite3.connect(f"file:{target}?mode=ro", uri=True, timeout=3.0)
            src.row_factory = sqlite3.Row
        except (sqlite3.Error, PermissionError, OSError) as exc:
            return {
                "ok": False,
                "imported": 0,
                "reason": "full_disk_access_required",
                "error": f"Could not open knowledgeC.db read-only ({exc}). Grant Full Disk Access to enable Screen Time sync.",
            }

        rows: list[sqlite3.Row] = []
        try:
            with src:
                rows = src.execute(
                    """
                    SELECT
                        o.Z_PK AS pk,
                        o.ZVALUESTRING AS app_id,
                        o.ZSTARTDATE AS start_apple,
                        o.ZENDDATE AS end_apple,
                        COALESCE(s.ZDEVICEID, 'apple_device') AS device_id
                    FROM ZOBJECT o
                    LEFT JOIN ZSOURCE s ON o.ZSOURCE = s.Z_PK
                    WHERE o.ZSTREAMNAME = '/app/usage'
                      AND o.ZVALUESTRING IS NOT NULL
                      AND o.ZSTARTDATE >= ?
                      AND o.ZENDDATE > o.ZSTARTDATE
                    ORDER BY o.ZSTARTDATE DESC
                    LIMIT ?
                    """,
                    (cutoff_apple, max(1, min(int(limit), 5000))),
                ).fetchall()
        except (sqlite3.Error, PermissionError, OSError) as exc:
            return {
                "ok": False,
                "imported": 0,
                "reason": "full_disk_access_required",
                "error": f"Could not query knowledgeC.db ({exc}). Grant Full Disk Access to enable Screen Time sync.",
            }
        finally:
            src.close()

        imported = 0
        with self._lock, self._connect() as conn:
            for r in rows:
                started = float(r["start_apple"]) + _APPLE_EPOCH_OFFSET
                ended = float(r["end_apple"]) + _APPLE_EPOCH_OFFSET
                dur = max(0.0, ended - started)
                if dur < 5.0:
                    continue
                app_id = str(r["app_id"] or "").strip()
                if not app_id:
                    continue
                label = app_id.rsplit(".", 1)[-1] if "." in app_id else app_id
                device = str(r["device_id"] or "apple_device").strip()[:64]
                dedup = f"kc:{r['pk']}:{int(started)}:{app_id}"
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO activity_buckets
                        (dedup_key, source, kind, label, detail, device, started_at, ended_at, duration_s, metadata_json)
                    VALUES (?, 'apple_knowledgec', 'app_focus', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dedup,
                        label[:160],
                        app_id[:240],
                        device,
                        started,
                        ended,
                        dur,
                        json.dumps({"bundle_id": app_id}, ensure_ascii=False),
                    ),
                )
                if cur.rowcount:
                    imported += 1
        return {
            "ok": True,
            "imported": imported,
            "scanned": len(rows),
            "days": int(days),
        }

    # ------------------------------------------------------------------
    # OwnTracks / iOS Shortcuts geofence & place-transition ingestion
    # ------------------------------------------------------------------

    def ingest_location_event(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Ingest an OwnTracks HTTP JSON payload or an Apple Shortcuts geofence webhook."""
        if not isinstance(payload, Mapping):
            raise ValueError("Location payload must be a JSON object.")

        msg_type = str(payload.get("_type") or "").strip().lower()
        raw_place = payload.get("place") or payload.get("desc") or payload.get("region") or ""
        place = str(raw_place).strip()[:120]
        raw_event = str(payload.get("event") or payload.get("action") or "").strip().lower()
        if raw_event in {"enter", "arrive", "arrived", "in"}:
            event_type = "enter"
        elif raw_event in {"leave", "depart", "departed", "exit", "out"}:
            event_type = "leave"
        elif msg_type == "location":
            event_type = "ping"
        else:
            event_type = "enter" if place else "ping"

        ts_raw = payload.get("timestamp") or payload.get("tst") or payload.get("occurred_at")
        try:
            occurred_at = float(ts_raw) if ts_raw is not None else time.time()
        except (TypeError, ValueError):
            occurred_at = time.time()

        def _opt_float(key: str) -> float | None:
            val = payload.get(key)
            if val is None:
                return None
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        lat = _opt_float("lat")
        lon = _opt_float("lon")
        acc = _opt_float("acc") if payload.get("acc") is not None else _opt_float("accuracy_m")
        source = "owntracks" if msg_type else str(payload.get("source") or "ios_shortcut").strip()[:64]
        if not place and lat is None:
            raise ValueError("Location event requires at least 'place'/'desc' or 'lat'/'lon'.")
        label = place or f"coords:{lat:.3f},{lon:.3f}" if (lat is not None and lon is not None) else place

        visit_recorded = None
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO place_transitions
                    (place, event_type, lat, lon, accuracy_m, source, occurred_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    label,
                    event_type,
                    lat,
                    lon,
                    acc,
                    source,
                    occurred_at,
                    json.dumps({k: v for k, v in payload.items() if k not in {"lat", "lon", "acc"}}, default=str),
                ),
            )
            tid = int(cur.lastrowid or 0)

            # Dawarich-style visit closure: when leaving a place, record the stay duration bucket.
            if event_type == "leave" and place:
                prev_enter = conn.execute(
                    """
                    SELECT occurred_at FROM place_transitions
                    WHERE place = ? AND event_type = 'enter' AND occurred_at <= ?
                    ORDER BY occurred_at DESC LIMIT 1
                    """,
                    (label, occurred_at),
                ).fetchone()
                if prev_enter:
                    started = float(prev_enter["occurred_at"])
                    dur = max(0.0, occurred_at - started)
                    if 60.0 <= dur <= 24 * 3600:
                        dedup = f"visit:{label}:{int(started)}:{int(occurred_at)}"
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO activity_buckets
                                (dedup_key, source, kind, label, detail, device, started_at, ended_at, duration_s, metadata_json)
                            VALUES (?, ?, 'place_visit', ?, ?, 'iphone', ?, ?, ?, '{}')
                            """,
                            (dedup, source, label, f"stay {int(dur // 60)}m", started, occurred_at, dur),
                        )
                        visit_recorded = {"place": label, "started_at": started, "ended_at": occurred_at, "duration_m": round(dur / 60.0, 1)}

        return {
            "ok": True,
            "id": tid,
            "place": label,
            "event_type": event_type,
            "occurred_at": occurred_at,
            "source": source,
            "visit": visit_recorded,
        }

    # ------------------------------------------------------------------
    # Timeline reconstruction ("What was I doing at any given moment?")
    # ------------------------------------------------------------------

    def query_timeline(
        self,
        *,
        hours: float = 24.0,
        date_str: str | None = None,
        limit: int = 80,
    ) -> dict[str, Any]:
        """Reconstruct a chronological timeline of presence, app focus, and place visits."""
        if date_str:
            try:
                day = datetime.strptime(date_str.strip(), "%Y-%m-%d").astimezone()
                start_ts = day.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
                end_ts = (day.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
            except ValueError as exc:
                raise ValueError("date must be YYYY-MM-DD") from exc
        else:
            end_ts = time.time()
            start_ts = end_ts - max(0.5, float(hours)) * 3600.0

        with self._lock, self._connect() as conn:
            buckets = conn.execute(
                """
                SELECT source, kind, label, detail, device, started_at, ended_at, duration_s
                FROM activity_buckets
                WHERE ended_at >= ? AND started_at <= ?
                ORDER BY started_at ASC
                LIMIT ?
                """,
                (start_ts, end_ts, max(1, min(int(limit), 300))),
            ).fetchall()
            places = conn.execute(
                """
                SELECT place, event_type, source, occurred_at
                FROM place_transitions
                WHERE occurred_at >= ? AND occurred_at <= ?
                ORDER BY occurred_at ASC
                LIMIT 100
                """,
                (start_ts, end_ts),
            ).fetchall()

        events: list[dict[str, Any]] = []
        app_totals: dict[str, float] = {}
        active_total_s = 0.0
        for row in buckets:
            dur = float(row["duration_s"] or 0.0)
            if row["kind"] == "app_focus":
                app_totals[str(row["label"])] = app_totals.get(str(row["label"]), 0.0) + dur
            elif row["kind"] == "presence" and row["label"] == "active":
                active_total_s += dur
            events.append({
                "kind": str(row["kind"]),
                "source": str(row["source"]),
                "label": str(row["label"]),
                "detail": str(row["detail"]),
                "device": str(row["device"]),
                "started_at": float(row["started_at"]),
                "ended_at": float(row["ended_at"]),
                "started_local": _local_dt(float(row["started_at"])).strftime("%Y-%m-%d %H:%M"),
                "duration_m": round(dur / 60.0, 1),
            })

        transitions = [
            {
                "place": str(p["place"]),
                "event_type": str(p["event_type"]),
                "source": str(p["source"]),
                "occurred_at": float(p["occurred_at"]),
                "occurred_local": _local_dt(float(p["occurred_at"])).strftime("%Y-%m-%d %H:%M"),
            }
            for p in places
        ]
        top_apps = sorted(
            ({"app": k, "minutes": round(v / 60.0, 1)} for k, v in app_totals.items()),
            key=lambda x: x["minutes"],
            reverse=True,
        )[:10]
        return {
            "ok": True,
            "window": {"start": start_ts, "end": end_ts, "date": date_str},
            "active_minutes": round(active_total_s / 60.0, 1),
            "top_apps": top_apps,
            "place_transitions": transitions,
            "events": events,
            "count": len(events),
        }

    # ------------------------------------------------------------------
    # Bi-temporal Routine Synthesizer (Graphiti + Mem0 + Honcho pattern)
    # ------------------------------------------------------------------

    def _upsert_hypothesis(
        self,
        conn: sqlite3.Connection,
        *,
        routine_key: str,
        category: str,
        label: str,
        day_group: str,
        typical_minute: int,
        spread_minutes: int,
        sample_count: int,
        consistency: float,
        evidence: list[str],
        now: float,
    ) -> dict[str, Any]:
        """Bi-temporal upsert: supersede the prior active hypothesis when timing shifts >= 35 min."""
        existing = conn.execute(
            """
            SELECT id, typical_minute, label, valid_from FROM routine_hypotheses
            WHERE routine_key = ? AND status = 'active'
            ORDER BY id DESC LIMIT 1
            """,
            (routine_key,),
        ).fetchone()
        superseded = False
        if existing is not None:
            drift = abs(int(existing["typical_minute"]) - int(typical_minute))
            if drift >= 35:
                conn.execute(
                    "UPDATE routine_hypotheses SET status = 'superseded', valid_until = ?, updated_at = ? WHERE id = ?",
                    (now, now, int(existing["id"])),
                )
                superseded = True
            else:
                conn.execute(
                    """
                    UPDATE routine_hypotheses
                    SET label = ?, typical_minute = ?, spread_minutes = ?, sample_count = ?,
                        consistency = ?, evidence_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        label,
                        int(typical_minute),
                        int(spread_minutes),
                        int(sample_count),
                        round(float(consistency), 3),
                        json.dumps(evidence[:8], ensure_ascii=False),
                        now,
                        int(existing["id"]),
                    ),
                )
                return {
                    "routine_key": routine_key,
                    "category": category,
                    "label": label,
                    "day_group": day_group,
                    "typical_time": _fmt_minute(typical_minute),
                    "spread_minutes": int(spread_minutes),
                    "sample_count": int(sample_count),
                    "consistency": round(float(consistency), 3),
                    "evidence": evidence[:8],
                    "superseded_prior": False,
                }

        conn.execute(
            """
            INSERT INTO routine_hypotheses
                (routine_key, category, label, day_group, typical_minute, spread_minutes,
                 sample_count, consistency, evidence_json, valid_from, valid_until, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'active', ?)
            """,
            (
                routine_key,
                category,
                label,
                day_group,
                int(typical_minute),
                int(spread_minutes),
                int(sample_count),
                round(float(consistency), 3),
                json.dumps(evidence[:8], ensure_ascii=False),
                now,
                now,
            ),
        )
        return {
            "routine_key": routine_key,
            "category": category,
            "label": label,
            "day_group": day_group,
            "typical_time": _fmt_minute(typical_minute),
            "spread_minutes": int(spread_minutes),
            "sample_count": int(sample_count),
            "consistency": round(float(consistency), 3),
            "evidence": evidence[:8],
            "superseded_prior": superseded,
        }

    def synthesize_routines(
        self,
        *,
        days: int = 14,
        min_days: int = 2,
        sync_owner_model: bool = True,
    ) -> dict[str, Any]:
        """Infer recurring wake, wind-down, place-transition, and peak focus routines."""
        now = time.time()
        cutoff = now - max(1, int(days)) * 86400.0
        with self._lock, self._connect() as conn:
            buckets = conn.execute(
                """
                SELECT kind, label, device, started_at, ended_at, duration_s
                FROM activity_buckets
                WHERE started_at >= ? AND (kind = 'app_focus' OR (kind = 'presence' AND label = 'active'))
                ORDER BY started_at ASC
                """,
                (cutoff,),
            ).fetchall()
            transitions = conn.execute(
                """
                SELECT place, event_type, occurred_at
                FROM place_transitions
                WHERE occurred_at >= ? AND event_type IN ('enter', 'leave')
                ORDER BY occurred_at ASC
                """,
                (cutoff,),
            ).fetchall()

            # Group first/last active minute per local calendar day & weekday/weekend
            day_first: dict[str, dict[str, int]] = {"weekday": {}, "weekend": {}}
            day_last: dict[str, dict[str, int]] = {"weekday": {}, "weekend": {}}
            focus_hours: dict[str, list[int]] = {}
            for row in buckets:
                dt_start = _local_dt(float(row["started_at"]))
                dt_end = _local_dt(float(row["ended_at"]))
                dkey = dt_start.strftime("%Y-%m-%d")
                grp = _day_bucket(dt_start)
                s_min = dt_start.hour * 60 + dt_start.minute
                e_min = dt_end.hour * 60 + dt_end.minute
                if dkey not in day_first[grp] or s_min < day_first[grp][dkey]:
                    day_first[grp][dkey] = s_min
                if dkey not in day_last[grp] or e_min > day_last[grp][dkey]:
                    day_last[grp][dkey] = e_min
                if row["kind"] == "app_focus" and float(row["duration_s"] or 0.0) >= 600.0:
                    app_name = str(row["label"])
                    focus_hours.setdefault(app_name, []).append(s_min)

            results: list[dict[str, Any]] = []
            for grp in ("weekday", "weekend"):
                starts = list(day_first[grp].items())
                if len(starts) >= min_days:
                    mins = [m for _, m in starts]
                    med = int(round(statistics.median(mins)))
                    spread = int(round(max(mins) - min(mins))) if len(mins) > 1 else 0
                    consistency = max(0.2, min(1.0, 1.0 - (spread / 180.0)))
                    label = f"Typical {grp} start around {_fmt_minute(med)} (±{max(5, spread // 2)}m across {len(mins)} days)"
                    results.append(
                        self._upsert_hypothesis(
                            conn,
                            routine_key=f"routine_start_{grp}"[:64],
                            category="routines",
                            label=label,
                            day_group=grp,
                            typical_minute=med,
                            spread_minutes=spread,
                            sample_count=len(mins),
                            consistency=consistency,
                            evidence=[f"{d}: {_fmt_minute(m)}" for d, m in starts[-5:]],
                            now=now,
                        )
                    )
                ends = list(day_last[grp].items())
                if len(ends) >= min_days:
                    mins = [m for _, m in ends]
                    med = int(round(statistics.median(mins)))
                    spread = int(round(max(mins) - min(mins))) if len(mins) > 1 else 0
                    consistency = max(0.2, min(1.0, 1.0 - (spread / 180.0)))
                    label = f"Typical {grp} wind-down around {_fmt_minute(med)} (±{max(5, spread // 2)}m across {len(mins)} days)"
                    results.append(
                        self._upsert_hypothesis(
                            conn,
                            routine_key=f"routine_winddown_{grp}"[:64],
                            category="routines",
                            label=label,
                            day_group=grp,
                            typical_minute=med,
                            spread_minutes=spread,
                            sample_count=len(mins),
                            consistency=consistency,
                            evidence=[f"{d}: {_fmt_minute(m)}" for d, m in ends[-5:]],
                            now=now,
                        )
                    )

            # Place transition habits (OwnTracks / iOS Shortcuts arrive/leave clusters)
            place_events: dict[tuple[str, str, str], list[tuple[str, int]]] = {}
            for row in transitions:
                dt = _local_dt(float(row["occurred_at"]))
                key = (str(row["place"]), str(row["event_type"]), _day_bucket(dt))
                place_events.setdefault(key, []).append((dt.strftime("%Y-%m-%d"), dt.hour * 60 + dt.minute))
            for (place, ev_type, grp), samples in place_events.items():
                by_day: dict[str, int] = {}
                for d, m in samples:
                    by_day.setdefault(d, m)
                if len(by_day) < min_days:
                    continue
                mins = list(by_day.values())
                med = int(round(statistics.median(mins)))
                spread = int(round(max(mins) - min(mins))) if len(mins) > 1 else 0
                consistency = max(0.2, min(1.0, 1.0 - (spread / 180.0)))
                verb = "arrives at" if ev_type == "enter" else "leaves"
                slug = re.sub(r"[^a-z0-9]+", "_", place.lower()).strip("_") or "place"
                label = f"Usually {verb} {place} on {grp}s around {_fmt_minute(med)} ({len(mins)} days)"
                results.append(
                    self._upsert_hypothesis(
                        conn,
                        routine_key=f"routine_place_{slug}_{ev_type}_{grp}"[:64],
                        category="routines",
                        label=label,
                        day_group=grp,
                        typical_minute=med,
                        spread_minutes=spread,
                        sample_count=len(mins),
                        consistency=consistency,
                        evidence=[f"{d}: {_fmt_minute(m)}" for d, m in list(by_day.items())[-5:]],
                        now=now,
                    )
                )

            # Recurring app-focus blocks (10+ min sessions seen across >= min_days occurrences)
            for app_name, mins in sorted(focus_hours.items(), key=lambda kv: len(kv[1]), reverse=True)[:5]:
                if len(mins) < min_days:
                    continue
                med = int(round(statistics.median(mins)))
                spread = int(round(max(mins) - min(mins))) if len(mins) > 1 else 0
                consistency = max(0.2, min(1.0, 1.0 - (spread / 240.0)))
                slug = re.sub(r"[^a-z0-9]+", "_", app_name.lower()).strip("_") or "app"
                label = f"Recurring deep focus in {app_name} around {_fmt_minute(med)} ({len(mins)} sessions)"
                results.append(
                    self._upsert_hypothesis(
                        conn,
                        routine_key=f"routine_focus_{slug}"[:64],
                        category="routines",
                        label=label,
                        day_group="all",
                        typical_minute=med,
                        spread_minutes=spread,
                        sample_count=len(mins),
                        consistency=consistency,
                        evidence=[_fmt_minute(m) for m in mins[-5:]],
                        now=now,
                    )
                )

        # Project high-consistency learned routines into OwnerModel if owner learning is enabled.
        projected = 0
        if sync_owner_model and self.owner_model is not None:
            snap = self.owner_model.snapshot()
            if snap.get("learning"):
                for item in results:
                    if item["sample_count"] >= max(3, min_days) and item["consistency"] >= 0.5:
                        self.owner_model.set_entry(
                            item["routine_key"],
                            "routines",
                            item["label"],
                            use_in_chat=True,
                        )
                        projected += 1

        return {
            "ok": True,
            "days": int(days),
            "routines": results,
            "count": len(results),
            "projected_to_owner_model": projected,
        }

    def list_routines(self, *, include_superseded: bool = False) -> list[dict[str, Any]]:
        """Return active (and optionally superseded bi-temporal) routine hypotheses."""
        with self._lock, self._connect() as conn:
            sql = (
                "SELECT * FROM routine_hypotheses ORDER BY updated_at DESC LIMIT 100"
                if include_superseded
                else "SELECT * FROM routine_hypotheses WHERE status = 'active' ORDER BY consistency DESC, sample_count DESC LIMIT 100"
            )
            rows = conn.execute(sql).fetchall()
        out = []
        for r in rows:
            try:
                ev = json.loads(r["evidence_json"] or "[]")
            except ValueError:
                ev = []
            out.append({
                "routine_key": str(r["routine_key"]),
                "category": str(r["category"]),
                "label": str(r["label"]),
                "day_group": str(r["day_group"]),
                "typical_time": _fmt_minute(int(r["typical_minute"])),
                "typical_minute": int(r["typical_minute"]),
                "spread_minutes": int(r["spread_minutes"]),
                "sample_count": int(r["sample_count"]),
                "consistency": float(r["consistency"]),
                "evidence": ev,
                "valid_from": float(r["valid_from"]),
                "valid_until": float(r["valid_until"]) if r["valid_until"] is not None else None,
                "status": str(r["status"]),
            })
        return out
