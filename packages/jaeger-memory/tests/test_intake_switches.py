"""KI-0 source switches: every source is OFF until an explicit owner action.

Synthetic data only: these tests register invented account ids and never read a real
mailbox, message store, calendar or note.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_memory.intake import SOURCE_KINDS, IntakeStore, SourceSwitches, UnknownSource, default_enabled
from jaeger_memory.intake.store import catalog_source_id
from jaeger_memory.intake.switches import assert_known_source


def test_every_source_is_listed_and_disabled_by_default(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    switches = SourceSwitches(store)
    snapshot = switches.snapshot()
    listed = {entry["source_id"] for entry in snapshot}
    assert listed == {catalog_source_id(kind) for kind in SOURCE_KINDS}
    assert snapshot and all(entry["enabled"] is False for entry in snapshot)
    assert all(entry["registered"] is True for entry in snapshot)
    assert switches.enabled_count() == 0
    assert len(SOURCE_KINDS) == 14 and "reminders" in SOURCE_KINDS and "nas_robotics" in SOURCE_KINDS


def test_default_enabled_is_false_for_known_and_unknown_kinds() -> None:
    for kind in (*SOURCE_KINDS, "carrier-pigeon", ""):
        assert default_enabled(kind) is False


def test_registered_accounts_stay_disabled_until_flipped(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    switches = SourceSwitches(store)
    store.register_sources(
        [
            {"source_id": "mail:work", "kind": "mail", "label": "Work"},
            {"source_id": "mail:personal", "kind": "mail", "label": "Personal"},
            {"source_id": "messages:iphone", "kind": "messages", "label": "iPhone"},
        ]
    )
    snapshot = switches.snapshot()
    assert all(entry["enabled"] is False for entry in snapshot)
    assert {e["source_id"] for e in snapshot if e["kind"] == "mail"} == {"mail:all", "mail:work", "mail:personal"}
    assert switches.is_enabled("mail:work") is False
    assert switches.is_enabled("mail:never-registered") is False


def test_switch_flip_persists_across_reopen_and_rejects_unknown(tmp_path: Path) -> None:
    db = tmp_path / "intake.sqlite3"
    store = IntakeStore(db)
    switches = SourceSwitches(store)
    assert switches.enable("mail:all")["enabled"] is True
    assert switches.set_enabled("notes:all", True)["enabled"] is True
    reopened = SourceSwitches(IntakeStore(db))
    assert reopened.is_enabled("mail:all") is True and reopened.is_enabled("notes:all") is True
    assert reopened.enabled_count() == 2
    assert reopened.disable("mail:all")["enabled"] is False
    assert IntakeStore(db).is_enabled("mail:all") is False
    with pytest.raises(UnknownSource):
        switches.enable("mail:ghost")
    with pytest.raises(UnknownSource):
        assert_known_source(store, "calendar:ghost")
    assert_known_source(store, "mail:all")  # registered ids pass


def test_disable_all_turns_every_source_off(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.register_sources([{"source_id": "calendar:home", "kind": "calendar"}])
    switches = SourceSwitches(store)
    switches.enable_many(["mail:all", "calendar:home", "notes:all"])
    assert switches.enabled_count() == 3
    assert len(switches.disable_all()) == 15
    assert switches.enabled_count() == 0
    assert store.status()["sources_enabled"] == []


def test_snapshot_without_catalog_rows_still_reports_off(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3", register_catalog=False)
    assert store.list_sources() == []
    snapshot = SourceSwitches(store).snapshot()
    assert len(snapshot) == 14
    assert all(e["enabled"] is False and e["registered"] is False for e in snapshot)
    assert store.record_source_state  # the store still works; only the rows are absent
    store.ensure_source("mail:all", kind="mail")
    assert SourceSwitches(store).enable("mail:all")["enabled"] is True
