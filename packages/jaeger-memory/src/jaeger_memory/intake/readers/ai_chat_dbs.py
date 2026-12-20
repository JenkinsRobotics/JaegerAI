"""SQLite-store adapters for the AI-chat reader (plus GPT4All's binary chat files, metadata only).

Every store is opened through ``base.open_sqlite_readonly`` (``mode=ro`` + ``query_only``; a live WAL is
snapshotted to a private temp directory, so intake never creates -wal/-shm files beside a foreign app).
Only transcript tables are queried; auth/user/token tables and credential files next to a store are
never touched. Schemas marked "public-docs" come from the vendor's public documentation/upstream
source and use column-name detection so a column rename degrades to "skipped", never to a crash.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterator

from .ai_chat_model import RawChat, Record, ScanContext
from .base import ROLES, file_link, iter_json_lines, open_sqlite_readonly, stamp, text_of, walk_files

APPS = "Library/Application Support"


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table.replace(chr(34), chr(34) * 2)}")')]


def _pick(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    lowered = {column.lower(): column for column in columns}
    return next((lowered[c] for c in candidates if c in lowered), None)


def _rows(conn: sqlite3.Connection, table: str, columns: list[str], order: str | None = None) -> Iterator[sqlite3.Row]:
    names = ",".join(f'"{column}"' for column in columns)
    sql = f'SELECT {names} FROM "{table}"' + (f' ORDER BY "{order}"' if order else "")
    for row in conn.execute(sql):
        yield row


def _load(value: Any) -> Any:
    if isinstance(value, (dict, list)) or value is None:
        return value
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _deep_text(value: Any, depth: int = 0) -> str:
    """Text from a nested event payload: the first string found under text/content/value/message keys."""
    if depth > 3:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(piece for piece in (_deep_text(item, depth + 1) for item in value[:50]) if piece)
    if isinstance(value, dict):
        for key in ("text", "content", "value", "message", "parts", "data"):
            inner = value.get(key)
            if inner is not None:
                found = _deep_text(inner, depth + 1)
                if found:
                    return found
    return ""


def _table_chats(ctx: ScanContext, path: Path, table: str, *, role: str | None, contents: tuple[str, ...],
                at: str | None, session: str | None, title: str | None = None, created: str | None = None,
                kind: str = "transcript") -> Iterator[RawChat]:
    """Group one transcript-like table into RawChat objects per session, skipping non-dialogue rows.

    ``contents`` lists candidate text columns in priority order (for example content, then event_json)."""
    groups: dict[str, list[Record]] = {}
    titles: dict[str, Any] = {}
    starts: dict[str, Any] = {}
    with open_sqlite_readonly(path) as conn:
        if table not in _tables(conn):
            ctx.stats.skipped(f"missing_table_{table}")
            return
        wanted = [column for column in (session, role, *contents, at, title, created) if column]
        for row in _rows(conn, table, wanted):
            data = dict(zip(wanted, tuple(row)))
            raw_role = data.get(role) if role else None
            role_name = ROLES.get(str(raw_role).lower()) if isinstance(raw_role, str) else None
            text = next((found for found in (_deep_text(_load(data.get(column))) for column in contents if column) if found), "")
            if role_name not in ("user", "assistant") or not text.strip():
                continue
            key = str(data.get(session) or "conversation") if session else "conversation"
            when = stamp(data.get(at)) if at else None
            groups.setdefault(key, []).append(Record(None, None, role_name, when, text))
            if title and data.get(title) and key not in titles:
                titles[key] = data[title]
            if created and data.get(created) and key not in starts:
                starts[key] = data[created]
    for key, records in groups.items():
        label = str(titles[key]) if titles.get(key) is not None else ""
        yield RawChat(key, title=label, created=starts.get(key), records=records,
                      link=f"{file_link(path)}#{table}/{key}", path=path, kind=kind, extra={"store": table})


def _dbs(ctx: ScanContext, directory: str, pattern: str) -> Iterator[Path]:
    for path in walk_files(ctx.home / directory, pattern, ctx.stats):
        if not ctx.use_db(path):
            continue
        yield path


def read_cursor(ctx: ScanContext) -> Iterator[RawChat]:
    """Cursor: ~/.cursor/projects/*/agent-transcripts/**/*.jsonl and state.vscdb composer/bubble keys (never auth:*)."""
    for path in walk_files(ctx.home / ".cursor/projects", "*/agent-transcripts/**/*.jsonl", ctx.stats):
        if not ctx.use(path):
            continue
        records = [Record(None, None, row.get("role"), row.get("timestamp"), text_of((row.get("message") or {}).get("content")))
                   for row in iter_json_lines(path, ctx.stats) if isinstance(row.get("message"), dict)]
        yield RawChat(path.stem, records=records, link=file_link(path, path.stem), path=path)
    for path in _dbs(ctx, f"{APPS}/Cursor/User", "globalStorage/state.vscdb"):
        try:
            with open_sqlite_readonly(path) as conn:
                if "cursorDiskKV" not in _tables(conn):
                    ctx.stats.skipped("missing_table_cursorDiskKV")
                    continue
                ids = {key.removeprefix("composerData:") for key, in conn.execute(
                    "SELECT key FROM cursorDiskKV WHERE key GLOB 'composerData:*'")}
                ids.update(key.split(":")[1] for key, in conn.execute(
                    "SELECT key FROM cursorDiskKV WHERE key GLOB 'bubbleId:*:*'"))
                for sid in sorted(ids):
                    chat = _cursor_chat(conn, sid)
                    if chat is not None:
                        yield RawChat(sid, title=str(chat.get("name") or ""), created=chat.get("createdAt"),
                                      updated=chat.get("lastUpdatedAt"), records=chat["records"],
                                      link=f"{file_link(path)}#composerData:{sid}", path=path)
        except (sqlite3.Error, ValueError, TypeError) as err:
            ctx.stats.skipped("unreadable")
            ctx.stats[f"last_error:{type(err).__name__}"] += 1


def _cursor_chat(conn: sqlite3.Connection, sid: str) -> dict | None:
    row = conn.execute("SELECT value FROM cursorDiskKV WHERE key=?", ("composerData:" + sid,)).fetchone()
    chat = _load(row[0]) if row else {}
    chat = chat if isinstance(chat, dict) else {}
    order = {b.get("bubbleId"): i for i, b in enumerate(chat.get("fullConversationHeadersOnly") or []) if isinstance(b, dict)}
    records = []
    for key, raw in conn.execute("SELECT key, value FROM cursorDiskKV WHERE key GLOB ?", (f"bubbleId:{sid}:*",)):
        bubble = _load(raw)
        if isinstance(bubble, dict) and bubble.get("type") in (1, 2):
            records.append(Record(bubble.get("bubbleId"), None, "user" if bubble["type"] == 1 else "assistant",
                                  bubble.get("createdAt"), text_of(bubble.get("text"))))
    if not records:
        return None
    records.sort(key=lambda m: (order.get(m.id, len(order)), stamp(m.at) or 0))
    return {"records": records, "name": chat.get("name"), "createdAt": chat.get("createdAt"), "lastUpdatedAt": chat.get("lastUpdatedAt")}


def _opencode_records(conn: sqlite3.Connection, sid: str) -> list[Record]:
    """Ordered user/assistant records of one session: the text parts of each message (synthetic/ignored parts dropped)."""
    records = []
    for mid, when, data in conn.execute("SELECT id,time_created,data FROM message WHERE session_id=? ORDER BY time_created,id", (sid,)):
        message = _load(data)
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        body = []
        for raw, in conn.execute("SELECT data FROM part WHERE message_id=? ORDER BY time_created,id", (mid,)):
            part = _load(raw)
            if (isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
                    and not (part.get("synthetic") or part.get("ignored"))):
                body.append(part["text"])
        if body:
            records.append(Record(mid, None, message["role"], when, "\n".join(body)))
    return records


def read_opencode(ctx: ScanContext) -> Iterator[RawChat]:
    """~/.local/share/opencode/opencode.db: session, message, part (text parts only; auth.json beside it is never opened)."""
    for path in _dbs(ctx, ".local/share/opencode", "opencode.db"):
        try:
            with open_sqlite_readonly(path) as conn:
                if not {"session", "message", "part"} <= _tables(conn):
                    ctx.stats.skipped("missing_table_opencode")
                    continue
                for sid, title, created, updated in conn.execute("SELECT id,title,time_created,time_updated FROM session"):
                    records = _opencode_records(conn, sid)
                    if records:
                        yield RawChat(sid, title=str(title or ""), created=created, updated=updated, records=records,
                                      link=f"{file_link(path)}#session/{sid}", path=path)
        except (sqlite3.Error, ValueError, TypeError) as err:
            ctx.stats.skipped("unreadable")
            ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_ollama(ctx: ScanContext) -> Iterator[RawChat]:
    """Ollama app db.sqlite: chats + messages (users table and attachment blobs are never selected)."""
    for path in _dbs(ctx, f"{APPS}/Ollama", "db.sqlite"):
        try:
            with open_sqlite_readonly(path) as conn:
                if not {"chats", "messages"} <= _tables(conn):
                    ctx.stats.skipped("missing_table_ollama")
                    continue
                titles = {row[0]: (row[1], row[2]) for row in conn.execute("SELECT id,title,created_at FROM chats")}
                groups: dict[Any, list[Record]] = {}
                for chat_id, role, content, thinking, created, updated in conn.execute(
                        "SELECT chat_id,role,content,thinking,created_at,updated_at FROM messages ORDER BY updated_at,id"):
                    body = text_of(content)
                    if ROLES.get(str(role).lower()) not in ("user", "assistant") or not body.strip():
                        continue
                    groups.setdefault(chat_id, []).append(Record(None, None, role, created, body))
                for chat_id, records in groups.items():
                    title, created = titles.get(chat_id, ("", None))
                    yield RawChat(str(chat_id), title=str(title or ""), created=created, updated=records[-1].at,
                                  records=records, link=f"{file_link(path)}#messages/{chat_id}", path=path)
        except (sqlite3.Error, ValueError, TypeError) as err:
            ctx.stats.skipped("unreadable")
            ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_anythingllm(ctx: ScanContext) -> Iterator[RawChat]:
    """anythingllm.db: workspace_chats grouped per workspace thread (.env with API keys sits beside it and is never opened)."""
    for path in _dbs(ctx, f"{APPS}/anythingllm-desktop/storage", "anythingllm.db"):
        try:
            with open_sqlite_readonly(path) as conn:
                if "workspace_chats" not in _tables(conn):
                    ctx.stats.skipped("missing_table_workspace_chats")
                    continue
                columns = _columns(conn, "workspace_chats")
                thread = _pick(columns, ("thread_id", "threadid"))
                wanted = [c for c in ("id", "workspace_id", "thread_id", "prompt", "response", "createdAt") if c in columns]
                groups: dict[str, list[Record]] = {}
                order: dict[str, Any] = {}
                for index, row in enumerate(_rows(conn, "workspace_chats", wanted, "id" if "id" in columns else None)):
                    data = dict(zip(wanted, tuple(row)))
                    answer = _load(data.get("response"))
                    answer = text_of(answer.get("text") if isinstance(answer, dict) else answer)
                    key = f"{data.get('workspace_id')}/{data.get(thread) if thread else ''}"
                    when = stamp(data.get("createdAt"))
                    order.setdefault(key, when)
                    groups[key] = groups.get(key, []) + [Record(f"{index}-user", None, "user", when, text_of(data.get("prompt"))),
                                                          Record(f"{index}-assistant", None, "assistant", when, answer)]
                for key, records in groups.items():
                    yield RawChat(key, created=order.get(key), records=records, link=f"{file_link(path)}#workspace_chats/{key}", path=path)
        except (sqlite3.Error, ValueError, TypeError) as err:
            ctx.stats.skipped("unreadable")
            ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_openclaw(ctx: ScanContext) -> Iterator[RawChat]:
    """OpenClaw: per-agent openclaw-agent.sqlite / state/openclaw.sqlite transcript tables and legacy session JSONL."""
    for path in _dbs(ctx, ".openclaw/agents", "*/agent/openclaw-agent.sqlite"):
        yield from _openclaw_db(ctx, path)
    for path in _dbs(ctx, ".openclaw/state", "openclaw.sqlite"):
        yield from _openclaw_db(ctx, path)
    for path in walk_files(ctx.home / ".openclaw/agents", "*/sessions/*.jsonl", ctx.stats):
        if not ctx.use(path):
            continue
        records = []
        for row in iter_json_lines(path, ctx.stats):
            message = row.get("message")
            message = message if isinstance(message, dict) else {}
            records.append(Record(row.get("id"), None, row.get("role") or message.get("role"), row.get("timestamp"),
                                 text_of(message.get("content")) or text_of(row.get("content"))))
        yield RawChat(path.stem, records=records, link=file_link(path, path.stem), path=path)


def _openclaw_db(ctx: ScanContext, path: Path) -> Iterator[RawChat]:
    try:
        with open_sqlite_readonly(path) as conn:
            names = _tables(conn)
            table = next((t for t in sorted(names) if "transcript" in t.lower()), None)
            if table is None:
                ctx.stats.skipped("missing_table_transcript_events")
                return
            columns = _columns(conn, table)
            yield from _table_chats(ctx, path, table, role=_pick(columns, ("role", "type", "kind", "event_type", "author")),
                                    contents=tuple(column for column in (
                                        _pick(columns, ("content", "text")), _pick(columns, ("event_json", "payload")),
                                        _pick(columns, ("message", "data"))) if column),
                                    at=_pick(columns, ("ts", "timestamp", "created_at", "created", "time")),
                                    session=_pick(columns, ("session_key", "session_id", "sessionid", "session", "chat_id")))
    except (sqlite3.Error, ValueError, TypeError) as err:
        ctx.stats.skipped("unreadable")
        ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_hermes(ctx: ScanContext) -> Iterator[RawChat]:
    """Hermes state.db (default profile and ~/.hermes/profiles/*/state.db): sessions + messages; .env, auth.json and kanban.db are never opened."""
    for path in _dbs(ctx, ".hermes", "state.db"):
        yield from _hermes_db(ctx, path)
    for path in _dbs(ctx, ".hermes/profiles", "*/state.db"):
        yield from _hermes_db(ctx, path)


def _hermes_db(ctx: ScanContext, path: Path) -> Iterator[RawChat]:
    try:
        with open_sqlite_readonly(path) as conn:
            if not {"sessions", "messages"} <= _tables(conn):
                ctx.stats.skipped("missing_table_hermes_sessions")
                return
            sc, mc = _columns(conn, "sessions"), _columns(conn, "messages")
            sid, title, started, source = (_pick(sc, ("id", "session_id")), _pick(sc, ("title", "name")),
                                          _pick(sc, ("started_at", "created_at")), _pick(sc, ("source",)))
            msid, role, content, at = (_pick(mc, ("session_id", "session")), _pick(mc, ("role", "type")),
                                       _pick(mc, ("content", "text", "message")), _pick(mc, ("timestamp", "created_at", "ts", "time")))
            if not all((sid, role, content)):
                ctx.stats.skipped("unsupported_schema_hermes")
                return
            meta = {row[0]: (row[1], row[2], row[3]) for row in conn.execute(
                f'SELECT "{sid}",{", ".join(chr(34) + c + chr(34) for c in (title or sid, started or sid, source or sid))} FROM sessions')}
            groups: dict[Any, list[Record]] = {}
            for row in _rows(conn, "messages", [c for c in (msid, role, content, at) if c], at or role):
                data = dict(zip([c for c in (msid, role, content, at) if c], tuple(row)))
                role_name = ROLES.get(str(data.get(role)).lower()) if isinstance(data.get(role), str) else None
                body = text_of(data.get(content))
                if role_name not in ("user", "assistant") or not body.strip():
                    continue
                groups.setdefault(data.get(msid), []).append(Record(None, None, role_name, stamp(data.get(at)) if at else None, body))
            for key, records in groups.items():
                name, begin, origin = meta.get(key, (None, None, None))
                yield RawChat(str(key), title=str(name or ""), created=begin, records=records,
                              link=f"{file_link(path)}#messages/{key}", path=path, extra={"profile": path.parent.name, "origin": origin})
    except (sqlite3.Error, ValueError, TypeError) as err:
        ctx.stats.skipped("unreadable")
        ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_chatgpt_desktop(ctx: ScanContext) -> Iterator[RawChat]:
    """ChatGPT desktop (com.openai.codex) ~/.codex/sqlite/codex-dev.db local_thread_catalog: titles and dates only.

    ChatGPT-mode transcripts live server-side; this store holds the catalog (id, title, updated) so a
    conversation can be cited and dated. Full text only ever comes from a user-exported ZIP, which the
    Gateway's existing archive import already handles.
    """
    for path in _dbs(ctx, ".codex/sqlite", "codex-dev.db"):
        try:
            with open_sqlite_readonly(path) as conn:
                if "local_thread_catalog" not in _tables(conn):
                    ctx.stats.skipped("missing_table_local_thread_catalog")
                    continue
                columns = _columns(conn, "local_thread_catalog")
                kind = _pick(columns, ("source_kind", "kind", "source"))
                fields = [c for c in (kind, _pick(columns, ("id", "thread_id", "conversation_id")), _pick(columns, ("title", "name")),
                                      _pick(columns, ("source_updated_at", "updated_at")), _pick(columns, ("source_created_at", "created_at"))) if c]
                where = f' WHERE "{kind}"=?' if kind else ""
                for row in conn.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in fields)} FROM local_thread_catalog{where}',
                                        ("chatgpt",) if kind else ()):
                    data = dict(zip(fields, tuple(row)))
                    title = data.get(_pick(columns, ("title", "name")))
                    sid = str(data.get(_pick(columns, ("id", "thread_id", "conversation_id"))) or title or "")
                    if not sid or not title:
                        continue
                    yield RawChat(sid, title=str(title), created=data.get(_pick(columns, ("source_created_at", "created_at"))),
                                  updated=data.get(_pick(columns, ("source_updated_at", "updated_at"))),
                                  link=f"{file_link(path)}#local_thread_catalog/{sid}", path=path, kind="catalog",
                                  extra={"note": "title-only catalog row; ChatGPT-mode text is server-side"})
        except (sqlite3.Error, ValueError, TypeError) as err:
            ctx.stats.skipped("unreadable")
            ctx.stats[f"last_error:{type(err).__name__}"] += 1


def read_gpt4all(ctx: ScanContext) -> Iterator[RawChat]:
    """GPT4All gpt4all-<uuid>.chat: Qt QDataStream binary (no verified layout yet) -> metadata-only rows.

    Indexes path, size and mtime so the conversation can be found and dated; a content parser is a
    follow-up once the format on the real Mac is confirmed (see REPORT).
    """
    for path in walk_files(ctx.home / APPS / "nomic.ai/GPT4All", "*.chat", ctx.stats):
        if not ctx.use(path):
            continue
        info = path.lstat()
        yield RawChat(path.stem, title=path.stem, created=info.st_mtime, records=[], link=file_link(path, path.stem), path=path,
                      kind="metadata", extra={"mtime": info.st_mtime, "bytes": info.st_size, "format": "qt-qdatastream"})


DB_TOOLS = (
    ("cursor", "repo", read_cursor),
    ("opencode", "repo", read_opencode),
    ("ollama", "public-docs (host schema check pending)", read_ollama),
    ("openclaw", "public-docs (host schema check pending)", read_openclaw),
    ("anythingllm", "public-docs (host schema check pending)", read_anythingllm),
    ("hermes", "public-docs (host schema check pending)", read_hermes),
    ("chatgpt-desktop", "public-docs (host schema check pending)", read_chatgpt_desktop),
    ("gpt4all", "public-docs; metadata-only until the binary layout is verified on the Mac", read_gpt4all),
)

__all__ = ["DB_TOOLS"]
