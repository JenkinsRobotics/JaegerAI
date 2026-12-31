"""Scheduler: live poll, throttled overnight backfill, restart resume without duplicates, pause."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

from jaeger_memory.intake import IntakeStore, KnowledgeIndex, TriageEngine
from jaeger_memory.intake.actions import ActionSink
from jaeger_memory.intake.index import resolve_link
from jaeger_memory.intake.knowledge import KnowledgeWriter
from jaeger_memory.intake.readers.calendar import CalendarReader
from jaeger_memory.intake.readers.files import FileReader
from jaeger_memory.intake.readers.mail import MailReader
from jaeger_memory.intake.readers.messages import MessagesReader
from jaeger_memory.intake.readers.notes import NotesReader
from jaeger_memory.intake.readers.reminders import RemindersReader
from jaeger_memory.intake.scheduler import IntakeScheduler, SchedulerConfig


class CannedKnowledge:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, *, model: str, prompt: str) -> str:
        self.calls += 1
        return '{"label":"knowledge","confidence":0.6,"knowledge":[]}'


def _scheduler(store, board, wiki, readers, *, model=None, config=None, index=None):
    # Pin triage clock to 2026-12-16T23:00:00Z (30m after fixture mail Date header) so 14-day cutoff never drifts with calendar date.
    return IntakeScheduler(
        store,
        triage=TriageEngine(store, client=model or CannedKnowledge(), clock=lambda: 1_797_462_000.0),
        actions=ActionSink(store, board),
        knowledge=KnowledgeWriter(store, wiki),
        readers=readers,
        index=index,
        config=config or SchedulerConfig(backfill_window=(0, 24)),
    )


def _digests(*paths: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def test_live_poll_ingests_new_note_reminder_and_file_on_the_next_poll(
    fx, store, board, wiki, notes_root, reminders_root, files_root, fake_embedder
) -> None:
    """KI-2 acceptance: a new fixture note, reminder and file appear on the next poll, indexed, sources untouched."""
    fx.build_note_store(notes_root, [{"uuid": "note-base", "title": "Baseline note", "paragraphs": ["nothing new"], "modified": 1_700_000_000}])
    fx.build_reminders_store(reminders_root, [{"uuid": "rem-base", "title": "Baseline reminder", "modified": 1_700_000_000}])
    fx.write_tree(files_root, {"baseline.md": "baseline"}, mtime=1_700_000_000)
    for source in ("notes", "reminders", "documents"):
        store.set_enabled(source, True)
    readers = {
        "notes": NotesReader(notes_root),
        "reminders": RemindersReader(reminders_root),
        "documents": FileReader("documents", files_root),
    }
    index = KnowledgeIndex(store, embedder=fake_embedder)
    sched = _scheduler(store, board, wiki, readers, index=index)

    first = sched.poll_live(now=2_000_000_000)
    assert {r.source: r.added for r in first} == {"notes": 0, "reminders": 0, "documents": 0}, "a fresh live lane baselines instead of replaying history"
    assert store.count_items() == 0

    fx.build_note_store(notes_root, [
        {"uuid": "note-base", "title": "Baseline note", "paragraphs": ["nothing new"], "modified": 1_700_000_000},
        {"uuid": "note-new", "title": "Gimbal note", "paragraphs": ["Jonathan said the gimbal motors ship Monday"], "modified": 1_900_000_000},
    ])
    fx.build_reminders_store(reminders_root, [
        {"uuid": "rem-base", "title": "Baseline reminder", "modified": 1_700_000_000},
        {"uuid": "rem-new", "title": "Order servo brackets", "notes": "check the bolt pattern", "modified": 1_900_000_000},
    ])
    fx.write_tree(files_root, {"brief.md": "Torque check before Friday", "notes/plan.md": "gimbal checklist"}, mtime=1_900_000_000)
    stores = (notes_root / "NoteStore.sqlite", reminders_root / "Data-1.sqlite")
    before = _digests(*stores)

    second = sched.poll_live(now=2_000_000_100)
    assert {r.source: r.added for r in second} == {"notes": 1, "reminders": 1, "documents": 2}, "one note, one reminder, two files (one in a subfolder)"
    assert store.count_items() == 4
    assert sum(r.indexed for r in second) == 4 and all(r.indexed == r.added for r in second), "every committed item is embedded in the same poll"
    assert index.pending_count() == 0 and index.vector_count() >= 4
    hits = index.search("gimbal")
    assert {hit.source for hit in hits} == {"notes", "documents"}
    assert all(resolve_link(hit.link)["exists"] is True for hit in hits if hit.source == "documents"), "file links point at the real file"
    note_hit = next(hit for hit in hits if hit.source == "notes")
    assert note_hit.link == "notes://note/note-new" and store.item_by_source_id("notes", "note-new") is not None
    assert _digests(*stores) == before, "a poll never writes to a source store"


def test_live_poll_ingests_new_fixture_items_on_the_next_poll(fx, store, board, wiki, mail_root, messages_root, calendar_root) -> None:
    fx.build_mail_store(mail_root, [{"rel": "acct/INBOX/1.emlx", "subject": "Baseline", "mtime": 1_700_000_000}])
    fx.build_chat_db(messages_root / "chat.db", [{"rowid": 1, "text": "baseline"}])
    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [{"uid": "ev-1", "summary": "Baseline", "modified": 1_700_000_000}])
    for source in ("mail", "messages", "calendar"):
        store.set_enabled(source, True)
    readers = {
        "mail": MailReader(mail_root / "V10"),
        "messages": MessagesReader(messages_root),
        "calendar": CalendarReader(calendar_root),
    }
    sched = _scheduler(store, board, wiki, readers)
    first = sched.poll_live(now=2_000_000_000)
    assert all(r.added == 0 for r in first), "a fresh live lane baselines instead of replaying history"

    fx.write_mail(
        mail_root / "V10", "acct/INBOX/2.emlx",
        fx.build_emlx(subject="Action needed", sender="ada@example.test", to="owner@example.test",
                      body="Please confirm the parts", date="Wed, 16 Dec 2026 22:30:00 +0000",
                      message_id="<live-1@example.test>"),
        mtime=1_900_000_000,
    )
    fx.build_chat_db(messages_root / "chat.db", [
        {"rowid": 1, "text": "baseline"}, {"rowid": 2, "attributed": "new message"}
    ])
    fx.build_calendar_db(calendar_root / "Calendar.sqlitedb", [
        {"uid": "ev-1", "summary": "Baseline", "modified": 1_700_000_000},
        {"uid": "ev-2", "summary": "New event", "modified": 1_900_000_000},
    ])

    second = sched.poll_live(now=2_000_000_100)
    added = {r.source: r.added for r in second}
    assert added == {"mail": 1, "messages": 1, "calendar": 1}
    assert store.count_items() == 3
    assert {i["source"] for i in store.items_for_source("mail")} == {"mail"}
    assert store.get_source("mail")["status"] == "ok"


def test_actionable_live_item_becomes_one_task_and_one_draft(fx, store, board, wiki, mail_root) -> None:
    class ActionModel:
        def generate(self, *, model: str, prompt: str) -> str:
            return ('{"label":"action","confidence":0.9,"action":{"kind":"reply","summary":"Confirm parts",'
                    '"draft":"Thanks, confirming."},"knowledge":[]}')

    fx.build_mail_store(mail_root, [{"rel": "acct/INBOX/1.emlx", "subject": "Baseline", "mtime": 1_700_000_000}])
    store.set_enabled("mail", True)
    sched = _scheduler(store, board, wiki, {"mail": MailReader(mail_root / "V10")}, model=ActionModel())
    sched.poll_live(now=2_000_000_000)

    fx.write_mail(
        mail_root / "V10", "acct/INBOX/2.emlx",
        fx.build_emlx(subject="Confirm the parts", sender="ada@example.test", to="owner@example.test",
                      body="Please confirm", date="Wed, 16 Dec 2026 22:30:00 +0000",
                      message_id="<act-1@example.test>"),
        mtime=1_900_000_000,
    )
    report = sched.poll_live(now=2_000_000_100)[0]
    assert report.added == 1
    assert len(board.list_items()) == 1, "exactly one task per actionable item"
    assert board.list_items()[0].labels["origin"] == "intake"
    assert len(store.drafts(status="draft")) == 1, "a reply suggestion becomes a draft card"
    assert store.drafts(status="approved") == []


def test_backfill_resumes_after_restart_without_duplicates(fx, store, board, wiki, mail_root) -> None:
    fx.build_mail_store(mail_root, [
        {"rel": f"acct/INBOX/{n}.emlx", "subject": f"Mail {n}", "mtime": 1_700_000_000 + n}
        for n in range(1, 7)
    ])
    store.set_enabled("mail", True)
    readers = {"mail": MailReader(mail_root / "V10")}
    first_run = _scheduler(store, board, wiki, readers, config=SchedulerConfig(backfill_batch=2, backfill_window=(0, 24)))

    # Two throttled batches, then "the Gateway restarts" mid-way.
    first_run.backfill_step(force=True, now=2_000_000_000)
    first_run.backfill_step(force=True, now=2_000_000_100)
    assert store.count_items() == 4
    progress = store.get_backfill_progress("mail")
    assert progress["done"] == 4 and progress["finished"] is False

    restarted = _scheduler(store, board, wiki, readers, config=SchedulerConfig(backfill_batch=2, backfill_window=(0, 24)))
    restarted.backfill_step(force=True, now=2_000_000_200)
    restarted.backfill_step(force=True, now=2_000_000_300)

    items = store.items_for_source("mail")
    assert len(items) == 6, "restart must finish the remaining history"
    assert len({i["source_id"] for i in items}) == 6, "no duplicates after resume"
    assert all(i["lane"] == "backfill" for i in items)
    assert store.get_backfill_progress("mail")["done"] == 6


def test_backfill_only_runs_in_the_overnight_window(fx, store, board, wiki, mail_root) -> None:
    fx.build_mail_store(mail_root, [{"rel": "acct/INBOX/1.emlx", "subject": "One", "mtime": 1_700_000_000}])
    store.set_enabled("mail", True)
    sched = _scheduler(
        store, board, wiki, {"mail": MailReader(mail_root / "V10")},
        config=SchedulerConfig(backfill_window=(1, 6)),
    )
    noon = time.mktime((2026, 12, 17, 12, 0, 0, 0, 0, -1))
    reports = sched.backfill_step(now=noon)
    assert reports[0].status == "skipped"
    assert store.count_items() == 0
    assert store.get_backfill_progress("mail") is None

    night = time.mktime((2026, 12, 17, 3, 0, 0, 0, 0, -1))
    assert sched.in_backfill_window(night) is True
    sched.backfill_step(now=night)
    assert store.count_items() == 1


def test_global_pause_stops_both_lanes(fx, store, board, wiki, mail_root) -> None:
    fx.build_mail_store(mail_root, [{"rel": "acct/INBOX/1.emlx", "subject": "One", "mtime": 1_700_000_000}])
    store.set_enabled("mail", True)
    store.set_pause(True)
    sched = _scheduler(store, board, wiki, {"mail": MailReader(mail_root / "V10")})
    assert sched.poll_live()[0].status == "paused"
    assert sched.backfill_step(force=True)[0].status == "paused"
    assert store.count_items() == 0
    store.set_pause(False)
    sched.backfill_step(force=True)
    assert store.count_items() == 1


def test_disabled_source_is_never_polled(fx, store, board, wiki, mail_root) -> None:
    fx.build_mail_store(mail_root, [{"rel": "acct/INBOX/1.emlx", "subject": "One", "mtime": 1_700_000_000}])
    sched = _scheduler(store, board, wiki, {"mail": MailReader(mail_root / "V10")})
    assert sched.poll_live() == []
    sched.backfill_step(force=True)
    assert store.count_items() == 0, "all sources stay off until the owner turns them on"


def test_unavailable_source_keeps_its_watermark_and_reports_status(fx, store, board, wiki, tmp_path) -> None:
    store.set_enabled("mail", True)
    sched = _scheduler(store, board, wiki, {"mail": MailReader(tmp_path / "missing" / "V10")})
    report = sched.poll_live(now=2_000_000_000)[0]
    assert report.status == "unavailable"
    assert store.get_source("mail")["status"] == "unavailable"
    assert store.get_watermark("mail", "live") is None
