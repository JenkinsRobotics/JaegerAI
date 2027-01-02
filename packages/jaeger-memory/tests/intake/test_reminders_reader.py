"""Reminders reader: Core Data schema mapping, several stores, cursors per store, pickup, source untouched."""

from __future__ import annotations

import hashlib
from pathlib import Path

from jaeger_memory.intake.readers.base import source_snapshot
from jaeger_memory.intake.readers.reminders import RemindersReader


def _reminders() -> list[dict]:
    return [
        {"uuid": "rem-fixture-1", "title": "Order servo brackets", "notes": "Check the bolt pattern",
         "due": 1_800_000_000, "modified": 1_700_000_000, "priority": 1},
        {"uuid": "rem-fixture-2", "title": "Call the plater", "due": 1_810_000_000, "completed": 1_700_500_000,
         "modified": 1_700_500_000},
    ]


def test_reminders_reader_maps_core_data_schema(fx, reminders_root: Path) -> None:
    fx.build_reminders_store(reminders_root, _reminders())
    reader = RemindersReader(reminders_root)
    assert reader.probe() == "ok"
    batch = reader.read(cursor=None, lane="backfill", limit=10)
    assert batch.status == "ok" and [i["source_id"] for i in batch.items] == ["rem-fixture-1", "rem-fixture-2"]
    first = batch.items[0]
    assert first["title"] == "Order servo brackets"
    assert "Check the bolt pattern" in first["text"] and "Due: 2027-01-15" in first["text"]
    assert first["ts"] == 1_700_000_000, "Core Data timestamps are shifted from the 2001 epoch"
    assert first["link"] == "reminders://reminder/rem-fixture-1"
    assert first["attachments"][0]["due"] == 1_800_000_000
    assert "Completed: " in batch.items[1]["text"]


def test_live_lane_picks_up_new_reminder_on_next_poll(fx, reminders_root: Path) -> None:
    fx.build_reminders_store(reminders_root, _reminders())
    reader = RemindersReader(reminders_root)
    baseline = reader.init_cursor("live")
    assert reader.read(cursor=baseline, lane="live").items == [], "live must not replay history"
    fx.build_reminders_store(reminders_root, _reminders() + [
        {"uuid": "rem-fixture-3", "title": "Book the test rig", "modified": 1_900_000_000},
    ])
    live = reader.read(cursor=baseline, lane="live", limit=10)
    assert [i["source_id"] for i in live.items] == ["rem-fixture-3"]
    assert reader.read(cursor=live.next_cursor, lane="live").items == []


def test_every_store_is_read_with_its_own_cursor(fx, reminders_root: Path) -> None:
    fx.build_reminders_store(reminders_root, _reminders(), name="Data-1.sqlite")
    fx.build_reminders_store(reminders_root, [
        {"uuid": "rem-store2-1", "title": "Renew the domain", "modified": 1_750_000_000},
        {"uuid": "rem-store2-2", "title": "Renew the domain again", "modified": 1_760_000_000},
    ], name="Data-2.sqlite")
    reader = RemindersReader(reminders_root)
    assert reader.total_estimate() == 4
    batch = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=10)
    assert sorted(i["source_id"] for i in batch.items) == ["rem-fixture-1", "rem-fixture-2", "rem-store2-1", "rem-store2-2"]
    assert set(batch.next_cursor["stores"]) == {"Data-1.sqlite", "Data-2.sqlite"}

    baseline = reader.init_cursor("live")
    # A new reminder in the second store only: the first store's watermark is untouched.
    fx.build_reminders_store(reminders_root, [
        {"uuid": "rem-store2-1", "title": "Renew the domain", "modified": 1_750_000_000},
        {"uuid": "rem-store2-2", "title": "Renew the domain again", "modified": 1_760_000_000},
        {"uuid": "rem-store2-3", "title": "Water the plant", "modified": 1_950_000_000},
    ], name="Data-2.sqlite")
    live = reader.read(cursor=baseline, lane="live", limit=10)
    assert [i["source_id"] for i in live.items] == ["rem-store2-3"]
    assert live.next_cursor["stores"]["Data-1.sqlite"]["after"] == baseline["stores"]["Data-1.sqlite"]["after"]


def test_backfill_resumes_in_small_batches_without_duplicates(fx, reminders_root: Path) -> None:
    fx.build_reminders_store(reminders_root, [
        {"uuid": f"rem-fixture-{n}", "title": f"Reminder {n}", "modified": 1_700_000_000 + n} for n in range(1, 6)
    ])
    reader = RemindersReader(reminders_root)
    cursor = reader.init_cursor("backfill")
    seen: list[str] = []
    for _ in range(10):
        batch = reader.read(cursor=cursor, lane="backfill", limit=2)
        if not batch.items:
            break
        seen.extend(i["source_id"] for i in batch.items)
        cursor = batch.next_cursor
    assert seen == [f"rem-fixture-{n}" for n in range(1, 6)]


def test_reminders_reader_never_touches_the_stores(fx, reminders_root: Path) -> None:
    one = fx.build_reminders_store(reminders_root, _reminders(), name="Data-1.sqlite")
    two = fx.build_reminders_store(reminders_root, [{"uuid": "rem-store2-1", "title": "x", "modified": 1_750_000_000}], name="Data-2.sqlite")
    before = source_snapshot([one, two])
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (one, two)]
    reader = RemindersReader(reminders_root)
    reader.init_cursor("live")
    reader.total_estimate()
    reader.read(cursor=None, lane="backfill", limit=10)
    assert source_snapshot([one, two]) == before
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in (one, two)] == hashes
    assert sorted(p.name for p in reminders_root.iterdir()) == ["Data-1.sqlite", "Data-2.sqlite"]


def test_tombstoned_reminder_is_skipped(fx, reminders_root: Path) -> None:
    fx.build_reminders_store(reminders_root, [
        {"uuid": "rem-fixture-1", "title": "Keep", "modified": 1_700_000_000},
        {"uuid": "rem-fixture-gone", "title": "Gone", "modified": 1_800_000_000, "deleted": 1},
    ])
    batch = RemindersReader(reminders_root).read(cursor=None, lane="backfill", limit=10)
    assert [i["source_id"] for i in batch.items] == ["rem-fixture-1"]


def test_unrecognised_schema_is_skipped_with_a_note(fx, reminders_root: Path) -> None:
    import sqlite3

    path = reminders_root / "Data-9.sqlite"
    with sqlite3.connect(str(path)) as conn:
        conn.execute("CREATE TABLE totally_unrelated (a TEXT)")
        conn.commit()
    reader = RemindersReader(reminders_root)
    assert reader.probe() == "ok"
    batch = reader.read(cursor=None, lane="live")
    assert batch.status == "ok" and batch.items == []
    assert "schema" in batch.note


def test_missing_stores_are_unavailable(tmp_path: Path) -> None:
    reader = RemindersReader(tmp_path / "nope")
    assert reader.probe() == "unavailable"
    assert reader.read(cursor=None, lane="live").status == "unavailable"


def test_remcdreminder_follows_modified_order_across_pages(tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / "Data-Test.sqlite")
    conn.executescript("""
        CREATE TABLE ZREMCDREMINDER (Z_PK INTEGER PRIMARY KEY, ZTITLE TEXT, ZLASTMODIFIEDDATE REAL);
        INSERT INTO ZREMCDREMINDER VALUES (1, 'Later', 710000000);
        INSERT INTO ZREMCDREMINDER VALUES (2, 'Earlier', 700000000);
    """)
    conn.close()
    reader = RemindersReader(tmp_path)
    page = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=1)
    assert page.items[0]["title"] == "Earlier"
    assert reader.read(cursor=page.next_cursor, lane="backfill").items[0]["title"] == "Later"
