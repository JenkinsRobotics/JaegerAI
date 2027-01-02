"""Cloud-drive reader: placeholder-aware indexing of Google Drive, OneDrive, iCloud."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jaeger_memory.intake.readers import files as files_mod
from jaeger_memory.intake.readers.base import SourceUnavailable
from jaeger_memory.intake.readers.cloud import CloudReader, expand_cloud_roots
from jaeger_memory.intake.runner import scan_source
from jaeger_memory.intake.store import IntakeStore


def _spy_opens(monkeypatch, opened: list[Path]) -> None:
    real_open = files_mod.open_readonly

    def spy(path: Path):
        opened.append(Path(path))
        return real_open(path)

    monkeypatch.setattr(files_mod, "open_readonly", spy)


def test_cloud_placeholders_recorded_never_downloaded(tmp_path: Path, monkeypatch) -> None:
    gdrive = tmp_path / "GoogleDrive-test@example.com"
    gdrive.mkdir()
    local = gdrive / "local.txt"
    local.write_text("local copy", encoding="utf-8")
    online_only = gdrive / "online-only.pdf"
    with open(online_only, "wb") as handle:
        handle.truncate(8192)  # dataless: size > 0, no allocated blocks

    opened: list[Path] = []
    _spy_opens(monkeypatch, opened)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("gdrive", gdrive, enabled=True)
    reader = CloudReader("gdrive", [gdrive])

    result = scan_source(reader, store, batch_limit=10)
    assert result["status"] == "ok"
    assert result["complete"] is True

    rows = {row["source_id"]: row for row in store.fetch_all("SELECT * FROM items")}
    placeholder = rows["GoogleDrive-test@example.com/online-only.pdf"]
    meta = json.loads(placeholder["meta"])
    assert meta["placeholder"] is True
    assert meta["size"] == 8192
    assert placeholder["text"] is None
    assert placeholder["content_hash"] is None

    materialized = rows["GoogleDrive-test@example.com/local.txt"]
    assert materialized["text"] == "local copy"
    assert materialized["content_hash"]

    # The placeholder was never opened, so no provider download could start.
    assert online_only not in opened
    assert local in opened


def test_secret_files_in_cloud_drives_are_metadata_only_and_never_opened(
    tmp_path: Path, monkeypatch
) -> None:
    onedrive = tmp_path / "OneDrive-Personal"
    onedrive.mkdir()
    (onedrive / "auth.json").write_text('{"token": "fake"}', encoding="utf-8")
    (onedrive / "plan.md").write_text("project plan", encoding="utf-8")
    opened: list[Path] = []
    _spy_opens(monkeypatch, opened)

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("onedrive", onedrive, enabled=True)
    scan_source(CloudReader("onedrive", [onedrive]), store, batch_limit=10)

    rows = {row["source_id"]: row for row in store.fetch_all("SELECT * FROM items")}
    secret = rows["OneDrive-Personal/auth.json"]
    assert json.loads(secret["meta"])["skipped_reason"] == "secret"
    assert secret["text"] is None
    assert secret["content_hash"] is None
    assert rows["OneDrive-Personal/plan.md"]["text"] == "project plan"
    assert onedrive / "auth.json" not in opened
    assert onedrive / "plan.md" in opened


def test_icloud_walks_both_local_copies_under_one_source(tmp_path: Path) -> None:
    mobile = tmp_path / "com~apple~CloudDocs"
    storage_copy = tmp_path / "iCloudDrive-iCloudDrive"
    mobile.mkdir()
    storage_copy.mkdir()
    (mobile / "Notes").mkdir()
    (mobile / "Notes" / "todo.md").write_text("same note in mobile documents", encoding="utf-8")
    (storage_copy / "Notes").mkdir()
    (storage_copy / "Notes" / "todo.md").write_text("same note in mobile documents", encoding="utf-8")

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("icloud", [mobile, storage_copy], enabled=True)
    result = scan_source(CloudReader("icloud", [mobile, storage_copy]), store, batch_limit=10)
    assert result["complete"] is True

    ids = {row["source_id"] for row in store.fetch_all("SELECT source_id FROM items")}
    assert ids == {
        "com~apple~CloudDocs/Notes/todo.md",
        "iCloudDrive-iCloudDrive/Notes/todo.md",
    }
    # Both copies carry the same content hash, so they link as duplicates.
    hashes = {row["content_hash"] for row in store.fetch_all("SELECT content_hash FROM items")}
    assert len(hashes) == 1


def test_missing_cloud_root_marks_source_unavailable(tmp_path: Path) -> None:
    missing = tmp_path / "GoogleDrive-not-mounted"
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("gdrive", missing, enabled=True)
    result = scan_source(CloudReader("gdrive", [missing]), store, batch_limit=10)
    assert result["status"] == "unavailable"
    assert store.source_status("gdrive")["status"] == "unavailable"
    with pytest.raises(SourceUnavailable):
        CloudReader("gdrive", [missing]).scan({}, limit=10)


def test_cloud_roots_expand_from_home_patterns(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Library" / "CloudStorage" / "GoogleDrive-me@example.com").mkdir(parents=True)
    (tmp_path / "Library" / "CloudStorage" / "OneDrive-Personal").mkdir(parents=True)
    (tmp_path / "Library" / "Mobile Documents" / "com~apple~CloudDocs").mkdir(parents=True)
    (tmp_path / "Library" / "CloudStorage" / "iCloudDrive-iCloudDrive").mkdir(parents=True)

    roots = expand_cloud_roots()
    assert [root.name for root in roots["gdrive"]] == ["GoogleDrive-me@example.com"]
    assert [root.name for root in roots["onedrive"]] == ["OneDrive-Personal"]
    assert {root.name for root in roots["icloud"]} == {
        "com~apple~CloudDocs",
        "iCloudDrive-iCloudDrive",
    }
    # A missing pattern expands to no roots instead of raising.
    assert expand_cloud_roots(tmp_path / "empty-home") == {
        "gdrive": [],
        "onedrive": [],
        "icloud": [],
    }


def test_duplicate_root_names_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        CloudReader("icloud", [tmp_path / "same", tmp_path / "nested" / "same"])


@pytest.mark.parametrize("name", ["nas_personal", "nas_robotics", "gdrive", "icloud", "onedrive"])
def test_scheduled_tree_roundtrip(name, tmp_path):
    from jaeger_memory.intake.readers import CloudReader, NasReader, ScheduledTreeReader

    root = tmp_path / name
    scanner = NasReader(name, root) if name.startswith("nas_") else CloudReader(name, [root])
    reader = ScheduledTreeReader(scanner)
    assert reader.probe() == "unavailable"
    root.mkdir()
    for title in ("one", "two"):
        (root / f"{title}.txt").write_text(f"silica {title}")
    assert reader.probe() == "ok"
    page = reader.read(cursor=reader.init_cursor("live"), limit=1)
    assert len(page.items) == 1 and page.has_more
    second = reader.read(cursor=page.next_cursor, limit=1)
    assert len(second.items) == 1
    assert page.items[0]["source_id"] != second.items[0]["source_id"]
    for item in page.items + second.items:
        assert item["source"] == name and item["lane"] == "live"
        assert item["link"].startswith("file:") and "silica" in item["text"]


def test_explicit_roots_bind_all_six_without_discovery(monkeypatch, tmp_path):
    from jaeger_memory.intake.readers import default_readers

    for name in ("NAS_PERSONAL", "NAS_ROBOTICS", "GDRIVE", "ICLOUD", "ONEDRIVE", "CHAT"):
        monkeypatch.setenv(f"JAEGER_INTAKE_{name}_ROOT", str(tmp_path / name))
    monkeypatch.setenv("JAEGER_INTAKE_CHAT_TOOL", "codex")
    readers = default_readers()
    assert len(readers) == 14
    assert readers["ai_chats"].source == "ai_chats"
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize("location", ["root", "parked", "parent", "absolute"])
def test_scheduled_tree_never_escapes_selected_root(tmp_path, location):
    from jaeger_memory.intake.readers import ScheduledTreeReader

    root, outside = tmp_path / "approved", tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("private fixture")
    if location == "root":
        root.symlink_to(outside, target_is_directory=True)
    else:
        root.mkdir()
        (root / "parked").symlink_to(outside, target_is_directory=True)
    directory = {"parent": "../outside", "absolute": str(outside), "parked": "parked", "root": "."}[location]
    cursor = {"root": 0, "stack": [[directory, None]]}
    batch = ScheduledTreeReader(CloudReader("icloud", [root])).read(cursor=cursor)
    assert batch.status == "needs_permission"
    assert not batch.items and batch.next_cursor == cursor
    assert str(outside) not in batch.note
