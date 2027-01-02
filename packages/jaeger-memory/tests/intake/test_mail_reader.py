"""Mail reader: .emlx parsing, Envelope Index fallback, live/backfill cursors, source untouched."""

from __future__ import annotations

import contextlib
import hashlib
import shutil
from pathlib import Path

from jaeger_memory.intake.readers.base import connect_readonly, source_snapshot
from jaeger_memory.intake.readers.mail import MailReader, parse_emlx


def test_parse_emlx_extracts_headers_body_and_thread(fx) -> None:
    blob = fx.build_emlx(
        subject="Droid parts",
        sender="Ada Fixture <ada@example.test>",
        to="owner@example.test",
        body="Please confirm the parts.",
        date="Wed, 16 Dec 2026 21:00:00 +0000",
        message_id="<parts-1@example.test>",
        in_reply_to="<thread-0@example.test>",
    )
    parsed = parse_emlx(blob)
    assert parsed["subject"] == "Droid parts"
    assert parsed["from"].startswith("Ada Fixture")
    assert parsed["message_id"] == "<parts-1@example.test>"
    assert parsed["text"].strip() == "Please confirm the parts."
    assert parsed["ts"] > 1_700_000_000
    assert parsed["in_reply_to"] == "<thread-0@example.test>"


def test_mail_reader_ingests_each_emlx_once(fx, mail_root: Path) -> None:
    fx.build_mail_store(mail_root, [
        {"rel": "acct-a/INBOX/1.emlx", "subject": "First", "mtime": 1_700_000_000},
        {"rel": "acct-a/Sent Messages/2.emlx", "subject": "Second", "mtime": 1_700_000_500},
    ])
    reader = MailReader(mail_root / "V10")
    assert reader.probe() == "ok"
    assert reader.total_estimate() == 2

    backfill = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=10)
    assert len(backfill.items) == 2 and backfill.status == "ok"
    assert backfill.items[0]["source_id"].endswith("1.emlx"), "backfill is oldest first"
    assert backfill.items[0]["link"].startswith("message://")
    assert backfill.items[0]["people"][0]["role"] == "from"

    again = reader.read(cursor=backfill.next_cursor, lane="backfill", limit=10)
    assert again.items == [], "a resumed cursor must not replay committed items"


def test_mail_live_lane_starts_at_now_and_picks_up_new_mail(fx, mail_root: Path) -> None:
    fx.build_mail_store(mail_root, [{"rel": "acct-a/INBOX/1.emlx", "subject": "Old", "mtime": 1_700_000_000}])
    reader = MailReader(mail_root / "V10")
    baseline = reader.init_cursor("live")
    assert reader.read(cursor=baseline, lane="live", limit=10).items == [], (
        "live lane must not replay history — that is the backfill lane's job"
    )

    fx.write_mail(
        mail_root / "V10",
        "acct-a/INBOX/2.emlx",
        fx.build_emlx(
            subject="New arrival",
            sender="bob@example.test",
            to="owner@example.test",
            body="New fixture mail body",
            date="Wed, 16 Dec 2026 22:00:00 +0000",
            message_id="<new-1@example.test>",
        ),
        mtime=1_700_000_900,
    )
    live = reader.read(cursor=baseline, lane="live", limit=10)
    assert len(live.items) == 1
    assert live.items[0]["title"] == "New arrival"
    assert live.next_cursor["count"] == 1


def test_mail_reader_never_writes_to_the_source(fx, mail_root: Path) -> None:
    v10 = fx.build_mail_store(mail_root, [
        {"rel": "acct-a/INBOX/1.emlx", "subject": "One", "mtime": 1_700_000_000},
        # no parseable Date: forces the reader to consult the Envelope Index during this read
        {"rel": "acct-a/INBOX/2.emlx", "subject": "Two", "date": "not a date", "mtime": 1_700_000_100},
    ])
    index_path = fx.build_envelope_index(v10, [
        {"message_id": "<1@example.test>", "subject": "One", "date_received": 1_700_000_000},
        {"message_id": "<2@example.test>", "subject": "Two", "date_received": 1_700_000_100},
    ])
    assert index_path == v10 / "MailData" / "Envelope Index", "fixture must use the spec §3 layout inside V10"
    targets = sorted(v10.rglob("*.emlx")) + [index_path]
    before = source_snapshot(targets)
    before_hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in targets}

    reader = MailReader(v10)
    items = {i["source_id"]: i for i in reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=10).items}
    reader.read(cursor=reader.init_cursor("live"), lane="live", limit=10)
    assert items["acct-a/INBOX/2.emlx"]["ts"] > 0, "the index must have been consulted through its private copy"

    assert source_snapshot(targets) == before, "size/mtime/mode of every source file must be unchanged"
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in targets} == before_hashes
    assert not list(mail_root.rglob("*-shm")) and not list(mail_root.rglob("*-wal"))
    assert not list(mail_root.rglob("*-journal"))


def test_envelope_index_fallback_fills_missing_date(fx, mail_root: Path) -> None:
    v10 = fx.build_mail_store(mail_root, [{"rel": "acct-a/INBOX/1.emlx", "subject": "Subjectless", "date": "not a date"}])
    fx.build_envelope_index(v10, [
        {"message_id": "<1@example.test>", "subject": "From index", "date_received": 1_700_000_000}
    ])
    reader = MailReader(v10)
    item = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5).items[0]
    assert item["ts"] > 0, "index must supply the date the header could not"
    assert item["title"] == "Subjectless"


def test_envelope_index_wal_rows_are_read_through_the_private_copy(fx, mail_root: Path, tmp_path: Path) -> None:
    """A live Mail index is a WAL db: the newest rows sit only in ``Envelope Index-wal`` until a checkpoint."""
    v10 = fx.build_mail_store(mail_root, [{"rel": "acct-a/INBOX/1.emlx", "subject": "Wal only", "date": "not a date"}])
    index_path = fx.build_envelope_index_wal(v10, [
        {"message_id": "<1@example.test>", "subject": "From wal", "date_received": 1_700_000_000}
    ])
    maildata = v10 / "MailData"
    assert (maildata / "Envelope Index-wal").stat().st_size > 0, "fixture must carry an un-checkpointed WAL"

    # Prove the row is not in the main file: a reader that ignored the sidecar would miss it.
    main_only = tmp_path / "main-only"
    main_only.mkdir()
    shutil.copy2(index_path, main_only / "Envelope Index")
    with contextlib.closing(connect_readonly(main_only / "Envelope Index")) as conn:
        has_table = conn.execute("SELECT count(*) FROM sqlite_master WHERE name='messages'").fetchone()[0]
    assert has_table == 0, "fixture setup: the row must exist only in -wal"

    targets = sorted(v10.rglob("*.emlx")) + sorted(maildata.iterdir())
    before = source_snapshot(targets)
    before_hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in targets}

    reader = MailReader(v10)
    item = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5).items[0]
    assert item["ts"] > 0, "the WAL-only row must be found through the private copy (db + -wal + -shm)"

    assert source_snapshot(targets) == before, "db, -wal and -shm of the source must be untouched"
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in targets} == before_hashes
    assert sorted(p.name for p in maildata.iterdir()) == ["Envelope Index", "Envelope Index-shm", "Envelope Index-wal"]


def test_missing_mail_root_is_unavailable_not_a_crash(tmp_path: Path) -> None:
    reader = MailReader(tmp_path / "nope" / "V10")
    assert reader.probe() == "unavailable"
    batch = reader.read(cursor=None, lane="live")
    assert batch.status == "unavailable" and batch.items == []


def test_planted_secret_is_redacted_in_stored_text(fx, mail_root: Path) -> None:
    fx.build_mail_store(mail_root, [
        {"rel": "acct-a/INBOX/1.emlx", "subject": "Creds", "body": f"use this key {fx.FAKE_SECRET} please"}
    ])
    reader = MailReader(mail_root / "V10")
    item = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5).items[0]
    assert fx.FAKE_SECRET not in item["text"], "raw secret must never be stored"
    assert "PLANTEDTOKEN" not in item["text"], "masked form must drop the secret middle"


def test_symlinked_emlx_is_never_followed(fx, mail_root: Path, tmp_path: Path) -> None:
    v10 = fx.build_mail_store(mail_root, [{"rel": "acct-a/INBOX/1.emlx", "subject": "Real"}])
    outside = tmp_path / "outside.emlx"
    outside.write_bytes(
        fx.build_emlx(
            subject="Trap", sender="x@example.test", to="y@example.test", body="x",
            date="Wed, 16 Dec 2026 21:00:00 +0000", message_id="<trap@example.test>",
        )
    )
    (v10 / "acct-a" / "INBOX" / "trap.emlx").symlink_to(outside)
    reader = MailReader(v10)
    assert reader.total_estimate() == 1
    items = reader.read(cursor=reader.init_cursor("backfill"), lane="backfill", limit=5).items
    assert [i["title"] for i in items] == ["Real"]


def test_invalid_encoded_sender_preserves_other_headers_and_body() -> None:
    parsed = parse_emlx(
        b"From: =?utf-8?q?A=0DB?= <a@example.org>\nSubject: Valid\n\nReadable"
    )
    assert "\r" not in parsed["from"]
    assert parsed["subject"] == "Valid"
    assert parsed["text"] == "Readable"
