"""KI-0 intake store: spec §4.1 schema, disabled-by-default sources, watermarks, masking.

Every test builds its own synthetic ledger under ``tmp_path``. No real mail, messages,
notes, calendar or AI chat history is read anywhere in this module.
"""

from __future__ import annotations

import json
import sqlite3
import stat
from pathlib import Path
from typing import Any, Iterator, Mapping

import pytest

from jaeger_memory.intake import (
    CURSOR_KINDS,
    IntakeError,
    IntakeStore,
    SOURCE_KINDS,
    SourceDisabled,
    UnknownSource,
    catalog_source_id,
    default_intake_db_path,
)
from jaeger_memory.intake import MASK, content_hash, sanitize_item
from jaeger_memory.intake.store import SPEC_COLUMNS

SPEC_TABLES = tuple(SPEC_COLUMNS) + ("watermarks",)

# Deliberately fake secrets that match the platform scrubber's patterns.
PLANTED_TOKEN = "sk-fake0123456789abcdefghijklmnop"
PLANTED_TOKEN_MIDDLE = "0123456789abcdefghijklmnop"
PLANTED_PASSWORD = "hunter2supersecret"
PLANTED_SHORT_TOKEN = "ghp_FakeToken12"  # 15 chars (< 18): the scrubber masks it entirely


def _item(source_id: str, text: str = "hello", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "source_id": source_id,
        "kind": "mail",
        "text": text,
        "title": f"subject {source_id}",
        "ts": 1_700_000_000.0,
        "payload": {"folder": "Inbox"},
    }
    item.update(extra)
    return item


def _db_bytes(path: Path) -> bytes:
    """Every byte the store may have written, including the WAL."""
    blob = path.read_bytes() if path.exists() else b""
    wal = path.with_name(path.name + "-wal")
    if wal.exists():
        blob += wal.read_bytes()
    return blob


def _columns(db: Path, table: str) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_store_creates_database_and_every_spec_table_and_column(tmp_path: Path) -> None:
    db = tmp_path / "intake" / "intake.sqlite3"
    store = IntakeStore(db)
    assert db.is_file(), "intake DB must be created on first use"
    assert stat.S_IMODE(db.parent.stat().st_mode) == 0o700
    with sqlite3.connect(db) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        version = conn.execute("SELECT value FROM intake_meta WHERE key='schema_version'").fetchone()[0]
    assert set(SPEC_TABLES) <= tables, tables
    for table, columns in SPEC_COLUMNS.items():
        assert set(columns) <= _columns(db, table), (table, columns - _columns(db, table))
    assert journal.lower() == "wal"
    assert version == "1"
    assert store.db_path == db
    assert store.status()["schema_version"] == 1


def test_default_db_path_is_under_jaeger_home_and_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("JAEGER_INTAKE_DB", raising=False)
    expected = Path.home() / ".jaeger" / "intake" / "intake.sqlite3"
    assert default_intake_db_path() == expected
    override = tmp_path / "elsewhere.sqlite3"
    monkeypatch.setenv("JAEGER_INTAKE_DB", str(override))
    store = IntakeStore()
    assert store.db_path == override
    assert override.is_file()


def test_every_source_is_listed_disabled_on_a_fresh_database(tmp_path: Path) -> None:
    db = tmp_path / "intake.sqlite3"
    store = IntakeStore(db)
    rows = store.list_sources()
    assert {row["source_id"] for row in rows} == {catalog_source_id(kind) for kind in SOURCE_KINDS}
    assert [row["source_id"] for row in rows] == sorted(row["source_id"] for row in rows)
    assert len(rows) == 14
    assert all(row["enabled"] is False for row in rows), "no source may ever start enabled"
    assert all(row["status"] == "idle" and row["permission_state"] == "unknown" for row in rows)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM sources WHERE enabled = 0").fetchone()[0] == 14
        assert conn.execute("SELECT count(*) FROM sources WHERE enabled <> 0").fetchone()[0] == 0
    # Re-opening the ledger must not reset or flip an owner's decision.
    assert store.set_enabled("mail:all", True)["enabled"] is True
    reopened = IntakeStore(db)
    assert reopened.is_enabled("mail:all") is True
    assert [s["source_id"] for s in reopened.list_sources() if s["enabled"]] == ["mail:all"]
    assert reopened.set_enabled("mail:all", False)["enabled"] is False


def test_account_sources_register_disabled_and_reject_unknown_ids(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    mail = store.ensure_source("mail:work", kind="mail", label="Work Mail")
    chat = store.ensure_source("messages:personal", kind="messages", label="Personal")
    assert mail["enabled"] is False and chat["enabled"] is False
    assert store.get_source("mail:work")["label"] == "Work Mail"
    # Re-registering must not flip the switch or duplicate the row.
    store.set_enabled("mail:work", True)
    assert store.ensure_source("mail:work", kind="mail")["enabled"] is True
    assert len(store.list_sources()) == 14 + 2
    with pytest.raises(ValueError):
        store.ensure_source("notes", kind="notes")  # missing account separator
    with pytest.raises(ValueError):
        store.ensure_source("calendar:work", kind="mail")  # kind/id mismatch
    with pytest.raises(UnknownSource):
        store.set_enabled("mail:ghost", True)  # never auto-create a source
    assert store.is_enabled("mail:ghost") is False


def test_source_state_is_recorded_masked_and_validated(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    row = store.record_source_state("notes:all", "needs_permission", error=f"probe: {PLANTED_TOKEN}")
    assert row["status"] == "needs_permission"
    assert PLANTED_TOKEN not in (row["last_error"] or ""), "reader errors are masked before storage"
    assert "sk-fak...mnop" in (row["last_error"] or ""), "long tokens keep first 6 / last 4 only"
    assert store.record_source_state("notes:all", "ok")["last_error"] is None
    with pytest.raises(ValueError):
        store.record_source_state("notes:all", "disabled")
    with pytest.raises(UnknownSource):
        store.record_source_state("mail:ghost", "ok")
    assert store.set_permission_state("notes:all", "denied")["permission_state"] == "denied"
    with pytest.raises(ValueError):
        store.set_permission_state("notes:all", "maybe")


def test_watermarks_persist_across_reopen_and_track_both_cursors(tmp_path: Path) -> None:
    db = tmp_path / "intake.sqlite3"
    store = IntakeStore(db)
    store.set_enabled("mail:all", True)
    assert store.watermark("mail:all", "live") is None
    store.commit_items("mail:all", "live", "msg-3", [_item("msg-3")])
    store.commit_items("mail:all", "backfill", "msg-1", [_item("msg-1")])
    reopened = IntakeStore(db)
    assert reopened.watermark("mail:all", "live") == "msg-3"
    assert reopened.watermark("mail:all", "backfill") == "msg-1"
    # Advancing the live cursor must not disturb the backfill cursor.
    reopened.commit_items("mail:all", "live", "msg-9", [_item("msg-9")])
    assert reopened.watermark("mail:all", "backfill") == "msg-1"
    with pytest.raises(ValueError):
        reopened.watermark("mail:all", "bogus")
    assert set(CURSOR_KINDS) == {"live", "backfill"}


class _PoisonedItem(Mapping[str, Any]):
    """Simulates a decoder blowing up mid-batch (third field read)."""

    def __init__(self, inner: dict[str, Any]) -> None:
        self._inner = inner
        self._reads = 0

    def __getitem__(self, key: str) -> Any:
        self._reads += 1
        if self._reads > 2:
            raise RuntimeError("fixture decoder exploded mid-batch")
        return self._inner[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._inner)

    def __len__(self) -> int:
        return len(self._inner)


def test_watermark_only_advances_after_a_successful_commit(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled("mail:all", True)
    store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    before = store.watermark("mail:all", "live")
    with pytest.raises(RuntimeError):
        store.commit_items(
            "mail:all",
            "live",
            "msg-2",
            [_item("msg-2"), _PoisonedItem(_item("msg-3"))],
        )
    assert store.watermark("mail:all", "live") == before, "cursor must not move on failure"
    assert store.counts()["items"] == 1, "the rolled-back batch must leave no rows"
    assert [i["source_id"] for i in store.recent_items()] == ["msg-1"]
    # A retry of the same batch succeeds and then advances exactly once.
    result = store.commit_items("mail:all", "live", "msg-2", [_item("msg-2")])
    assert (result.added, result.duplicates, result.cursor) == (1, 0, "msg-2")
    assert store.watermark("mail:all", "live") == "msg-2"


def test_empty_batch_with_an_unset_cursor_succeeds_and_writes_no_watermark(tmp_path: Path) -> None:
    """First poll of an empty-but-readable store: nothing to persist, so the cursor stays unset.

    ``watermarks.cursor`` is NOT NULL; an empty batch must neither store NULL nor fail.
    """
    db = tmp_path / "intake.sqlite3"
    store = IntakeStore(db)
    store.set_enabled("messages:all", True)
    for cursor_kind in CURSOR_KINDS:
        result = store.commit_items("messages:all", cursor_kind, None, [])
        assert (result.added, result.duplicates, result.cursor) == (0, 0, None)
        assert store.watermark("messages:all", cursor_kind) is None
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM watermarks").fetchone()[0] == 0, "no placeholder row"
    # Once data arrives the same call advances exactly as usual.
    assert store.commit_items("messages:all", "live", "row-7", [_item("row-7")]).added == 1
    assert store.watermark("messages:all", "live") == "row-7"
    # An empty batch whose reader echoed the current cursor keeps it where it was.
    assert store.commit_items("messages:all", "live", "row-7", []).cursor == "row-7"
    assert store.watermark("messages:all", "live") == "row-7"
    assert store.watermark("messages:all", "backfill") is None, "live and backfill stay independent"


def test_items_without_a_cursor_are_rejected_and_rolled_back(tmp_path: Path) -> None:
    """A batch that ingested rows must name its next cursor: never a silent replay loop."""
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled("mail:all", True)
    store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    before = store.watermark("mail:all", "live")
    for cursor_kind in CURSOR_KINDS:
        for cursor in (None, ""):
            with pytest.raises(ValueError, match="cursor"):
                store.commit_items("mail:all", cursor_kind, cursor, [_item("msg-2")])
    assert store.watermark("mail:all", "live") == before
    assert store.watermark("mail:all", "backfill") is None
    assert store.counts()["items"] == 1, "the rejected batch leaves no rows"
    # Even a duplicate-only replay must carry the cursor it replayed to.
    with pytest.raises(ValueError, match="cursor"):
        store.commit_items("mail:all", "live", None, [_item("msg-1")])


def test_planted_fake_token_is_masked_before_storage(tmp_path: Path) -> None:
    db = tmp_path / "intake.sqlite3"
    store = IntakeStore(db)
    store.set_enabled("mail:all", True)
    text = (
        "Forwarding the fixture credential: token "
        f"{PLANTED_TOKEN} and password={PLANTED_PASSWORD} and a short one {PLANTED_SHORT_TOKEN}."
    )
    item = _item(
        "msg-1",
        text=text,
        title=f"Re: {PLANTED_TOKEN}",
        link=f"https://mail.example.invalid/x?token={PLANTED_TOKEN}",
        payload={"mailbox": "Inbox", "note": f"api_key={PLANTED_TOKEN}"},
        people=[{"role": "from", "handle": f"password={PLANTED_PASSWORD}", "display": f"Fake {PLANTED_TOKEN}"}],
        attachments=[{"name": f"{PLANTED_TOKEN}.pdf", "size": 10}],
        thread_id=f"thread-{PLANTED_TOKEN}",
    )
    store.commit_items("mail:all", "live", "msg-1", [item])
    stored = store.recent_items()[0]
    stored_text = json.dumps(stored, default=str)
    for secret in (PLANTED_TOKEN, PLANTED_TOKEN_MIDDLE, PLANTED_PASSWORD, PLANTED_SHORT_TOKEN):
        assert secret not in stored_text, f"{secret!r} leaked into the item row"
        assert secret.encode() not in _db_bytes(db), "raw DB bytes must not hold the planted secret"
    assert MASK in stored_text, "short tokens are replaced by the full mask"
    assert stored["people"][0]["handle"] == "password=hunter...cret"
    assert stored["attachments"][0]["name"].startswith("sk-fak...")
    assert stored["link"].endswith("token=REDACTED")
    # Masking happens before hashing, so the hash is recomputable from masked data only.
    assert stored["content_hash"] == content_hash(stored)
    assert stored["content_hash"] != content_hash({"text": PLANTED_TOKEN})
    assert content_hash({"text": "a  b"}) == content_hash({"text": "a b", "title": "different"})
    assert content_hash({"text": "", "source_id": "a", "title": "same"}) != content_hash({"text": "", "source_id": "b", "title": "same"})
    assert sanitize_item({"text": PLANTED_TOKEN})["text"] != PLANTED_TOKEN
    # A draft card that quotes the secret is masked on the same choke point.
    draft, _ = store.save_draft("mail:all:msg-1:reply", channel="mail", recipient="a@fake.invalid", body=text)
    assert PLANTED_TOKEN not in draft["body"] and PLANTED_PASSWORD not in draft["body"]
    assert PLANTED_TOKEN.encode() not in _db_bytes(db)


def test_content_hash_links_the_same_text_across_sources(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    for sid in ("mail:all", "notes:all"):
        store.set_enabled(sid, True)
    body = "Jonathan said the droid parts ship on Friday.\n\n  Thanks!  "
    store.commit_items("mail:all", "live", "<msg-1@fake.invalid>", [_item("<msg-1@fake.invalid>", text=body)])
    store.commit_items(
        "notes:all",
        "live",
        "note-7",
        [_item("note-7", text="Jonathan said the droid parts ship on Friday.  Thanks!", payload={"folder": "Notes"})],
    )
    hashes = {i["content_hash"] for i in store.recent_items()}
    assert len(hashes) == 1, "whitespace differences must not defeat cross-source dedupe"
    assert store.counts()["items"] == 2, "linking never drops the second source's row"
    store.commit_items("mail:all", "live", "<msg-2@fake.invalid>", [_item("<msg-2@fake.invalid>", text="different")])
    assert len({i["content_hash"] for i in store.recent_items()}) == 2


def test_items_carry_spec_fields_lane_and_pending_triage(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled("messages:all", True)
    item = _item(
        "row-42|fake-guid",
        text="hi",
        kind="message",
        thread_id="chat-1",
        ts=1_700_000_005.0,
        people=[{"role": "to", "handle": "+15550000000", "display": "Fake"}],
        attachments=[{"name": "a.png", "size": 3, "path": "/fake/a.png"}],
        link="imessage:/fake/chat-1",
    )
    store.commit_items("messages:all", "backfill", "42", [item])
    stored = store.recent_items()[0]
    assert stored["source"] == "messages" and stored["source_account"] == "messages:all"
    assert (stored["source_id"], stored["thread_id"], stored["ts"]) == ("row-42|fake-guid", "chat-1", 1_700_000_005.0)
    assert stored["people"] == [{"role": "to", "handle": "+15550000000", "display": "Fake"}]
    assert stored["attachments"] == [{"name": "a.png", "size": 3, "path": "/fake/a.png"}]
    assert stored["link"] == "imessage:/fake/chat-1"
    assert stored["lane"] == "backfill", "the lane is which cursor delivered the row"
    assert stored["triage_state"] == "pending" and stored["triaged_at"] is None and stored["triage_model"] is None
    assert stored["payload"] == {"folder": "Inbox"}
    # Re-delivering the same native id through the live cursor is a duplicate, not a second row.
    replay = store.commit_items("messages:all", "live", "42", [_item("row-42|fake-guid", text="hi")])
    assert (replay.added, replay.duplicates) == (0, 1)
    with pytest.raises(ValueError):
        store.commit_items("messages:all", "live", "x", [{"text": "no native id"}])


def test_commit_dedupes_replayed_items_and_refuses_unknown_or_disabled(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    with pytest.raises(SourceDisabled):
        store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    with pytest.raises(UnknownSource):
        store.commit_items("mail:ghost", "live", "msg-1", [_item("msg-1")])
    store.set_enabled("mail:all", True)
    first = store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    replay = store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    assert (first.added, first.duplicates) == (1, 0)
    assert (replay.added, replay.duplicates) == (0, 1), "replay must not duplicate the item"
    assert store.counts()["items"] == 1
    with pytest.raises(IntakeError):
        store.mark_action("act_missing", "done")


def test_actions_drafts_knowledge_identities_and_backfill_roundtrip(tmp_path: Path) -> None:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled("mail:all", True)
    store.commit_items("mail:all", "live", "msg-1", [_item("msg-1")])
    item_id = store.recent_items()[0]["item_id"]

    action, created = store.propose_action(item_id, "reply", "mail:all:msg-1:task")
    replay, replay_created = store.propose_action(item_id, "reply", "mail:all:msg-1:task")
    assert created is True and replay_created is False and action["action_id"] == replay["action_id"]
    assert action["board_item_id"] is None and action["status"] == "proposed"
    linked = store.attach_board_item(action["action_id"], "board-fixture-1")
    assert linked["board_item_id"] == "board-fixture-1"
    assert store.mark_action(action["action_id"], "done")["status"] == "done"
    with pytest.raises(IntakeError):
        store.attach_board_item("act_missing", "x")

    draft, draft_created = store.save_draft(
        "mail:all:msg-1:reply", item_id=item_id, channel="mail", recipient="fake@example.invalid", body="Thanks!"
    )
    _, draft_replay = store.save_draft(
        "mail:all:msg-1:reply", item_id=item_id, channel="mail", recipient="fake@example.invalid", body="Thanks!"
    )
    assert draft_created is True and draft_replay is False
    assert draft["status"] == "draft" and draft["channel"] == "mail"
    assert store.list_drafts()[0]["draft_id"] == draft["draft_id"]
    assert store.list_drafts(status="approved") == []
    # There is no "sent" state at the SQL level: intake cannot record a send.
    with sqlite3.connect(store.db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE drafts SET status = 'sent' WHERE draft_id = ?", (draft["draft_id"],))
        conn.execute("UPDATE drafts SET status = 'approved' WHERE draft_id = ?", (draft["draft_id"],))
    assert store.list_drafts(status="approved")[0]["draft_id"] == draft["draft_id"]

    write, write_created = store.record_knowledge_write(item_id, "wiki/entities/fake.md", "h" * 64)
    _, write_replay = store.record_knowledge_write(item_id, "wiki/entities/fake.md", "h" * 64)
    assert write_created is True and write_replay is False
    assert write["status"] == "pending" and write["wiki_path"] == "wiki/entities/fake.md"

    email, email_created = store.link_identity("fake@example.invalid", kind="email", display_name="Fake Person")
    phone, phone_created = store.link_identity("+15550000000", kind="phone", person_key=email["person_key"])
    assert email_created is True and phone_created is True
    assert phone["person_key"] == email["person_key"], "two handles of one person share a key"
    assert store.link_identity("fake@example.invalid", kind="email", registry_person_id="registry-fixture-1")[1] is False
    # A registry match is a fact about the person, so it reaches every handle with that key.
    assert store.get_identity("+15550000000", kind="phone")["registry_person_id"] == "registry-fixture-1"
    assert store.get_identity("fake@example.invalid", kind="email")["display_name"] == "Fake Person"
    assert store.get_identity("fake@example.invalid", kind="name") is None
    assert len(store.list_identities()) == 2
    with pytest.raises(ValueError):
        store.link_identity("", kind="email")
    with pytest.raises(ValueError):
        store.link_identity("x", kind="carrier-pigeon")

    progress = store.set_backfill("mail:all", phase="running", cursor="msg-1", done=1, total=3)
    assert (progress["phase"], progress["cursor"], progress["done"], progress["total"]) == (
        "running",
        "msg-1",
        1,
        3,
    )
    resumed = store.set_backfill("mail:all", phase="paused")
    assert (resumed["phase"], resumed["cursor"], resumed["done"]) == ("paused", "msg-1", 1)
    assert store.backfill("mail:unknown")["phase"] == "idle"

    counts = store.counts()
    assert counts["actions"] == 1 and counts["drafts"] == 1 and counts["knowledge_writes"] == 1
    assert counts["identities"] == 2 and counts["backfill_progress"] == 1
    status = store.status()
    assert status["sources_enabled"] == ["mail:all"]
    assert status["items_total"] == 1 and status["items_pending"] == 1
    assert status["watermarks"][0]["cursor_kind"] == "live"
    assert status["sources_total"] == 14
    assert "hello" not in json.dumps(status), "status must not leak item text"
    assert "Inbox" not in json.dumps(status), "status must not leak item payload"
