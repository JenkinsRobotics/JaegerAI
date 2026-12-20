"""Synthetic intake fixtures.

Every store built here is fake, generated from scratch in ``tmp_path``.  No test in
this package reads real mail, messages, calendar data or files — the data rules
in the KI-1 card forbid that, and the fixtures are deliberately obvious fakes
(``example.test`` addresses, ``Fixture`` names, ``FAKE`` tokens).
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import gzip
import hashlib
import io
import json
import math
import os
import re
import shutil
import sqlite3
import time
import zlib
from contextlib import contextmanager
from html import escape
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from zipfile import ZipFile

import pytest

from jaeger_memory import LocalWikiStore
from jaeger_memory.intake import IntakeStore, ModelUnavailable
from jaeger_orchestration.task_board import TaskBoard

FAKE_SECRET = "sk-FAKEPLANTEDTOKEN1234567890abcdef"


# --------------------------------------------------------------------------- mail
def build_emlx(
    *,
    subject: str,
    sender: str,
    to: str,
    body: str,
    date: str,
    message_id: str,
    cc: str = "",
    in_reply_to: str = "",
) -> bytes:
    msg = email.message_from_string(body, policy=email.policy.default)
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    msg["Date"] = date
    msg["Message-ID"] = message_id
    if cc:
        msg["Cc"] = cc
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    mime = msg.as_bytes()
    head = str(len(mime)).encode()
    plist = b'<?xml version="1.0"?><plist version="1.0"><dict/><plist/>'
    return head + b"\n" + mime + b"\n" + plist


def write_mail(root: Path, rel: str, blob: bytes, *, mtime: float) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return path


def build_mail_store(root: Path, messages: Iterable[dict[str, Any]]) -> Path:
    """``root`` becomes ``<...>/V10``; returns the V10 dir used as ``MailReader(root=...)``."""
    v10 = root / "V10"
    for spec in messages:
        rel = spec["rel"]
        blob = build_emlx(
            subject=spec.get("subject", "Fixture subject"),
            sender=spec.get("from", "Sender Fixture <sender@example.test>"),
            to=spec.get("to", "owner@example.test"),
            body=spec.get("body", "Fixture body."),
            date=spec.get("date", "Wed, 16 Dec 2026 21:00:00 +0000"),
            message_id=spec.get("message_id", f"<{Path(rel).stem}@example.test>"),
            cc=spec.get("cc", ""),
            in_reply_to=spec.get("in_reply_to", ""),
        )
        write_mail(v10, rel, blob, mtime=spec.get("mtime", time.time()))
    return v10


_INDEX_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS messages ("
    " ROWID INTEGER PRIMARY KEY, message_id TEXT, subject TEXT, date_received REAL)"
)
_INDEX_FILES = ("Envelope Index", "Envelope Index-wal", "Envelope Index-shm")


def _write_envelope_rows(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> None:
    conn.execute(_INDEX_SCHEMA)
    for row in rows:
        conn.execute(
            "INSERT INTO messages (message_id, subject, date_received) VALUES (?,?,?)",
            (row.get("message_id"), row.get("subject"), row.get("date_received", 0)),
        )
    conn.commit()


def build_envelope_index(mail_root: Path, rows: Iterable[dict[str, Any]]) -> Path:
    """``<mail_root>/MailData/Envelope Index`` — spec §3 layout: ``MailData`` is a child of the V10 root.

    ``mail_root`` is the directory ``MailReader`` is built with (``<...>/V10``), so the
    fixture tree is exactly the tree the reader walks.
    """
    maildata = mail_root / "MailData"
    maildata.mkdir(parents=True, exist_ok=True)
    path = maildata / "Envelope Index"
    with contextlib.closing(sqlite3.connect(str(path))) as conn:  # closed: no -journal sidecar is left behind
        _write_envelope_rows(conn, rows)
    return path


def build_envelope_index_wal(mail_root: Path, rows: Iterable[dict[str, Any]]) -> Path:
    """Spec §3 layout, but the rows live only in an un-checkpointed ``-wal``.

    That is the state of a live Mail store: the index is a WAL database and the newest
    rows are in ``Envelope Index-wal`` until Mail checkpoints.  The db is written in WAL
    mode and copied with its ``-wal``/``-shm`` while the connection is open; after that
    connection closes (checkpointing into the main file and deleting the sidecars), the
    pre-checkpoint copies are put back — a main file without the rows plus a WAL that has them.
    """
    maildata = mail_root / "MailData"
    maildata.mkdir(parents=True, exist_ok=True)
    path = maildata / "Envelope Index"
    hold = maildata / ".pre-checkpoint"
    hold.mkdir()
    with contextlib.closing(sqlite3.connect(str(path))) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        _write_envelope_rows(conn, rows)
        for name in _INDEX_FILES:
            shutil.copy2(maildata / name, hold / name)
    for name in _INDEX_FILES:
        shutil.move(str(hold / name), str(maildata / name))
    hold.rmdir()
    return path


# --------------------------------------------------------------------------- messages
def attributed_body(text: str) -> bytes:
    """Build a typedstream ``attributedBody`` the real decoder can read."""
    payload = text.encode("utf-8")
    if len(payload) < 128:
        length = bytes([len(payload)])
    elif len(payload) < 65_536:
        length = b"\x81" + len(payload).to_bytes(2, "little")
    else:
        length = b"\x82" + len(payload).to_bytes(4, "little")
    return b"streamtypedtypedstream\x00NSString" + b"+" + length + payload


def build_chat_db(path: Path, rows: Iterable[dict[str, Any]]) -> Path:
    """Fake ``chat.db`` with the columns the reader joins (plus WAL sidecar-free layout)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with sqlite3.connect(str(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, country TEXT, service TEXT);
            CREATE TABLE chat (
                ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT,
                service_name TEXT, display_name TEXT
            );
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
                date INTEGER, date_read INTEGER, handle_id INTEGER, subject TEXT,
                service TEXT, is_from_me INTEGER, is_read INTEGER
            );
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE attachment (
                ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
                total_bytes INTEGER, transfer_state INTEGER
            );
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            """
        )
        for row in rows:
            conn.execute(
                "INSERT INTO handle (id, country, service) VALUES (?,?,?)",
                (row.get("handle", "+15550000001"), "us", row.get("service", "iMessage")),
            )
            handle_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO chat (guid, chat_identifier, service_name, display_name) VALUES (?,?,?,?)",
                (
                    row.get("chat_guid", "chat-fixture-1"),
                    row.get("chat_identifier", "chat-fixture-1"),
                    "iMessage",
                    row.get("chat_name", "Fixture Contact"),
                ),
            )
            chat_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            date_ns = int((row.get("ts", 1_800_000_000) - 978_307_200) * 1e9)
            conn.execute(
                """INSERT INTO message (guid, text, attributedBody, date, handle_id, subject, is_from_me)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    row.get("guid", f"guid-{row.get('rowid', 1)}"),
                    row.get("text", None),
                    attributed_body(row["attributed"]) if row.get("attributed") else None,
                    date_ns,
                    handle_id,
                    row.get("subject", ""),
                    row.get("is_from_me", 0),
                ),
            )
            rowid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (?,?)", (chat_id, rowid))
            if row.get("attachment"):
                conn.execute(
                    "INSERT INTO attachment (guid, filename, mime_type, total_bytes, transfer_state) VALUES (?,?,?,?,0)",
                    ("att-guid", row["attachment"], "image/png", 1234),
                )
                att_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.execute(
                    "INSERT INTO message_attachment_join (message_id, attachment_id) VALUES (?,?)",
                    (rowid, att_id),
                )
        conn.commit()
    return path


# --------------------------------------------------------------------------- calendar
def build_calendar_db(path: Path, events: Iterable[dict[str, Any]]) -> Path:
    """Fake ``Calendar.sqlitedb`` in Core Data style (``ZCI_CALENDARITEM`` + Z-prefixed columns)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with sqlite3.connect(str(path)) as conn:
        conn.executescript(
            """
            CREATE TABLE ZCI_CALENDARITEM (
                Z_PK INTEGER PRIMARY KEY,
                ZUID TEXT, ZSUMMARY TEXT, ZLOCATION TEXT, ZNOTES TEXT,
                ZSTARTDATE REAL, ZENDDATE REAL, ZLASTMODIFIEDDATE REAL
            );
            CREATE TABLE ZNODE (Z_PK INTEGER PRIMARY KEY, ZTYPE INTEGER);
            """
        )
        for event in events:
            conn.execute(
                """INSERT INTO ZCI_CALENDARITEM
                   (ZUID, ZSUMMARY, ZLOCATION, ZNOTES, ZSTARTDATE, ZENDDATE, ZLASTMODIFIEDDATE)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    event.get("uid", f"event-{event.get('pk', 1)}"),
                    event.get("summary", "Fixture event"),
                    event.get("location", ""),
                    event.get("notes", ""),
                    float(event.get("start", 1_800_000_000)) - 978_307_200,
                    float(event.get("end", 1_800_000_000)) - 978_307_200,
                    float(event.get("modified", 1_800_000_000)) - 978_307_200,
                ),
            )
        conn.commit()
    return path


# --------------------------------------------------------------------------- notes
def _varint(number: int) -> bytes:
    out = bytearray()
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def pb_field(field: int, payload: bytes) -> bytes:
    """One protobuf length-delimited field (what the note body format is made of)."""
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def note_body(paragraphs: Iterable[str]) -> bytes:
    """gzip-compressed protobuf in the shape of a note: document → paragraph → text{utf8, attrs}.

    The attribute run is a binary UTF-16 length prefix, like the real store, so a
    reader must pull out the UTF-8 runs and leave the binary ones alone.
    """
    document = b""
    for paragraph in paragraphs:
        utf8 = pb_field(1, paragraph.encode("utf-8"))
        attrs = pb_field(2, b"\x01" + (len(paragraph) * 2).to_bytes(2, "little"))
        document += pb_field(1, pb_field(1, utf8 + attrs))
    return gzip.compress(b"\x10\x02" + pb_field(3, document))


def build_note_store(root: Path, notes: Iterable[dict[str, Any]]) -> Path:
    """Fake ``NoteStore.sqlite`` in Core Data style: note rows plus gzipped protobuf bodies."""
    path = root / "NoteStore.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with contextlib.closing(sqlite3.connect(str(path))) as conn:  # closed: no -journal sidecar
        conn.executescript(
            """
            CREATE TABLE ZICCLOUDSYNCINGOBJECT (
                Z_PK INTEGER PRIMARY KEY, ZTITLE1 TEXT, ZIDENTIFIER TEXT, ZMODIFICATIONDATE REAL,
                ZCREATIONDATE REAL, ZMARKEDFORDELETION INTEGER DEFAULT 0, ZNOTEDATA INTEGER
            );
            CREATE TABLE ZNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZDATA BLOB);
            CREATE TABLE Z_UUID (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER);
            """
        )
        for note in notes:
            modified = float(note.get("modified", 1_700_000_000)) - 978_307_200
            created = float(note.get("created", note.get("modified", 1_700_000_000))) - 978_307_200
            conn.execute("INSERT INTO ZNOTEDATA (ZDATA) VALUES (?)", (note_body(note["paragraphs"]),))
            data_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                """INSERT INTO ZICCLOUDSYNCINGOBJECT
                   (ZTITLE1, ZIDENTIFIER, ZMODIFICATIONDATE, ZCREATIONDATE, ZMARKEDFORDELETION, ZNOTEDATA)
                   VALUES (?,?,?,?,?,?)""",
                (note.get("title", "FAKE fixture note"), note["uuid"], modified, created, int(note.get("deleted", 0)), data_id),
            )
        conn.commit()
    return path


def build_plain_note_store(root: Path, notes: Iterable[dict[str, Any]]) -> Path:
    """A store with plain column names and uncompressed bodies (the schema-tolerant path)."""
    path = root / "NoteStore.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with contextlib.closing(sqlite3.connect(str(path))) as conn:
        conn.execute("CREATE TABLE notes (ROWID INTEGER PRIMARY KEY, title TEXT, body TEXT, modified REAL, uid TEXT)")
        for note in notes:
            conn.execute(
                "INSERT INTO notes (title, body, modified, uid) VALUES (?,?,?,?)",
                (note["title"], note["paragraphs"][0], float(note.get("modified", 1_700_000_000)), note["uuid"]),
            )
        conn.commit()
    return path


# --------------------------------------------------------------------------- reminders
def build_reminders_store(root: Path, reminders: Iterable[dict[str, Any]], *, name: str = "Data-1.sqlite") -> Path:
    """Fake Reminders ``Data-N.sqlite`` in Core Data style (``ZNODE`` rows)."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with contextlib.closing(sqlite3.connect(str(path))) as conn:
        conn.executescript(
            """
            CREATE TABLE ZNODE (
                Z_PK INTEGER PRIMARY KEY, ZTITLE1 TEXT, ZCONTENT TEXT, ZDUEDATE REAL, ZCOMPLETEDDATE REAL,
                ZCREATIONDATE REAL, ZMODIFICATIONDATE REAL, ZIDENTIFIER TEXT, ZTYPE INTEGER DEFAULT 1,
                ZPRIORITY INTEGER DEFAULT 0, ZMARKEDFORDELETION INTEGER DEFAULT 0
            );
            CREATE TABLE ZLIST (Z_PK INTEGER PRIMARY KEY, ZTITLE TEXT);
            """
        )
        for item in reminders:
            epoch = lambda value: (float(value) - 978_307_200) if value else None  # noqa: E731
            conn.execute(
                """INSERT INTO ZNODE (ZTITLE1, ZCONTENT, ZDUEDATE, ZCOMPLETEDDATE, ZCREATIONDATE, ZMODIFICATIONDATE,
                                     ZIDENTIFIER, ZPRIORITY, ZMARKEDFORDELETION)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    item["title"], item.get("notes", ""), epoch(item.get("due")), epoch(item.get("completed")),
                    epoch(item.get("created", item.get("modified", 1_700_000_000))), epoch(item.get("modified", 1_700_000_000)),
                    item["uuid"], int(item.get("priority", 0)), int(item.get("deleted", 0)),
                ),
            )
        conn.commit()
    return path


# --------------------------------------------------------------------------- files
def build_pdf(text: str, *, compress: bool = False) -> bytes:
    """A minimal, valid one-page PDF showing ``text`` (uncompressed or Flate content stream)."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", "replace")
    stream = zlib.compress(content) if compress else content
    filt = b"/Filter /FlateDecode " if compress else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< " + filt + b"/Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def build_docx(paragraphs: Iterable[str]) -> bytes:
    """A minimal DOCX (zip + ``word/document.xml``) whose paragraphs hold the text."""
    runs = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>' for text in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + runs + "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("_rels/.rels", "<Relationships/>")
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def write_tree(root: Path, files: Mapping[str, bytes | str], *, mtime: float | None = None) -> Path:
    """Write ``{relative path: content}`` under ``root`` (optionally stamping one mtime on every file)."""
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        if mtime is not None:
            os.utime(path, (mtime, mtime))
    return root


# --------------------------------------------------------------------------- fakes for the index
class FakeEmbedder:
    """Deterministic stand-in for the local embedding model: hashed bag-of-words vectors, no network."""

    model = "fake-embedding-fixture"

    def __init__(self, *, dims: int = 64, down: bool = False) -> None:
        self.dims = int(dims)
        self.down = bool(down)
        self.calls: list[list[str]] = []

    def vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for token in re.findall(r"[a-z0-9]+", str(text).lower()):
            digest = hashlib.md5(token.encode("utf-8")).hexdigest()
            vec[int(digest[:8], 16) % self.dims] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.down:
            raise ModelUnavailable("simulated local model downtime")
        return [self.vector(text) for text in texts]


# --------------------------------------------------------------------------- fakes for triage
class FakeModel:
    """Scripted local model: returns canned verdicts, records prompts, can simulate downtime."""

    def __init__(self, verdicts: Iterable[dict[str, Any]] | None = None, *, down: bool = False) -> None:
        self.verdicts = list(verdicts or [])
        self.calls: list[dict[str, Any]] = []
        self.down = bool(down)

    def generate(self, *, model: str, prompt: str) -> str:
        self.calls.append({"model": model, "prompt": prompt})
        if self.down:
            raise ConnectionError("simulated local model downtime")
        verdict = self.verdicts.pop(0) if self.verdicts else {"label": "knowledge", "confidence": 0.1, "knowledge": []}
        return json.dumps(verdict)


# --------------------------------------------------------------------------- fixtures
class Fixtures:
    """Namespace of synthetic builders handed to tests as the ``fx`` fixture."""

    FAKE_SECRET = FAKE_SECRET

    build_emlx = staticmethod(build_emlx)
    build_mail_store = staticmethod(build_mail_store)
    build_envelope_index = staticmethod(build_envelope_index)
    build_envelope_index_wal = staticmethod(build_envelope_index_wal)
    build_chat_db = staticmethod(build_chat_db)
    build_calendar_db = staticmethod(build_calendar_db)
    attributed_body = staticmethod(attributed_body)
    write_mail = staticmethod(write_mail)
    build_note_store = staticmethod(build_note_store)
    build_plain_note_store = staticmethod(build_plain_note_store)
    build_reminders_store = staticmethod(build_reminders_store)
    build_pdf = staticmethod(build_pdf)
    build_docx = staticmethod(build_docx)
    write_tree = staticmethod(write_tree)
    note_body = staticmethod(note_body)
    pb_field = staticmethod(pb_field)


@pytest.fixture
def fx() -> Fixtures:
    return Fixtures()


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
def store(state_dir: Path) -> IntakeStore:
    return IntakeStore(state_dir / "intake" / "intake.sqlite3")


@pytest.fixture
def wiki(tmp_path: Path) -> LocalWikiStore:
    return LocalWikiStore(tmp_path / "wiki")


@pytest.fixture
def board(state_dir: Path) -> TaskBoard:
    return TaskBoard(state_dir)


@pytest.fixture
def mail_root(tmp_path: Path) -> Path:
    root = tmp_path / "mail"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def messages_root(tmp_path: Path) -> Path:
    root = tmp_path / "messages"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def calendar_root(tmp_path: Path) -> Path:
    root = tmp_path / "calendar"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def fake_model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def notes_root(tmp_path: Path) -> Path:
    root = tmp_path / "notes"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def reminders_root(tmp_path: Path) -> Path:
    root = tmp_path / "reminders" / "Stores"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def files_root(tmp_path: Path) -> Path:
    root = tmp_path / "documents"
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()
