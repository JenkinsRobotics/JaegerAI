"""Intake store: sources, watermarks, redaction, atomic batch commit, FTS index."""

from __future__ import annotations

import json
from pathlib import Path

from jaeger_memory.intake.index import IntakeIndex
from jaeger_memory.intake.store import IntakeStore, default_db_path, item_id_for


def _item(source: str = "nas_personal", source_id: str = "docs/a.txt", **overrides) -> dict:
    item = {
        "source": source,
        "source_id": source_id,
        "title": "a.txt",
        "ts": 1_700_000_000,
        "text": "hello world",
        "link": "file:///Volumes/Personal-Drive/docs/a.txt",
        "content_hash": "h" * 64,
        "meta": {"size": 11, "placeholder": False},
    }
    item.update(overrides)
    return item


def test_default_db_path_follows_state_dir(tmp_path: Path) -> None:
    assert default_db_path(tmp_path) == tmp_path / "intake" / "intake.sqlite3"


def test_item_id_is_stable_per_source_and_source_id() -> None:
    assert item_id_for("nas_personal", "docs/a.txt") == item_id_for("nas_personal", "docs/a.txt")
    assert item_id_for("nas_personal", "docs/a.txt") != item_id_for("nas_robotics", "docs/a.txt")


def test_sources_are_off_until_enabled(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", "/Volumes/Personal-Drive")
    assert store.is_enabled("nas_personal") is False
    store.set_enabled("nas_personal", True)
    assert store.is_enabled("nas_personal") is True
    assert store.is_enabled("never_registered") is False


def test_upsert_is_idempotent_and_refreshes_text(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    item_id, created = store.upsert_item(_item())
    assert created is True
    same_id, created_again = store.upsert_item(_item(text="changed"))
    assert (same_id, created_again) == (item_id, False)
    row = store.fetch_all("SELECT text, meta FROM items WHERE item_id = ?", (item_id,))[0]
    assert row["text"] == "changed"
    assert json.loads(row["meta"])["size"] == 11
    assert store.count_items("nas_personal") == 1


def test_text_is_redacted_before_storage(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    item_id, _ = store.upsert_item(_item(text="api key sk-1234567890abcdefghijklmnp please"))
    row = store.fetch_all("SELECT text, redacted FROM items WHERE item_id = ?", (item_id,))[0]
    assert "sk-1234567890abcdefghijklmnp" not in row["text"]
    assert row["redacted"] == 1


def test_watermark_roundtrip(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    cursor = {"root": 0, "stack": [["docs", None]]}
    store.set_cursor("nas_personal", cursor)
    assert store.get_cursor("nas_personal") == cursor
    assert store.get_cursor("missing") == {}


def test_commit_batch_moves_watermark_and_status_atomically(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", "/Volumes/Personal-Drive", enabled=True)
    store.set_status("nas_personal", "unavailable", error="not mounted")
    assert store.source_status("nas_personal")["status"] == "unavailable"

    stored = store.commit_batch(
        "nas_personal",
        [_item(source_id="a.txt"), _item(source_id="b.txt")],
        {"root": 0, "stack": []},
    )
    assert stored == 2
    assert store.source_status("nas_personal")["status"] == "ok"
    assert store.source_status("nas_personal")["last_error"] is None
    assert store.get_cursor("nas_personal") == {"root": 0, "stack": []}
    assert store.count_items("nas_personal") == 2


def test_fts_search_returns_citations_and_filters_by_source(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", "/Volumes/Personal-Drive", enabled=True)
    store.register_source("gdrive", "/Users/t/Library/CloudStorage/GoogleDrive-test", enabled=True)
    store.upsert_item(
        _item(
            source="nas_personal",
            source_id="docs/gimbal.md",
            title="gimbal.md",
            text="JP01 gimbal kinematics privacy park at -85 deg",
            link="file:///Volumes/Personal-Drive/docs/gimbal.md",
        )
    )
    store.upsert_item(
        _item(
            source="gdrive",
            source_id="GoogleDrive-test/notes.txt",
            title="notes.txt",
            text="grocery list and gimbal parts",
            link="file:///Users/t/Library/CloudStorage/GoogleDrive-test/notes.txt",
        )
    )

    index = IntakeIndex(store)
    hits = index.search("gimbal privacy")
    assert hits and hits[0]["source"] == "nas_personal"
    assert hits[0]["link"].startswith("file://")
    assert "gimbal" in (str(hits[0]["title"]) + str(hits[0]["snippet"])).lower()

    assert [hit["source"] for hit in index.search("gimbal", sources=["gdrive"])] == ["gdrive"]
    assert index.search("gimbal", sources=["onedrive"]) == []
    assert index.search("") == []
    assert index.search("   ") == []


def test_fts_index_follows_item_updates(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    item_id, _ = store.upsert_item(_item(text="old wording only"))
    assert IntakeIndex(store).search("old wording")
    store.upsert_item(_item(text="new wording only"))
    assert IntakeIndex(store).search("old wording") == []
    assert IntakeIndex(store).search("new wording")[0]["item_id"] == item_id


def test_fresh_batch_avoids_fts_full_scan_and_update_replaces(tmp_path):
    store = IntakeStore(state_dir=tmp_path)
    statements = []
    try:
        store._conn.set_trace_callback(statements.append)
        row = {"source": "documents", "source_id": "file1", "title": "fixture", "text": "firstword"}
        store.commit_items(source="documents", items=[row], cursor={"n": 1})
        assert not any("DELETE FROM items_fts WHERE" in q for q in statements)
        store.commit_items(source="documents", items=[dict(row, text="secondword")], cursor={"n": 2})
        assert not store.search("firstword")
        assert len(store.search("secondword")) == 1
    finally:
        store.close()
