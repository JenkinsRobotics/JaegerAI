"""File reader: stat-only walk, text/PDF/DOCX extraction, metadata-only binaries, secret and placeholder skips, untouched tree."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from jaeger_memory.intake.readers import files as files_module
from jaeger_memory.intake.readers.base import source_snapshot
from jaeger_memory.intake.readers.files import FileReader, is_placeholder, looks_secret

BASELINE_TS = 1_700_000_000.0


def _tree(fx, root: Path, mtime: float = BASELINE_TS) -> None:
    fx.write_tree(root, {
        "notes/brief.md": "# Fixture brief\nThe gimbal motors need a torque check.",
        "data/parts.csv": "part,qty\nmotor,3\n",
        "specs/datasheet.pdf": fx.build_pdf("Servo torque curve 12 kg cm", compress=True),
        "plans/build.docx": fx.build_docx(["Assemble the arm", "Torque the bolts"]),
        "image.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
        "secret/.env": "FAKE_TOKEN=planted-fake-value",
        "keys/id_rsa": "FAKE private key material",
        "notes/credentials.json": "FAKE credential blob",
        ".hidden/notes.txt": "hidden fixture",
    }, mtime=mtime)
    (root / "loop").symlink_to(root / "notes")
    (root / "link.txt").symlink_to(root / "notes" / "brief.md")


def test_backfill_ingests_text_pdf_and_docx(fx, files_root: Path) -> None:
    _tree(fx, files_root)
    reader = FileReader("documents", files_root)
    assert reader.probe() == "ok"
    batch = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=50)
    assert batch.status == "ok"
    by_id = {item["source_id"]: item for item in batch.items}
    assert set(by_id) == {"notes/brief.md", "data/parts.csv", "specs/datasheet.pdf", "plans/build.docx", "image.png"}
    assert "gimbal motors need a torque check" in by_id["notes/brief.md"]["text"]
    assert by_id["notes/brief.md"]["attachments"][0]["kind"] == "text"
    assert "Servo torque curve 12 kg cm" in by_id["specs/datasheet.pdf"]["text"], "Flate PDF stream decoded without a library"
    assert by_id["specs/datasheet.pdf"]["attachments"][0]["kind"] == "pdf"
    assert "Assemble the arm Torque the bolts" in by_id["plans/build.docx"]["text"]
    assert by_id["plans/build.docx"]["attachments"][0]["kind"] == "docx"
    png = by_id["image.png"]
    assert png["text"] == "" and png["attachments"][0]["kind"] == "binary", "binaries are metadata only, never dumped"
    assert png["attachments"][0]["size"] > 0
    assert "FAKE_TOKEN" not in str(batch.items) and "FAKE private" not in str(batch.items)
    assert "skipped" in batch.note and "secret" in batch.note and "symlink" in batch.note


def test_file_links_resolve_to_the_real_fixture_file(fx, files_root: Path) -> None:
    _tree(fx, files_root)
    items = FileReader("documents", files_root).read(cursor=None, lane="backfill", limit=50).items
    for item in items:
        parsed = urlparse(item["link"])
        assert parsed.scheme == "file" and parsed.netloc == ""
        path = Path(unquote(parsed.path))
        assert path.is_file() and path.is_relative_to(files_root)
        assert item["title"] == item["source_id"]


def test_live_lane_picks_up_a_new_file_on_the_next_poll(fx, files_root: Path) -> None:
    _tree(fx, files_root)
    reader = FileReader("documents", files_root)
    baseline = reader.init_cursor("live")
    assert reader.read(cursor=baseline, lane="live").items == [], "live must not replay history"
    fx.write_tree(files_root, {"notes/new-note.md": "Freshly written note about the droid arm"}, mtime=BASELINE_TS + 500)
    live = reader.read(cursor=baseline, lane="live", limit=50)
    assert [i["source_id"] for i in live.items] == ["notes/new-note.md"]
    assert reader.read(cursor=live.next_cursor, lane="live").items == []


def test_a_changed_file_updates_the_same_item_instead_of_duplicating(fx, files_root: Path, store) -> None:
    _tree(fx, files_root)
    reader = FileReader("documents", files_root)
    store.set_enabled("documents", True)
    first = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=50)
    store.commit_items(cursor=first.next_cursor, items=first.items, source="documents", lane="backfill")
    fx.write_tree(files_root, {"notes/brief.md": "# Fixture brief\nRewritten: the gimbal motors are fine."}, mtime=BASELINE_TS + 900)
    changed = reader.read(cursor=first.next_cursor, lane="live", limit=50)
    assert [i["source_id"] for i in changed.items] == ["notes/brief.md"]
    result = store.commit_items(cursor=changed.next_cursor, items=changed.items, source="documents", lane="live")
    assert result.updated == 1 and result.added == 0
    briefs = [i for i in store.items_for_source("documents") if i["source_id"] == "notes/brief.md"]
    assert len(briefs) == 1 and "Rewritten" in briefs[0]["text"]
    assert store.count_items("documents") == 5


def test_secret_files_are_never_opened(fx, files_root: Path, monkeypatch) -> None:
    _tree(fx, files_root)
    opened: list[Path] = []
    real = files_module._read_upto

    def spy(path: Path, limit: int) -> bytes:
        opened.append(Path(path))
        return real(path, limit)

    monkeypatch.setattr(files_module, "_read_upto", spy)
    batch = FileReader("documents", files_root).read(cursor=None, lane="backfill", limit=50)
    assert batch.items
    assert not [p for p in opened if looks_secret(p.name)], "a secret-looking file is skipped before any open"
    assert all(".env" not in str(p) and "id_rsa" not in str(p) and "credentials" not in str(p) for p in opened)
    assert looks_secret(".env") and looks_secret("server.pem") and looks_secret("id_ed25519") and looks_secret("Service-Credentials.json")
    assert not looks_secret("brief.md") and not looks_secret("torque.csv")


def test_cloud_placeholder_is_recorded_and_never_opened(fx, files_root: Path, monkeypatch) -> None:
    _tree(fx, files_root)
    placeholder = files_root / "cloud" / "online-only.txt"
    fx.write_tree(files_root, {"cloud/online-only.txt": "x" * 4096}, mtime=BASELINE_TS)
    real_placeholder = files_module.is_placeholder
    # Simulate the dataless state (content size, no allocated blocks) for that one file.
    monkeypatch.setattr(files_module, "is_placeholder", lambda st: real_placeholder(st) or st.st_size == 4096)
    opened: list[str] = []
    real_read = files_module._read_upto

    def spy(path: Path, limit: int) -> bytes:
        opened.append(str(path))
        return real_read(path, limit)

    monkeypatch.setattr(files_module, "_read_upto", spy)
    batch = FileReader("documents", files_root).read(cursor=None, lane="backfill", limit=50)
    by_id = {item["source_id"]: item for item in batch.items}
    assert by_id["cloud/online-only.txt"]["attachments"][0]["kind"] == "placeholder", by_id["cloud/online-only.txt"]
    assert by_id["cloud/online-only.txt"]["text"] == "" and by_id["cloud/online-only.txt"]["attachments"][0]["size"] == 4096
    assert str(placeholder) not in opened, "a placeholder is never opened (an open could trigger a download)"
    assert opened, "the other files were read normally"


def test_is_placeholder_uses_blocks_and_the_dataless_flag() -> None:
    import stat as statmod

    class _St:
        st_size = 10
        st_blocks = 0
        st_flags = 0

    assert is_placeholder(_St()) is True
    _St.st_blocks = 8
    assert is_placeholder(_St()) is False
    _St.st_flags = files_module.UF_DATALESS
    assert is_placeholder(_St()) is True


def test_oversized_file_is_metadata_only_and_never_read(fx, files_root: Path, monkeypatch) -> None:
    _tree(fx, files_root)
    fx.write_tree(files_root, {"big/huge.txt": "x" * 5000}, mtime=BASELINE_TS)
    opened: list[Path] = []
    real = files_module._read_upto
    monkeypatch.setattr(files_module, "_read_upto", lambda path, limit: (opened.append(Path(path)), real(path, limit))[1])
    batch = FileReader("documents", files_root, max_extract_bytes=1024).read(cursor=None, lane="backfill", limit=50)
    big = {item["source_id"]: item for item in batch.items}["big/huge.txt"]
    assert big["text"] == "" and big["attachments"][0]["kind"] == "large" and big["attachments"][0]["size"] == 5000
    assert files_root / "big" / "huge.txt" not in opened


def test_reader_never_touches_the_tree(fx, files_root: Path) -> None:
    _tree(fx, files_root)
    paths = sorted(p for p in files_root.rglob("*") if p.is_file())
    before = source_snapshot(paths)
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    reader = FileReader("documents", files_root)
    reader.init_cursor("live")
    reader.total_estimate()
    reader.read(cursor=None, lane="backfill", limit=50)
    assert source_snapshot(paths) == before
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths} == hashes
    assert sorted(p.name for p in files_root.iterdir()) == sorted({"notes", "data", "specs", "plans", "image.png", "secret", "keys", ".hidden", "loop", "link.txt"})


def test_missing_folder_is_unavailable(tmp_path: Path) -> None:
    reader = FileReader("desktop", tmp_path / "nope")
    assert reader.probe() == "unavailable"
    assert reader.read(cursor=None, lane="live").status == "unavailable"


def test_bad_source_name_is_refused() -> None:
    import pytest

    with pytest.raises(ValueError):
        FileReader("nas_personal", "/tmp")
