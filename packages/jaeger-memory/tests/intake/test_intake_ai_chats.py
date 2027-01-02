"""Acceptance proof for KI-4 against synthetic fixtures only: each tool's conversation is ingested with the
correct source and date, the credential files planted beside it are never opened, the source stores are
left byte-for-byte untouched, and search cites the original chat."""
from __future__ import annotations

import builtins
import io
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from jaeger_memory.intake import AIChatReader, IntakeStore
from jaeger_memory.intake.readers import base
from jaeger_memory.intake.store import BATCH

from .fixture_stores import BUILDERS, CANARY, CREDENTIALS, WHEN_EPOCH, make_db, plant_credentials, write_jsonl

TOOLS = sorted(BUILDERS)


def _snapshot(root: Path) -> dict[str, tuple[int, int, bytes]]:
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            info = path.stat()
            out[str(path.relative_to(root))] = (info.st_size, info.st_mtime_ns, path.read_bytes())
    return out


@pytest.mark.parametrize("tool", TOOLS)
def test_fixture_conversation_is_ingested_with_correct_source_date_and_citation(tmp_path: Path, tool: str) -> None:
    home = tmp_path / "home"
    facts = BUILDERS[tool](home)
    store = IntakeStore(tmp_path / "intake/intake.sqlite3")
    result = AIChatReader(home).ingest(store, tool)
    assert result["status"] == "ok" and result["added"] >= 1, result
    needle = facts["id"] if tool == "gpt4all" else f"quokka-{tool}-servo-bus"
    hits = store.search(needle, source=f"ai_{tool}")
    assert hits, result
    hit = hits[0]
    assert hit["source"] == f"ai_{tool}" and hit["source_id"] == facts["id"]
    assert hit["ts"] == pytest.approx(WHEN_EPOCH, abs=1)
    link = urlsplit(hit["link"])
    assert link.scheme == "file" and unquote(link.path) == str(facts["path"])
    assert facts["id"] in unquote(hit["link"]), "citation must carry the conversation id"
    if tool not in ("gpt4all", "chatgpt-desktop"):
        item = store.item(hit["item_id"])
        assert item["text"].startswith(("user: ", "assistant: ")) or "user:" in item["text"]
        assert json.loads(item["extra_json"])["kind"] == "transcript"
        if "title" in facts:
            assert hit["title"] == facts["title"]


def test_gateway_normalizer_is_reused_for_every_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from jaeger_gateway.conversation_archive import ChatGPTZip
    calls = []
    real = ChatGPTZip.normalize

    def counting(chat: dict):
        calls.append(chat["id"])
        return real(chat)

    home = tmp_path / "home"
    BUILDERS["codex"](home)
    BUILDERS["claude-code"](home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    reader = AIChatReader(home, normalizer=counting)
    assert reader.ingest(store, "codex")["added"] == 1 and reader.ingest(store, "claude-code")["added"] == 2
    assert set(calls) == {"31034567-abcd-abcd-abcd-0123456789ab", "31034567-abcd-abcd-abcd-0123456789ab#agent-1"}
    item = store.item(store.search("quokka-claude-code-servo-bus")[0]["item_id"])
    extra = json.loads(item["extra_json"])
    assert extra["messages"] == 2 and extra["active"] == 2  # tool row dropped; question and answer are on the active branch


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every path any code path opens or connects to during an ingest."""
    seen: list[str] = []
    real_open, real_os_open, real_connect = builtins.open, os.open, sqlite3.connect

    def spy_open(file, *args, **kwargs):
        seen.append(str(file))
        return real_open(file, *args, **kwargs)

    def spy_os_open(path, *args, **kwargs):
        seen.append(str(path))
        return real_os_open(path, *args, **kwargs)

    def spy_connect(database, *args, **kwargs):
        seen.append(str(database))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(sqlite3, "connect", spy_connect)
    return seen


def test_credential_files_are_never_opened_and_sources_stay_untouched(tmp_path: Path, opened: list[str]) -> None:
    home = tmp_path / "home"
    for tool in TOOLS:
        BUILDERS[tool](home)
    for folder in (home, home / "Desktop/Old-App"):
        plant_credentials(folder)
    before = _snapshot(home)
    names = {Path(path).name for path in before}
    assert set(CREDENTIALS) <= names, "fixture must plant every credential file name"
    store = IntakeStore(tmp_path / "intake/intake.sqlite3")
    reader = AIChatReader(home)
    mark = len(opened)
    for tool in TOOLS:
        assert reader.ingest(store, tool)["status"] == "ok", tool
    touched = [path for path in opened[mark:] if path.startswith(str(home))]
    bad = [path for path in touched if base.is_credential_name(Path(path).name)]
    assert not bad, f"credential files were opened: {bad}"
    assert not [path for path in touched if path.endswith((".env", ".pem", "Cookies"))]
    text = " ".join(row["text"] for row in (store.item(item["item_id"]) for item in store.search("canary credential do not read")))
    assert CANARY not in text and not store.search("canary-credential-do-not-read-0f3a")
    after = _snapshot(home)
    assert set(after) == set(before), "reader created or removed files in a source store (e.g. -wal/-shm)"
    assert all(after[key] == before[key] for key in before), "reader modified a source file"
    assert store.counts().keys() >= {f"ai_{tool}" for tool in TOOLS}


def test_secrets_in_transcripts_are_redacted_before_storage(tmp_path: Path) -> None:
    home = tmp_path / "home"
    BUILDERS["codex"](home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    AIChatReader(home).ingest(store, "codex")
    text = store.item(store.search("quokka-codex-servo-bus")[0]["item_id"])["text"]
    assert "fixture_secret_value" not in text and "sk-abcdefghijklmnopqrstuvwxyz" not in text
    assert "api_key=" in text and "CAN bus" in text
    assert "<environment_context>" not in text


def test_injected_redactor_is_applied_to_titles_and_text(tmp_path: Path) -> None:
    """The redactor= argument is honoured (regression: the constructor used to keep the module default instead)."""
    home = tmp_path / "home"
    BUILDERS["codex"](home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    AIChatReader(home, redactor=lambda text: f"<custom>{text}</custom>").ingest(store, "codex")
    row = store.item(store.search("quokka-codex-servo-bus")[0]["item_id"])
    assert row["text"].startswith("<custom>user: ") and row["text"].endswith("</custom>")
    assert row["title"].startswith("<custom>") and row["title"].endswith("</custom>")


def test_ingest_is_incremental_and_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    facts = BUILDERS["codex"](home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    reader = AIChatReader(home)
    assert reader.ingest(store, "codex")["added"] == 1
    again = reader.ingest(store, "codex")
    assert again["conversations"] == 0 and again["added"] == 0 and again["revised"] == 0
    assert again["stats"]["unchanged_files"] == 1, "an unchanged transcript must not be re-parsed"
    with (facts["path"]).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"timestamp": "2026-03-04T06:00:00Z", "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "follow-up about the brake"}]}}) + "\n")
    revised = reader.ingest(store, "codex")
    assert revised["revised"] == 1 and revised["added"] == 0
    hit = store.search("brake")[0]
    assert hit["ts"] == pytest.approx(WHEN_EPOCH, abs=1), "created date must not move when a chat grows"
    assert json.loads(store.item(hit["item_id"])["extra_json"])["messages"] == 3
    assert store.watermark("ai_codex") and store.sources()[0]["status"] == "ok"


def test_large_batches_and_empty_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    rows = [{"role": "user", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": f"bulk chat {i}"}}
            for i in range(BATCH + 5)]
    for i in range(BATCH + 5):
        write_jsonl(home / f".cursor/projects/p/agent-transcripts/bulk-{i}.jsonl", rows[:1])
    store = IntakeStore(tmp_path / "intake.sqlite3")
    result = AIChatReader(home).ingest(store, "cursor")
    assert result["added"] == BATCH + 5
    assert len(store.search("bulk chat", limit=50)) == 50
    missing = AIChatReader(tmp_path / "elsewhere").ingest(store, "ollama")
    assert missing["status"] == "ok" and missing["conversations"] == 0


def test_live_wal_store_is_snapshotted_not_opened_in_place(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = make_db(home / ".hermes/state.db", [
        "CREATE TABLE sessions (id TEXT, title TEXT, started_at REAL)",
        "CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL)",
        "INSERT INTO sessions VALUES ('s', 't', 1)",
        "INSERT INTO messages VALUES (1, 's', 'user', 'wal only row', 1)",
    ], wal=True)
    assert (home / ".hermes/state.db-wal").exists() and not (home / ".hermes/state.db-shm").exists()
    store = IntakeStore(tmp_path / "intake.sqlite3")
    assert AIChatReader(home).ingest(store, "hermes")["added"] == 1
    assert not (home / ".hermes/state.db-shm").exists()
    assert store.search("wal only row")


def test_search_citation_resolves_to_the_original_chat_file(tmp_path: Path) -> None:
    home = tmp_path / "home"
    facts = BUILDERS["claude-code"](home)
    store = IntakeStore(tmp_path / "intake.sqlite3")
    AIChatReader(home).ingest(store, "claude-code")
    hit = store.search("quokka claude code servo bus")[0]
    path = Path(unquote(urlsplit(hit["link"]).path))
    assert path == facts["path"] and path.exists()
    assert hit["title"] == "Bus choice" and hit["ts"] == pytest.approx(WHEN_EPOCH, abs=1)
    assert "[quokka-" in hit["excerpt"] or "quokka" in hit["excerpt"]
    assert store.search("does-not-exist-anywhere") == []


def test_scheduler_chat_reader_requires_format_and_resumes(tmp_path):
    from jaeger_memory.intake.readers.ai_chats import ScheduledChatReader

    BUILDERS["codex"](tmp_path)
    assert ScheduledChatReader(tmp_path, "").probe() == "unavailable"
    reader = ScheduledChatReader(tmp_path, "codex")
    batch = reader.read()
    assert len(batch.items) == 1
    item = batch.items[0]
    assert item["source"] == "ai_chats" and item["source_id"].startswith("codex:")
    assert item["link"] and "quokka-codex-servo-bus" in item["text"]
    assert CANARY not in json.dumps(item)
    assert not reader.read(cursor=batch.next_cursor).items


def test_archive_pages_resume_without_persisting_text(tmp_path):
    from jaeger_memory.intake.readers.ai_chats import ScheduledChatReader

    BUILDERS["claude-code"](tmp_path)
    reader = ScheduledChatReader(tmp_path, "claude-code")
    first = reader.read(limit=1)
    assert len(first.items) == 1 and first.has_more
    saved = json.dumps(first.next_cursor)
    assert first.items[0]["text"] not in saved
    restarted = ScheduledChatReader(tmp_path, "claude-code")
    last = restarted.read(cursor=json.loads(saved), limit=1)
    assert len(last.items) == 1 and not last.has_more
    assert first.items[0]["source_id"] != last.items[0]["source_id"]
    assert not restarted.read(cursor=last.next_cursor).items


def test_vscode_nested_index_patch_preserves_messages_and_truncates_tail():
    from jaeger_memory.intake.readers.ai_chat_tools import _mutate

    state = _mutate({}, {"kind": 0, "v": {"requests": [{"message": "one", "response": ["a", "b"]}]}})
    _mutate(state, {"kind": 1, "k": ["requests", 0, "status"], "v": "done"})
    _mutate(state, {"kind": 2, "k": ["requests", 0, "response"], "i": 1, "v": ["c", "d"]})
    _mutate(state, {"kind": 2, "k": ["requests", 0, "response"], "i": 2})
    _mutate(state, {"kind": 1, "k": ["requests", 99, "status"], "v": "ignored"})
    assert state == {"requests": [{"message": "one", "response": ["a", "c"], "status": "done"}]}


def test_copilot_transcript_reads_visible_messages_only(tmp_path):
    folder = tmp_path / "Library/Application Support/Code/User/workspaceStorage/work/GitHub.copilot-chat/transcripts"
    folder.mkdir(parents=True)
    events = [
        {"type": "user.message", "data": {"content": "Visible request"}},
        {"type": "tool.result", "data": {"content": "Tool fixture"}},
        {"type": "assistant.message", "data": {"content": "Visible answer", "reasoningText": "Private fixture"}},
    ]
    (folder / "sample.jsonl").write_text("\n".join(json.dumps(event) for event in events))
    item, = AIChatReader(tmp_path).scan("vscode-copilot").items
    assert "Visible request" in item.text and "Visible answer" in item.text
    assert "fixture" not in item.text
