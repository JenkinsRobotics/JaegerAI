"""Notes reader: Core Data schema mapping, gzip-protobuf bodies, cursor, new-note pickup, source untouched."""

from __future__ import annotations

import hashlib
from pathlib import Path

from jaeger_memory.intake.readers.base import source_snapshot
from jaeger_memory.intake.readers.notes import NotesReader, body_text, protobuf_text


def _notes() -> list[dict]:
    return [
        {"uuid": "note-fixture-1", "title": "Droid parts", "paragraphs": ["Order the gimbal motors", "Ask about lead time"],
         "modified": 1_700_000_000, "created": 1_690_000_000},
    ]


def test_notes_reader_maps_core_data_schema_and_decodes_body(fx, notes_root: Path) -> None:
    fx.build_note_store(notes_root, _notes())
    reader = NotesReader(notes_root)
    assert reader.probe() == "ok"
    batch = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5)
    assert batch.status == "ok"
    item = batch.items[0]
    assert item["title"] == "Droid parts"
    assert "Order the gimbal motors Ask about lead time" in item["text"], "the gzipped protobuf body must be decoded"
    assert item["text"].count("\x01") == 0 and "\x00" not in item["text"], "binary attribute runs never reach the item"
    assert item["ts"] == 1_700_000_000, "Core Data timestamps are shifted from the 2001 epoch"
    assert item["source_id"] == "note-fixture-1"
    assert item["link"] == "notes://note/note-fixture-1"
    assert item["source"] == "notes"


def test_protobuf_text_keeps_runs_and_drops_binary(fx) -> None:
    raw = fx.pb_field(3, fx.pb_field(1, fx.pb_field(1, fx.pb_field(1, b"Hello world") + fx.pb_field(2, b"\x01\x0a\x00"))))
    assert protobuf_text(raw) == "Hello world"
    assert body_text(fx.note_body(["one", "two"])) == "one\ntwo", "inflated gzip body, paragraphs joined with newlines"
    assert protobuf_text(b"\x01\x02\x03") == "", "binary that is not a message yields nothing"
    assert body_text(fx.note_body([])) == ""
    assert body_text(b"plain uncompressed body") == "plain uncompressed body", "an uncompressed body is kept as-is"
    assert body_text(b"\x00\x01\x02") == ""


def test_tombstoned_note_is_skipped(fx, notes_root: Path) -> None:
    fx.build_note_store(notes_root, _notes() + [
        {"uuid": "note-fixture-gone", "title": "Deleted note", "paragraphs": ["should not appear"], "modified": 1_800_000_000, "deleted": 1},
    ])
    batch = NotesReader(notes_root).read(cursor=None, lane="backfill", limit=10)
    assert [i["source_id"] for i in batch.items] == ["note-fixture-1"]


def test_plain_schema_store_is_read_too(fx, notes_root: Path) -> None:
    fx.build_plain_note_store(notes_root, _notes())
    reader = NotesReader(notes_root)
    assert reader.probe() == "ok"
    item = reader.read(cursor=None, lane="backfill", limit=5).items[0]
    assert item["title"] == "Droid parts" and "Order the gimbal motors" in item["text"]
    assert item["ts"] == 1_700_000_000, "plain schemas hold Unix epoch timestamps"


def test_live_lane_picks_up_new_note_on_next_poll(fx, notes_root: Path) -> None:
    fx.build_note_store(notes_root, _notes())
    reader = NotesReader(notes_root)
    baseline = reader.init_cursor("live")
    assert reader.read(cursor=baseline, lane="live").items == [], "live must not replay history"

    fx.build_note_store(notes_root, _notes() + [
        {"uuid": "note-fixture-2", "title": "Servo calibration", "paragraphs": ["Check the torque curve"], "modified": 1_900_000_000},
    ])
    live = reader.read(cursor=baseline, lane="live", limit=5)
    assert [i["source_id"] for i in live.items] == ["note-fixture-2"]
    assert reader.read(cursor=live.next_cursor, lane="live").items == [], "the watermark advanced: nothing is re-read"
    assert store_round_trip(reader, live.next_cursor) == 0


def store_round_trip(reader: NotesReader, cursor) -> int:
    return len(reader.read(cursor=cursor, lane="live").items)


def test_backfill_cursor_resumes_without_duplicates(fx, notes_root: Path) -> None:
    fx.build_note_store(notes_root, [
        {"uuid": f"note-fixture-{n}", "title": f"Note {n}", "paragraphs": [f"Body {n}"], "modified": 1_700_000_000 + n}
        for n in range(1, 6)
    ])
    reader = NotesReader(notes_root)
    cursor = reader.init_cursor("backfill")
    seen: list[str] = []
    batches = 0
    while True:
        batch = reader.read(cursor=cursor, lane="backfill", limit=2)
        batches += 1
        if not batch.items:
            break
        seen.extend(i["source_id"] for i in batch.items)
        cursor = batch.next_cursor
        assert batches < 10
    assert seen == [f"note-fixture-{n}" for n in range(1, 6)]


def test_notes_reader_never_touches_the_store(fx, notes_root: Path) -> None:
    db = fx.build_note_store(notes_root, _notes())
    before = source_snapshot([db])
    before_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    reader = NotesReader(notes_root)
    reader.init_cursor("live")
    reader.total_estimate()
    reader.read(cursor=None, lane="backfill", limit=5)
    assert source_snapshot([db]) == before, "size, mtime and mode of the store (and sidecars) are unchanged"
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before_hash
    assert sorted(p.name for p in notes_root.iterdir()) == ["NoteStore.sqlite"], "no -journal/-shm sidecar is left behind"


def test_unrecognised_schema_is_unavailable_with_a_note(fx, notes_root: Path) -> None:
    import sqlite3

    path = notes_root / "NoteStore.sqlite"
    with sqlite3.connect(str(path)) as conn:
        conn.execute("CREATE TABLE totally_unrelated (a TEXT)")
        conn.commit()
    batch = NotesReader(notes_root).read(cursor=None, lane="live")
    assert batch.status == "unavailable"
    assert "schema" in batch.note


def test_missing_store_is_unavailable(tmp_path: Path) -> None:
    reader = NotesReader(tmp_path / "nope")
    assert reader.probe() == "unavailable"
    assert reader.read(cursor=None, lane="live").status == "unavailable"
