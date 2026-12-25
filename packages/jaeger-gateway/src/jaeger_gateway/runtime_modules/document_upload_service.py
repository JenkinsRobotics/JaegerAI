"""Bounded, safe per-session document attachment upload & text extraction service.

Adapted from OpenJarvis Contributors (Stanford Hazy Research / Scaling
Intelligence Lab, Apache License, Version 2.0) with JaegerAI's zero-mandatory-dep
stdlib `.docx` extraction, fail-closed filename/size/null-byte validation,
credential stripping, and embedded SQLite WAL storage.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import sqlite3
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jaeger_authority.taint import strip_credentials

logger = logging.getLogger(__name__)

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
DEFAULT_PREVIEW_CHARS = 500
DEFAULT_MAX_EXTRACTED_CHARS = 200_000

TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".txt",
    ".md",
    ".json",
    ".csv",
    ".py",
    ".ts",
    ".js",
    ".html",
    ".xml",
    ".yaml",
    ".yml",
})

ALLOWED_EXTENSIONS: frozenset[str] = TEXT_EXTENSIONS | frozenset({".docx", ".pdf"})

_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._ -]+")

_CREATE_ATTACHMENTS_TABLE = """\
CREATE TABLE IF NOT EXISTS session_attachments (
    attachment_id         TEXT    PRIMARY KEY,
    session_id            TEXT    NOT NULL,
    filename              TEXT    NOT NULL,
    extension             TEXT    NOT NULL,
    content_type          TEXT    NOT NULL DEFAULT '',
    size_bytes            INTEGER NOT NULL,
    sha256                TEXT    NOT NULL,
    extraction_status     TEXT    NOT NULL,
    extraction_notice     TEXT    NOT NULL DEFAULT '',
    credentials_detected  INTEGER NOT NULL DEFAULT 0,
    credential_kinds_json TEXT    NOT NULL DEFAULT '[]',
    extracted_text        TEXT    NOT NULL DEFAULT '',
    preview               TEXT    NOT NULL DEFAULT '',
    created_at            TEXT    NOT NULL
);
"""

_CREATE_ATTACHMENTS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_session_attachments_session_created "
    "ON session_attachments (session_id, created_at DESC);"
)


class DocumentUploadError(ValueError):
    """Validation or extraction error carrying an HTTP status code."""

    def __init__(self, message: str, *, status: int = 400, code: str = "invalid_attachment") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class ExtractionOutcome:
    """Result of extracting text from uploaded bytes."""

    text: str
    status: str  # "ok" | "parser_unavailable"
    notice: str = ""


def sanitize_filename(raw_filename: str) -> tuple[str, str]:
    """Sanitize an uploaded filename, preventing path traversal and control chars.

    Returns ``(safe_filename, lowercase_extension)``.
    """
    if not raw_filename or not isinstance(raw_filename, str):
        raise DocumentUploadError("Filename is required.", status=400, code="missing_filename")

    if "\x00" in raw_filename:
        raise DocumentUploadError("Filename contains null bytes.", status=400, code="invalid_filename")

    # Reject explicit traversal segments before stripping directory prefixes.
    parts = re.split(r"[/\\]+", raw_filename.strip())
    if any(part == ".." for part in parts):
        raise DocumentUploadError("Path traversal is not permitted in filename.", status=400, code="path_traversal")

    leaf = parts[-1].strip()
    if not leaf or leaf in {".", ".."}:
        raise DocumentUploadError("Invalid filename.", status=400, code="invalid_filename")

    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", leaf).strip(" .")
    if not cleaned:
        raise DocumentUploadError("Filename contains no valid characters.", status=400, code="invalid_filename")

    if "." not in cleaned:
        raise DocumentUploadError(
            f"Unsupported file type: missing extension. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            status=400,
            code="unsupported_extension",
        )

    stem, _, ext_part = cleaned.rpartition(".")
    ext = f".{ext_part.lower()}"
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentUploadError(
            f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            status=400,
            code="unsupported_extension",
        )

    safe_stem = (stem or "document")[:120].strip(" .") or "document"
    return f"{safe_stem}{ext}", ext


_MAX_DOCX_ENTRIES = 500
_MAX_DOCX_XML_BYTES = 16 * 1024 * 1024
_MAX_PDF_PAGES = 200


def extract_docx_text_stdlib(data: bytes) -> str:
    """Extract paragraph text from a ``.docx`` archive using Python stdlib only."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_DOCX_ENTRIES:
                raise DocumentUploadError(
                    "Invalid .docx archive: too many archive entries.",
                    status=413,
                    code="docx_too_large",
                )
            if "word/document.xml" not in zf.namelist():
                raise DocumentUploadError(
                    "Invalid .docx archive: missing word/document.xml.",
                    status=400,
                    code="invalid_docx",
                )
            chunks: list[bytes] = []
            total = 0
            with zf.open("word/document.xml", "r") as member:
                while True:
                    chunk = member.read(65_536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_DOCX_XML_BYTES:
                        raise DocumentUploadError(
                            f".docx XML exceeds maximum uncompressed size of {_MAX_DOCX_XML_BYTES} bytes.",
                            status=413,
                            code="docx_too_large",
                        )
                    chunks.append(chunk)
            xml_bytes = b"".join(chunks)
    except zipfile.BadZipFile as exc:
        raise DocumentUploadError(f"Invalid .docx archive: {exc}", status=400, code="invalid_docx") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise DocumentUploadError(f"Malformed .docx XML content: {exc}", status=400, code="invalid_docx") from exc

    paragraphs: list[str] = []
    for para in root.iter(f"{_WORD_NS}p"):
        runs = [node.text for node in para.iter(f"{_WORD_NS}t") if node.text]
        joined = "".join(runs).strip()
        if joined:
            paragraphs.append(joined)
    return "\n\n".join(paragraphs)


def extract_pdf_text_optional(data: bytes) -> ExtractionOutcome:
    """Extract PDF text using optional ``pypdf`` or ``pdfplumber`` with honest fallback."""
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError:
        pypdf = None

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(io.BytesIO(data))
            pages: list[str] = []
            chars = 0
            for idx, page in enumerate(reader.pages):
                if idx >= _MAX_PDF_PAGES or chars >= DEFAULT_MAX_EXTRACTED_CHARS:
                    break
                txt = (page.extract_text() or "").strip()
                if txt:
                    pages.append(txt)
                    chars += len(txt) + 2
            return ExtractionOutcome(text="\n\n".join(pages), status="ok")
        except Exception as exc:  # noqa: BLE001
            raise DocumentUploadError(f"Failed to parse PDF document: {exc}", status=400, code="invalid_pdf") from exc

    try:
        import pdfplumber  # type: ignore[import-not-found]
    except ImportError:
        pdfplumber = None

    if pdfplumber is not None:
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                pages = []
                chars = 0
                for idx, page in enumerate(pdf.pages):
                    if idx >= _MAX_PDF_PAGES or chars >= DEFAULT_MAX_EXTRACTED_CHARS:
                        break
                    txt = (page.extract_text() or "").strip()
                    if txt:
                        pages.append(txt)
                        chars += len(txt) + 2
            return ExtractionOutcome(text="\n\n".join(pages), status="ok")
        except Exception as exc:  # noqa: BLE001
            raise DocumentUploadError(f"Failed to parse PDF document: {exc}", status=400, code="invalid_pdf") from exc

    return ExtractionOutcome(
        text="",
        status="parser_unavailable",
        notice="PDF text extraction unavailable: optional dependency 'pypdf' or 'pdfplumber' is not installed.",
    )


def extract_document_text(data: bytes, extension: str) -> ExtractionOutcome:
    """Extract text from validated document bytes according to *extension*."""
    if extension in TEXT_EXTENSIONS:
        if b"\x00" in data:
            raise DocumentUploadError(
                f"Binary null bytes are not allowed in text format '{extension}'.",
                status=400,
                code="binary_null_bytes",
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        return ExtractionOutcome(text=text, status="ok")

    if extension == ".docx":
        return ExtractionOutcome(text=extract_docx_text_stdlib(data), status="ok")

    if extension == ".pdf":
        return extract_pdf_text_optional(data)

    raise DocumentUploadError(f"Unsupported file type '{extension}'.", status=400, code="unsupported_extension")


class DocumentUploadService:
    """Per-session document attachment store backed by embedded SQLite WAL."""

    def __init__(
        self,
        state_dir: Path,
        *,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        preview_chars: int = DEFAULT_PREVIEW_CHARS,
    ) -> None:
        self._state_dir = Path(state_dir)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._state_dir / "document_uploads.sqlite3"
        self._max_file_bytes = max(1, int(max_file_bytes))
        self._preview_chars = max(32, int(preview_chars))
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(_CREATE_ATTACHMENTS_TABLE)
        self._conn.execute(_CREATE_ATTACHMENTS_INDEX)
        self._conn.commit()

    @property
    def max_file_bytes(self) -> int:
        return self._max_file_bytes

    def upload(
        self,
        *,
        session_id: str,
        filename: str,
        data: bytes,
        content_type: str = "",
    ) -> dict[str, Any]:
        """Validate, extract, credential-strip, and persist an uploaded attachment."""
        sid = (session_id or "").strip()
        if not sid:
            raise DocumentUploadError("Session ID is required.", status=400, code="missing_session_id")
        if not data:
            raise DocumentUploadError("Uploaded file is empty.", status=400, code="empty_file")
        if len(data) > self._max_file_bytes:
            raise DocumentUploadError(
                f"File exceeds maximum allowed size of {self._max_file_bytes} bytes.",
                status=413,
                code="file_too_large",
            )

        safe_name, ext = sanitize_filename(filename)
        outcome = extract_document_text(data, ext)
        # Strip credentials BEFORE truncating so secrets straddling DEFAULT_MAX_EXTRACTED_CHARS cannot escape redaction.
        full_redacted, credential_kinds = strip_credentials(outcome.text)
        redacted_text = full_redacted[:DEFAULT_MAX_EXTRACTED_CHARS]
        preview_source = redacted_text.strip() if redacted_text.strip() else outcome.notice
        preview = preview_source[: self._preview_chars]

        attachment_id = f"att_{uuid.uuid4().hex[:16]}"
        sha256_hex = hashlib.sha256(data).hexdigest()
        created_at = datetime.now(timezone.utc).isoformat()
        credentials_detected = bool(credential_kinds)

        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO session_attachments (
                    attachment_id, session_id, filename, extension, content_type,
                    size_bytes, sha256, extraction_status, extraction_notice,
                    credentials_detected, credential_kinds_json, extracted_text,
                    preview, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attachment_id,
                    sid,
                    safe_name,
                    ext,
                    (content_type or "").strip(),
                    len(data),
                    sha256_hex,
                    outcome.status,
                    outcome.notice,
                    1 if credentials_detected else 0,
                    json.dumps(credential_kinds),
                    redacted_text,
                    preview,
                    created_at,
                ),
            )

        return {
            "attachment_id": attachment_id,
            "session_id": sid,
            "filename": safe_name,
            "extension": ext,
            "content_type": (content_type or "").strip(),
            "size_bytes": len(data),
            "sha256": sha256_hex,
            "extraction_status": outcome.status,
            "extraction_notice": outcome.notice,
            "credentials_detected": credentials_detected,
            "credential_kinds": credential_kinds,
            "extracted_chars": len(redacted_text),
            "preview": preview,
            "created_at": created_at,
        }

    def list_attachments(self, session_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        """List attachment metadata and extracted previews for *session_id*."""
        sid = (session_id or "").strip()
        if not sid:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT attachment_id, session_id, filename, extension, content_type,
                       size_bytes, sha256, extraction_status, extraction_notice,
                       credentials_detected, credential_kinds_json,
                       LENGTH(extracted_text) AS extracted_chars, preview, created_at
                FROM session_attachments
                WHERE session_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (sid, max(1, int(limit))),
            ).fetchall()
        return [self._row_to_summary(row) for row in rows]

    def get_attachment(self, session_id: str, attachment_id: str) -> dict[str, Any] | None:
        """Retrieve a single attachment including its redacted extracted text."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM session_attachments
                WHERE session_id = ? AND attachment_id = ?
                """,
                (session_id.strip(), attachment_id.strip()),
            ).fetchone()
        if row is None:
            return None
        summary = self._row_to_summary(row)
        summary["extracted_text"] = str(row["extracted_text"])
        return summary

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
        try:
            kinds = json.loads(row["credential_kinds_json"] or "[]")
        except ValueError:
            kinds = []
        extracted_chars = (
            int(row["extracted_chars"])
            if "extracted_chars" in row.keys()
            else len(str(row["extracted_text"] or ""))
        )
        return {
            "attachment_id": str(row["attachment_id"]),
            "session_id": str(row["session_id"]),
            "filename": str(row["filename"]),
            "extension": str(row["extension"]),
            "content_type": str(row["content_type"]),
            "size_bytes": int(row["size_bytes"]),
            "sha256": str(row["sha256"]),
            "extraction_status": str(row["extraction_status"]),
            "extraction_notice": str(row["extraction_notice"]),
            "credentials_detected": bool(row["credentials_detected"]),
            "credential_kinds": [str(k) for k in kinds] if isinstance(kinds, list) else [],
            "extracted_chars": extracted_chars,
            "preview": str(row["preview"]),
            "created_at": str(row["created_at"]),
        }


__all__ = [
    "ALLOWED_EXTENSIONS",
    "DEFAULT_MAX_FILE_BYTES",
    "DocumentUploadError",
    "DocumentUploadService",
    "ExtractionOutcome",
    "TEXT_EXTENSIONS",
    "extract_document_text",
    "extract_docx_text_stdlib",
    "extract_pdf_text_optional",
    "sanitize_filename",
]
