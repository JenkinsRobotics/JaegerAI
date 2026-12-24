"""Read-only source scanning, schema discovery, and secret scrubbing for Hermes state imports.

All source SQLite databases are opened strictly via `file:...?mode=ro` (`uri=True`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SECRET_FILE_RE = re.compile(
    r"(?:^\.env(?:\..+)?$|token|secret|key|credential|password|passwd|oauth|auth\.json|"
    r"id_rsa|id_ed25519|\.pem$|\.p12$|\.pfx$|\.key$)",
    re.IGNORECASE,
)
_SECRET_KEY_FRAGS = (
    "token", "secret", "api_key", "apikey", "password", "passwd",
    "credential", "private_key", "access_key", "oauth", "cookie", "bearer",
)
_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)\b(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|AUTH_TOKEN|PASSWORD)\s*[:=]\s*['\"]?[^\s'\"`]{6,}['\"]?"),
)
_EXECUTABLE_EXTS = frozenset({".py", ".sh", ".bash", ".zsh", ".js", ".ts", ".mjs", ".rb", ".pl", ".command"})
_ALLOWED_PROFILE_FIELDS = frozenset({"display_name", "preferred_name", "persona", "timezone", "locale", "bio", "style"})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_secret_path(rel_path: str) -> bool:
    return any(_SECRET_FILE_RE.search(part) for part in Path(rel_path).parts)


def scrub_text(text: str) -> tuple[str, int]:
    cleaned, hits = text, 0
    for pattern in _SECRET_VALUE_PATTERNS:
        cleaned, count = pattern.subn("[REDACTED_SECRET]", cleaned)
        hits += count
    return cleaned, hits


def _scrub_value(val: Any) -> tuple[Any, int]:
    if isinstance(val, str):
        return scrub_text(val)
    if isinstance(val, Mapping):
        return scrub_mapping(val)
    if isinstance(val, list):
        items, hits = [], 0
        for item in val:
            cleaned, n = _scrub_value(item)
            items.append(cleaned)
            hits += n
        return items, hits
    return val, 0


def scrub_mapping(data: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    out: dict[str, Any] = {}
    hits = 0
    for key, val in data.items():
        if any(frag in str(key).lower() for frag in _SECRET_KEY_FRAGS):
            hits += 1
            continue
        cleaned, n = _scrub_value(val)
        out[str(key)] = cleaned
        hits += n
    return out, hits


def open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    """Strictly open a SQLite file in URI read-only mode (never writes/creates WAL)."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def discover_schema(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Version-aware schema discovery using `PRAGMA table_info`."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    schema: dict[str, list[str]] = {}
    for (table,) in rows:
        safe_ident = str(table).replace('"', '""')
        schema[str(table)] = [str(r["name"]) for r in conn.execute(f'PRAGMA table_info("{safe_ident}")').fetchall()]
    return schema


def _pick_col(row: sqlite3.Row, cols: set[str], candidates: Sequence[str], default: Any = "") -> Any:
    for name in candidates:
        if name in cols and row[name] is not None:
            return row[name]
    return default


def _to_float_ts(val: Any, fallback: float) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str) and val.strip():
        try:
            return float(val)
        except ValueError:
            return fallback
    return fallback


@dataclass(frozen=True)
class ImportInventory:
    """Structured read-only inventory produced by dry-run or pre-import scan."""

    source_dir: str
    discovered_schemas: dict[str, dict[str, list[str]]]
    counts: dict[str, int]
    excluded_secret_files: tuple[str, ...]
    scrubbed_secret_matches: int
    executable_skills: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["excluded_secret_files"] = list(self.excluded_secret_files)
        d["executable_skills"] = list(self.executable_skills)
        d["warnings"] = list(self.warnings)
        return d


@dataclass(frozen=True)
class IntegrityVerificationReport:
    """Post-import integrity report checking DB integrity, counts, and SHA-256 digests."""

    ok: bool
    sqlite_integrity_ok: bool
    expected_counts: dict[str, int]
    actual_counts: dict[str, int]
    checksum_mismatches: tuple[str, ...]
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["checksum_mismatches"] = list(self.checksum_mismatches)
        d["errors"] = list(self.errors)
        return d


@dataclass(frozen=True)
class ImportReport:
    """Complete result of a Hermes import or dry-run inventory scan."""

    dry_run: bool
    inventory: ImportInventory
    imported_counts: dict[str, int] = field(default_factory=dict)
    skipped_duplicates: dict[str, int] = field(default_factory=dict)
    identity_preserved: bool = True
    identity_action: str = "not_run"
    verification: IntegrityVerificationReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "inventory": self.inventory.to_dict(),
            "imported_counts": dict(self.imported_counts),
            "skipped_duplicates": dict(self.skipped_duplicates),
            "identity_preserved": self.identity_preserved,
            "identity_action": self.identity_action,
            "verification": self.verification.to_dict() if self.verification else None,
        }


@dataclass
class ScannedBundle:
    """In-memory read-only snapshot of all importable Hermes records."""

    inventory: ImportInventory
    sessions: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    projects: list[dict[str, Any]]
    project_links: list[tuple[str, str]]
    cron_jobs: list[dict[str, Any]]
    profile_data: dict[str, Any]
    memory_docs: list[dict[str, Any]]
    skills: list[dict[str, Any]]


def _scan_state_db(
    db_path: Path, schemas: dict[str, dict[str, list[str]]], warnings: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    if not db_path.is_file():
        return [], [], 0
    sessions, messages, hits, now = [], [], 0, time.time()
    conn = open_readonly_sqlite(db_path)
    try:
        schema = discover_schema(conn)
        schemas["state.db"] = schema
        if "sessions" in schema:
            cols = set(schema["sessions"])
            for row in conn.execute("SELECT * FROM sessions").fetchall():
                raw_id = str(_pick_col(row, cols, ("session_id", "id", "uuid"), "")).strip()
                if not raw_id:
                    continue
                title, n = scrub_text(str(_pick_col(row, cols, ("title", "name"), "Imported Session")))
                hits += n
                sessions.append({
                    "source_key": f"hermes:session:{raw_id}",
                    "target_id": f"hermes_{_SAFE_NAME_RE.sub('_', raw_id)[:64]}",
                    "raw_id": raw_id, "title": title,
                    "workspace": str(_pick_col(row, cols, ("workspace", "cwd", "root_path"), "")),
                    "status": str(_pick_col(row, cols, ("status",), "idle")),
                    "created_at": _to_float_ts(_pick_col(row, cols, ("created_at", "started_at"), now), now),
                    "updated_at": _to_float_ts(_pick_col(row, cols, ("updated_at", "created_at"), now), now),
                })
        if "messages" in schema:
            cols = set(schema["messages"])
            for idx, row in enumerate(conn.execute("SELECT * FROM messages").fetchall()):
                sid = str(_pick_col(row, cols, ("session_id", "conversation_id"), "")).strip()
                if not sid:
                    continue
                msg_id = str(_pick_col(row, cols, ("id", "message_id"), idx))
                content, n = scrub_text(str(_pick_col(row, cols, ("content", "text", "body"), "")))
                hits += n
                messages.append({
                    "source_key": f"hermes:message:{sid}:{msg_id}",
                    "session_target_id": f"hermes_{_SAFE_NAME_RE.sub('_', sid)[:64]}",
                    "role": str(_pick_col(row, cols, ("role", "sender"), "user")),
                    "content": content,
                    "created_at": _to_float_ts(_pick_col(row, cols, ("created_at", "timestamp"), now), now),
                })
    except sqlite3.DatabaseError as exc:
        warnings.append(f"state.db unreadable: {exc}")
    finally:
        conn.close()
    return sessions, messages, hits


def _scan_projects_db(
    db_path: Path, schemas: dict[str, dict[str, list[str]]], warnings: list[str]
) -> tuple[list[dict[str, Any]], list[tuple[str, str]], int]:
    if not db_path.is_file():
        return [], [], 0
    projects, links, hits, now = [], [], 0, time.time()
    conn = open_readonly_sqlite(db_path)
    try:
        schema = discover_schema(conn)
        schemas["projects.db"] = schema
        if "projects" in schema:
            cols = set(schema["projects"])
            for row in conn.execute("SELECT * FROM projects").fetchall():
                raw_id = str(_pick_col(row, cols, ("project_id", "id"), "")).strip()
                if not raw_id:
                    continue
                name, n1 = scrub_text(str(_pick_col(row, cols, ("name", "title"), raw_id)))
                instr, n2 = scrub_text(str(_pick_col(row, cols, ("instructions", "system_prompt", "description"), "")))
                hits += n1 + n2
                pinned = _pick_col(row, cols, ("pinned_files_json", "pinned_files"), "[]")
                scope = str(_pick_col(row, cols, ("memory_scope",), "shared"))
                projects.append({
                    "source_key": f"hermes:project:{raw_id}",
                    "target_id": f"hermes_proj_{_SAFE_NAME_RE.sub('_', raw_id)[:60]}",
                    "name": name, "instructions": instr,
                    "root_path": str(_pick_col(row, cols, ("root_path", "path", "workspace"), "")),
                    "pinned_files_json": pinned if isinstance(pinned, str) else json.dumps(pinned),
                    "memory_scope": scope if scope in ("shared", "project_only", "off") else "shared",
                    "created_at": _to_float_ts(_pick_col(row, cols, ("created_at",), now), now),
                    "updated_at": _to_float_ts(_pick_col(row, cols, ("updated_at", "created_at"), now), now),
                })
        if "project_sessions" in schema:
            cols = set(schema["project_sessions"])
            for row in conn.execute("SELECT * FROM project_sessions").fetchall():
                pid = str(_pick_col(row, cols, ("project_id",), "")).strip()
                sid = str(_pick_col(row, cols, ("session_id",), "")).strip()
                if pid and sid:
                    links.append((f"hermes_proj_{_SAFE_NAME_RE.sub('_', pid)[:60]}", f"hermes_{_SAFE_NAME_RE.sub('_', sid)[:64]}"))
    except sqlite3.DatabaseError as exc:
        warnings.append(f"projects.db unreadable: {exc}")
    finally:
        conn.close()
    return projects, links, hits


def _scan_cron_jobs(source_dir: Path, warnings: list[str]) -> tuple[list[dict[str, Any]], int]:
    jobs, hits = [], 0
    for rel in ("cron/jobs.json", "jobs.json"):
        cand = source_dir / rel
        if not cand.is_file():
            continue
        try:
            raw = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warnings.append(f"{rel} unreadable: {exc}")
            continue
        items = raw.get("jobs", []) if isinstance(raw, Mapping) else (raw if isinstance(raw, list) else [])
        for idx, item in enumerate(items):
            if not isinstance(item, Mapping):
                continue
            cleaned, n = scrub_mapping(item)
            hits += n
            raw_id = str(cleaned.get("job_id") or cleaned.get("id") or f"job_{idx}").strip()
            prompt = str(cleaned.get("prompt") or cleaned.get("command") or cleaned.get("task") or "").strip()
            if not prompt:
                continue
            jobs.append({
                "source_key": f"hermes:cron:{raw_id}",
                "target_id": f"hermes_job_{_SAFE_NAME_RE.sub('_', raw_id)[:60]}",
                "name": str(cleaned.get("name") or raw_id), "prompt": prompt,
                "cron_expr": str(cleaned.get("cron_expr") or cleaned.get("schedule") or cleaned.get("cron") or "").strip() or None,
                "interval_s": cleaned.get("interval_s"),
                "original_enabled": bool(cleaned.get("enabled", False)),
            })
        break
    return jobs, hits


def _scan_profile_and_memory(
    source_dir: Path, excluded: list[str], warnings: list[str]
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    profile: dict[str, Any] = {}
    hits = 0
    for name in ("profile.json", "identity.json", "config.json"):
        path = source_dir / name
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warnings.append(f"{name} unreadable: {exc}")
            continue
        if isinstance(raw, Mapping):
            cleaned, n = scrub_mapping(raw)
            hits += n
            for k, v in cleaned.items():
                if k in _ALLOWED_PROFILE_FIELDS and k not in profile:
                    profile[k] = v
    docs: list[dict[str, Any]] = []
    candidates = [source_dir / n for n in ("MEMORY.md", "USER.md") if (source_dir / n).is_file()]
    mem_dir = source_dir / "memory"
    if mem_dir.is_dir():
        candidates.extend(sorted(p for p in mem_dir.rglob("*.md") if p.is_file()))
    for doc in candidates:
        rel = doc.relative_to(source_dir).as_posix()
        if is_secret_path(rel):
            excluded.append(rel)
            continue
        text, n = scrub_text(doc.read_text(encoding="utf-8", errors="replace"))
        hits += n
        docs.append({"source_key": f"hermes:memory:{rel}", "rel_path": rel, "content": text, "sha256": sha256_text(text)})
    return profile, docs, hits


def _scan_one_skill(entry: Path, source_dir: Path, excluded: list[str]) -> tuple[dict[str, Any] | None, int]:
    files: list[tuple[str, bytes]] = []
    is_exec, hits = False, 0
    src_files = [entry] if entry.is_file() else sorted(p for p in entry.rglob("*") if p.is_file())
    for fpath in src_files:
        rel_full = fpath.relative_to(source_dir).as_posix()
        if is_secret_path(rel_full):
            excluded.append(rel_full)
            continue
        rel_in = fpath.name if entry.is_file() else fpath.relative_to(entry).as_posix()
        raw = fpath.read_bytes()
        if fpath.suffix.lower() in _EXECUTABLE_EXTS or raw.startswith(b"#!") or bool(fpath.stat().st_mode & 0o111):
            is_exec = True
        try:
            cleaned, n = scrub_text(raw.decode("utf-8"))
            hits += n
            raw = cleaned.encode("utf-8")
        except UnicodeDecodeError:
            logger.debug("Binary skill file skipped from UTF-8 scrub: %s", rel_in)
        files.append((rel_in, raw))
    if not files:
        return None, hits
    digest = hashlib.sha256()
    for rel_name, payload in files:
        digest.update(rel_name.encode("utf-8") + b"\x00" + payload + b"\x00")
    safe_name = _SAFE_NAME_RE.sub("_", entry.stem if entry.is_file() else entry.name).strip("._") or "skill"
    return {
        "source_key": f"hermes:skill:{entry.name}",
        "skill_id": f"hermes_skill_{safe_name}_{digest.hexdigest()[:8]}",
        "name": safe_name, "executable": is_exec, "files": files, "sha256": digest.hexdigest(),
    }, hits


def _scan_skills(source_dir: Path, excluded: list[str]) -> tuple[list[dict[str, Any]], list[str], int]:
    skills_dir = source_dir / "skills"
    if not skills_dir.is_dir():
        return [], [], 0
    skills, exec_names, hits = [], [], 0
    for entry in sorted(skills_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        rel = entry.relative_to(source_dir).as_posix()
        if is_secret_path(rel):
            excluded.append(rel)
            continue
        sk, n = _scan_one_skill(entry, source_dir, excluded)
        hits += n
        if sk is not None:
            skills.append(sk)
            if sk["executable"]:
                exec_names.append(sk["name"])
    return skills, exec_names, hits


def scan_hermes_source(source_dir: Path) -> ScannedBundle:
    """Perform a strictly read-only scan of a Hermes state directory."""
    if not source_dir.is_dir():
        raise FileNotFoundError(f"Hermes source directory does not exist: {source_dir}")
    excluded = [
        p.relative_to(source_dir).as_posix()
        for p in sorted(source_dir.rglob("*"))
        if p.is_file() and is_secret_path(p.relative_to(source_dir).as_posix())
    ]
    warnings: list[str] = []
    schemas: dict[str, dict[str, list[str]]] = {}
    sessions, messages, h1 = _scan_state_db(source_dir / "state.db", schemas, warnings)
    projects, links, h2 = _scan_projects_db(source_dir / "projects.db", schemas, warnings)
    cron_jobs, h3 = _scan_cron_jobs(source_dir, warnings)
    profile, memory_docs, h4 = _scan_profile_and_memory(source_dir, excluded, warnings)
    skills, exec_skills, h5 = _scan_skills(source_dir, excluded)
    inv = ImportInventory(
        source_dir=str(source_dir), discovered_schemas=schemas,
        counts={
            "sessions": len(sessions), "messages": len(messages), "projects": len(projects),
            "cron_jobs": len(cron_jobs), "memory_docs": len(memory_docs),
            "skills": len(skills), "profile_fields": len(profile),
        },
        excluded_secret_files=tuple(sorted(set(excluded))),
        scrubbed_secret_matches=h1 + h2 + h3 + h4 + h5,
        executable_skills=tuple(sorted(exec_skills)), warnings=tuple(warnings),
    )
    return ScannedBundle(inv, sessions, messages, projects, links, cron_jobs, profile, memory_docs, skills)


__all__ = [
    "ImportInventory",
    "ImportReport",
    "IntegrityVerificationReport",
    "ScannedBundle",
    "discover_schema",
    "is_secret_path",
    "open_readonly_sqlite",
    "scan_hermes_source",
    "scrub_mapping",
    "scrub_text",
    "sha256_text",
]
