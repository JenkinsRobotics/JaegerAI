"""Synthetic fixture stores for the KI-4 intake tests: fake transcripts in each tool's documented shape.

Every builder writes only fake conversations (no real personal data) under a tmp "home" and returns
the facts a test checks: the conversation id, the expected epoch date, a unique search needle, the
file that a citation must point back at, and the store root that must stay untouched.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

APPS = "Library/Application Support"
WHEN_ISO = "2026-03-04T05:06:07Z"
WHEN_EPOCH = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc).timestamp()
WHEN_MS = int(WHEN_EPOCH * 1000)
UUID = "31034567-abcd-abcd-abcd-0123456789ab"
CREDENTIALS = ("auth.json", ".credentials.json", "oauth_creds.json", "Cookies", ".codex-global-state.json",
               ".env", "secrets.env", "token.json", "id_ed25519", "server.pem", "api_keys.json")
CANARY = "canary-CREDENTIAL-DO-NOT-READ-0f3a"


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def write_json(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def make_db(path: Path, statements: list[str], *, wal: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    if wal:
        # Stand in for a live app: leave a -wal file with frames and no -shm beside the database.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS _intake_probe (x)")
        conn.execute("INSERT INTO _intake_probe VALUES (1)")
        conn.commit()
        sidecar = path.with_name(path.name + "-wal")
        frames = sidecar.read_bytes()
        conn.close()
        sidecar.write_bytes(frames)
        return path
    conn.close()
    return path


def plant_credentials(root: Path) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    planted = []
    for name in CREDENTIALS:
        file = root / name
        file.write_text(CANARY, encoding="utf-8")
        planted.append(file)
    return planted


def needle(tool: str) -> str:
    return f"quokka-{tool}-servo-bus"


def _record(tool: str) -> dict:
    return {"id": UUID, "ts": WHEN_EPOCH, "needle": needle(tool)}


# ---- file stores (shapes already parsed by scripts/collect_local_ai_history.py) ----------------------------

def codex(home: Path) -> dict:
    root = home / ".codex"
    plant_credentials(root)
    path = write_jsonl(root / "sessions/2026/03/04" / f"rollout-2026-03-04T05-06-07-{UUID}.jsonl", [
        {"timestamp": WHEN_ISO, "type": "session_meta", "payload": {"id": UUID}},
        {"timestamp": WHEN_ISO, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "<environment_context>cwd=/nowhere</environment_context>"}]}},
        {"timestamp": WHEN_ISO, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": f"Pick a bus for the {needle('codex')}"}]}},
        {"timestamp": WHEN_ISO, "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Use the CAN bus; api_key=fixture_secret_value sk-abcdefghijklmnopqrstuvwxyz"}]}},
        {"timestamp": WHEN_ISO, "type": "event_msg", "payload": {"type": "agent_message", "message": "not a transcript row"}},
    ])
    return _record("codex") | {"path": path}


def claude_code(home: Path) -> dict:
    root = home / ".claude"
    plant_credentials(root)
    write_jsonl(root / "projects/-Users-me-proj" / f"{UUID}.jsonl", [
        {"type": "custom-title", "customTitle": "Bus choice", "sessionId": UUID},
        {"type": "user", "uuid": "root", "parentUuid": None, "sessionId": UUID, "timestamp": WHEN_ISO, "message": {"content": f"Question about {needle('claude-code')}"}},
        {"type": "assistant", "uuid": "tool", "parentUuid": "root", "sessionId": UUID, "timestamp": WHEN_ISO,
         "message": {"content": [{"type": "tool_use", "text": "omit me"}]}},
        {"type": "assistant", "uuid": "answer", "parentUuid": "tool", "sessionId": UUID, "timestamp": WHEN_ISO, "message": {"content": "CAN bus"}},
    ])
    write_jsonl(root / "projects/-Users-me-proj" / f"{UUID}/subagents" / "agent-1.jsonl", [
        {"type": "user", "uuid": "sub", "parentUuid": None, "sessionId": UUID, "timestamp": WHEN_ISO, "message": {"content": "subagent prompt"}},
    ])
    path = root / "projects/-Users-me-proj" / f"{UUID}.jsonl"
    return _record("claude-code") | {"path": path, "title": "Bus choice"}


def claude_desktop(home: Path) -> dict:
    base = home / APPS / "Claude"
    plant_credentials(base)
    path = write_jsonl(base / "local-agent-mode-sessions/acct/org/session" / ".claude/projects/slug" / f"{UUID}.jsonl", [
        {"type": "user", "uuid": "root", "parentUuid": None, "sessionId": UUID, "timestamp": WHEN_ISO,
         "message": {"content": f"Cowork task {needle('claude-desktop')}"}},
        {"type": "assistant", "uuid": "answer", "parentUuid": "root", "sessionId": UUID, "timestamp": WHEN_ISO, "message": {"content": "Done"}},
    ])
    return _record("claude-desktop") | {"path": path}


def gemini_cli(home: Path) -> dict:
    root = home / ".gemini"
    plant_credentials(root)
    chats = root / "tmp/abc123/chats"
    write_json(chats / "session-snap.json", {"sessionId": "session-snap", "summary": "Snapshot chat", "startTime": WHEN_ISO,
                                                "lastUpdated": WHEN_ISO, "messages": [
            {"id": "m1", "type": "user", "timestamp": WHEN_ISO, "content": f"Snapshot {needle('gemini-cli')}"},
            {"id": "m2", "type": "gemini", "timestamp": WHEN_ISO, "content": "model answer"}]})
    path = write_jsonl(chats / "session-journal.jsonl", [
        {"sessionId": "session-journal", "summary": "Journal chat", "startTime": WHEN_ISO, "messages": []},
        {"$set": {"lastUpdated": WHEN_ISO}},
        {"$push": {"messages": {"$each": [{"id": "j1", "type": "user", "timestamp": WHEN_ISO, "content": "Journal question"},
                                           {"id": "j2", "type": "model", "timestamp": WHEN_ISO, "content": f"Journal {needle('gemini-cli')}"}]}}},
    ])
    return _record("gemini-cli") | {"id": "session-journal", "path": path}


def antigravity(home: Path) -> dict:
    root = home / ".gemini"
    plant_credentials(root / "antigravity" / "plugin_data" / "x")
    logs = root / f"antigravity/brain/{UUID}/.system_generated/logs"
    write_jsonl(logs / "transcript.jsonl", [{"type": "USER_INPUT", "created_at": WHEN_ISO, "content": "truncated"}])
    path = write_jsonl(logs / "transcript_full.jsonl", [
        {"type": "USER_INPUT", "step_index": 1, "created_at": WHEN_ISO, "content": f"Plan {needle('antigravity')}"},
        {"type": "PLANNER_RESPONSE", "step_index": 2, "created_at": WHEN_ISO, "content": "Plan written"},
        {"type": "OTHER", "created_at": WHEN_ISO, "content": "ignored"},
    ])
    return _record("antigravity") | {"path": path}


def grok(home: Path) -> dict:
    root = home / "Documents/Archives/Chat-Exports/Grok-Conversation-Export-2026/raw/conv-1"
    plant_credentials(root.parent.parent)
    path = write_jsonl(root / "chat_history.jsonl", [
        {"role": "user", "timestamp": WHEN_ISO, "content": [{"type": "text", "text": f"Export {needle('grok')}"}]},
        {"role": "assistant", "synthetic_reason": "injected", "content": "skip me"},
        {"role": "assistant", "timestamp": WHEN_ISO, "content": "Answered"},
    ])
    write_json(root / "summary.json", {"title": "Exported chat", "created_at": WHEN_ISO, "updated_at": WHEN_ISO})
    return _record("grok") | {"id": "conv-1", "path": path, "title": "Exported chat"}


def ares(home: Path) -> dict:
    root = home / APPS / "SAM"
    plant_credentials(root)
    path = write_json(root / f"conversations/{UUID}/conversation.json", {
        "id": UUID, "title": "ARES chat", "created": WHEN_MS, "updated": WHEN_MS, "messages": [
            {"id": "a1", "isFromUser": True, "timestamp": WHEN_MS, "content": f"ARES {needle('ares')}"},
            {"id": "t1", "isFromUser": False, "isToolMessage": True, "timestamp": WHEN_MS, "content": "tool output"},
            {"id": "a2", "isFromUser": False, "timestamp": WHEN_MS, "content": "reply"}]})
    return _record("ares") | {"path": path, "title": "ARES chat"}


def vscode_copilot(home: Path) -> dict:
    user = home / APPS / "Code/User"
    plant_credentials(user)
    snapshot = write_json(user / f"workspaceStorage/abc123/chatSessions/{UUID}.json", {
        "version": 3, "sessionId": UUID, "creationDate": WHEN_ISO,
        "requests": [{"message": {"text": f"Copilot {needle('vscode-copilot')}"}, "response": [{"kind": "markdownContent", "content": {"value": "Copilot answer"}}], "timestamp": WHEN_ISO}]})
    journal = write_jsonl(user / "globalStorage/emptyWindowChatSessions/empty-1.jsonl", [
        {"kind": 0, "state": {"version": 3, "sessionId": "empty-1", "creationDate": WHEN_ISO, "requests": []}},
        {"kind": 1, "k": ["title"], "v": "Empty window"},
        {"kind": 2, "k": ["requests"], "v": {"message": {"text": "Empty window question"}, "response": [{"value": "Empty window answer"}], "timestamp": WHEN_ISO}},
    ])
    return _record("vscode-copilot") | {"path": snapshot, "journal": journal}


# ---- SQLite stores -----------------------------------------------------------------------------------------

def cursor(home: Path) -> dict:
    root = home / ".cursor"
    plant_credentials(root)
    path = write_jsonl(root / "projects/proj/agent-transcripts" / "transcript-1.jsonl", [
        {"role": "user", "timestamp": WHEN_ISO, "message": {"content": f"Cursor transcript {needle('cursor')}"}},
        {"role": "assistant", "timestamp": WHEN_ISO, "message": {"content": [{"type": "text", "text": "Reply"}]}},
    ])
    make_db(home / APPS / "Cursor/User/globalStorage/state.vscdb", [
        "CREATE TABLE cursorDiskKV (key TEXT, value TEXT)",
        f"INSERT INTO cursorDiskKV VALUES ('composerData:composer-1', '{json.dumps({'name': 'Composer', 'createdAt': WHEN_MS, 'lastUpdatedAt': WHEN_MS, 'fullConversationHeadersOnly': [{'bubbleId': 'b1'}, {'bubbleId': 'b2'}]})}')",
        f"INSERT INTO cursorDiskKV VALUES ('bubbleId:composer-1:b1', '{json.dumps({'type': 1, 'bubbleId': 'b1', 'text': 'First', 'createdAt': 1})}')",
        f"INSERT INTO cursorDiskKV VALUES ('bubbleId:composer-1:b2', '{json.dumps({'type': 2, 'bubbleId': 'b2', 'text': 'Second ' + needle('cursor'), 'createdAt': 2})}')",
        f"INSERT INTO cursorDiskKV VALUES ('auth:cursor', '{CANARY}')",
        "CREATE TABLE _keep (x)",
    ], wal=True)
    return _record("cursor") | {"id": "transcript-1", "path": path}


def opencode(home: Path) -> dict:
    root = home / ".local/share/opencode"
    plant_credentials(root)
    path = make_db(root / "opencode.db", [
        "CREATE TABLE session (id TEXT, title TEXT, time_created REAL, time_updated REAL)",
        "CREATE TABLE message (id TEXT, session_id TEXT, time_created REAL, data TEXT)",
        "CREATE TABLE part (id TEXT, message_id TEXT, time_created REAL, data TEXT)",
        f"INSERT INTO session VALUES ('ses_1', 'OpenCode chat', {WHEN_EPOCH}, {WHEN_EPOCH})",
        f"INSERT INTO message VALUES ('m1', 'ses_1', {WHEN_EPOCH}, '{json.dumps({'role': 'user'})}')",
        f"INSERT INTO message VALUES ('m2', 'ses_1', {WHEN_EPOCH + 1}, '{json.dumps({'role': 'assistant'})}')",
        f"INSERT INTO part VALUES ('p1', 'm1', {WHEN_EPOCH}, '{json.dumps({'type': 'text', 'text': 'OpenCode ' + needle('opencode')})}')",
        f"INSERT INTO part VALUES ('p2', 'm2', {WHEN_EPOCH}, '{json.dumps({'type': 'text', 'text': 'ignored part', 'ignored': True})}')",
        f"INSERT INTO part VALUES ('p3', 'm2', {WHEN_EPOCH}, '{json.dumps({'type': 'text', 'text': 'answer part'})}')",
    ])
    return _record("opencode") | {"id": "ses_1", "path": path, "title": "OpenCode chat"}


def ollama(home: Path) -> dict:
    root = home / APPS / "Ollama"
    plant_credentials(root)
    path = make_db(root / "db.sqlite", [
        "CREATE TABLE chats (id TEXT, title TEXT, created_at REAL)",
        "CREATE TABLE messages (id TEXT, chat_id TEXT, role TEXT, content TEXT, thinking TEXT, model_name TEXT, created_at REAL, updated_at REAL)",
        "CREATE TABLE users (id TEXT, email TEXT)",
        "CREATE TABLE attachments (id TEXT, message_id TEXT, filename TEXT, data BLOB)",
        f"INSERT INTO chats VALUES ('chat-1', 'Ollama chat', {WHEN_MS})",
        f"INSERT INTO users VALUES ('u1', '{CANARY}')",
        f"INSERT INTO messages VALUES ('m1', 'chat-1', 'user', 'Ollama {needle('ollama')}', NULL, 'qwen3:14b', {WHEN_MS}, {WHEN_MS})",
        f"INSERT INTO messages VALUES ('m2', 'chat-1', 'assistant', 'local answer', 'hidden reasoning', 'qwen3:14b', {WHEN_MS + 1000}, {WHEN_MS + 1000})",
    ])
    return _record("ollama") | {"id": "chat-1", "path": path, "title": "Ollama chat"}


def openclaw(home: Path) -> dict:
    root = home / ".openclaw/agents/main/agent"
    plant_credentials(root)
    path = make_db(root / "openclaw-agent.sqlite", [
        "CREATE TABLE transcript_events (id INTEGER PRIMARY KEY, session_key TEXT, seq INTEGER, ts REAL, role TEXT, content TEXT, event_json TEXT, event_zstd BLOB)",
        "CREATE TABLE auth_state (token TEXT)",
        f"INSERT INTO auth_state VALUES ('{CANARY}')",
        f"INSERT INTO transcript_events VALUES (1, 'agent:main:main', 1, {WHEN_EPOCH}, 'user', NULL, '{json.dumps({'type': 'message', 'message': {'role': 'user', 'content': 'OpenClaw ' + needle('openclaw')}})}', NULL)",
        f"INSERT INTO transcript_events VALUES (2, 'agent:main:main', 2, {WHEN_EPOCH + 1}, 'assistant', 'plain answer', NULL, NULL)",
        f"INSERT INTO transcript_events VALUES (3, 'agent:main:main', 3, {WHEN_EPOCH + 2}, 'tool', 'tool output', NULL, NULL)",
    ], wal=True)
    return _record("openclaw") | {"id": "agent:main:main", "path": path}


def anythingllm(home: Path) -> dict:
    root = home / APPS / "anythingllm-desktop/storage"
    plant_credentials(root)
    path = make_db(root / "anythingllm.db", [
        "CREATE TABLE workspaces (id INTEGER, name TEXT, slug TEXT)",
        "CREATE TABLE workspace_threads (id INTEGER, name TEXT)",
        "CREATE TABLE workspace_chats (id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id INTEGER, thread_id INTEGER, prompt TEXT, response TEXT, include INTEGER, createdAt TEXT)",
        "INSERT INTO workspaces VALUES (1, 'Droid lab', 'droid-lab')",
        "INSERT INTO workspace_threads VALUES (10, 'Servos')",
        f"INSERT INTO workspace_chats VALUES (1, 1, 10, 'AnythingLLM {needle('anythingllm')}', '{json.dumps({'text': 'answer one', 'sources': []})}', 1, '{WHEN_ISO}')",
        f"INSERT INTO workspace_chats VALUES (2, 1, 10, 'second prompt', '{json.dumps({'text': 'answer two'})}', 1, '{WHEN_ISO}')",
    ])
    return _record("anythingllm") | {"id": "1/10", "path": path}


def hermes(home: Path) -> dict:
    plant_credentials(home / ".hermes")
    schema = [
        "CREATE TABLE sessions (id TEXT, source TEXT, user_id TEXT, model TEXT, parent_session_id TEXT, started_at REAL, ended_at REAL, title TEXT)",
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL, reasoning TEXT)",
        "CREATE TABLE _keep (x)",
    ]
    default = make_db(home / ".hermes/state.db", schema + [
        f"INSERT INTO sessions VALUES ('{UUID}', 'cli', 'me', 'qwen3:14b', NULL, {WHEN_EPOCH}, NULL, 'Hermes chat')",
        f"INSERT INTO messages VALUES (1, '{UUID}', 'user', 'Hermes default {needle('hermes')}', NULL, NULL, NULL, {WHEN_EPOCH}, NULL)",
        f"INSERT INTO messages VALUES (2, '{UUID}', 'assistant', 'reply', NULL, NULL, NULL, {WHEN_EPOCH + 1}, 'hidden')",
        f"INSERT INTO messages VALUES (3, '{UUID}', 'tool', 'tool output', NULL, NULL, NULL, {WHEN_EPOCH + 2}, NULL)",
    ], wal=True)
    make_db(home / ".hermes/profiles/glm/state.db", schema + [
        f"INSERT INTO sessions VALUES ('ses-profile', 'telegram', 'me', 'qwen3:14b', NULL, {WHEN_EPOCH}, NULL, 'Profile chat')",
        f"INSERT INTO messages VALUES (1, 'ses-profile', 'user', 'Profile question', NULL, NULL, NULL, {WHEN_EPOCH}, NULL)",
    ])
    (home / ".hermes/kanban.db").write_bytes(b"not a chat store")
    return _record("hermes") | {"path": default, "title": "Hermes chat"}


def chatgpt_desktop(home: Path) -> dict:
    root = home / ".codex/sqlite"
    plant_credentials(root)
    path = make_db(root / "codex-dev.db", [
        "CREATE TABLE local_thread_catalog (thread_id TEXT, title TEXT, source_kind TEXT, source_created_at REAL, source_updated_at REAL)",
        f"INSERT INTO local_thread_catalog VALUES ('thread-chatgpt-1', '{needle('chatgpt-desktop')}', 'chatgpt', {WHEN_EPOCH}, {WHEN_EPOCH + 60})",
        f"INSERT INTO local_thread_catalog VALUES ('thread-codex-1', 'Codex mode row', 'codex', {WHEN_EPOCH}, {WHEN_EPOCH})",
    ])
    return _record("chatgpt-desktop") | {"id": "thread-chatgpt-1", "path": path}


def gpt4all(home: Path) -> dict:
    root = home / APPS / "nomic.ai/GPT4All"
    plant_credentials(root)
    path = root / f"gpt4all-{UUID}.chat"
    path.write_bytes(b"\x00\x00\x00\x00qt-binary-fixture")
    os.utime(path, (WHEN_EPOCH, WHEN_EPOCH))
    return _record("gpt4all") | {"id": f"gpt4all-{UUID}", "path": path}


BUILDERS = {
    "codex": codex, "claude-code": claude_code, "claude-desktop": claude_desktop, "gemini-cli": gemini_cli,
    "antigravity": antigravity, "grok": grok, "ares": ares, "vscode-copilot": vscode_copilot,
    "cursor": cursor, "opencode": opencode, "ollama": ollama, "openclaw": openclaw, "anythingllm": anythingllm,
    "hermes": hermes, "chatgpt-desktop": chatgpt_desktop, "gpt4all": gpt4all,
}
