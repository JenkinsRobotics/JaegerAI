"""Intake store contract: schema, 14 default-off sources, idempotent commits, watermarks."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_memory.intake import (
    SOURCE_CATALOG,
    TRIAGE_KNOWLEDGE,
    TRIAGE_PENDING,
    IntakeStore,
    content_hash,
    stable_item_id,
)


def _item(source: str = "mail", source_id: str = "m1", text: str = "hello", **kw) -> dict:
    return {"source": source, "source_id": source_id, "text": text, "title": kw.pop("title", "t"), **kw}


def test_intake_store_schema_and_default_off_sources(store: IntakeStore) -> None:
    sources = store.list_sources()
    assert len(sources) == 14
    assert all(s["enabled"] is False for s in sources), "every source must be off by default"
    assert {s["source"] for s in sources} == {row["source"] for row in SOURCE_CATALOG}
    assert store.count_items() == 0
    assert store.status()["paused"] is False


def test_source_switch_is_owner_only_and_validated(store: IntakeStore) -> None:
    with pytest.raises(PermissionError):
        store.set_enabled("mail", True, actor="dispatcher")
    with pytest.raises(ValueError):
        store.set_enabled("not_a_source", True)
    assert store.set_enabled("mail", True)["enabled"] is True
    assert store.enabled_sources() == ["mail"]
    assert store.set_enabled("mail", False)["enabled"] is False


def test_pause_is_owner_only(store: IntakeStore) -> None:
    with pytest.raises(PermissionError):
        store.set_pause(True, actor="bot")
    assert store.set_pause(True) is True
    assert store.paused() is True
    store.set_pause(False)
    assert store.paused() is False


def test_commit_items_requires_cursor_when_items_present(store: IntakeStore) -> None:
    with pytest.raises(ValueError):
        store.commit_items(items=[_item()])
    # Empty batch with no cursor is a successful, no-op poll (first live poll).
    result = store.commit_items(cursor=None, items=[])
    assert (result.added, result.updated, result.cursor) == (0, 0, None)
    assert store.list_sources() and all(s["enabled"] is False for s in store.list_sources())


def test_commit_is_idempotent_on_source_id(store: IntakeStore) -> None:
    first = store.commit_items(cursor={"after": 1}, items=[_item(text="one")])
    assert first.added == 1 and first.updated == 0
    second = store.commit_items(cursor={"after": 2}, items=[_item(text="one"), _item(source_id="m2", text="two")])
    assert (second.added, second.updated) == (1, 1)
    assert store.count_items() == 2
    assert len({i["item_id"] for i in store.items_for_source("mail")}) == 2


def test_item_id_is_stable_and_text_is_normalized(store: IntakeStore) -> None:
    assert stable_item_id("mail", "a") == stable_item_id("mail", "a")
    assert stable_item_id("mail", "a") != stable_item_id("messages", "a")
    store.commit_items(
        cursor={"after": 1},
        items=[_item(text="  spaced   out\ttext\n")],
    )
    item = store.item_by_source_id("mail", "m1")
    assert item is not None and item["text"] == "spaced out text"
    assert item["content_hash"] == content_hash("spaced out text")
    assert item["triage_state"] == TRIAGE_PENDING


def test_search_is_over_redacted_local_items(store: IntakeStore) -> None:
    store.commit_items(
        cursor={"after": 1},
        items=[_item(text="gimbal motor torque curve", title="JP01")],
    )
    hits = store.search("gimbal")
    assert len(hits) == 1 and hits[0]["source"] == "mail"
    assert store.search("   ") == []


def test_triage_state_roundtrip_and_validation(store: IntakeStore) -> None:
    store.commit_items(cursor={"after": 1}, items=[_item()])
    item_id = store.item_by_source_id("mail", "m1")["item_id"]
    store.mark_triage(item_id, TRIAGE_KNOWLEDGE, model="qwen3.5:9b", payload={"confidence": 0.7})
    got = store.item(item_id)
    assert got["triage_state"] == TRIAGE_KNOWLEDGE
    assert got["triage_model"] == "qwen3.5:9b"
    assert got["triage"] == {"confidence": 0.7}
    assert store.pending_items() == []
    with pytest.raises(ValueError):
        store.mark_triage(item_id, "not-a-state")


def test_drafts_are_cards_not_outbox_and_owner_approved(store: IntakeStore) -> None:
    draft_id = store.add_draft("item-1", channel="mail", recipient="a@example.test", body="hi")
    assert store.add_draft("item-1", channel="mail", recipient="a@example.test", body="hi") == draft_id
    rows = store.drafts(item_id="item-1")
    assert len(rows) == 1 and rows[0]["status"] == "draft"
    with pytest.raises(ValueError):
        store.set_draft_status(draft_id, "sent")
    with pytest.raises(PermissionError):
        store.set_draft_status(draft_id, "approved", actor="bot")
    assert store.set_draft_status(draft_id, "discarded") is True
    assert store.drafts()[0]["status"] == "discarded"


def test_backfill_progress_roundtrip(store: IntakeStore) -> None:
    assert store.get_backfill_progress("mail") is None
    store.set_backfill_progress("mail", cursor={"after": "k1"}, done=5, total=10)
    got = store.get_backfill_progress("mail")
    assert got["cursor"] == {"after": "k1"} and got["done"] == 5 and got["finished"] is False
    store.set_backfill_progress("mail", cursor={"after": "k2"}, done=10, total=10, finished=True)
    assert store.get_backfill_progress("mail")["finished"] is True


def test_watermarks_are_per_lane(store: IntakeStore) -> None:
    store.set_watermark("mail", "live", {"after": "x"})
    store.set_watermark("mail", "backfill", {"after": ""})
    assert store.get_watermark("mail", "live") == {"after": "x"}
    assert store.get_watermark("mail", "backfill") == {"after": ""}
    assert store.get_watermark("messages", "live") is None


def test_store_path_defaults_under_state_dir(tmp_path: Path) -> None:
    from jaeger_memory.intake import default_intake_path

    path = default_intake_path(tmp_path)
    assert path == tmp_path / "intake" / "intake.sqlite3"
    fresh = IntakeStore(path)
    assert fresh.path.exists()
