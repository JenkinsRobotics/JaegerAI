"""KI-4: old code archives on the Desktop, indexed as knowledge (read-only).

For each top-level Desktop folder that looks like a code archive (README/docs plus source files) this
reader yields three kinds of intake items under source ``desktop_code``:
- one **archive** item: source-file metadata (counts per extension, bytes, oldest/newest mtime, layout);
- one **doc** item per README / design / architecture markdown or rst file (redacted text, capped);
- one **feature** item per *unique feature*: a feature heading (README "Features" section) or module
  docstring headline that appears in exactly one archive. Shared features are the common baseline and
  are not flagged; unique ones are marked ``triage_state="knowledge"`` so the triage stage keeps them.
Source files are only counted and read for docstrings (bounded reads through ``base.read_bytes``: no symlink
or dataless placeholder is opened, nothing is executed); credential-looking files are skipped like everywhere
else in intake and every skipped/unreadable file is counted on ``Stats``.
"""
from __future__ import annotations

import ast
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..redact import redact
from .ai_chat_model import ScanResult
from .base import Item, Stats, is_credential_name, read_bytes

CODE_SUFFIXES = frozenset({".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".swift", ".m", ".mm", ".c", ".h", ".cpp",
                           ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".lua", ".dart", ".vue", ".svelte", ".scala",
                           ".html", ".css", ".scss", ".sql", ".sh", ".bash", ".ps1", ".ipynb", ".toml", ".yaml", ".yml"})
DOC_SUFFIXES = frozenset({".md", ".markdown", ".rst", ".txt"})
DOC_STEM = re.compile(r"^(readme|guide|design|architecture|overview|notes?|docs?|[-\w]*[-_.](?:readme|design|architecture))"
                      r"(?:[-_.].*)?$", re.I)
SKIP_DIRS = frozenset({"node_modules", ".git", "venv", ".venv", "__pycache__", "dist", "build", ".tox", "site-packages",
                       ".mypy_cache", ".pytest_cache", "target", "bin", "obj"})
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET = re.compile(r"^\s*[-*+]\s+(.+)$")
FEATURE_HEADING = re.compile(r"^(?:features?|capabilities|what it does|functional(?:ity)?|highlights|modules?|components?)\b", re.I)
GENERIC = frozenset({"features", "feature", "overview", "requirements", "installation", "usage", "license", "getting started",
                     "introduction", "architecture", "design", "notes", "note", "documentation", "docs", "todo", "changelog"})
MAX_ARCHIVES = 300
MAX_FILES = 20000
MAX_DEPTH = 8
MAX_DOC_BYTES = 1024 * 1024
MAX_DOC_TEXT = 64 * 1024
MAX_SOURCE_BYTES = 1024 * 1024  # a larger .py file is counted, never loaded (only its docstring is wanted)
DOCSTRING_BYTES = 64 * 1024     # leading bytes parsed for the module docstring
MAX_FEATURES = 200
MAX_DOCSTRINGS = 30


@dataclass
class Archive:
    name: str
    path: Path
    rel: str
    files: int = 0
    bytes: int = 0
    code_files: int = 0
    newest: float | None = None
    oldest: float | None = None
    extensions: Counter = field(default_factory=Counter)
    docs: list[Path] = field(default_factory=list)
    features: dict[str, tuple[str, float, Path]] = field(default_factory=dict)


def _walk(archive: Archive, stats: Stats) -> None:
    stack = [(archive.path, 0)]
    while stack:
        directory, depth = stack.pop()
        if depth > MAX_DEPTH or archive.files >= MAX_FILES:
            stats.skipped("archive_walk_capped")
            return
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            stats.skipped("unreadable")
            continue
        for entry in entries:
            if entry.is_symlink():
                stats.skipped("symlink_skipped")
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in SKIP_DIRS or entry.name.startswith("."):
                    continue
                stack.append((Path(entry.path), depth + 1))
                continue
            if not entry.is_file(follow_symlinks=False) or is_credential_name(entry.name):
                if is_credential_name(entry.name):
                    stats.skipped("credential_skipped")
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                stats.skipped("unreadable")
                continue
            archive.files += 1
            archive.bytes += info.st_size
            suffix = Path(entry.name).suffix.lower()
            archive.extensions[suffix or "(none)"] += 1
            if suffix in CODE_SUFFIXES:
                archive.code_files += 1
            if suffix in DOC_SUFFIXES and info.st_size <= MAX_DOC_BYTES and (DOC_STEM.match(entry.name) or depth == 0 or "/docs/" in entry.path):
                archive.docs.append(Path(entry.path))
            archive.newest = max(archive.newest or info.st_mtime, info.st_mtime)
            archive.oldest = min(archive.oldest or info.st_mtime, info.st_mtime)


def _feature_key(text: str) -> str | None:
    key = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    key = " ".join(key.split())[:80]
    if len(key) < 4 or key.strip(" .") in GENERIC:
        return None
    return key


def doc_features(markdown: str) -> list[tuple[str, str]]:
    """(feature, excerpt) pairs from a Features-style markdown section: sub-headings and bullets."""
    features: list[tuple[str, str]] = []
    section: int | None = None
    for line in markdown.splitlines():
        heading = HEADING.match(line)
        if heading:
            level, text = len(heading[1]), heading[2].strip()
            if section is not None and level <= section:
                section = None
            elif section is not None and len(features) < MAX_FEATURES:
                features.append((text, ""))
            elif section is None and FEATURE_HEADING.match(text):
                section = level
            continue
        if section is None:
            continue
        bullet = BULLET.match(line)
        if bullet and len(features) < MAX_FEATURES:
            features.append((bullet[1].strip(), ""))
        elif line.strip() and features and len(features[-1][1]) < 400:
            features[-1] = (features[-1][0], (features[-1][1] + " " + line.strip()).strip())
    return [(name, excerpt) for name, excerpt in features if _feature_key(name)]


def _docstring_headline(path: Path, stats: Stats) -> str | None:
    """First line of a module docstring, read through the bounded read-only reader (``None`` when unavailable)."""
    data = read_bytes(path, stats, cap=MAX_SOURCE_BYTES)
    if data is None:
        return None
    head = data[:DOCSTRING_BYTES]
    if len(data) > DOCSTRING_BYTES:
        # Cut on a line boundary: a larger file's prefix still parses unless a bracket or string spans the cut.
        head = head[:head.rfind(b"\n") + 1]
    try:
        tree = ast.parse(head)
    except (ValueError, SyntaxError, RecursionError):
        stats.skipped("unparsable_source")
        return None
    doc = ast.get_docstring(tree) or ""
    headline = doc.strip().split("\n", 1)[0].strip()
    return headline if len(headline.split()) >= 3 and len(headline) <= 120 else None


def _doc_text(path: Path, stats: Stats) -> str | None:
    """Doc text through the bounded read-only reader; ``None`` when the file was skipped or is unreadable."""
    data = read_bytes(path, stats, cap=MAX_DOC_BYTES)
    return None if data is None else data.decode("utf-8", "replace")


def _mtime(path: Path, stats: Stats) -> float:
    try:
        return path.lstat().st_mtime
    except OSError:
        stats.skipped("unreadable")
        return 0.0


def _collect_features(archive: Archive, stats: Stats) -> None:
    for doc in archive.docs[:40]:
        text = _doc_text(doc, stats)
        if text is None:
            continue
        mtime = _mtime(doc, stats)
        for name, excerpt in doc_features(text):
            key = _feature_key(name)
            if key and key not in archive.features:
                archive.features[key] = (name, mtime, doc)
    counted = 0
    stack = [(archive.path, 0)]
    while stack and counted < MAX_DOCSTRINGS:
        directory, depth = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            stats.skipped("unreadable")
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in SKIP_DIRS and not entry.name.startswith(".") and depth < 2:
                    stack.append((Path(entry.path), depth + 1))
                continue
            if entry.name.endswith(".py") and not is_credential_name(entry.name):
                headline = _docstring_headline(Path(entry.path), stats)
                key = _feature_key(headline) if headline else None
                if key and key not in archive.features:
                    archive.features[key] = (headline, _mtime(Path(entry.path), stats), Path(entry.path))
                    counted += 1
                    if counted >= MAX_DOCSTRINGS:
                        break


def _stamp_of(archive: Archive) -> list:
    return [archive.files, archive.bytes, int((archive.newest or 0) * 1e9)]


def _cursor_features(archive: Archive) -> list[list]:
    return sorted([key, name, mtime] for key, (name, mtime, _) in archive.features.items())[:MAX_FEATURES]


class DesktopCodeReader:
    SOURCE = "desktop_code"

    def __init__(self, home: Path, *, root: str = "Desktop", redactor: Callable[[str], str] = redact) -> None:
        self.home = Path(home)
        self.root = self.home / root
        self.redact = redactor

    def _archives(self, ctx_stats: Stats, cursor: dict) -> dict[str, Archive]:
        archives: dict[str, Archive] = {}
        try:
            entries = sorted((e for e in os.scandir(self.root) if e.is_dir(follow_symlinks=False)), key=lambda e: e.name)
        except OSError:
            ctx_stats.skipped("desktop_unavailable")
            return archives
        for entry in entries[:MAX_ARCHIVES]:
            rel = f"{self.root.name}/{entry.name}"
            known = cursor.get(rel)
            archive = Archive(entry.name, Path(entry.path), rel)
            _walk(archive, ctx_stats)
            if archive.code_files < 3 and not archive.docs:
                ctx_stats.skipped("not_a_code_archive")
                continue
            if known and known.get("stamp") == _stamp_of(archive):
                ctx_stats["unchanged_archives"] += 1
                # Unchanged archive: reuse the feature list from the cursor so cross-archive uniqueness stays exact.
                archive.features = {key: (name, mtime, archive.path) for key, name, mtime in known.get("features", [])}
                archives[rel] = archive
                continue
            _collect_features(archive, ctx_stats)
            archives[rel] = archive
        return archives

    def scan(self, cursor: dict | None = None) -> ScanResult:
        stats = Stats()
        cursor = dict(cursor or {})
        archives = self._archives(stats, cursor)
        owners: dict[str, set[str]] = {}
        for archive in archives.values():
            for key in archive.features:
                owners.setdefault(key, set()).add(archive.rel)
        items: list[Item] = []
        fresh: dict[str, dict] = {}
        for archive in archives.values():
            fresh[archive.rel] = {"stamp": _stamp_of(archive), "features": _cursor_features(archive)}
            items.extend(self._archive_items(archive, owners, stats))
        return ScanResult(items=items, cursor=fresh, stats=stats, source=self.SOURCE)

    def _archive_items(self, archive: Archive, owners: dict[str, set[str]], stats: Stats) -> list[Item]:
        items = [Item(source=self.SOURCE, source_id=f"archive:{archive.rel}", title=archive.name, text=self._summary(archive),
                      ts=archive.newest, link=archive.path.as_uri(), extra={
                          "kind": "archive", "files": archive.files, "bytes": archive.bytes, "code_files": archive.code_files,
                          "extensions": dict(archive.extensions.most_common(12)), "oldest": archive.oldest, "newest": archive.newest,
                          "unique_features": sum(1 for key in archive.features if len(owners.get(key, ())) == 1)})]
        for doc in archive.docs[:40]:
            text = _doc_text(doc, stats)
            if text is None:
                continue
            items.append(Item(source=self.SOURCE, source_id=f"doc:{doc.relative_to(self.home).as_posix()}", title=doc.name,
                              text=self.redact(text[:MAX_DOC_TEXT]), ts=_mtime(doc, stats), link=doc.as_uri(),
                              extra={"kind": "doc", "archive": archive.name}))
        for key, (name, mtime, _) in archive.features.items():
            slug = re.sub(r"[^a-z0-9]+", "-", key).strip("-")[:60]
            shared = sorted(owners.get(key, ()))
            unique = len(shared) == 1
            status = f"Documented only in {shared[0]}." if unique else f"Shared by {len(shared)} archives: {', '.join(shared)}"
            items.append(Item(source=self.SOURCE, source_id=f"feature:{archive.rel}:{slug}", title=f"{archive.name}: {name}",
                              text=self.redact(f"{name}\n{status}"), ts=mtime or archive.newest, link=archive.path.as_uri(),
                              triage_state="knowledge" if unique else "junk",
                              triage_json={"label": "knowledge" if unique else "junk", "rule": "unique_feature" if unique else "shared_feature",
                                            "model": None, "reason": f"documented in {len(shared)} Desktop code archive(s)"},
                              extra={"kind": "feature", "archive": archive.name, "feature_key": key, "archives": shared}))
        return items

    def _summary(self, archive: Archive) -> str:
        languages = ", ".join(f"{ext}: {count}" for ext, count in archive.extensions.most_common(8))
        span = f"{archive.oldest:.0f} to {archive.newest:.0f}" if archive.oldest and archive.newest else "unknown"
        return (f"Code archive {archive.name}: {archive.code_files} source files of {archive.files} files, "
                f"{archive.bytes} bytes, mtimes {span} (epoch). File types: {languages}.")

    def ingest(self, store, *, lane: str = "backfill") -> dict:
        try:
            result = self.scan(store.watermark(self.SOURCE))
        except OSError as err:
            store.set_source(self.SOURCE, status="error", error=f"{type(err).__name__}: {err}"[:500])
            return {"source": self.SOURCE, "status": "error", "error": str(err)[:500], "items": 0}
        counts = store.upsert(result.items, lane=lane)
        store.set_watermark(self.SOURCE, result.cursor)
        store.set_source(self.SOURCE, status="ok", error=None)
        return {"source": self.SOURCE, "status": "ok", "items": len(result.items), **counts, "stats": dict(result.stats)}


__all__ = ["Archive", "DesktopCodeReader", "doc_features"]
