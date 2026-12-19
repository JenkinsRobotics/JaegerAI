"""Messages reader: chat.db copy-open, attributedBody decode, cursor, source untouched."""

from __future__ import annotations

import hashlib
from pathlib import Path

from jaeger_memory.intake.readers.base import source_snapshot
from jaeger_memory.intake.readers.messages import MessagesReader


def test_messages_reader_decodes_attributed_body(fx, messages_root: Path) -> None:
    fx.build_chat_db(messages_root / "chat.db", [
        {"rowid": 1, "attributed": "hello from typedstream", "handle": "+15550000001", "chat_name": "Fixture Contact"},
        {"rowid": 2, "text": "plain text fallback", "handle": "+15550000002", "chat_name": "Other Contact"},
    ])
    reader = MessagesReader(messages_root)
    assert reader.probe() == "ok"
    batch = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=10)
    assert [i["text"] for i in batch.items] == ["hello from typedstream", "plain text fallback"]
    assert batch.items[0]["title"] == "Fixture Contact"
    assert batch.items[0]["link"].startswith("chatdb://message/1")
    assert batch.items[0]["ts"] > 1_700_000_000
    assert batch.items[0]["people"][1]["handle"] == "+15550000001"
    assert batch.next_cursor == {"after": 2, "count": 2}
    assert reader.read(cursor=batch.next_cursor, lane="backfill").items == []


def test_messages_live_lane_baselines_at_max_rowid(fx, messages_root: Path) -> None:
    fx.build_chat_db(messages_root / "chat.db", [{"rowid": 1, "text": "old"}])
    reader = MessagesReader(messages_root)
    baseline = reader.init_cursor("live")
    assert baseline == {"after": 1, "count": 0}
    assert reader.read(cursor=baseline, lane="live").items == []
    fx.build_chat_db(messages_root / "chat.db", [{"rowid": 1, "text": "old"}, {"rowid": 2, "attributed": "new"}])
    live = reader.read(cursor=baseline, lane="live", limit=10)
    assert [i["text"] for i in live.items] == ["new"]
    assert live.next_cursor["after"] == 2


def test_messages_reader_never_touches_chat_db(fx, messages_root: Path) -> None:
    db = fx.build_chat_db(messages_root / "chat.db", [
        {"rowid": 1, "text": "one"}, {"rowid": 2, "text": "two"}
    ])
    before = source_snapshot([db])
    before_hash = hashlib.sha256(db.read_bytes()).hexdigest()
    reader = MessagesReader(messages_root)
    reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=10)
    reader.read(cursor=reader.init_cursor("live"), lane="live", limit=10)
    assert source_snapshot([db]) == before
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before_hash
    assert not (messages_root / "chat.db-shm").exists()
    assert not (messages_root / "chat.db-wal").exists()


def test_attachment_metadata_is_recorded_without_reading_the_file(fx, messages_root: Path) -> None:
    fx.build_chat_db(messages_root / "chat.db", [
        {"rowid": 1, "text": "see attached", "attachment": "/Users/fixture/Library/Messages/Attachments/ab/photo.png"}
    ])
    item = MessagesReader(messages_root).read(cursor={"after": 0}, lane="backfill").items[0]
    assert item["attachments"][0]["name"] == "photo.png"
    assert item["attachments"][0]["size"] == 1234
    assert "Attachments" not in item["attachments"][0]["name"]


def test_missing_chat_db_is_unavailable(tmp_path: Path) -> None:
    reader = MessagesReader(tmp_path / "empty")
    assert reader.probe() == "unavailable"
    assert reader.read(cursor=None, lane="live").status == "unavailable"


def test_corrupt_store_reports_error_not_crash(fx, messages_root: Path) -> None:
    (messages_root / "chat.db").write_bytes(b"not a sqlite database at all")
    reader = MessagesReader(messages_root)
    batch = reader.read(cursor={"after": 0}, lane="backfill")
    assert batch.status == "error" and batch.items == []
