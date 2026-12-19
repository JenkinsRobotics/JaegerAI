"""KI-3b keep-and-mark-missing policy, on synthetic fixture directories.

A completed pass of an available source records which pass saw every file. A
row that the pass did not see is never deleted: it either follows a rename (its
content hash matches a row first recorded at a new path in that same pass) or
it is marked ``missing_since`` until the file comes back. An unmounted share,
an interrupted pass and a dataless cloud placeholder must never be marked
missing, and a dead ``file://`` link is never presented as openable.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from jaeger_memory.intake.index import IntakeIndex
from jaeger_memory.intake.readers import files as files_mod
from jaeger_memory.intake.readers.cloud import CloudReader
from jaeger_memory.intake.readers.nas import NasReader
from jaeger_memory.intake.runner import scan_source
from jaeger_memory.intake.store import IntakeStore


def _share(root: Path, files: dict[str, str]) -> Path:
    share = root / "Personal-Drive"
    share.mkdir()
    for rel, text in files.items():
        path = share / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return share


def _store_for(tmp_path: Path, share: Path) -> IntakeStore:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    return store


def _drain(reader, store: IntakeStore, *, batch: int = 1) -> dict:
    """Poll one batch at a time until the current pass completes."""
    for _ in range(100):
        result = scan_source(reader, store, batch_limit=batch)
        assert result["status"] == "ok", result
        if result["complete"]:
            return result
    raise AssertionError("walk never completed")


def _row(store: IntakeStore, source_id: str, source: str = "nas_personal") -> dict:
    rows = store.fetch_all(
        "SELECT * FROM items WHERE source = ? AND source_id = ?", (source, source_id)
    )
    assert len(rows) == 1, (source_id, rows)
    return rows[0]


def _hit(store: IntakeStore, query: str, source_id: str) -> dict:
    hits = {hit["source_id"]: hit for hit in IntakeIndex(store).search(query)}
    assert source_id in hits, hits
    return hits[source_id]


def test_deleted_file_is_marked_missing_and_kept_searchable(tmp_path: Path) -> None:
    share = _share(tmp_path, {"a.txt": "alpha content", "b.txt": "beta content"})
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)

    _drain(reader, store)  # pass 1: both files seen
    assert store.pass_count("nas_personal") == 1
    seen = _row(store, "a.txt")
    assert seen["last_seen_pass"] == 1
    assert seen["last_seen_at"] is not None
    assert seen["missing_since"] is None

    (share / "a.txt").unlink()
    _drain(reader, store)  # pass 2: a.txt is gone from the share

    gone = _row(store, "a.txt")
    assert gone["missing_since"] is not None  # marked, never deleted
    assert gone["last_seen_pass"] == 1  # last seen in the pass before it vanished
    assert gone["text"] == "alpha content"  # text and history kept
    assert gone["link"].startswith("file://")  # the stored row keeps its last link
    assert _row(store, "b.txt")["missing_since"] is None
    assert store.count_items("nas_personal") == 2

    # Still returned by search, flagged source-gone, dead link not presented.
    alpha = _hit(store, "alpha", "a.txt")
    assert alpha["source_gone"] is True
    assert alpha["link"] is None
    assert alpha["source_gone_label"].startswith("source gone (last seen ")
    assert alpha["last_seen_at"] == gone["last_seen_at"]
    assert alpha["snippet"]  # the kept text still answers the query
    beta = _hit(store, "beta", "b.txt")
    assert beta["source_gone"] is False
    assert beta["link"].startswith("file://")

    # A later pass keeps the original missing date instead of refreshing it.
    first_missing_since = gone["missing_since"]
    _drain(reader, store)  # pass 3
    assert _row(store, "a.txt")["missing_since"] == first_missing_since


def test_renamed_file_is_relinked_instead_of_marked_missing(tmp_path: Path) -> None:
    share = _share(tmp_path, {"a.txt": "alpha content", "b.txt": "beta content"})
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1
    old_id = _row(store, "a.txt")["item_id"]

    (share / "a.txt").rename(share / "renamed.txt")
    _drain(reader, store)  # pass 2

    old = _row(store, "a.txt")
    new = _row(store, "renamed.txt")
    assert old["moved_to"] == new["item_id"]  # alias of the live row
    assert old["missing_since"] is None  # a rename is not a missing file
    assert old["text"] == "alpha content"  # history kept
    assert old["last_seen_pass"] == 1
    assert new["last_seen_pass"] == 2
    assert new["created_pass"] == 2
    assert store.count_items("nas_personal") == 3  # nothing hard-deleted

    # Citations for the old path follow the live path, not the dead one.
    citation = _hit(store, "alpha", "a.txt")
    assert citation["source_gone"] is False
    assert citation["link"] == new["link"]
    assert citation["link"].endswith("renamed.txt")
    assert not citation["link"].endswith("a.txt")
    assert _hit(store, "alpha", "renamed.txt")["link"] == new["link"]


def test_rename_chain_resolves_to_the_current_path(tmp_path: Path) -> None:
    share = _share(tmp_path, {"a.txt": "alpha content", "keep.txt": "keeper"})
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1

    (share / "a.txt").rename(share / "b.txt")
    _drain(reader, store)  # pass 2: a.txt -> b.txt
    (share / "b.txt").rename(share / "c.txt")
    _drain(reader, store)  # pass 3: b.txt -> c.txt

    first = _row(store, "a.txt")
    second = _row(store, "b.txt")
    third = _row(store, "c.txt")
    assert first["moved_to"] == second["item_id"]
    assert second["moved_to"] == third["item_id"]
    assert first["missing_since"] is None
    assert second["missing_since"] is None

    citation = _hit(store, "alpha", "a.txt")
    assert citation["source_gone"] is False
    assert citation["link"] == third["link"]
    assert citation["link"].endswith("c.txt")


def test_unmount_mid_pass_marks_nothing_missing(tmp_path: Path) -> None:
    share = _share(
        tmp_path,
        {"a.txt": "alpha content", "b.txt": "beta content", "c.txt": "gamma content"},
    )
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1 complete
    (share / "c.txt").unlink()  # would be marked once a pass completes without it

    # Pass 2 walks part of the share, then the share is unmounted.
    partial = scan_source(reader, store, batch_limit=1)
    assert partial["status"] == "ok"
    assert partial["complete"] is False
    assert partial["pass"] == 1  # pass 2 has not completed
    share.rename(tmp_path / "Personal-Drive.off")
    unavailable = scan_source(reader, store, batch_limit=1)
    assert unavailable["status"] == "unavailable"

    # The interrupted pass applied the policy to nothing.
    rows = store.fetch_all("SELECT source_id, missing_since FROM items")
    assert {row["source_id"] for row in rows} == {"a.txt", "b.txt", "c.txt"}
    assert all(row["missing_since"] is None for row in rows)
    assert store.pass_count("nas_personal") == 1

    # Remount: the kept cursor resumes the same pass, and only its completion
    # may mark the file that disappeared.
    (tmp_path / "Personal-Drive.off").rename(share)
    _drain(reader, store)
    assert store.pass_count("nas_personal") == 2
    assert _row(store, "c.txt")["missing_since"] is not None
    assert _row(store, "a.txt")["missing_since"] is None
    assert _row(store, "b.txt")["missing_since"] is None


def test_reappearing_file_clears_the_missing_flag(tmp_path: Path) -> None:
    share = _share(tmp_path, {"a.txt": "alpha content", "b.txt": "beta content"})
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1

    (share / "a.txt").unlink()
    _drain(reader, store)  # pass 2: marked missing
    assert _row(store, "a.txt")["missing_since"] is not None

    (share / "a.txt").write_text("alpha content", encoding="utf-8")
    _drain(reader, store)  # pass 3: the file is back

    back = _row(store, "a.txt")
    assert back["missing_since"] is None
    assert back["moved_to"] is None
    assert back["last_seen_pass"] == 3
    assert back["text"] == "alpha content"
    citation = _hit(store, "alpha", "a.txt")
    assert citation["source_gone"] is False
    assert citation["link"].startswith("file://")
    assert "source_gone_label" not in citation


def test_dataless_placeholder_counts_as_seen(tmp_path: Path, monkeypatch) -> None:
    gdrive = tmp_path / "GoogleDrive-test@example.com"
    gdrive.mkdir()
    local = gdrive / "local.txt"
    local.write_text("local copy", encoding="utf-8")
    online_only = gdrive / "online-only.pdf"
    with open(online_only, "wb") as handle:
        handle.truncate(8192)  # dataless: size > 0 with no allocated blocks

    opened: list[Path] = []
    real_open = files_mod.open_readonly

    def spy(path: Path):
        opened.append(Path(path))
        return real_open(path)

    monkeypatch.setattr(files_mod, "open_readonly", spy)

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("gdrive", gdrive, enabled=True)
    reader = CloudReader("gdrive", [gdrive])
    _drain(reader, store, batch=10)  # pass 1
    _drain(reader, store, batch=10)  # pass 2

    placeholder = _row(store, "GoogleDrive-test@example.com/online-only.pdf", "gdrive")
    assert json.loads(placeholder["meta"])["placeholder"] is True
    assert placeholder["content_hash"] is None  # recorded from stat metadata only
    assert placeholder["missing_since"] is None  # seen, so never marked missing
    assert placeholder["last_seen_pass"] == 2
    assert placeholder["last_seen_at"] is not None
    assert _row(store, "GoogleDrive-test@example.com/local.txt", "gdrive")["missing_since"] is None
    # The placeholder was never opened, so no provider download could start.
    assert online_only not in opened
    assert local in opened


def test_deleted_file_with_an_identical_copy_is_still_flagged(tmp_path: Path) -> None:
    """A pre-existing duplicate is not a rename, so the deleted file stays gone.

    The relink only follows content that this pass first recorded at a new
    path; a copy that has always lived beside the file must not silently
    absorb its citation.
    """
    share = _share(
        tmp_path,
        {"a.txt": "same bytes", "copy.txt": "same bytes", "b.txt": "other bytes"},
    )
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1

    (share / "a.txt").unlink()
    _drain(reader, store)  # pass 2

    gone = _row(store, "a.txt")
    assert gone["missing_since"] is not None
    assert gone["moved_to"] is None  # copy.txt is not a new path
    assert _row(store, "copy.txt")["missing_since"] is None
    assert _hit(store, "same bytes", "a.txt")["source_gone"] is True


def test_missing_file_relinks_when_its_content_reappears_at_a_new_path(tmp_path: Path) -> None:
    """Content that comes back at a new path revives the old citation."""
    share = _share(tmp_path, {"a.txt": "alpha content", "b.txt": "beta content"})
    store = _store_for(tmp_path, share)
    reader = NasReader("nas_personal", share)
    _drain(reader, store)  # pass 1

    (share / "a.txt").unlink()
    _drain(reader, store)  # pass 2: marked missing
    assert _row(store, "a.txt")["missing_since"] is not None

    (share / "restored.txt").write_text("alpha content", encoding="utf-8")
    _drain(reader, store)  # pass 3: the same bytes live at a new path

    old = _row(store, "a.txt")
    assert old["moved_to"] == _row(store, "restored.txt")["item_id"]
    assert old["missing_since"] is None
    citation = _hit(store, "alpha", "a.txt")
    assert citation["source_gone"] is False
    assert citation["link"].endswith("restored.txt")


def test_rows_written_outside_a_pass_are_never_marked(tmp_path: Path) -> None:
    """A direct upsert (no scan observed it) keeps ``last_seen_pass`` NULL."""
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", tmp_path / "Personal-Drive", enabled=True)
    item_id, created = store.upsert_item(
        {
            "source": "nas_personal",
            "source_id": "docs/legacy.txt",
            "title": "legacy.txt",
            "ts": 1_700_000_000,
            "text": "written by a non-file reader",
            "link": "file:///Volumes/Personal-Drive/docs/legacy.txt",
            "content_hash": "h" * 64,
            "meta": {"size": 25},
        }
    )
    assert created is True

    store.commit_batch("nas_personal", [], {"root": 0, "stack": []}, finish_pass=True)

    assert store.pass_count("nas_personal") == 1
    row = store.get_item(item_id)
    assert row["missing_since"] is None
    assert row["last_seen_pass"] is None


def test_schema_v1_database_is_migrated_in_place(tmp_path: Path) -> None:
    """An intake DB written before KI-3b keeps its rows and gains the new columns."""
    path = tmp_path / "intake.sqlite3"
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE sources (
            source TEXT PRIMARY KEY, root TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'unknown', last_error TEXT, updated_at INTEGER NOT NULL
        );
        CREATE TABLE watermarks (
            source TEXT PRIMARY KEY, cursor TEXT NOT NULL DEFAULT '{}', updated_at INTEGER NOT NULL
        );
        CREATE TABLE items (
            item_id TEXT PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL, ts INTEGER,
            title TEXT, text TEXT, link TEXT, content_hash TEXT, meta TEXT,
            redacted INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
        );
        CREATE UNIQUE INDEX items_source_id ON items (source, source_id);
        CREATE TABLE item_links (
            content_hash TEXT NOT NULL, item_id TEXT NOT NULL,
            PRIMARY KEY (content_hash, item_id)
        ) WITHOUT ROWID;
        CREATE VIRTUAL TABLE items_fts USING fts5(title, text, item_id UNINDEXED);
        INSERT INTO sources VALUES ('nas_personal', '/Volumes/Personal-Drive', 1, 'ok', NULL, 1700000000);
        INSERT INTO items VALUES (
            'legacy-item', 'nas_personal', 'docs/old.txt', 1700000000, 'old.txt',
            'kept text', 'file:///Volumes/Personal-Drive/docs/old.txt', 'x', '{}', 0, 1700000000, 1700000000
        );
        INSERT INTO items_fts (title, text, item_id) VALUES ('old.txt', 'kept text', 'legacy-item');
        """
    )
    conn.commit()
    conn.close()

    store = IntakeStore(path)
    row = store.get_item("legacy-item")
    assert row["text"] == "kept text"  # migration never rewrites or deletes a row
    assert row["missing_since"] is None
    assert row["last_seen_pass"] is None
    assert row["moved_to"] is None
    assert store.pass_count("nas_personal") == 0
    assert store.source_status("nas_personal")["status"] == "ok"

    # A pass over the migrated DB may mark, but never the pre-policy row.
    store.commit_batch("nas_personal", [], {"root": 0, "stack": []}, finish_pass=True)
    assert store.pass_count("nas_personal") == 1
    assert store.get_item("legacy-item")["missing_since"] is None
    assert _hit(store, "kept text", "docs/old.txt")["source_gone"] is False
