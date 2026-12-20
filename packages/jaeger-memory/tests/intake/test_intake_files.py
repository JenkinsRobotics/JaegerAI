"""File extraction: text/hash, binary and oversize handling, secrets, placeholders."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from jaeger_memory.intake.readers import files as files_mod
from jaeger_memory.intake.readers.files import extract_file, is_placeholder, is_secret_name


def _spy_opens(monkeypatch, opened: list[Path]) -> None:
    real_open = files_mod.open_readonly

    def spy(path: Path):
        opened.append(Path(path))
        return real_open(path)

    monkeypatch.setattr(files_mod, "open_readonly", spy)


def test_extracts_text_and_hashes_exact_bytes(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("quarterly report", encoding="utf-8")
    extraction = extract_file(path)
    assert extraction.text == "quarterly report"
    assert extraction.content_hash == hashlib.sha256(b"quarterly report").hexdigest()
    assert extraction.placeholder is False
    assert extraction.skipped_reason is None
    assert extraction.truncated is False


def test_binary_is_metadata_only_but_still_hashed(tmp_path: Path) -> None:
    payload = b"\x00\x01\x02payload"
    path = tmp_path / "image.bin"
    path.write_bytes(payload)
    extraction = extract_file(path)
    assert extraction.text is None
    assert extraction.skipped_reason == "binary"
    assert extraction.content_hash == hashlib.sha256(payload).hexdigest()


def test_unknown_document_suffix_stays_metadata_only(tmp_path: Path) -> None:
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-1.7 not really parsed")
    extraction = extract_file(path)
    assert extraction.text is None
    assert extraction.skipped_reason == "unsupported"
    assert extraction.content_hash == hashlib.sha256(b"%PDF-1.7 not really parsed").hexdigest()


def test_oversize_text_is_truncated_but_fully_hashed(tmp_path: Path) -> None:
    payload = b"x" * 100
    path = tmp_path / "big.txt"
    path.write_bytes(payload)
    extraction = extract_file(path, max_text_bytes=10)
    assert extraction.truncated is True
    assert extraction.text == "x" * 10
    assert extraction.content_hash == hashlib.sha256(payload).hexdigest()
    assert extraction.hash_partial is False


def test_hash_is_partial_and_size_stamped_beyond_hash_cap(tmp_path: Path) -> None:
    payload = b"y" * 100
    path = tmp_path / "huge.bin"
    path.write_bytes(payload)
    extraction = extract_file(path, max_hash_bytes=10)
    assert extraction.hash_partial is True
    assert extraction.content_hash == hashlib.sha256(b"y" * 10 + b"\x00jaeger-partial-hash:size=100").hexdigest()


def test_secret_files_are_never_opened(tmp_path: Path, monkeypatch) -> None:
    opened: list[Path] = []
    _spy_opens(monkeypatch, opened)
    for name in (".env", "id_rsa", "auth.json", "service-credentials.json", "server.pem", "Cookies"):
        path = tmp_path / name
        path.write_text("TOP SECRET", encoding="utf-8")
        extraction = extract_file(path)
        assert extraction.skipped_reason == "secret", name
        assert extraction.text is None
        assert extraction.content_hash is None
    assert is_secret_name(".env.production") is True
    assert is_secret_name("notes.txt") is False
    assert opened == []


def test_dataless_placeholder_is_recorded_without_reading(tmp_path: Path, monkeypatch) -> None:
    opened: list[Path] = []
    _spy_opens(monkeypatch, opened)
    placeholder = tmp_path / "online-only.pdf"
    with open(placeholder, "wb") as handle:
        handle.truncate(4096)  # sparse file: size > 0 with st_blocks == 0, like an APFS dataless file
    assert is_placeholder(os.stat(placeholder)) is True

    extraction = extract_file(placeholder)
    assert extraction.placeholder is True
    assert extraction.skipped_reason == "placeholder"
    assert extraction.size == 4096
    assert extraction.text is None
    assert extraction.content_hash is None
    assert opened == []  # never opened, so no provider download can be triggered


def test_regular_file_is_not_a_placeholder(tmp_path: Path) -> None:
    path = tmp_path / "local.txt"
    path.write_text("local copy", encoding="utf-8")
    assert is_placeholder(os.stat(path)) is False
    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    assert is_placeholder(os.stat(empty)) is False


def test_unreadable_file_is_recorded_not_raised(tmp_path: Path) -> None:
    broken_symlink = tmp_path / "dangling.txt"
    broken_symlink.symlink_to(tmp_path / "does-not-exist.txt")
    extraction = extract_file(broken_symlink)
    # A dangling symlink is never followed: open fails and is reported, not raised.
    assert extraction.skipped_reason in {"unreadable", "secret"}
