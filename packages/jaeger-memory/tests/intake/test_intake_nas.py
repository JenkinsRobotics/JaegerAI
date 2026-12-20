"""NAS reader: resumable walk, unmount marking, remount resume, read-only access."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jaeger_memory.intake.readers import nas as nas_mod
from jaeger_memory.intake.readers.base import SourceUnavailable
from jaeger_memory.intake.readers.nas import NAS_SOURCES, NasReader
from jaeger_memory.intake.runner import scan_source
from jaeger_memory.intake.store import IntakeStore


def _make_share(root: Path) -> None:
    (root / "docs" / "deep").mkdir(parents=True)
    (root / "docs" / "a.txt").write_text("alpha", encoding="utf-8")
    (root / "docs" / "b.txt").write_text("beta", encoding="utf-8")
    (root / "docs" / "deep" / "c.md").write_text("# gamma", encoding="utf-8")
    (root / "d.txt").write_text("delta", encoding="utf-8")
    (root / ".DS_Store").write_text("finder junk", encoding="utf-8")
    (root / "._d.txt").write_text("appledouble junk", encoding="utf-8")
    (root / "loop").symlink_to(root, target_is_directory=True)
    (root / "link.txt").symlink_to(root / "d.txt")


def _drain(reader: NasReader, store: IntakeStore, *, batch: int = 2) -> list[dict]:
    rounds = []
    for _ in range(50):
        result = scan_source(reader, store, batch_limit=batch)
        assert result["status"] == "ok", result
        rounds.append(result)
        if result["complete"]:
            return rounds
    raise AssertionError("walk never completed")


def test_nas_sources_are_the_two_mounted_shares() -> None:
    assert NAS_SOURCES == {
        "nas_personal": "/Volumes/Personal-Drive",
        "nas_robotics": "/Volumes/Jenkins_Robotics",
    }


def test_indexes_share_files_in_sorted_batches(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    reader = NasReader("nas_personal", share)

    first = scan_source(reader, store, batch_limit=2)
    assert first["status"] == "ok"
    assert first["items"] == 2
    assert first["complete"] is False
    assert store.get_cursor("nas_personal")["stack"]  # mid-pass position saved

    _drain(reader, store)
    rows = store.fetch_all(
        "SELECT source_id, title, link, text, meta FROM items WHERE source = 'nas_personal' ORDER BY source_id"
    )
    assert [row["source_id"] for row in rows] == [
        "d.txt",
        "docs/a.txt",
        "docs/b.txt",
        "docs/deep/c.md",
    ]
    assert all(row["link"].startswith("file://") for row in rows)
    by_id = {row["source_id"]: row for row in rows}
    assert by_id["docs/deep/c.md"]["text"] == "# gamma"
    meta = json.loads(by_id["d.txt"]["meta"])
    assert meta["path"].endswith("d.txt")
    assert meta["placeholder"] is False


def test_junk_and_symlinks_are_skipped_without_loops(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    _drain(NasReader("nas_personal", share), store)
    ids = {row["source_id"] for row in store.fetch_all("SELECT source_id FROM items")}
    assert ".DS_Store" not in ids
    assert "._d.txt" not in ids
    assert "link.txt" not in ids
    assert not any(sid.startswith("loop") for sid in ids)


def test_cursor_resumes_without_duplicates(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    reader = NasReader("nas_personal", share)

    scan_source(reader, store, batch_limit=2)
    cursor = store.get_cursor("nas_personal")
    assert cursor["stack"] != []
    assert store.count_items("nas_personal") == 2

    _drain(reader, store)
    assert store.count_items("nas_personal") == 4
    distinct = store.fetch_all("SELECT COUNT(DISTINCT source_id) AS n FROM items")[0]["n"]
    assert distinct == 4


def test_unmount_marks_unavailable_and_remount_resumes(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    reader = NasReader("nas_personal", share)

    scan_source(reader, store, batch_limit=2)
    cursor = store.get_cursor("nas_personal")

    # Simulate the share being unmounted (the mount point disappears).
    share.rename(tmp_path / "Personal-Drive.off")
    unavailable = scan_source(reader, store, batch_limit=2)
    assert unavailable["status"] == "unavailable"
    status = store.source_status("nas_personal")
    assert status["status"] == "unavailable"
    assert status["last_error"]
    assert store.get_cursor("nas_personal") == cursor  # watermark kept for the remount
    with pytest.raises(SourceUnavailable):
        reader.scan(cursor, limit=2)

    # Remount: the same cursor resumes the walk and the remaining files land exactly once.
    (tmp_path / "Personal-Drive.off").rename(share)
    _drain(reader, store)
    assert store.source_status("nas_personal")["status"] == "ok"
    assert {row["source_id"] for row in store.fetch_all("SELECT source_id FROM items")} == {
        "d.txt",
        "docs/a.txt",
        "docs/b.txt",
        "docs/deep/c.md",
    }
    assert store.count_items("nas_personal") == 4


def test_disabled_source_is_never_read(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share)  # off by default
    result = scan_source(NasReader("nas_personal", share), store, batch_limit=10)
    assert result["status"] == "disabled"
    assert store.count_items() == 0


def test_unmount_mid_walk_marks_unavailable_and_keeps_cursor(tmp_path: Path, monkeypatch) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    reader = NasReader("nas_personal", share)
    first = reader.scan({}, limit=1)
    assert first.complete is False

    # The share disappears while the walk is inside a subdirectory.
    import jaeger_memory.intake.readers.base as base_mod

    def vanished(path):
        raise FileNotFoundError(str(path))

    monkeypatch.setattr(base_mod.os, "scandir", vanished)
    with pytest.raises(SourceUnavailable):
        reader.scan(first.cursor, limit=1)


def _park_cursor_in(share: Path, store: IntakeStore, reader: NasReader, subdir: str) -> dict:
    """Advance one item per batch until the cursor's top frame is ``subdir``."""
    for _ in range(20):
        cursor = store.get_cursor("nas_personal")
        stack = cursor.get("stack") or []
        if stack and stack[0][0] == subdir:
            return cursor
        result = scan_source(reader, store, batch_limit=1)
        assert result["status"] == "ok", result
    raise AssertionError(f"cursor never reached {subdir}: {store.get_cursor('nas_personal')}")


def test_nested_dir_deleted_under_parked_cursor_is_skipped_not_unavailable(tmp_path: Path) -> None:
    """A vanished *nested* directory is an ordinary change on a mounted share.

    The cursor must not park on the deleted directory, the share must stay
    ``ok`` (an unmounted share is the only thing that marks it unavailable)
    and the sibling files after it must still be indexed exactly once.
    Reviewer repro: ``a.txt``, ``docs/b.txt``, ``docs/deep/{c,d}.txt``, ``z.txt``.
    """
    share = tmp_path / "Personal-Drive"
    (share / "docs" / "deep").mkdir(parents=True)
    (share / "a.txt").write_text("alpha", encoding="utf-8")
    (share / "docs" / "b.txt").write_text("beta", encoding="utf-8")
    (share / "docs" / "deep" / "c.txt").write_text("gamma", encoding="utf-8")
    (share / "docs" / "deep" / "d.txt").write_text("delta", encoding="utf-8")
    (share / "y.txt").write_text("upsilon", encoding="utf-8")
    (share / "z.txt").write_text("zeta", encoding="utf-8")
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    reader = NasReader("nas_personal", share)

    parked = _park_cursor_in(share, store, reader, "docs/deep")
    assert parked["stack"][0] == ["docs/deep", "c.txt"]
    assert {row["source_id"] for row in store.fetch_all("SELECT source_id FROM items")} == {
        "a.txt",
        "docs/b.txt",
        "docs/deep/c.txt",
    }

    # The owner deletes the directory the cursor is parked in; the share stays mounted.
    import shutil

    shutil.rmtree(share / "docs" / "deep")

    resumed = scan_source(reader, store, batch_limit=1)
    assert resumed["status"] == "ok", resumed
    assert resumed["items"] == 1  # y.txt: the walk continued past the deleted directory
    assert resumed["complete"] is False
    cursor = store.get_cursor("nas_personal")
    assert cursor["stack"][0] == [".", "y.txt"]  # cursor advanced, not stuck on docs/deep
    assert "docs/deep" not in [frame[0] for frame in cursor["stack"]]
    assert store.source_status("nas_personal")["status"] == "ok"
    assert store.source_status("nas_personal")["last_error"] is None

    _drain(reader, store)
    rows = store.fetch_all("SELECT source_id FROM items ORDER BY source_id")
    assert [row["source_id"] for row in rows] == [
        "a.txt",
        "docs/b.txt",
        "docs/deep/c.txt",  # indexed before its directory was deleted
        "y.txt",
        "z.txt",
    ]
    assert store.count_items("nas_personal") == 5
    assert store.source_status("nas_personal")["status"] == "ok"


def test_unmount_while_parked_in_nested_dir_still_marks_unavailable(tmp_path: Path, monkeypatch) -> None:
    """Root-only rule: an unmounted root is still detected from a nested cursor."""
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    # Two files in deep so a one-item batch parks the cursor inside it.
    (share / "docs" / "deep" / "d.md").write_text("# delta", encoding="utf-8")
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    reader = NasReader("nas_personal", share)
    parked = _park_cursor_in(share, store, reader, "docs/deep")
    assert parked["stack"][0] == ["docs/deep", "c.md"]

    import jaeger_memory.intake.readers.base as base_mod

    def vanished(path):
        raise FileNotFoundError(str(path))

    with monkeypatch.context() as patched:
        patched.setattr(base_mod.os, "scandir", vanished)
        unavailable = scan_source(reader, store, batch_limit=1)
    assert unavailable["status"] == "unavailable"
    assert unavailable["error"] == f"source root disappeared during walk: {share}"
    assert store.source_status("nas_personal")["status"] == "unavailable"
    assert store.get_cursor("nas_personal") == parked  # watermark kept for the remount

    # Remounted: the same cursor resumes and the remaining files land exactly once.
    _drain(reader, store)
    assert store.source_status("nas_personal")["status"] == "ok"
    assert {row["source_id"] for row in store.fetch_all("SELECT source_id FROM items")} == {
        "d.txt",
        "docs/a.txt",
        "docs/b.txt",
        "docs/deep/c.md",
        "docs/deep/d.md",
    }


def test_io_error_marks_unavailable_without_raising(tmp_path: Path) -> None:
    share = tmp_path / "Personal-Drive"
    share.mkdir()
    _make_share(share)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    store.commit_batch("nas_personal", [], {"root": 0, "stack": [["docs", None]]})
    cursor_before = store.get_cursor("nas_personal")

    class ExplodingReader(NasReader):
        def scan(self, cursor=None, *, limit=100):
            raise OSError("disk I/O error")

    result = scan_source(ExplodingReader("nas_personal", share), store, batch_limit=2)
    assert result["status"] == "unavailable"
    assert store.source_status("nas_personal")["status"] == "unavailable"
    assert store.get_cursor("nas_personal") == cursor_before


def test_reader_never_mounts_or_uses_credentials() -> None:
    import ast

    source = Path(nas_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    # No process spawning, no mount tooling, no credential helpers.
    assert not {"subprocess", "pexpect", "shlex"} & imported
    assert not any(name.startswith("jaeger_macos") for name in imported)
    assert not any(name.startswith("keyring") for name in imported)
    assert "os.system" not in source
