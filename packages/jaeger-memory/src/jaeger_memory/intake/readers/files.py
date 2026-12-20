"""Read-only file reader for the local folders (Documents, Desktop, Downloads).

A poll walks the folder with ``stat`` only, so a poll that finds nothing new
never opens a file.  A file is opened through a read-only, no-follow descriptor
and only when it is a candidate under the extraction size cap.  Secret-looking
files are skipped before any open, binaries are recorded by metadata alone,
cloud placeholders (``st_blocks == 0``) are recorded by metadata and never
opened (an open can trigger a download), and symlinks and hidden entries are
never followed.  Text, PDF and DOCX extraction uses an installed library when one
exists and falls back to a standard-library decoder otherwise, so the reader
works on a machine with no optional packages installed.

The cursor is ``{"after_ts": <newest mtime_ns seen>, "at_ts": [paths at that
mtime]}``: a file is new when its mtime is newer than ``after_ts`` or it shares
``after_ts`` but was not seen yet.  A file that changes is re-read into the same
item (its path is the source id), so search never keeps stale duplicates.
"""

from __future__ import annotations

import hashlib
import stat

import fnmatch
import io
import hashlib
import os
import re
import stat as statmod
import zipfile
import zlib
from collections import Counter
from html import unescape
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Iterator

from .base import Batch, file_link, lstat_entry, make_item, open_readonly, open_readonly_fd, probe_path

DEFAULT_ROOTS: dict[str, tuple[str, str]] = {
    "documents": ("JAEGER_DOCUMENTS_ROOT", "~/Documents"),
    "desktop": ("JAEGER_DESKTOP_ROOT", "~/Desktop"),
    "downloads": ("JAEGER_DOWNLOADS_ROOT", "~/Downloads"),
}
#: Files above this size are recorded by metadata only (never read).
MAX_EXTRACT_BYTES = 8 * 1024 * 1024
#: Safety bound for one walk (entries examined).
MAX_WALK_ENTRIES = 250_000
#: Cap on the list of paths kept at the watermark mtime (a bulk copy shares one mtime).
MAX_CURSOR_KEYS = 10_000
#: macOS dataless-file flag; ``st_blocks == 0`` is the portable signal.
UF_DATALESS = 0x40000000

TEXT_EXTS = frozenset({
    ".txt", ".text", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".log", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".rb", ".go",
    ".rs", ".java", ".kt", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php", ".sh", ".bash",
    ".zsh", ".sql", ".r", ".lua", ".pl", ".html", ".htm", ".xml", ".svg", ".css", ".tex", ".org",
    ".adoc", ".ics", ".eml", ".plist", ".proto", ".gradle", ".properties",
})
SECRET_PATTERNS = (
    ".env", ".env.*", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "auth.json", "credentials.json",
    "credentials.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx", "*.keystore", "*.jks", "id_rsa", "id_rsa.*",
    "id_dsa", "id_dsa.*", "id_ed25519", "id_ed25519.*", "id_ecdsa", "id_ecdsa.*", "*credentials*",
    "*secret*", "*keychain*", "cookies*", "*.cookie", ".htpasswd", "wallet.dat",
)


def default_root(source: str) -> Path:
    env, fallback = DEFAULT_ROOTS[source]
    return Path(os.environ.get(env) or fallback).expanduser()


def looks_secret(name: str) -> bool:
    """A file whose name looks like a credential store is never opened."""
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in SECRET_PATTERNS)


def is_placeholder(st: os.stat_result) -> bool:
    """True for dataless cloud placeholders, from stat metadata only."""
    mode = getattr(st, "st_mode", None)
    if mode is not None and not stat.S_ISREG(mode):
        return False
    if bool(getattr(st, "st_flags", 0) & UF_DATALESS):
        return True
    return st.st_size > 0 and getattr(st, "st_blocks", 1) == 0


class FileReader:
    """Read-only reader over one local folder; ``source`` is documents/desktop/downloads."""

    def __init__(
        self,
        source: str,
        root: Path | str | None = None,
        *,
        max_extract_bytes: int = MAX_EXTRACT_BYTES,
    ) -> None:
        if source not in DEFAULT_ROOTS:
            raise ValueError(f"unsupported file source {source!r}")
        self.source = source
        self._root = Path(root).expanduser() if root else default_root(source)
        self._max_bytes = int(max_extract_bytes)

    @property
    def root(self) -> Path:
        return self._root

    def probe(self) -> str:
        return probe_path(self._root)

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        if lane != "live":
            return {"after_ts": 0, "at_ts": [], "count": 0}
        newest = 0
        at: list[str] = []
        for rel, _path, st in self._walk(Counter()):
            ts = int(st.st_mtime_ns)
            if ts > newest:
                newest, at = ts, [rel]
            elif ts == newest:
                at.append(rel)
        return {"after_ts": newest, "at_ts": at[:MAX_CURSOR_KEYS], "count": 0}

    def total_estimate(self) -> int:
        return sum(1 for _ in self._walk(Counter()))

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        if not self._root.is_dir():
            return Batch(self.source, status="unavailable", note=f"missing folder {self._root}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None or "after_ts" not in cur:
            return Batch(self.source, status="error", note="bad files cursor")
        after_ts = int(cur.get("after_ts") or 0)
        at_ts = {str(k) for k in (cur.get("at_ts") or [])}
        skipped: Counter[str] = Counter()
        candidates: list[tuple[int, str, Path, os.stat_result]] = []
        for rel, path, st in self._walk(skipped):
            if looks_secret(path.name):
                skipped["secret"] += 1
                continue
            ts = int(st.st_mtime_ns)
            if ts > after_ts or (ts == after_ts and rel not in at_ts):
                candidates.append((ts, rel, path, st))
        candidates.sort(key=lambda c: (c[0], c[1]))
        cap = int(limit)
        emitted = candidates[:cap]
        batch = Batch(self.source, status="ok")
        for ts, rel, path, st in emitted:
            batch.items.append(self._item(rel, path, st, skipped))
        if len(candidates) > len(emitted):
            batch.has_more = True
        if emitted:
            newest = max(c[0] for c in emitted)
            keys = {c[1] for c in emitted if c[0] == newest}
            if newest == after_ts:
                keys |= at_ts
            batch.next_cursor = {
                "after_ts": newest,
                "at_ts": sorted(keys)[:MAX_CURSOR_KEYS],
                "count": int(cur.get("count") or 0) + len(emitted),
            }
        else:
            batch.next_cursor = cur
        batch.note = _skip_note(skipped)
        return batch

    # ------------------------------------------------------------------ walk
    def _walk(self, skipped: Counter[str]) -> Iterator[tuple[str, Path, os.stat_result]]:
        """Yield ``(relative path, path, lstat)`` for every regular file, opening nothing."""
        stack: list[Path] = [self._root]
        seen = 0
        while stack and seen < MAX_WALK_ENTRIES:
            folder = stack.pop()
            try:
                with os.scandir(folder) as entries:
                    ordered = sorted(entries, key=lambda e: e.name)
            except OSError:
                skipped["unreadable_dir"] += 1
                continue
            for entry in ordered:
                seen += 1
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    skipped["stat_error"] += 1
                    continue
                if entry.name.startswith("."):
                    skipped["hidden"] += 1
                    continue
                mode = st.st_mode
                if statmod.S_ISLNK(mode):
                    skipped["symlink"] += 1
                    continue
                if statmod.S_ISDIR(mode):
                    stack.append(Path(entry.path))
                    continue
                if not statmod.S_ISREG(mode):
                    skipped["special"] += 1
                    continue
                yield os.path.relpath(entry.path, str(self._root)).replace(os.sep, "/"), Path(entry.path), st

    # ------------------------------------------------------------------ item building
    def _item(self, rel: str, path: Path, st: os.stat_result, skipped: Counter[str]) -> dict[str, Any]:
        size = int(st.st_size)
        ext = path.suffix.lower()
        if is_placeholder(st):
            kind, text = "placeholder", ""
            skipped["placeholder"] += 1
        elif size == 0:
            kind, text = "empty", ""
        elif size > self._max_bytes:
            kind, text = "large", ""
            skipped["over_size_cap"] += 1
        else:
            kind, text = self._extract(path, size, ext)
            if kind == "binary":
                skipped["binary"] += 1
        item = make_item(
            source=self.source,
            source_id=rel,
            text=text,
            title=rel,
            ts=st.st_mtime,
            link=path.absolute().as_uri(),
            people=[],
            lane="live",
        )
        item["attachments"] = [{"kind": kind, "size": size, "ext": ext, "mtime_ns": int(st.st_mtime_ns)}]
        return item

    def _extract(self, path: Path, size: int, ext: str) -> tuple[str, str]:
        try:
            data = _read_upto(path, min(int(size), self._max_bytes))
        except OSError:
            return "unreadable", ""
        head = data[:8192]
        if ext == ".pdf":
            if not head.startswith(b"%PDF-"):
                return "binary", ""
            return "pdf", _pdf_text(data)
        if ext == ".docx":
            if not head.startswith(b"PK\x03\x04"):
                return "binary", ""
            return "docx", _docx_text(data)
        if ext == ".rtf":
            return "rtf", _rtf_text(_decode(data))
        if ext in TEXT_EXTS:
            if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
                return "binary", ""
            return "text", _decode(data)
        if b"\x00" in head:
            return "binary", ""
        text = _decode(data)
        if text and _printable_ratio(text) >= 0.85:
            return "text", text
        return "binary", ""


def _read_upto(path: Path, limit: int) -> bytes:
    """Read at most ``limit`` bytes through a read-only, no-follow descriptor."""
    fd = open_readonly_fd(path)
    try:
        chunks: list[bytes] = []
        remaining = max(0, int(limit))
        while remaining > 0:
            chunk = os.read(fd, min(1 << 20, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _skip_note(skipped: Counter[str]) -> str:
    parts = [f"{name}: {count}" for name, count in sorted(skipped.items()) if count]
    return ("skipped " + ", ".join(parts))[:400] if parts else ""


# ------------------------------------------------------------------ decoders
def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            pass
    text = data.decode("utf-8", errors="replace")
    if text.count("\ufffd") > max(8, len(text) // 100):
        return data.decode("latin-1", errors="replace")
    return text


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    good = sum(1 for ch in text if ch.isprintable() or ch in " \n\t\r")
    return good / len(text)


def _rtf_text(text: str) -> str:
    out = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)
    out = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), out)
    out = re.sub(r"\\par[d]?\b", "\n", out)
    out = re.sub(r"\\[a-zA-Z]+-?\d*\s?", "", out)
    out = out.replace("{", "").replace("}", "")
    return re.sub(r"[ \t]+", " ", out).strip()


def _docx_text(data: bytes) -> str:
    """Paragraph text of a DOCX; python-docx when installed, the document part otherwise."""
    lib = _library_docx_text(data)
    if lib:
        return lib
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 64 * 1024 * 1024:
                return ""
            xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError, RuntimeError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""
    paragraphs = []
    for chunk in re.split(r"<w:p(?:\s[^>]*)?>", xml)[1:]:
        chunk = chunk.split("</w:p>", 1)[0]
        chunk = re.sub(r"<w:tab/>", "\t", chunk)
        chunk = re.sub(r"<w:br(?:\s[^>]*)?/>", "\n", chunk)
        runs = re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", chunk, flags=re.S)
        text = unescape("".join(runs)).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _pdf_text(data: bytes) -> str:
    """Text of a PDF; pypdf when installed, the content streams otherwise."""
    lib = _library_pdf_text(data)
    if lib:
        return lib
    return _pdf_text_fallback(data)


def _library_pdf_text(data: bytes) -> str:
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001 - a damaged PDF falls back to the stream decoder  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""


def _library_docx_text(data: bytes) -> str:
    try:
        import docx  # type: ignore[import-not-found]
    except ImportError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""
    try:
        document = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in document.paragraphs if p.text)
    except Exception:  # noqa: BLE001 - a damaged package falls back to the XML decoder  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""


_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
_HEX_RE = re.compile(rb"<([0-9A-Fa-f\s]*)>")


def _pdf_text_fallback(data: bytes) -> str:
    """Pull shown strings out of the (optionally Flate-compressed) content streams."""
    lines: list[str] = []
    for match in _STREAM_RE.finditer(data):
        chunk = match.group(1)
        try:
            content = zlib.decompress(chunk)
        except zlib.error:
            content = chunk
        if b"Tj" not in content and b"TJ" not in content and b"'" not in content:
            continue
        lines.extend(_pdf_stream_strings(content))
    return "\n".join(line for line in lines if line.strip())


def _pdf_stream_strings(content: bytes) -> list[str]:  # health: allow JH008 -- merged 0.0.9-dev slice; tracked for follow-up cleanup
    out: list[str] = []
    parts: list[str] = []
    i, size = 0, len(content)
    while i < size:
        char = content[i]
        if char == 0x28:  # (
            text, i = _pdf_literal(content, i)
            parts.append(text)
        elif char == 0x3C and content[i : i + 2] != b"<<":  # <
            end = content.find(b">", i)
            raw = content[i + 1 : end if end >= 0 else size]
            parts.append(_pdf_hex_text(raw))
            i = (end + 1) if end >= 0 else size
        elif char == 0x5B:  # [
            i += 1
        elif char == 0x5D:  # ]  end of a TJ array
            out.append("".join(parts))
            parts = []
            i += 1
        elif content.startswith(b"Tj", i) or char in (0x27, 0x22):  # Tj, ', "
            out.append("".join(parts))
            parts = []
            i += 2 if content.startswith(b"Tj", i) else 1
        elif content.startswith((b"T*", b"Td", b"TD", b"Tm", b"BT"), i):
            if parts:
                out.append("".join(parts))
                parts = []
            i += 2
        else:
            i += 1
    if parts:
        out.append("".join(parts))
    return [line for line in out if line]


def _pdf_literal(content: bytes, start: int) -> tuple[str, int]:
    out: list[str] = []
    i = start + 1
    depth = 1
    size = len(content)
    while i < size:
        char = content[i]
        if char == 0x5C:  # backslash escape
            nxt = content[i + 1 : i + 2]
            if nxt in (b"n", b"r", b"t", b"b", b"f"):
                out.append({"n": "\n", "r": "\r", "t": "\t", "b": "", "f": ""}[nxt.decode()])
                i += 2
            elif nxt.isdigit() and nxt in b"01234567":
                octal = content[i + 1 : i + 4]
                digits = ""
                for d in octal.decode("latin-1"):
                    if d in "01234567" and len(digits) < 3:
                        digits += d
                    else:
                        break
                out.append(chr(int(digits or "0", 8)))
                i += 1 + len(digits)
            elif nxt in (b"(", b")", b"\\"):
                out.append(nxt.decode())
                i += 2
            elif nxt == b"\n" or nxt == b"\r":
                i += 2
            else:
                i += 2
            continue
        if char == 0x28:
            depth += 1
            out.append("(")
        elif char == 0x29:
            depth -= 1
            if depth == 0:
                return "".join(out), i + 1
            out.append(")")
        else:
            out.append(chr(char))
        i += 1
    return "".join(out), size


def _pdf_hex_text(raw: bytes) -> str:
    digits = re.sub(rb"\s", b"", raw).decode("ascii", "replace")
    if len(digits) % 2:
        digits += "0"
    try:
        if digits.startswith("feff"):
            return bytes.fromhex(digits[4:]).decode("utf-16-be", errors="replace")
        if digits.startswith("00"):
            return bytes.fromhex(digits).decode("utf-16-be", errors="replace")
        return bytes.fromhex(digits).decode("latin-1", errors="replace")
    except ValueError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""



# ---------------------------------------------------------------------------
# KI-3b: shared local-file extraction helpers (NAS / Cloud / Files)
# ---------------------------------------------------------------------------

#: Suffixes extracted as text; everything else is metadata-only (hash + size).
TEXT_SUFFIXES: frozenset[str] = frozenset(
    {
        ".adoc", ".bash", ".c", ".cfg", ".conf", ".cpp", ".cs", ".css", ".csv",
        ".go", ".h", ".hpp", ".htm", ".html", ".ini", ".java", ".js", ".json",
        ".jsx", ".log", ".lua", ".md", ".markdown", ".mjs", ".org", ".php",
        ".pl", ".py", ".rb", ".rst", ".rs", ".rtf", ".sh", ".sql", ".svg",
        ".toml", ".ts", ".tsv", ".tsx", ".txt", ".tex", ".xml", ".yaml", ".yml",
        ".zsh",
    }
)

#: Text extraction cap; larger files keep metadata and a full content hash.
MAX_TEXT_BYTES: int = 2 * 1024 * 1024
#: Full-hash cap; larger files get a size-stamped partial hash.
MAX_HASH_BYTES: int = 64 * 1024 * 1024
#: Bytes sniffed for the NUL binary signal.
SNIFF_BYTES: int = 4096
#: Chunk size for the single read pass.
CHUNK_BYTES: int = 1024 * 1024

_SECRET_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".git-credentials",
        ".netrc",
        "auth.json",
        "cookies",
        "cookies.txt",
        "credentials",
        "credentials.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
        "keychain",
        "login.keychain",
    }
)
_SECRET_SUFFIXES: tuple[str, ...] = (".kdbx", ".key", ".keychain", ".p12", ".pem", ".pfx")
_SECRET_SUBSTRINGS: tuple[str, ...] = ("cookie", "credential", "keychain")


def is_secret_name(name: str) -> bool:
    """True for credential-looking file names that must never be opened."""
    low = name.lower()
    if low in _SECRET_EXACT_NAMES or low.startswith(".env."):
        return True
    if any(low.endswith(suffix) for suffix in _SECRET_SUFFIXES):
        return True
    if any(part in low for part in _SECRET_SUBSTRINGS):
        return True
    return low.startswith("id_")


@dataclass(frozen=True)
class FileExtraction:
    """Result of extracting one local file without ever writing to it."""

    title: str
    text: str | None = None
    content_hash: str | None = None
    hash_partial: bool = False
    truncated: bool = False
    placeholder: bool = False
    skipped_reason: str | None = None  # "secret" | "placeholder" | "binary" | "unreadable" | None
    open_error: str | None = None
    size: int = 0
    mtime: float = 0.0


def extract_file(
    path: Path,
    *,
    max_text_bytes: int = MAX_TEXT_BYTES,
    max_hash_bytes: int = MAX_HASH_BYTES,
) -> FileExtraction:
    """Extract text and content hash from one file, read-only and placeholder-aware."""
    st = lstat_entry(path)
    title = path.name
    if is_secret_name(title):
        return FileExtraction(title=title, skipped_reason="secret", size=st.st_size, mtime=st.st_mtime)
    if is_placeholder(st):
        # Stat only: opening a dataless file would trigger the provider download.
        return FileExtraction(
            title=title,
            placeholder=True,
            skipped_reason="placeholder",
            size=st.st_size,
            mtime=st.st_mtime,
        )
    try:
        handle = open_readonly(path)
    except OSError as exc:
        return FileExtraction(
            title=title,
            skipped_reason="unreadable",
            open_error=str(exc),
            size=st.st_size,
            mtime=st.st_mtime,
        )

    hasher = hashlib.sha256()
    text_chunks: list[bytes] = []
    hashed = 0
    text_bytes = 0
    binary = False
    first_chunk = True
    with handle:
        while True:
            # Stop as soon as both caps are satisfied: a multi-GB NAS video must
            # not be read end-to-end just to learn its size.
            if hashed >= max_hash_bytes and (binary or text_bytes >= max_text_bytes):
                break
            chunk = handle.read(CHUNK_BYTES)
            if not chunk:
                break
            if hashed < max_hash_bytes:
                take = chunk[: max_hash_bytes - hashed]
                hasher.update(take)
                hashed += len(take)
            if first_chunk:
                first_chunk = False
                if b"\x00" in chunk[:SNIFF_BYTES]:
                    binary = True
            if not binary and text_bytes < max_text_bytes:
                take = chunk[: max_text_bytes - text_bytes]
                text_chunks.append(take)
                text_bytes += len(take)
    hash_partial = st.st_size > max_hash_bytes
    if hash_partial:
        hasher.update(b"\x00jaeger-partial-hash:size=%d" % st.st_size)
    content_hash = hasher.hexdigest()

    text: str | None = None
    skipped_reason: str | None = None
    truncated = st.st_size > max_text_bytes
    if binary:
        skipped_reason = "binary"
    elif path.suffix.lower() in TEXT_SUFFIXES or not path.suffix:
        text = b"".join(text_chunks).decode("utf-8", errors="replace")
    elif st.st_size == 0:
        text = ""
    else:
        # Binary document formats (PDF, DOCX, ...) stay metadata-only here;
        # their text extraction is the KI-2 document-extractor concern.
        skipped_reason = "unsupported"
    return FileExtraction(
        title=title,
        text=text,
        content_hash=content_hash,
        hash_partial=hash_partial,
        truncated=truncated and not binary,
        skipped_reason=skipped_reason,
        size=st.st_size,
        mtime=st.st_mtime,
    )


def file_item(
    *,
    source: str,
    source_id: str,
    path: Path,
    extraction: FileExtraction,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the common intake item record for one extracted file."""
    meta: dict[str, Any] = {
        "path": str(path),
        "size": extraction.size,
        "mtime": extraction.mtime,
        "placeholder": extraction.placeholder,
        "skipped_reason": extraction.skipped_reason,
        "hash_partial": extraction.hash_partial,
        "truncated": extraction.truncated,
    }
    if extra_meta:
        meta.update(extra_meta)
    return {
        "source": source,
        "source_id": source_id,
        "title": extraction.title,
        "ts": int(extraction.mtime),
        "text": extraction.text,
        "link": file_link(path),
        "content_hash": extraction.content_hash,
        "meta": meta,
    }


__all__ = [
    "CHUNK_BYTES",
    "FileExtraction",
    "MAX_HASH_BYTES",
    "MAX_TEXT_BYTES",
    "SNIFF_BYTES",
    "TEXT_SUFFIXES",
    "extract_file",
    "file_item",
    "is_secret_name",
    "DEFAULT_ROOTS",
    "FileReader",
    "MAX_EXTRACT_BYTES",
    "SECRET_PATTERNS",
    "TEXT_EXTS",
    "default_root",
    "is_placeholder",
    "looks_secret",
]
