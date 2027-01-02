"""Read-only Apple Mail reader (.emlx files + Envelope Index copy).

Layout read, ``root`` being ``~/Library/Mail/V10`` (spec §3)::

    <root>/<account-uuid>/<Mailbox>/…/<n>.emlx
    <root>/MailData/Envelope Index

``MailData`` is a child of the V10 root, beside the account folders — never an
account itself.  The ``.emlx`` files are the source of truth for headers and body.  The Envelope
Index is read only as a *fallback* for a missing/unparseable ``Date`` or
``Subject`` header, from a private copy — never from the original file, so the
source store keeps its exact bytes and never gains a ``-shm`` sidecar.
"""

from __future__ import annotations

import contextlib
import email
import email.policy
import os
import re
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterator

from .base import (
    Batch,
    SourceUnavailable,
    copy_with_wal,
    make_item,
    probe_path,
    read_bytes_readonly,
)

DEFAULT_ROOT = "~/Library/Mail/V10"
EMLX_SUFFIX = ".emlx"
_HTML_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def default_mail_root() -> Path:
    root = Path(os.environ.get("JAEGER_MAIL_ROOT") or DEFAULT_ROOT).expanduser()
    return root


class EnvelopeIndex:
    """Tolerant read-only view of ``Envelope Index`` (schema varies by Mail version)."""

    def __init__(self, index_path: Path | str) -> None:
        self._path = Path(index_path)
        self._rows: dict[str, dict[str, Any]] = {}

    @property
    def available(self) -> bool:
        return bool(self._rows)

    def load(self) -> int:
        """Populate the message-id → {subject, date} fallback map.  Returns row count."""
        if not self._path.exists():
            return 0
        copy, stack = copy_with_wal(self._path)
        try:
            from .base import connect_readonly

            with contextlib.closing(connect_readonly(copy)) as conn:
                tables = {
                    r[0].lower()
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "messages" not in tables:
                    return 0
                cols = {r[1].lower() for r in conn.execute("PRAGMA table_info('messages')")}
                if not ({"message_id"} & cols):
                    return 0
                subj_col = "subject" if "subject" in cols else ("normalized_subject" if "normalized_subject" in cols else "")
                date_col = next(
                    (c for c in ("date_received", "date_saved", "date_sent") if c in cols), ""
                )
                sel = "message_id" + (f", {subj_col}" if subj_col else "") + (f", {date_col}" if date_col else "")
                rows = 0
                for row in conn.execute(f"SELECT {sel} FROM messages"):
                    mid = str(row[0] or "").strip()
                    if not mid:
                        continue
                    entry: dict[str, Any] = {}
                    if subj_col and row[1]:
                        entry["subject"] = str(row[1])
                    if date_col and row[2]:
                        entry["date"] = _apple_epoch(row[2])
                    self._rows[mid] = entry
                    rows += 1
                return rows
        except Exception:  # noqa: BLE001 - index is an optional enrichment  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0
        finally:
            stack.close()

    def lookup(self, message_id: str) -> dict[str, Any]:
        return self._rows.get(str(message_id or "").strip(), {})


def _apple_epoch(value: Any) -> float | None:
    """Core Data timestamps are seconds since 2001-01-01 UTC; Mail stores seconds."""
    try:
        num = float(value)
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return None
    if num <= 0:
        return None
    return num + 978_307_200.0 if num < 10_000_000_000 else num


def _decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    try:
        return str(make_header(decode_header(str(raw))))
    except Exception:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
        return str(raw)


def _body_text(msg: EmailMessage) -> str:
    plain: list[str] = []
    html: list[str] = []
    for part in msg.walk() if hasattr(msg, "walk") else ():
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            continue
        try:
            payload = part.get_content()
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            continue
        if not isinstance(payload, str):
            continue
        if ctype == "text/plain":
            plain.append(payload)
        elif ctype == "text/html" and not plain:
            html.append(payload)
    if plain:
        return "\n".join(plain)
    if html:
        text = _HTML_TAG.sub(" ", "\n".join(html))
        return _WS.sub(" ", text)
    return ""


def parse_emlx(data: bytes) -> dict[str, Any]:
    """Parse one ``.emlx`` blob: ``<bytecount>\\n<mime bytes>\\n<plist>``."""
    raw = bytes(data or b"")
    mime = raw
    first_nl = raw.find(b"\n")
    if first_nl > 0:
        head = raw[:first_nl].strip()
        if head.isdigit():
            start = first_nl + 1
            try:
                size = int(head)
                if size > 0 and start + size <= len(raw) + 4096:
                    mime = raw[start : start + size]
            except ValueError:
                mime = raw
    try:
        msg = email.message_from_bytes(mime, policy=email.policy.default)
    except Exception:  # noqa: BLE001 - malformed fixture or truncated mail  # health: allow JH003 -- boundary handler returns structured error without crashing caller
        msg = email.message_from_bytes(mime, policy=email.policy.compat32)
    headers: dict[str, str] = {}
    for key in ("subject", "from", "to", "cc", "date", "message-id", "in-reply-to", "references"):
        try:
            headers[key] = _decode_header_value(msg.get(key))
        except (ValueError, IndexError, email.errors.HeaderParseError):
            # Header parsing is lazy. Ignore only the malformed field, preserving the body.
            headers[key] = ""
    ts = 0.0
    if headers["date"]:
        try:
            ts = parsedate_to_datetime(headers["date"]).timestamp()
        except (TypeError, ValueError, IndexError):
            ts = 0.0
    attachments: list[dict[str, Any]] = []
    for part in msg.iter_attachments() if hasattr(msg, "iter_attachments") else ():
        attachments.append(
            {
                "name": str(part.get_filename() or "")[:200],
                "type": part.get_content_type(),
                "size": len(part.get_payload(decode=True) or b""),
            }
        )
    return {
        "subject": headers["subject"],
        "from": headers["from"],
        "to": headers["to"],
        "cc": headers["cc"],
        "date_header": headers["date"],
        "ts": ts,
        "message_id": (headers["message-id"] or "").strip(),
        "in_reply_to": (headers["in-reply-to"] or "").strip(),
        "references": (headers["references"] or "").strip(),
        "text": _body_text(msg),
        "attachments": attachments,
    }


def _address_people(role: str, raw: str) -> list[dict[str, str]]:
    people: list[dict[str, str]] = []
    for display, addr in getaddresses([raw or ""]):
        if not addr and not display:
            continue
        people.append({"role": role, "handle": addr or display, "display": display if display != addr else ""})
        if len(people) >= 16:
            break
    return people


class MailReader:
    """Read-only reader over ``V10`` mailboxes.  One item per ``.emlx`` file."""

    source = "mail"

    def __init__(self, root: Path | str | None = None, *, live_grace_s: float = 0.0) -> None:
        self._root = Path(root).expanduser() if root else default_mail_root()
        self._live_grace_s = float(live_grace_s)
        self._index: EnvelopeIndex | None = None

    # ------------------------------------------------------------------ paths
    @property
    def root(self) -> Path:
        return self._root

    def probe(self) -> str:
        return probe_path(self._root)

    def _accounts(self) -> list[Path]:
        if not self._root.is_dir():
            return []
        out: list[Path] = []
        for entry in sorted(self._root.iterdir()):
            # ``MailData`` (the Envelope Index dir) sits beside the accounts inside V10; it is not an account.
            if not entry.is_dir() or entry.name == "MailData":
                continue
            out.append(entry)
        return out

    def _emlx_files(self) -> list[tuple[str, Path]]:
        """All ``.emlx`` files as ``(sort_key, path)``; key is fixed-width so text order == time order."""
        out: list[tuple[str, Path]] = []
        for account in self._accounts():
            for path in account.rglob(f"*{EMLX_SUFFIX}"):
                try:
                    st = path.stat()
                except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                    continue
                if not path.is_file() or path.is_symlink():
                    continue
                if st.st_size == 0:  # cloud placeholder or empty file: never read
                    continue
                rel = path.relative_to(self._root).as_posix()
                out.append((f"{st.st_mtime_ns:020d}|{rel}", path))
        out.sort(key=lambda kv: kv[0])
        return out

    def _key(self, path: Path) -> str:
        st = path.stat()
        rel = path.relative_to(self._root).as_posix()
        return f"{st.st_mtime_ns:020d}|{rel}"

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        files = self._emlx_files()
        if lane == "live":
            # Live starts at "now": history belongs to the backfill lane.
            newest = files[-1][0] if files else ""
            return {"after": newest, "count": 0}
        return {"after": "", "count": 0}

    def total_estimate(self) -> int:
        return len(self._emlx_files())

    def _load_index(self) -> EnvelopeIndex:
        if self._index is None:
            # Spec §3 / real Mail: the index lives at <V10>/MailData/Envelope Index, inside the mail root.
            self._index = EnvelopeIndex(self._root / "MailData" / "Envelope Index")
            self._index.load()
        return self._index

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        if not self._root.is_dir():
            return Batch(self.source, status="unavailable", note=f"missing mail root {self._root}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None:
            return Batch(self.source, status="error", note="bad mail cursor")
        after = str(cur.get("after") or "")
        files = self._emlx_files()
        pending = [(key, path) for key, path in files if key > after]
        batch = Batch(self.source, status="ok")
        batch.items = [self._item(path) for _key, path in pending[: int(limit)]]
        if batch.items:
            last_key = pending[len(batch.items) - 1][0]
            batch.next_cursor = {"after": last_key, "count": int(cur.get("count") or 0) + len(batch.items)}
            batch.has_more = len(pending) > len(batch.items)
        else:
            batch.next_cursor = cur
        return batch

    # ------------------------------------------------------------------ item building
    def _item(self, path: Path) -> dict[str, Any]:
        rel = path.relative_to(self._root).as_posix()
        parsed = parse_emlx(read_bytes_readonly(path))
        subject = parsed["subject"]
        ts = parsed["ts"]
        if (not subject or not ts) and parsed["message_id"]:
            fallback = self._load_index().lookup(parsed["message_id"])
            subject = subject or str(fallback.get("subject") or "")
            ts = ts or float(fallback.get("date") or 0.0)
        mailbox = rel.split("/")[-2] if rel.count("/") >= 2 else ""
        people = [
            *_address_people("from", parsed["from"]),
            *_address_people("to", parsed["to"]),
            *_address_people("cc", parsed["cc"]),
        ]
        thread_id = parsed["references"].split()[0] if parsed["references"] else (parsed["in_reply_to"] or parsed["message_id"])
        link = f"message://{parsed['message_id']}" if parsed["message_id"] else f"file://{path}"
        text = parsed["text"] or parsed["subject"]
        item = make_item(
            source=self.source,
            source_id=rel,
            text=text,
            title=subject or "(no subject)",
            ts=ts,
            thread_id=thread_id,
            link=link,
            people=people,
            lane="live",
        )
        item["attachments"] = [
            {"mailbox": mailbox, **att} if mailbox else dict(att) for att in parsed["attachments"]
        ]
        item["thread_id"] = thread_id
        return item


__all__ = ["EnvelopeIndex", "MailReader", "default_mail_root", "parse_emlx"]
