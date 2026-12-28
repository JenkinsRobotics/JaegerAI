"""SQLite schema, timestamp bucketing, and macOS presence probe helpers for RoutineLearningStore."""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from datetime import datetime

logger = logging.getLogger(__name__)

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
        logger.debug("ioreg HID idle query failed", exc_info=True)
        return None
    match = _HID_IDLE_RE.search(proc.stdout or "")
    if not match:
        return None
    try:
        return max(0.0, int(match.group(1)) / 1_000_000_000.0)
    except ValueError:
        logger.debug("Invalid HIDIdleTime integer", exc_info=True)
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
        logger.debug("osascript frontmost app query failed", exc_info=True)
    return ""


