"""KI-4 old Desktop code archives: README/docs text, source-file metadata, and unique features flagged as knowledge."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from jaeger_memory.intake import DesktopCodeReader, IntakeStore
from jaeger_memory.intake.readers import desktop_code
from jaeger_memory.intake.readers.desktop_code import doc_features

from .fixture_stores import CANARY

WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND | getattr(os, "O_EXCL", 0)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _desktop(home: Path) -> None:
    a = home / "Desktop/Jaeger-Old-A"
    _write(a / "README.md", "# Jaeger Old A\n\n## Features\n\n### Servo bus auto-detect\nDetects the droid servo bus automatically.\n\n"
                           "- Quokka camera privacy park\n\n## Installation\n\nRun install.sh\n")
    _write(a / "src/servo.py", '"""Quokka camera privacy park at minus eighty five degrees."""\nimport os\n')
    _write(a / "src/other.py", '"""Servo bus auto detect for the droid line."""\nimport os\n')
    _write(a / "src/legacy.py", "import os\n")
    _write(a / ".env", CANARY)
    b = home / "Desktop/Jaeger-Older-B"
    _write(b / "README.md", "# Older\n\n## Features\n\n### Servo bus auto-detect\nShared baseline feature.\n\n### Minecraft embodiment bridge\nOnly in this archive.\n")
    _write(b / "docs/design.md", "# Design\n\nThe bridge blocks falling damage.\n")
    _write(b / "src/bridge.py", "BRIDGE = 1\n")
    _write(home / "Desktop/Photos/holiday.jpg", "not code")
    _write(home / "Desktop/Notes.txt", "loose file, not an archive")


def _by_kind(store: IntakeStore) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for hit in store.search("", limit=100):
        full = store.item(hit["item_id"])
        kind = json.loads(full["extra_json"] or "{}").get("kind")
        out.setdefault(kind, []).append(full)
    return out


def test_doc_features_reads_subheadings_and_bullets_under_a_features_section() -> None:
    text = "# T\n\n## Overview\nskip\n\n## Features\n\n### One thing\n### Two thing\n- Bullet thing\nmore text\n\n## Install\nnope\n"
    assert [name for name, _ in doc_features(text)] == ["One thing", "Two thing", "Bullet thing"]
    assert doc_features("# No section\n- stray") == []


def test_archives_docs_and_unique_features_are_indexed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _desktop(home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    result = DesktopCodeReader(home).ingest(store)
    assert result["status"] == "ok" and result["stats"]["credential_skipped"] == 1 and result["stats"]["not_a_code_archive"] == 1
    kinds = _by_kind(store)
    assert {a["title"] for a in kinds["archive"]} == {"Jaeger-Old-A", "Jaeger-Older-B"}
    older = next(a for a in kinds["archive"] if a["title"] == "Jaeger-Older-B")
    assert json.loads(older["extra_json"])["code_files"] == 1 and older["text"].startswith("Code archive Jaeger-Older-B")
    assert {d["title"] for d in kinds["doc"]} == {"README.md", "design.md"}
    design = store.search("bridge blocks falling damage")[0]
    assert Path(design["link"]).name == "design.md"
    features = {json.loads(f["extra_json"])["feature_key"]: f for f in kinds["feature"]}
    flagged = {key for key, item in features.items() if item["triage_state"] == "knowledge"}
    assert "minecraft embodiment bridge" in flagged and "quokka camera privacy park" in flagged
    assert "servo bus auto detect" not in flagged and features["servo bus auto detect"]["triage_state"] == "junk"
    assert json.loads(features["servo bus auto detect"]["triage_json"])["rule"] == "shared_feature"
    assert all(item["triage_model"] is None for item in features.values()), "flags are rule-based; no model was called"
    assert not store.search(CANARY.split("-")[2]) and CANARY not in json.dumps([a["text"] for a in kinds["archive"]])
    assert all(row["enabled"] == 0 for row in store.sources()), "intake sources stay off until the owner switches them on"


def test_feature_flags_follow_archive_changes_and_rescans_are_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _desktop(home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    reader = DesktopCodeReader(home)
    first = reader.ingest(store)
    again = reader.ingest(store)
    assert again["added"] == 0 and again["revised"] == 0 and again["unchanged"] == first["items"] == len(store.search("", limit=100))
    assert again["stats"]["unchanged_archives"] == 2
    # A second archive documents the same feature: it stops being unique knowledge and becomes shared baseline.
    _write(home / "Desktop/Jaeger-Older-B/README.md",
           "# Older\n\n## Features\n\n### Servo bus auto-detect\nShared.\n\n### Minecraft embodiment bridge\nOnly here.\n\n- Quokka camera privacy park\n")
    changed = reader.ingest(store)
    assert changed["revised"] >= 1
    park = {row["source_id"]: row for row in _rows(store, store.search("quokka camera privacy park", limit=10))
            if json.loads(row["extra_json"])["kind"] == "feature"}
    assert park["feature:Desktop/Jaeger-Old-A:quokka-camera-privacy-park"]["triage_state"] == "junk", "shared feature must lose its knowledge flag"
    assert park["feature:Desktop/Jaeger-Old-A:quokka-camera-privacy-park-at-minus-eighty-five-degrees"]["triage_state"] == "knowledge"
    assert all(row["triage_state"] == "knowledge" for row in _rows(store, store.search("minecraft embodiment bridge"))
               if json.loads(row["extra_json"])["kind"] == "feature")
    assert store.search("bridge blocks falling damage")[0]["ts"] > 0


def test_docstring_headline_of_a_large_source_file_is_read_from_a_line_aligned_prefix(tmp_path: Path) -> None:
    """A module bigger than the 64 KiB parse window still yields its docstring: the window is cut on a line boundary."""
    home = tmp_path / "home"
    _desktop(home)
    _write(home / "Desktop/Jaeger-Old-A/src/big.py",
           '"""Quokka line aligned prefix docstring headline for big modules."""\n' + "value = 1\n" * 20000)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    result = DesktopCodeReader(home).ingest(store)
    assert result["status"] == "ok" and result["stats"].get("unparsable_source", 0) == 0
    features = {json.loads(f["extra_json"])["feature_key"] for f in _by_kind(store)["feature"]}
    assert "quokka line aligned prefix docstring headline for big modules" in features


def test_sources_are_read_bounded_read_only_and_skipped_files_are_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Docs and sources go through base.read_bytes: O_RDONLY|O_NOFOLLOW opens only, a size cap enforced before the
    open, and an unreadable or oversized file is counted on Stats instead of aborting the archive."""
    home = tmp_path / "home"
    _desktop(home)
    huge = home / "Desktop/Jaeger-Old-A/src/huge.py"
    _write(huge, "# padding\n" + "x = 1\n" * (desktop_code.MAX_SOURCE_BYTES // 6 + 10))
    locked = home / "Desktop/Jaeger-Older-B/docs/design.md"
    locked.chmod(0)
    opened: list[tuple[str, int]] = []
    real_open = os.open

    def spy_os_open(path, flags, *args, **kwargs):
        opened.append((str(path), flags))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_os_open)
    try:
        result = DesktopCodeReader(home).ingest(IntakeStore(tmp_path / "intake.sqlite3"))
    finally:
        locked.chmod(0o644)
    assert result["status"] == "ok"
    assert result["stats"]["files_too_large"] == 1 and result["stats"]["unreadable"] >= 1
    assert str(huge) not in {path for path, _ in opened}, "an oversized source must be rejected on its lstat size, never opened"
    for path, flags in opened:
        if path.startswith(str(home)):
            assert flags & WRITE_FLAGS == 0 and flags & os.O_NOFOLLOW, (path, flags)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    docs = {d["title"] for d in _by_kind(store)["doc"]}
    assert "README.md" in docs and "design.md" not in docs, "the unreadable doc is skipped and counted, the rest indexed"


def _rows(store: IntakeStore, hits: list[dict]) -> list[dict]:
    return [store.item(hit["item_id"]) for hit in hits]
