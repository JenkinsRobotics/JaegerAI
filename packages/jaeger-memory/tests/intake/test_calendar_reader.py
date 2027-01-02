"""Calendar reader: Core Data schema introspection, cursor, new-event pickup, source untouched."""

from __future__ import annotations

import hashlib
from pathlib import Path

from jaeger_memory.intake.readers.base import source_snapshot
from jaeger_memory.intake.readers.calendar import CalendarReader


def test_calendar_reader_maps_core_data_schema(fx, calendar_root: Path) -> None:
    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {
            "uid": "ev-1", "summary": "Design review", "location": "Lab",
            "notes": "Bring the gimbal", "start": 1_700_000_000, "end": 1_700_010_000,
            "modified": 1_700_000_000,
        }
    ])
    reader = CalendarReader(calendar_root)
    assert reader.probe() == "ok"
    item = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5).items[0]
    assert item["title"] == "Design review"
    # Item text is stored as whitespace-collapsed plain text (redact.scrub_item_text).
    assert item["text"] == "Design review Lab Bring the gimbal"
    assert item["link"] == "calendar://event/ev-1"
    assert item["ts"] == 1_700_000_000, "Core Data timestamps must be shifted from the 2001 epoch"
    assert item["attachments"][0]["start"] == 1_700_000_000


def test_calendar_live_lane_picks_up_new_event_on_next_poll(fx, calendar_root: Path) -> None:
    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {"uid": "ev-1", "summary": "Old event", "modified": 1_700_000_000, "start": 1_700_000_000}
    ])
    reader = CalendarReader(calendar_root)
    baseline = reader.init_cursor("live")
    assert reader.read(cursor=baseline, lane="live").items == [], "live must not replay history"

    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {"uid": "ev-1", "summary": "Old event", "modified": 1_700_000_000, "start": 1_700_000_000},
        {"uid": "ev-2", "summary": "New event", "modified": 1_800_000_000, "start": 1_800_000_000},
    ])
    live = reader.read(cursor=baseline, lane="live", limit=5)
    assert [i["title"] for i in live.items] == ["New event"]


def test_calendar_reader_never_touches_the_store(fx, calendar_root: Path) -> None:
    db = fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {"uid": "ev-1", "summary": "One", "modified": 1_700_000_000}
    ])
    before = source_snapshot([db])
    before_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    reader = CalendarReader(calendar_root)
    reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5)
    assert source_snapshot([db]) == before
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before_hash


def test_unrecognised_schema_is_unavailable_with_a_note(fx, calendar_root: Path) -> None:
    import sqlite3

    path = calendar_root / "Calendar.sqlitedb"
    with sqlite3.connect(str(path)) as conn:
        conn.execute("CREATE TABLE totally_unrelated (a TEXT)")
        conn.commit()
    batch = CalendarReader(calendar_root).read(cursor=None, lane="live")
    assert batch.status == "unavailable"
    assert "schema" in batch.note


def test_missing_store_is_unavailable(tmp_path: Path) -> None:
    reader = CalendarReader(tmp_path / "nope")
    assert reader.probe() == "unavailable"
    assert reader.read(cursor=None, lane="live").status == "unavailable"


def test_backfill_cursor_resumes_without_duplicates(fx, calendar_root: Path) -> None:
    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {"uid": f"ev-{n}", "summary": f"Event {n}", "modified": 1_700_000_000 + n, "start": 1_700_000_000 + n}
        for n in range(1, 6)
    ])
    reader = CalendarReader(calendar_root)
    cursor = reader.init_cursor("backfill")
    seen: list[str] = []
    while True:
        batch = reader.read(cursor=cursor, lane="backfill", limit=2)
        if not batch.items:
            break
        seen.extend(i["source_id"] for i in batch.items)
        cursor = batch.next_cursor
    assert seen == [f"ev-{n}" for n in range(1, 6)]


def test_calendaritem_uses_rowid_apple_epoch_and_cursor_order(tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / "Calendar.sqlitedb")
    conn.executescript("""
        CREATE TABLE CalendarItem (summary TEXT, start_date REAL, last_modified REAL, UUID TEXT);
        INSERT INTO CalendarItem VALUES ('Later', 710000000, 710000000, 'second');
        INSERT INTO CalendarItem VALUES ('Earlier', 700000000, 700000000, 'first');
    """)
    conn.close()
    reader = CalendarReader(tmp_path)
    page = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=1)
    assert page.items[0]["ts"] == 1678307200
    assert page.items[0]["source_id"] == "first"
    assert reader.read(cursor=page.next_cursor, lane="backfill").items[0]["source_id"] == "second"
