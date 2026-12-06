from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from jaeger_cognition.owner_model import OwnerModel
from jaeger_cognition.routine_learning import _APPLE_EPOCH_OFFSET, RoutineLearningStore


def _ts_for_days_ago(days_ago: int, hour: int, minute: int) -> float:
    base = datetime.now().astimezone().replace(hour=hour, minute=minute, second=0, microsecond=0)
    # Pick a weekday deterministically by stepping back from Monday if needed
    dt = base - timedelta(days=days_ago)
    return dt.timestamp()


def test_heartbeat_compression_and_timeline_query(tmp_path: Path) -> None:
    store = RoutineLearningStore(tmp_path)
    t0 = _ts_for_days_ago(0, 9, 0)
    first = store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t0)
    second = store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t0 + 120)
    assert first["merged"] is False
    assert second["merged"] is True
    assert second["duration_s"] == 120.0

    # Separate gap starts a fresh bucket
    third = store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t0 + 600)
    assert third["merged"] is False

    tl = store.query_timeline(hours=48)
    assert tl["ok"] is True
    assert tl["count"] == 2
    assert tl["active_minutes"] == 2.0


def test_owntracks_and_shortcuts_location_visit_closure(tmp_path: Path) -> None:
    store = RoutineLearningStore(tmp_path)
    enter_ts = _ts_for_days_ago(1, 8, 30)
    leave_ts = enter_ts + 8 * 3600

    res_enter = store.ingest_location_event(
        {"_type": "transition", "desc": "Office", "event": "enter", "tst": enter_ts, "lat": 34.05, "lon": -118.25, "acc": 15}
    )
    assert res_enter["ok"] is True
    assert res_enter["event_type"] == "enter"
    assert res_enter["visit"] is None

    res_leave = store.ingest_location_event(
        {"place": "Office", "event": "leave", "timestamp": leave_ts, "source": "ios_shortcut"}
    )
    assert res_leave["ok"] is True
    assert res_leave["event_type"] == "leave"
    assert res_leave["visit"] is not None
    assert res_leave["visit"]["duration_m"] == 480.0

    tl = store.query_timeline(hours=72)
    assert any(ev["kind"] == "place_visit" and ev["label"] == "Office" for ev in tl["events"])


def test_bitemporal_routine_synthesis_supersedes_shifted_habit(tmp_path: Path) -> None:
    owner = OwnerModel(tmp_path)
    owner.set_learning(True)
    store = RoutineLearningStore(tmp_path, owner_model=owner)

    # Create 4 weekday mornings starting around 6:00 AM
    now_local = datetime.now().astimezone().replace(second=0, microsecond=0)
    weekdays: list[datetime] = []
    cursor = now_local
    while len(weekdays) < 4:
        if cursor.weekday() < 5:
            weekdays.append(cursor)
        cursor -= timedelta(days=1)

    for idx, day in enumerate(weekdays):
        t_start = day.replace(hour=6, minute=idx * 2).timestamp()
        store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t_start)
        store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t_start + 60)

    first_run = store.synthesize_routines(days=14, min_days=3, sync_owner_model=True)
    assert first_run["ok"] is True
    start_routines = [r for r in first_run["routines"] if r["routine_key"] == "routine_start_weekday"]
    assert len(start_routines) == 1
    assert "6:0" in start_routines[0]["typical_time"]
    assert first_run["projected_to_owner_model"] >= 1

    # Now add earlier 4:55 AM starts on those same days to simulate habit shift (>= 35 min)
    for idx, day in enumerate(weekdays):
        t_early = day.replace(hour=4, minute=55 + idx).timestamp()
        store.record_heartbeat(source="macos_hid", kind="presence", label="active", timestamp=t_early)

    second_run = store.synthesize_routines(days=14, min_days=3, sync_owner_model=True)
    shifted = [r for r in second_run["routines"] if r["routine_key"] == "routine_start_weekday"][0]
    assert shifted["superseded_prior"] is True
    assert "4:5" in shifted["typical_time"]

    all_rows = store.list_routines(include_superseded=True)
    statuses = [r["status"] for r in all_rows if r["routine_key"] == "routine_start_weekday"]
    assert "active" in statuses
    assert "superseded" in statuses


def test_knowledgec_import_reads_mock_sqlite_and_deduplicates(tmp_path: Path) -> None:
    kc_path = tmp_path / "knowledgeC.db"
    now = datetime.now().astimezone().timestamp()
    with sqlite3.connect(kc_path) as conn:
        conn.executescript(
            """
            CREATE TABLE ZSOURCE (Z_PK INTEGER PRIMARY KEY, ZDEVICEID TEXT);
            CREATE TABLE ZOBJECT (
                Z_PK INTEGER PRIMARY KEY,
                ZSTREAMNAME TEXT,
                ZVALUESTRING TEXT,
                ZSTARTDATE REAL,
                ZENDDATE REAL,
                ZSOURCE INTEGER
            );
            """
        )
        conn.execute("INSERT INTO ZSOURCE (Z_PK, ZDEVICEID) VALUES (1, 'iPhone-Test')")
        conn.execute(
            "INSERT INTO ZOBJECT (Z_PK, ZSTREAMNAME, ZVALUESTRING, ZSTARTDATE, ZENDDATE, ZSOURCE) VALUES (?, '/app/usage', 'com.apple.MobileSMS', ?, ?, 1)",
            (10, now - 3600 - _APPLE_EPOCH_OFFSET, now - 3000 - _APPLE_EPOCH_OFFSET),
        )

    store = RoutineLearningStore(tmp_path)
    first = store.import_screentime_knowledgec(days=7, db_path=kc_path)
    assert first["ok"] is True
    assert first["imported"] == 1
    second = store.import_screentime_knowledgec(days=7, db_path=kc_path)
    assert second["ok"] is True
    assert second["imported"] == 0
