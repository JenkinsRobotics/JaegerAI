"""Cross-source duplicates: NAS and cloud copies linked by content hash."""

from __future__ import annotations

from pathlib import Path

from jaeger_memory.intake.index import IntakeIndex
from jaeger_memory.intake.readers.cloud import CloudReader
from jaeger_memory.intake.readers.nas import NasReader
from jaeger_memory.intake.runner import scan_source
from jaeger_memory.intake.store import IntakeStore

PAYLOAD = b"quarterly numbers 42\n"


def _setup(tmp_path: Path) -> tuple[IntakeStore, Path, Path]:
    share = tmp_path / "Personal-Drive"
    gdrive = tmp_path / "GoogleDrive-test"
    (share / "shared").mkdir(parents=True)
    gdrive.mkdir()
    (share / "shared" / "report.txt").write_bytes(PAYLOAD)
    (gdrive / "report (copy).txt").write_bytes(PAYLOAD)
    (gdrive / "other.txt").write_bytes(b"something else entirely")

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    store.register_source("gdrive", gdrive, enabled=True)
    scan_source(NasReader("nas_personal", share), store, batch_limit=10)
    scan_source(CloudReader("gdrive", [gdrive]), store, batch_limit=10)
    return store, share, gdrive


def test_duplicates_across_nas_and_cloud_link_by_content_hash(tmp_path: Path) -> None:
    store, _, _ = _setup(tmp_path)
    rows = {row["source_id"]: row for row in store.fetch_all(
        "SELECT item_id, source, source_id, content_hash FROM items"
    )}
    nas_item = rows["shared/report.txt"]
    cloud_item = rows["GoogleDrive-test/report (copy).txt"]
    assert nas_item["source"] == "nas_personal"
    assert cloud_item["source"] == "gdrive"
    assert nas_item["content_hash"] == cloud_item["content_hash"]

    duplicates = store.duplicates(nas_item["item_id"])
    assert [(dup["source"], dup["source_id"]) for dup in duplicates] == [
        ("gdrive", "GoogleDrive-test/report (copy).txt")
    ]
    reverse = store.duplicates(cloud_item["item_id"])
    assert [(dup["source"], dup["source_id"]) for dup in reverse] == [
        ("nas_personal", "shared/report.txt")
    ]


def test_different_content_is_not_linked(tmp_path: Path) -> None:
    store, _, _ = _setup(tmp_path)
    other = store.fetch_all(
        "SELECT item_id FROM items WHERE source_id = 'GoogleDrive-test/other.txt'"
    )[0]["item_id"]
    assert store.duplicates(other) == []


def test_linked_duplicates_keep_their_own_citations(tmp_path: Path) -> None:
    store, share, gdrive = _setup(tmp_path)
    hits = IntakeIndex(store).search("quarterly numbers")
    assert {hit["source"] for hit in hits} == {"nas_personal", "gdrive"}
    links = {hit["link"] for hit in hits}
    assert any(link.endswith("Personal-Drive/shared/report.txt") for link in links)
    assert any("GoogleDrive-test" in link for link in links)
