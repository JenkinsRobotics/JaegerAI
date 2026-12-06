"""Read-only provider history, reconciled transactionally in the Gateway database."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Iterator, Protocol
from zipfile import ZipFile

MAX_ZIP = 512 * 1024**2
MAX_SHARD = 128 * 1024**2
MAX_ATTACHMENT = 32 * 1024**2
_SHARD = re.compile(r"conversations(?:[-_]?\d+)?\.json", re.I)
_ROLLOUT = re.compile(r"rollout-[\w-]+\.jsonl", re.I)
LOCAL_PROVIDERS = frozenset({"codex", "claude-code", "claude-desktop", "gemini-cli", "antigravity", "cursor", "ares", "grok", "opencode"})
_LOCAL = re.compile(r"jaeger-local-([a-z-]+)-\d{4}\.json")
_FILE = re.compile(r"(?<![\w-])(file[-_][a-zA-Z0-9]+)(?![a-zA-Z0-9])")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_imports (
 id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, sha256 TEXT NOT NULL,
 imported_at REAL NOT NULL, audit_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversation_archive (
 id INTEGER PRIMARY KEY AUTOINCREMENT, batch INTEGER NOT NULL REFERENCES conversation_imports(id) ON DELETE CASCADE,
 provider TEXT NOT NULL, external_id TEXT NOT NULL, digest TEXT NOT NULL,
 title TEXT NOT NULL, created REAL, updated REAL, current_node TEXT, raw_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversation_archive_source ON conversation_archive(provider, external_id, id DESC);
CREATE INDEX IF NOT EXISTS conversation_archive_batch ON conversation_archive(batch);
CREATE TABLE IF NOT EXISTS conversation_archive_messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL REFERENCES conversation_archive(id) ON DELETE CASCADE,
 node TEXT NOT NULL, parent TEXT, role TEXT NOT NULL, created REAL, text TEXT NOT NULL, active INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS conversation_archive_revision ON conversation_archive_messages(revision, id);
CREATE TABLE IF NOT EXISTS conversation_archive_attachments (
 id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL REFERENCES conversation_archive(id) ON DELETE CASCADE,
 file_id TEXT NOT NULL, name TEXT NOT NULL, data BLOB NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS conversation_archive_fts USING fts5(text, content='conversation_archive_messages', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS conversation_archive_message_add AFTER INSERT ON conversation_archive_messages BEGIN
 INSERT INTO conversation_archive_fts(rowid,text) VALUES(new.id,new.text);
END;
CREATE TRIGGER IF NOT EXISTS conversation_archive_message_remove AFTER DELETE ON conversation_archive_messages BEGIN
 INSERT INTO conversation_archive_fts(conversation_archive_fts,rowid,text) VALUES('delete',old.id,old.text);
END;
"""


def _stamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value < 253402300800:
        return float(value)
    return None


@contextmanager
def _checked_export(path):
    with ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > 100_000 or len({i.filename for i in infos}) != len(infos):
            raise ValueError("ZIP has too many entries or duplicate member names.")
        if sum(i.file_size for i in infos) > 2 * 1024**3:
            raise ValueError("ZIP expands beyond the 2 GiB validation limit.")
        if archive.testzip() is not None:
            raise ValueError("ZIP failed its integrity check.")
        yield archive, infos


@dataclass
class Conversation:
    external_id: str
    title: str
    created: float | None
    updated: float | None
    current_node: str | None
    raw: str
    messages: list[tuple]
    branch_points: int
    archived: bool
    file_ids: set[str]


class ConversationAdapter(Protocol):
    provider: str
    def read(self, archive: ZipFile) -> Iterator[Conversation]: ...


class ChatGPTZip:
    provider = "chatgpt"

    def read(self, archive: ZipFile) -> Iterator[Conversation]:
        shards = [i for i in archive.infolist() if _SHARD.fullmatch(PurePosixPath(i.filename).name)]
        if not shards or sum(i.file_size for i in shards) > MAX_ZIP:
            raise ValueError("No supported conversation JSON files, or their expanded size exceeds 512 MiB.")
        for shard in shards:
            if shard.file_size > MAX_SHARD:
                raise ValueError("A conversation JSON shard exceeds 128 MiB.")
            conversations = json.loads(archive.read(shard))
            if not isinstance(conversations, list):
                raise ValueError("Expected a list of conversations in every shard.")
            for chat in conversations:
                yield self.normalize(chat)

    @staticmethod
    def normalize(chat: dict) -> Conversation:
        if not isinstance(chat, dict) or not isinstance(chat.get("mapping"), dict):
            raise ValueError("A conversation has no valid message tree.")
        key = chat.get("conversation_id") or chat.get("id")
        if not isinstance(key, str) or not key or len(key) > 512:
            raise ValueError("A conversation has no valid source ID.")
        mapping = chat["mapping"]
        current = chat.get("current_node")
        current = current if isinstance(current, str) else None
        active = set()
        cursor = current
        while cursor in mapping and cursor not in active:
            active.add(cursor)
            node = mapping[cursor]
            cursor = node.get("parent") if isinstance(node, dict) else None
            if not isinstance(cursor, str):
                break
        messages = []
        refs = set()
        branches = 0
        for node_id, node in mapping.items():
            if not isinstance(node, dict):
                raise ValueError("Invalid conversation tree node.")
            if isinstance(node.get("children"), list) and len(node["children"]) > 1:
                branches += 1
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            author = msg.get("author") or {}
            content = msg.get("content") or {}
            role = str(author.get("role") or "unknown") if isinstance(author, dict) else "unknown"
            parts = content.get("parts") or [] if isinstance(content, dict) else []
            text = "\n".join(p if isinstance(p, str) else p["text"] for p in parts
                             if isinstance(p, str) or (isinstance(p, dict) and isinstance(p.get("text"), str))) if isinstance(parts, list) else ""
            if not text and isinstance(content, dict) and isinstance(content.get("text"), str):
                text = content["text"]
            if isinstance(parts, list):
                for part in parts:
                    if isinstance(part, dict):
                        refs.update(_FILE.findall(str(part.get("asset_pointer") or "")))
            meta = msg.get("metadata") or {}
            if isinstance(meta, dict) and isinstance(meta.get("attachments"), list):
                for attachment in meta["attachments"]:
                    if isinstance(attachment, dict):
                        refs.update(_FILE.findall(str(attachment.get("id") or attachment.get("file_id") or "")))
            parent = node.get("parent")
            messages.append((node_id, parent if isinstance(parent, str) else None, role, _stamp(msg.get("create_time")), text, int(node_id in active)))
        # Undated IDE exports already supply graph/turn order. Do not lexically sort IDs.
        if messages and all(m[3] is not None for m in messages):
            messages.sort(key=lambda m: m[3])
        return Conversation(key, str(chat.get("title") or "Untitled")[:1000], _stamp(chat.get("create_time")),
                            _stamp(chat.get("update_time")), current, json.dumps(chat, sort_keys=True, ensure_ascii=True),
                            messages, branches, chat.get("is_archived") is True, refs)

class CodexZip:
    """User-selected rollouts only. Never reads config, tool output, or app credentials."""
    provider = "codex"

    def read(self, archive: ZipFile) -> Iterator[Conversation]:
        for member in archive.infolist():
            if not _ROLLOUT.fullmatch(PurePosixPath(member.filename).name):
                continue
            if member.file_size > MAX_SHARD:
                raise ValueError("A Codex rollout exceeds 128 MiB.")
            metadata = None
            messages = {}
            parent = None
            start = end = None
            title = ""
            with archive.open(member) as stream:
                while line := stream.readline(8 * 1024**2 + 1):
                    if len(line) > 8 * 1024**2:
                        raise ValueError("A Codex rollout line exceeds 8 MiB.")
                    try:
                        row = json.loads(line)
                    except ValueError:
                        raise ValueError("A Codex rollout contains invalid JSON.") from None
                    if not isinstance(row, dict) or not isinstance(payload := row.get("payload"), dict):
                        continue
                    kind = row.get("type")
                    if kind == "session_meta" and metadata is None:
                        metadata = payload.get("id")
                        continue
                    if kind != "response_item" or payload.get("type") != "message":
                        continue
                    role, parts = payload.get("role"), payload.get("content")
                    if role not in ("user", "assistant") or not isinstance(parts, list):
                        continue
                    texts = [p["text"] for p in parts if isinstance(p, dict)
                             and p.get("type") in ("input_text", "output_text") and isinstance(p.get("text"), str)]
                    if not texts:
                        continue
                    timestamp = row.get("timestamp")
                    try:
                        when = _stamp(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()) if isinstance(timestamp, str) else None
                    except (ValueError, OSError, OverflowError):
                        when = None
                    if when is not None:
                        start = min(start or when, when)
                        end = max(end or when, when)
                    node = str(len(messages) + 1)
                    messages[node] = {"parent": parent, "children": [], "message": {
                        "author": {"role": role}, "create_time": when, "content": {"parts": texts},
                    }}
                    if parent is not None:
                        messages[parent]["children"] = [node]
                    parent = node
                    if role == "user" and not title:
                        title = texts[0].split("\n", 1)[0][:120]
            if not isinstance(metadata, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", metadata):
                raise ValueError("A Codex rollout has no supported session ID.")
            if messages:
                yield ChatGPTZip.normalize({"id": metadata, "title": title or "Codex conversation",
                                            "create_time": start, "update_time": end, "current_node": parent, "mapping": messages})


class LocalHistoryZip:
    """Loss-controlled normalized exports created by Jaeger's local collector."""

    def __init__(self, provider: str):
        if provider not in LOCAL_PROVIDERS:
            raise ValueError("Unrecognized local conversation provider.")
        self.provider = provider

    def read(self, archive: ZipFile) -> Iterator[Conversation]:
        for member in archive.infolist():
            match = _LOCAL.fullmatch(member.filename)
            if not match or match.group(1) != self.provider:
                continue
            if member.file_size > MAX_SHARD:
                raise ValueError("A local history shard exceeds 128 MiB.")
            rows = json.loads(archive.read(member))
            if not isinstance(rows, list):
                raise ValueError("Expected a list of conversations in every local history shard.")
            for row in rows:
                yield ChatGPTZip.normalize(row)


class ConversationArchive:
    def __init__(self, gateway_store):
        self.store = gateway_store
        with self.store._lock, self.store._connect() as conn:
            conn.executescript(_SCHEMA)

    def reconcile(self, path, *, preview: bool, expected_sha256: str = "", adapter: ConversationAdapter | None = None) -> dict:
        digest = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        sha = digest.hexdigest()
        if not preview and expected_sha256 != sha:
            raise ValueError("The ZIP differs from the preview. Audit it again before importing.")
        with _checked_export(path) as (zipf, infos), (nullcontext() if preview else self.store._lock), self.store._connect() as conn:
            if adapter is None:
                has_chatgpt = any(_SHARD.fullmatch(PurePosixPath(i.filename).name) for i in infos)
                has_codex = any(_ROLLOUT.fullmatch(PurePosixPath(i.filename).name) for i in infos)
                local_sources = {m.group(1) for i in infos if (m := _LOCAL.fullmatch(i.filename))}
                if int(has_chatgpt) + int(has_codex) + len(local_sources) > 1:
                    raise ValueError("Import one source per ZIP.")
                adapter = LocalHistoryZip(local_sources.pop()) if local_sources else CodexZip() if has_codex else ChatGPTZip()
            if preview:
                conn.execute("BEGIN")
            files = {}
            ambiguous = set()
            inventory = {"memory": 0, "projects": 0, "custom_instructions": 0}
            for info in infos:
                if info.is_dir():
                    continue
                stem = PurePosixPath(info.filename).name
                normalized = info.filename.lower().replace("-", "_").replace(" ", "_")
                for tag in inventory:
                    inventory[tag] += int(tag in normalized)
                m = _FILE.match(stem)
                if m:
                    file_id = m.group(1)
                    if file_id in files:
                        ambiguous.add(file_id)
                    files[file_id] = info
            batch = None
            audit = dict(ok=True, sha256=sha, provider=adapter.provider, zip_entries=len(infos), integrity="verified",
                         conversations=0, messages=0, branch_points=0, archived=0, added=0, revised=0,
                         unchanged=0, older=0, attachments_available=0, attachments_unavailable=0,
                         attachments_imported=0, extras_inventory=inventory, earliest=None, latest=None)
            seen = {}
            attachment_bytes = 0
            for item in adapter.read(zipf):
                revision_digest = hashlib.sha256(item.raw.encode()).hexdigest()
                if item.external_id in seen:
                    if seen[item.external_id] != revision_digest:
                        raise ValueError("The ZIP contains conflicting copies of one conversation ID.")
                    continue
                seen[item.external_id] = revision_digest
                audit["conversations"] += 1
                audit["messages"] += len(item.messages)
                audit["branch_points"] += item.branch_points
                audit["archived"] += item.archived
                if item.created is not None:
                    audit["earliest"] = min(audit["earliest"] or item.created, item.created)
                last = item.updated or item.created
                if last is not None:
                    audit["latest"] = max(audit["latest"] or last, last)
                found = [(fid, files[fid]) for fid in sorted(item.file_ids) if fid in files and fid not in ambiguous
                         and files[fid].file_size <= MAX_ATTACHMENT]
                audit["attachments_available"] += len(found)
                audit["attachments_unavailable"] += len(item.file_ids) - len(found)
                # Attachment availability can improve in a later export even if the graph did not change.
                compound = hashlib.sha256(json.dumps([revision_digest, [(fid, i.CRC, i.file_size) for fid, i in found]]).encode()).hexdigest()
                prev = conn.execute("SELECT digest, updated FROM conversation_archive WHERE provider=? AND external_id=? ORDER BY id DESC LIMIT 1",
                                    (adapter.provider, item.external_id)).fetchone()
                if prev and prev["digest"] == compound:
                    audit["unchanged"] += 1
                    continue
                if prev and prev["updated"] and item.updated and prev["updated"] > item.updated:
                    audit["older"] += 1
                    continue
                audit["revised" if prev else "added"] += 1
                if preview:
                    continue
                if batch is None:
                    batch = conn.execute("INSERT INTO conversation_imports(provider,sha256,imported_at,audit_json) VALUES (?,?,?,?)",
                                         (adapter.provider, sha, time.time(), "{}")).lastrowid
                revision = conn.execute("""INSERT INTO conversation_archive(batch,provider,external_id,digest,title,created,updated,current_node,raw_json)
                                         VALUES(?,?,?,?,?,?,?,?,?)""",
                                        (batch, adapter.provider, item.external_id, compound, item.title, item.created, item.updated, item.current_node, item.raw)).lastrowid
                conn.executemany("INSERT INTO conversation_archive_messages(revision,node,parent,role,created,text,active) VALUES(?,?,?,?,?,?,?)",
                                 ((revision, *m) for m in item.messages))
                for fid, info in found:
                    attachment_bytes += info.file_size
                    if attachment_bytes > MAX_ZIP:
                        raise ValueError("Referenced attachments exceed the 512 MiB per-import limit.")
                    conn.execute("INSERT INTO conversation_archive_attachments(revision,file_id,name,data) VALUES(?,?,?,?)",
                                 (revision, fid, PurePosixPath(info.filename).name, zipf.read(info)))
                    audit["attachments_imported"] += 1
            if not audit["conversations"]:
                raise ValueError("No conversations found.")
            audit["batch"] = batch
            if batch is not None:
                conn.execute("UPDATE conversation_imports SET audit_json=? WHERE id=?", (json.dumps(audit), batch))
            return audit

    def batches(self) -> list[dict]:
        with self.store._connect() as conn:
            return [json.loads(row[0]) for row in conn.execute("SELECT audit_json FROM conversation_imports ORDER BY id DESC LIMIT 20")]

    def rollback(self, batch: int) -> bool:
        with self.store._lock, self.store._connect() as conn:
            return bool(conn.execute("DELETE FROM conversation_imports WHERE id=? AND id=(SELECT max(id) FROM conversation_imports)", (batch,)).rowcount)

    def search(self, query: str) -> list[dict]:
        terms = re.findall(r"\w+", query[:200])
        with self.store._connect() as conn:
            if not terms:
                rows = conn.execute("""SELECT a.id AS revision, a.title, a.updated, a.provider FROM conversation_archive a
                                      WHERE NOT EXISTS (SELECT 1 FROM conversation_archive n WHERE n.provider=a.provider
                                                       AND n.external_id=a.external_id AND n.id>a.id)
                                      ORDER BY coalesce(a.updated,a.created,0) DESC LIMIT 50""")
            else:
                rows = conn.execute("""SELECT a.id AS revision,a.title,a.provider,m.id AS message,m.role,m.created,
                                       snippet(conversation_archive_fts,0,'[',']','…',24) AS excerpt
                                       FROM conversation_archive_fts JOIN conversation_archive_messages m ON m.id=conversation_archive_fts.rowid
                                       JOIN conversation_archive a ON a.id=m.revision WHERE conversation_archive_fts MATCH ?
                                       AND NOT EXISTS (SELECT 1 FROM conversation_archive n WHERE n.provider=a.provider AND n.external_id=a.external_id AND n.id>a.id)
                                       ORDER BY bm25(conversation_archive_fts), m.id DESC LIMIT 50""",
                                    (" AND ".join(f'"{t}"' for t in terms[:12]),))
            return [dict(row) for row in rows]

    def read(self, revision: int, *, after: int = 0) -> dict | None:
        with self.store._connect() as conn:
            row = conn.execute("SELECT id,title,provider,external_id,created,updated,current_node FROM conversation_archive WHERE id=?", (revision,)).fetchone()
            if not row:
                return None
            messages = [dict(m) for m in conn.execute("""SELECT id,node,parent,role,created,text,active FROM conversation_archive_messages
                                                        WHERE revision=? AND id>? ORDER BY id LIMIT 101""", (revision, after))]
            return dict(row) | {
                "messages": messages[:100], "next_after": messages[99]["id"] if len(messages) > 100 else None,
                "revisions": [dict(r) for r in conn.execute("SELECT id,updated,batch FROM conversation_archive WHERE provider=? AND external_id=? ORDER BY id DESC LIMIT 100", (row["provider"], row["external_id"]))],
                "attachments": [dict(a) for a in conn.execute("SELECT id,file_id,name,length(data) AS bytes FROM conversation_archive_attachments WHERE revision=?", (revision,))],
            }

    def attachment(self, attachment_id: int):
        with self.store._connect() as conn:
            return conn.execute("SELECT name,data FROM conversation_archive_attachments WHERE id=?", (attachment_id,)).fetchone()

    def memory_source(self, message: int) -> dict | None:
        with self.store._connect() as conn:
            row = conn.execute("""SELECT a.provider, a.external_id, a.title, a.id AS revision,
                                  m.node, m.created FROM conversation_archive_messages m
                                  JOIN conversation_archive a ON a.id=m.revision
                                  WHERE m.id=? AND m.role='user' AND m.text<>''""", (message,)).fetchone()
            return dict(row) if row else None
