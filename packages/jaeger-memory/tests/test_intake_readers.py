"""KI-0 reader contract: read-only opens, incremental cursors, permission states.

All sources are synthetic fixtures built in ``tmp_path`` (fake ``.emlx``, fake
``chat.db`` including a live-WAL one, fake notes). No real mail, messages, notes or
calendar data is read.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterator

import pytest

from jaeger_memory.intake import IntakeStore, ReaderState, SourceReader, SourceSwitches
from jaeger_memory.intake.readers import (
    Cursor,
    RawItem,
    ReadOnlyViolation,
    SourceUnavailable,
    assert_readonly_mode,
    connect_readonly,
    file_digest,
    open_readonly,
    snapshot_sqlite_source,
    source_digest,
)

_LOCAL_CONFTEST_SPEC = importlib.util.spec_from_file_location(
    "_jaeger_memory_tests_conftest",
    Path(__file__).with_name("conftest.py"),
)
assert _LOCAL_CONFTEST_SPEC and _LOCAL_CONFTEST_SPEC.loader
_local_conftest = importlib.util.module_from_spec(_LOCAL_CONFTEST_SPEC)
_LOCAL_CONFTEST_SPEC.loader.exec_module(_local_conftest)

build_fake_chat_db = _local_conftest.build_fake_chat_db
build_fake_chat_db_in_wal = _local_conftest.build_fake_chat_db_in_wal
build_fake_mail_dir = _local_conftest.build_fake_mail_dir
read_fake_emlx = _local_conftest.read_fake_emlx
write_fake_emlx = _local_conftest.write_fake_emlx


class FakeMailReader(SourceReader):
    """Minimal mail reader over the fixture ``.emlx`` tree (read-only, cursor by id)."""

    kind = "mail"

    def iter_new(self, cursor: Cursor, *, limit: int) -> Iterator[RawItem]:
        emitted = 0
        for path in self.iter_files(suffix=".emlx"):
            item_id = path.stem
            if cursor.value and item_id <= cursor.value:
                continue
            parsed = read_fake_emlx(path)
            yield RawItem(
                source_id=item_id,
                kind="mail",
                title=parsed["subject"],
                text=parsed["body"],
                ts=float(parsed["date"]),
                people=[{"role": "from", "handle": parsed["sender"]}],
            )
            emitted += 1
            if emitted >= limit:
                return


class FakeMessagesReader(SourceReader):
    """Minimal Messages reader over a fixture ``chat.db``.

    Uses the spec §4.2 path: snapshot DB + ``-wal`` first, then open the copy ``mode=ro``.
    """

    kind = "messages"

    def iter_new(self, cursor: Cursor, *, limit: int) -> Iterator[RawItem]:
        since = int(cursor.value or 0)
        with self.snapshot_sqlite_source() as snapshot:
            conn = snapshot.connect_readonly()
            try:
                rows = conn.execute(
                    "SELECT ROWID, text, date, is_from_me FROM message WHERE ROWID > ? ORDER BY ROWID LIMIT ?",
                    (since, limit),
                ).fetchall()
            finally:
                conn.close()
        for row in rows:
            yield RawItem(
                source_id=f"row-{row['ROWID']}|fake-{row['ROWID']}",
                kind="message",
                text=row["text"] or "",
                ts=float(row["date"] or 0),
                payload={"from_me": bool(row["is_from_me"])},
            )


class RecordingReader(SourceReader):
    """Reader that records whether its source was ever opened."""

    kind = "recording"

    def __init__(self, source_id: str, root: Path) -> None:
        super().__init__(source_id, root)
        self.opens = 0

    def iter_new(self, cursor: Cursor, *, limit: int) -> Iterator[RawItem]:
        self.opens += 1
        with self.open_readonly(self.root / "probe.txt") as handle:
            body = handle.read().decode()
        yield RawItem(source_id="probe", kind="probe", text=body)


# --------------------------------------------------------------------- read-only opens
@pytest.mark.parametrize("mode", ["rb", "r", "r+b", "wb", "ab", "x", "w+", "wb+"])
def test_write_modes_are_rejected_before_any_source_is_touched(mode: str) -> None:
    if set(mode) & set("wax+"):
        with pytest.raises(ReadOnlyViolation):
            assert_readonly_mode(mode)
    else:
        assert assert_readonly_mode(mode) == mode
    with pytest.raises(ReadOnlyViolation):
        assert_readonly_mode("")
    with pytest.raises(ReadOnlyViolation):
        assert_readonly_mode(3)  # type: ignore[arg-type]


def test_readonly_handle_cannot_write_or_truncate(tmp_path: Path) -> None:
    source = write_fake_emlx(
        tmp_path / "mail" / "0001.emlx", subject="s", sender="a@fake.invalid", body="fixture body", date=1.0
    )
    before = file_digest(source)
    with pytest.raises(ReadOnlyViolation):
        open_readonly(source, mode="wb")
    handle = open_readonly(source)
    try:
        with pytest.raises(io.UnsupportedOperation):
            handle.write(b"tamper")
        with pytest.raises(io.UnsupportedOperation):
            handle.truncate(0)
        assert b"fixture body" not in handle.read()  # .emlx payload is base64 inside a plist
    finally:
        handle.close()
    assert file_digest(source) == before, "reading must not modify the source bytes"


def test_sqlite_source_is_read_only_and_creates_no_side_files(tmp_path: Path) -> None:
    db = build_fake_chat_db(
        tmp_path / "chat.db",
        [{"id": "1", "text": "hello", "date": 1_700_000_000}, {"id": "2", "text": "hi", "date": 1_700_000_001}],
    )
    before = file_digest(db)
    conn = connect_readonly(db)
    try:
        rows = conn.execute("SELECT ROWID, text FROM message ORDER BY ROWID").fetchall()
        assert [r["text"] for r in rows] == ["hello", "hi"]
        for statement in (
            "INSERT INTO message(text) VALUES ('nope')",
            "DELETE FROM message",
            "UPDATE message SET text = 'tamper'",
            "CREATE TABLE sneaky(x)",
            "DROP TABLE message",
            "PRAGMA user_version=5",
        ):
            with pytest.raises(sqlite3.OperationalError):
                conn.execute(statement)
    finally:
        conn.close()
    assert file_digest(db) == before
    assert not list(tmp_path.glob("chat.db-*")), "read-only opens must not create -wal/-shm files"
    assert [p.name for p in tmp_path.iterdir()] == ["chat.db"]


def test_live_wal_store_is_read_from_a_private_snapshot_not_the_source(tmp_path: Path) -> None:
    db = tmp_path / "chat.db"
    writer = build_fake_chat_db_in_wal(
        db, [{"id": "1", "text": "only-in-wal", "date": 1_700_000_000}, {"id": "2", "text": "also-wal", "date": 1_700_000_001}]
    )
    try:
        names_before = sorted(p.name for p in tmp_path.iterdir())
        digests_before = {p.name: file_digest(p) for p in tmp_path.iterdir()}
        assert "chat.db-wal" in names_before
        # An immutable open of the source ignores the WAL: it sees the table but no rows.
        # (Opening the live source non-immutable is forbidden by the static guard below.)
        stale = connect_readonly(db)
        try:
            assert stale.execute("SELECT count(*) FROM message").fetchone()[0] == 0
        finally:
            stale.close()

        snapshot = snapshot_sqlite_source(db)
        try:
            assert snapshot.path.parent != tmp_path and snapshot.path.name == "chat.db"
            conn = snapshot.connect_readonly()
            try:
                assert [r["text"] for r in conn.execute("SELECT text FROM message ORDER BY ROWID")] == [
                    "only-in-wal",
                    "also-wal",
                ]
                with pytest.raises(sqlite3.OperationalError):
                    conn.execute("UPDATE message SET text = 'tamper'")
            finally:
                conn.close()
            assert (snapshot.tmpdir / "chat.db-wal").is_file(), "the sidecar was copied, not left behind"
        finally:
            snapshot.cleanup()
        assert not snapshot.tmpdir.exists(), "the private copy is removed afterwards"

        assert sorted(p.name for p in tmp_path.iterdir()) == names_before
        assert {p.name: file_digest(p) for p in tmp_path.iterdir()} == digests_before, "source untouched"
    finally:
        writer.close()
    assert not db.with_name("chat.db-wal").exists(), "closing the writer checkpointed the WAL"
    with snapshot_sqlite_source(db) as snapshot:
        # Writer closed → rows checkpointed into the main file; a fresh snapshot sees them.
        assert snapshot.connect_readonly().execute("SELECT count(*) FROM message").fetchone()[0] == 2
    with sqlite3.connect(db) as check:
        assert check.execute("SELECT count(*) FROM message").fetchone()[0] == 2
    with pytest.raises(SourceUnavailable):
        snapshot_sqlite_source(tmp_path / "absent.sqlite3")


def test_missing_or_unreadable_source_reports_and_records_a_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert FakeMailReader("mail:all", tmp_path / "absent").probe() is ReaderState.UNAVAILABLE
    empty = tmp_path / "empty"
    empty.mkdir()
    assert FakeMailReader("mail:all", empty).probe() is ReaderState.UNAVAILABLE

    locked = tmp_path / "locked"
    locked.mkdir()
    write_fake_emlx(locked / "0001.emlx", subject="s", sender="a@fake.invalid", body="b", date=1.0)
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda *_a, **_k: False)  # TCC / ACL denial
    assert FakeMailReader("mail:all", locked).probe() is ReaderState.NEEDS_PERMISSION
    monkeypatch.setattr(os, "access", real_access)

    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled("mail:all", True)
    monkeypatch.setattr(os, "access", lambda *_a, **_k: False)
    report = FakeMailReader("mail:all", locked).poll(store)
    assert report.state is ReaderState.NEEDS_PERMISSION
    assert report.added == 0 and store.watermark("mail:all") is None
    assert store.counts()["items"] == 0, "a permission denial must never ingest"
    assert store.get_source("mail:all")["status"] == "needs_permission"
    assert "needs_permission" in (store.get_source("mail:all")["last_error"] or "")
    unavailable = FakeMailReader("mail:all", tmp_path / "absent").poll(store)
    assert unavailable.state is ReaderState.UNAVAILABLE
    assert store.get_source("mail:all")["status"] == "unavailable"
    monkeypatch.setattr(os, "access", real_access)
    # A granted permission replays the same window and clears the state to ok.
    assert store.set_permission_state("mail:all", "granted")["permission_state"] == "granted"
    ok = FakeMailReader("mail:all", locked).poll(store)
    assert ok.state is ReaderState.OK and ok.added == 1
    assert store.watermark("mail:all") == "0001"
    assert store.get_source("mail:all")["status"] == "ok"
    with pytest.raises((FileNotFoundError, SourceUnavailable)):
        open_readonly(tmp_path / "absent" / "0001.emlx")


# --------------------------------------------------------------------- incremental polls
def _mail_fixture(tmp_path: Path, messages: list[dict[str, Any]]) -> Path:
    return build_fake_mail_dir(tmp_path / "mail", messages)


def _store_with(tmp_path: Path, source_id: str) -> IntakeStore:
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.set_enabled(source_id, True)
    return store


def test_poll_ingests_new_items_then_only_the_delta(tmp_path: Path) -> None:
    messages = [
        {"id": "msg-0001", "subject": "first", "sender": "a@fake.invalid", "body": "one", "date": 1.0},
        {"id": "msg-0002", "subject": "second", "sender": "b@fake.invalid", "body": "two", "date": 2.0},
        {"id": "msg-0003", "subject": "third", "sender": "c@fake.invalid", "body": "three", "date": 3.0},
    ]
    root = _mail_fixture(tmp_path, messages)
    digest_before = source_digest(root)
    store = _store_with(tmp_path, "mail:all")
    reader = FakeMailReader("mail:all", root)

    first = reader.poll(store)
    assert first.state is ReaderState.OK
    assert (first.added, first.duplicates, first.cursor) == (3, 0, "msg-0003")
    assert store.watermark("mail:all", "live") == "msg-0003"
    assert source_digest(root) == digest_before, "ingesting must not modify source bytes"
    ingested = store.recent_items()
    assert {i["people"][0]["handle"] for i in ingested} == {"a@fake.invalid", "b@fake.invalid", "c@fake.invalid"}
    assert {i["people"][0]["role"] for i in ingested} == {"from"}

    replay = reader.poll(store)
    assert (replay.added, replay.duplicates) == (0, 0), "the cursor filters already-seen items"
    assert store.counts()["items"] == 3

    write_fake_emlx(root / "msg-0004.emlx", subject="fourth", sender="d@fake.invalid", body="four", date=4.0)
    digest_after_write = source_digest(root)
    second = reader.poll(store)
    assert (second.added, second.duplicates, second.cursor) == (1, 0, "msg-0004")
    assert store.counts()["items"] == 4
    assert source_digest(root) == digest_after_write
    assert store.watermark("mail:all", "live") == "msg-0004"
    assert [i["source_id"] for i in store.recent_items(limit=1)] == ["msg-0004"]
    assert store.recent_items(limit=1)[0]["people"][0]["handle"] == "d@fake.invalid"
    assert store.recent_items(limit=1)[0]["lane"] == "live"


def test_backfill_and_live_cursors_are_independent(tmp_path: Path) -> None:
    root = _mail_fixture(
        tmp_path,
        [
            {"id": "msg-0001", "subject": "a", "sender": "a@fake.invalid", "body": "1", "date": 1.0},
            {"id": "msg-0002", "subject": "b", "sender": "b@fake.invalid", "body": "2", "date": 2.0},
        ],
    )
    store = _store_with(tmp_path, "mail:all")
    reader = FakeMailReader("mail:all", root)
    first_backfill = reader.poll(store, cursor_kind="backfill", limit=1)
    assert (first_backfill.added, first_backfill.cursor) == (1, "msg-0001")
    assert store.watermark("mail:all", "backfill") == "msg-0001"
    assert store.watermark("mail:all", "live") is None, "backfill must not move the live cursor"
    assert store.recent_items()[0]["lane"] == "backfill"
    live = reader.poll(store, cursor_kind="live")
    assert (live.added, live.duplicates, live.cursor) == (1, 1, "msg-0002")
    assert store.watermark("mail:all", "backfill") == "msg-0001"
    assert store.counts()["items"] == 2, "one item may feed both cursors, never two rows"
    with pytest.raises(ValueError):
        reader.poll(store, cursor_kind="sideways")


def test_messages_reader_reads_chat_db_readonly(tmp_path: Path) -> None:
    db = build_fake_chat_db(
        tmp_path / "chat.db",
        [
            {"id": "1", "text": "hello", "date": 1_700_000_000, "from_me": False},
            {"id": "2", "text": "hi there", "date": 1_700_000_005, "from_me": True},
        ],
    )
    before = file_digest(db)
    store = _store_with(tmp_path, "messages:all")
    reader = FakeMessagesReader("messages:all", db)
    report = reader.poll(store)
    assert report.state is ReaderState.OK and report.added == 2
    assert report.cursor == "row-2|fake-2"
    bodies = {i["source_id"]: i["text"] for i in store.recent_items()}
    assert bodies == {"row-1|fake-1": "hello", "row-2|fake-2": "hi there"}
    assert file_digest(db) == before
    assert not list(tmp_path.glob("chat.db-*"))
    assert reader.poll(store).added == 0


def test_first_poll_of_a_readable_source_with_no_items_is_ok(tmp_path: Path) -> None:
    """An empty-but-present store (schema only, zero rows) is a successful poll, not a failure.

    Nothing is read, so nothing is persisted: the watermark stays unset, the source is
    ``ok`` (never ``unavailable``) and data that arrives later is picked up normally.
    """
    db = build_fake_chat_db(tmp_path / "chat.db", [])
    before = file_digest(db)
    store = _store_with(tmp_path, "messages:all")
    reader = FakeMessagesReader("messages:all", db)
    assert reader.probe() is ReaderState.OK
    for cursor_kind in ("live", "backfill"):
        report = reader.poll(store, cursor_kind=cursor_kind)
        assert report.state is ReaderState.OK, report.reason
        assert (report.added, report.duplicates, report.cursor) == (0, 0, None)
        assert reader.poll(store, cursor_kind=cursor_kind).state is ReaderState.OK, "repeat stays ok"
    assert store.get_source("messages:all")["status"] == "ok"
    assert store.get_source("messages:all")["last_error"] is None
    assert store.watermark("messages:all", "live") is None
    assert store.watermark("messages:all", "backfill") is None
    assert store.counts()["items"] == 0
    assert file_digest(db) == before, "polling an empty store must not touch it"
    assert not list(tmp_path.glob("chat.db-*"))
    # A row that arrives later is read on the next poll, and only then sets the watermark.
    with sqlite3.connect(db) as writer:
        writer.execute("INSERT INTO message(guid, text, date, is_from_me) VALUES ('fake-1', 'late', 1, 1)")
    late = reader.poll(store)
    assert (late.state, late.added, late.cursor) == (ReaderState.OK, 1, "row-1|fake-1")
    assert store.watermark("messages:all", "live") == "row-1|fake-1"
    assert store.counts()["items"] == 1


def test_readable_directory_with_no_items_is_ok_on_first_poll(tmp_path: Path) -> None:
    """A readable directory that yields zero items is an empty success, not ``unavailable``."""
    root = tmp_path / "mail"
    root.mkdir()
    (root / "README.txt").write_text("not a message", encoding="utf-8")
    store = _store_with(tmp_path, "mail:all")
    report = FakeMailReader("mail:all", root).poll(store)
    assert (report.state, report.added, report.cursor) == (ReaderState.OK, 0, None)
    assert store.get_source("mail:all")["status"] == "ok"
    assert store.watermark("mail:all") is None
    assert store.counts()["items"] == 0


def test_messages_reader_sees_rows_that_live_only_in_the_wal(tmp_path: Path) -> None:
    db = tmp_path / "chat.db"
    writer = build_fake_chat_db_in_wal(db, [{"id": "1", "text": "only-in-wal", "date": 1_700_000_000}])
    try:
        store = _store_with(tmp_path, "messages:all")
        report = FakeMessagesReader("messages:all", db).poll(store)
        assert report.state is ReaderState.OK and report.added == 1
        assert store.recent_items()[0]["text"] == "only-in-wal"
        assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("chat.db")) == [
            "chat.db",
            "chat.db-shm",
            "chat.db-wal",
        ]
    finally:
        writer.close()


def test_commit_failure_reports_state_and_keeps_the_cursor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _mail_fixture(
        tmp_path, [{"id": "msg-0001", "subject": "a", "sender": "a@fake.invalid", "body": "1", "date": 1.0}]
    )
    store = _store_with(tmp_path, "mail:all")
    reader = FakeMailReader("mail:all", root)
    assert reader.poll(store).added == 1
    before = store.watermark("mail:all", "live")

    write_fake_emlx(root / "msg-0002.emlx", subject="b", sender="b@fake.invalid", body="2", date=2.0)

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.OperationalError("fixture disk full")

    monkeypatch.setattr(IntakeStore, "commit_items", boom)
    report = FakeMailReader("mail:all", root).poll(store)
    assert report.state is ReaderState.UNAVAILABLE
    assert "commit failed" in (report.reason or "")
    assert store.counts()["items"] == 1, "nothing may be half-written"
    assert store.watermark("mail:all", "live") == before
    assert store.get_source("mail:all")["status"] == "unavailable"
    monkeypatch.undo()
    assert FakeMailReader("mail:all", root).poll(store).added == 1
    assert store.get_source("mail:all")["status"] == "ok"
    assert store.watermark("mail:all", "live") == "msg-0002"


def test_disabled_source_is_never_opened(tmp_path: Path) -> None:
    root = tmp_path / "recording"
    root.mkdir()
    (root / "probe.txt").write_text("fixture", encoding="utf-8")
    store = IntakeStore(tmp_path / "intake.sqlite3")
    store.ensure_source("recording:fixture", kind="recording")
    reader = RecordingReader("recording:fixture", root)
    report = reader.poll(store)
    assert report.state is ReaderState.DISABLED
    assert reader.opens == 0, "a switched-off source must never be opened"
    assert store.counts()["items"] == 0
    assert store.watermark("recording:fixture") is None
    assert store.get_source("recording:fixture")["status"] == "idle"
    SourceSwitches(store).enable("recording:fixture")
    assert reader.poll(store).state is ReaderState.OK
    assert reader.opens == 1
    assert store.watermark("recording:fixture") == "probe"


def test_symlinks_and_special_files_are_never_read(tmp_path: Path) -> None:
    root = tmp_path / "mail"
    root.mkdir()
    write_fake_emlx(root / "0001.emlx", subject="s", sender="a@fake.invalid", body="real fixture", date=1.0)
    outside = tmp_path / "outside.emlx"
    write_fake_emlx(outside, subject="trap", sender="trap@fake.invalid", body="trap", date=9.0)
    (root / "0002.emlx").symlink_to(outside)
    (root / "loop").symlink_to(root)
    os.mkfifo(root / "pipe")
    reader = FakeMailReader("mail:all", root)
    names = [p.name for p in reader.iter_files(suffix=".emlx")]
    assert names == ["0001.emlx"], "symlinks and non-regular files are skipped"
    store = _store_with(tmp_path, "mail:all")
    assert reader.poll(store).added == 1
    assert store.recent_items()[0]["title"] == "s"
    with pytest.raises(SourceUnavailable):
        list(FakeMailReader("mail:all", tmp_path / "gone").iter_files())


# --------------------------------------------------------------------- static guarantees
def _intake_modules() -> list[Path]:
    from jaeger_memory.intake import readers as _readers

    package = Path(_readers.__file__).resolve().parent.parent
    return sorted(package.rglob("*.py"))


def _enclosing_function(tree: ast.AST, node: ast.AST) -> ast.FunctionDef | None:
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            child is node for child in ast.walk(fn)
        ):
            return fn
    return None


def _literal_mode(call: ast.Call) -> str | None:
    """``open``-style call mode: a ``mode=`` keyword, else the positional mode, else ``'r'``."""
    for keyword in call.keywords:
        if keyword.arg == "mode":
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                return keyword.value.value
            return None
    # builtin open(file, mode) → index 1; Path.open(mode) → index 0.
    index = 0 if isinstance(call.func, ast.Attribute) else 1
    if len(call.args) > index and isinstance(call.args[index], ast.Constant) and isinstance(call.args[index].value, str):
        return call.args[index].value
    return "r"


WRITE_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"}


def test_intake_package_has_no_send_path_or_write_open() -> None:
    """Static guard: readers never import a transport, never open a source for writing.

    The only sanctioned write is the private SQLite snapshot copy
    (``_copy_into_snapshot`` inside ``snapshot_sqlite_source``), and it may only write
    into the ``tempfile.mkdtemp`` directory that function creates.
    """
    banned_imports = {"smtplib", "imaplib", "poplib", "nntplib", "telnetlib", "ftplib", "requests", "httpx"}
    problems: list[str] = []
    for module in _intake_modules():
        tree = ast.parse(module.read_text(encoding="utf-8"), filename=str(module))
        connect_fn = next((fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name == "connect_readonly"), None)
        connect_ids = {id(n) for n in ast.walk(connect_fn)} if connect_fn else set()
        copy_fn = next((fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name == "_copy_into_snapshot"), None)
        copy_ids = {id(n) for n in ast.walk(copy_fn)} if copy_fn else set()
        snapshot_fn = next((fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name == "snapshot_sqlite_source"), None)
        snapshot_uses_mkdtemp = snapshot_fn is not None and any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "tempfile"
            and n.func.attr == "mkdtemp"
            for n in ast.walk(snapshot_fn)
        )
        if copy_fn is not None and not snapshot_uses_mkdtemp:
            problems.append(f"{module.name}: snapshot copy exists without a private mkdtemp destination")
        # ``immutable=False`` is only ever legal inside SQLiteSnapshot.connect_readonly (a private copy).
        snapshot_method_ids: set[int] = set()
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SQLiteSnapshot"):
            for method in (n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "connect_readonly"):
                snapshot_method_ids |= {id(n) for n in ast.walk(method)}
        for module_attr in (n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os"):
            if module_attr.attr in WRITE_FLAGS:
                problems.append(f"{module.name} uses os.{module_attr.attr}")
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in banned_imports:
                    problems.append(f"{module.name} imports {name}")

            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_open = (isinstance(func, ast.Name) and func.id == "open") or (
                isinstance(func, ast.Attribute) and func.attr == "open" and isinstance(func.value, ast.Name)
            )
            if is_open:
                mode = _literal_mode(node)
                if mode is None or set(mode) & set("wax+"):
                    if id(node) not in copy_ids:
                        problems.append(f"{module.name} opens with mode={mode!r} outside the snapshot copy")
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "open"
                and isinstance(func.value, ast.Name)
                and func.value.id == "os"
            ):
                flag_names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id.startswith("O_")}
                if flag_names & WRITE_FLAGS:
                    problems.append(f"{module.name} os.open with write flags {sorted(flag_names & WRITE_FLAGS)}")
            is_sqlite_connect = (
                isinstance(func, ast.Attribute)
                and func.attr == "connect"
                and isinstance(func.value, ast.Name)
                and func.value.id == "sqlite3"
            )
            if is_sqlite_connect and module.parent.name == "readers" and id(node) not in connect_ids:
                problems.append(f"{module.name} opens SQLite outside connect_readonly")
            if isinstance(func, ast.Name) and func.id == "_copy_into_snapshot":
                parent = _enclosing_function(tree, node)
                if parent is None or parent.name != "snapshot_sqlite_source":
                    problems.append(f"{module.name} copies into a snapshot outside snapshot_sqlite_source")
            if isinstance(func, ast.Name) and func.id == "connect_readonly" and module.parent.name == "readers":
                immutable = next((kw.value for kw in node.keywords if kw.arg == "immutable"), None)
                if immutable is not None and id(node) not in snapshot_method_ids:
                    problems.append(f"{module.name} overrides immutable outside SQLiteSnapshot")
    assert not problems, problems
    base = next(m for m in _intake_modules() if m.parent.name == "readers" and m.name == "base.py")
    assert "mode=ro" in base.read_text(encoding="utf-8"), "SQLite sources must be opened mode=ro"
    assert not [name for name in dir(SourceReader) if name.startswith("send")]
    for module in _intake_modules():
        assert "subprocess" not in {n.names[0].name for n in ast.walk(ast.parse(module.read_text())) if isinstance(n, ast.Import)}


def test_reader_exports_are_masked_and_cursor_is_opaque() -> None:
    item = RawItem(source_id="x", text="body")
    assert set(item.as_item()) == {
        "source_id",
        "kind",
        "text",
        "title",
        "ts",
        "thread_id",
        "people",
        "attachments",
        "link",
        "payload",
    }
    assert RawItem(source_id="x", people=[{"handle": "a"}]).as_item()["people"] == [{"handle": "a"}]
    with pytest.raises(ValueError):
        Cursor("sideways")
    assert FakeMailReader("mail:all", ".").live_cursor().kind == "live"
    assert FakeMailReader("mail:all", ".").backfill_cursor().kind == "backfill"
    assert FakeMailReader("mail:all", ".").next_cursor(Cursor("live"), []) is None
    with pytest.raises(ValueError):
        FakeMailReader("mailall", ".")
