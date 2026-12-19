"""KI-3 acceptance proof, end to end, on synthetic fixture directories.

Exercises the four acceptance criteria in one flow:
1. files from a mounted NAS share are indexed;
2. a simulated unmount marks the source unavailable without errors and a
   remount resumes the walk from the saved cursor;
3. cloud dataless placeholders are recorded but never read or downloaded;
4. identical files on the NAS and a cloud drive are linked by content hash.
"""

from __future__ import annotations

import json
from pathlib import Path

from jaeger_memory.intake.index import IntakeIndex
from jaeger_memory.intake.readers.cloud import CloudReader
from jaeger_memory.intake.readers.nas import NasReader
from jaeger_memory.intake.runner import scan_source
from jaeger_memory.intake.store import IntakeStore

SHARED_BYTES = b"JP01 gimbal assembly notes - torque 0.8 Nm\n"


def _fixture_tree(tmp_path: Path) -> tuple[Path, Path]:
    share = tmp_path / "Personal-Drive"
    gdrive = tmp_path / "GoogleDrive-test@example.com"
    (share / "robotics" / "gimbal").mkdir(parents=True)
    (share / "robotics" / "gimbal" / "assembly.md").write_bytes(SHARED_BYTES)
    (share / "robotics" / "gimbal" / "budget.csv").write_text("part,qty\nmotor,2\n", encoding="utf-8")
    (share / "robotics" / "README.txt").write_text("robotics lab notes", encoding="utf-8")
    gdrive.mkdir()
    (gdrive / "assembly (cloud copy).md").write_bytes(SHARED_BYTES)
    return share, gdrive


def test_ki3_acceptance_flow(tmp_path: Path) -> None:
    share, gdrive = _fixture_tree(tmp_path)
    # An online-only cloud file: size > 0 but no allocated blocks (dataless).
    with open(gdrive / "online-only.pdf", "wb") as handle:
        handle.truncate(2048)

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_source("nas_personal", share, enabled=True)
    store.register_source("gdrive", gdrive, enabled=True)
    nas = NasReader("nas_personal", share)

    # 1. Files indexed, batch by batch, with the cursor advancing between batches.
    first = scan_source(nas, store, batch_limit=2)
    assert first["status"] == "ok" and first["items"] == 2
    cursor = store.get_cursor("nas_personal")
    assert cursor["stack"] != []

    # 2. Simulated unmount: unavailable, no error, watermark kept; remount resumes.
    share.rename(tmp_path / "Personal-Drive.off")
    unavailable = scan_source(nas, store, batch_limit=2)
    assert unavailable["status"] == "unavailable"
    assert "not mounted" in unavailable["error"]
    assert store.source_status("nas_personal")["status"] == "unavailable"
    assert store.get_cursor("nas_personal") == cursor
    (tmp_path / "Personal-Drive.off").rename(share)
    for _ in range(20):
        result = scan_source(nas, store, batch_limit=2)
        assert result["status"] == "ok", result
        if result["complete"]:
            break
    else:
        raise AssertionError("NAS walk never completed after remount")
    assert store.source_status("nas_personal")["status"] == "ok"
    nas_rows = store.fetch_all("SELECT source_id, content_hash FROM items WHERE source='nas_personal'")
    assert {row["source_id"] for row in nas_rows} == {
        "robotics/README.txt",
        "robotics/gimbal/assembly.md",
        "robotics/gimbal/budget.csv",
    }

    # 3. Cloud placeholders recorded, never opened or downloaded.
    cloud = CloudReader("gdrive", [gdrive])
    cloud_result = scan_source(cloud, store, batch_limit=10)
    assert cloud_result["complete"] is True
    rows = {row["source_id"]: row for row in store.fetch_all("SELECT * FROM items")}
    placeholder = rows["GoogleDrive-test@example.com/online-only.pdf"]
    assert json.loads(placeholder["meta"])["placeholder"] is True
    assert placeholder["text"] is None
    assert placeholder["content_hash"] is None

    # 4. The shared NAS/cloud file is linked by content hash.
    nas_copy = rows["robotics/gimbal/assembly.md"]
    cloud_copy = rows["GoogleDrive-test@example.com/assembly (cloud copy).md"]
    assert nas_copy["content_hash"] == cloud_copy["content_hash"]
    duplicates = store.duplicates(nas_copy["item_id"])
    assert [dup["source"] for dup in duplicates] == ["gdrive"]
    assert store.duplicates(cloud_copy["item_id"])[0]["source"] == "nas_personal"

    # Citations point back at the original files on both sources.
    hits = IntakeIndex(store).search("gimbal torque")
    assert {hit["source"] for hit in hits} == {"nas_personal", "gdrive"}
    assert all(hit["link"].startswith("file://") for hit in hits)
