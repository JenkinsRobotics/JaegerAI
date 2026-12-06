import json
import sqlite3
from pathlib import Path

from jaeger_gateway import GatewayStore
from jaeger_gateway.conversation_archive import ConversationArchive
from scripts.collect_local_ai_history import Collection


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")


def test_collect_grok_and_index_incrementally(tmp_path):
    convo = tmp_path / "Documents/Archives/Chat-Exports/Grok-Conversation-Export-2026/raw/fixture/chat_history.jsonl"
    write_jsonl(convo, [
        {"type": "user", "content": [{"type": "text", "text": "Pick a color."}]},
        {"type": "user", "synthetic_reason": "injected", "content": "synthetic instruction"},
        {"type": "assistant", "content": "Blue. api_key=fixture_secret_value"},
        {"type": "tool_result", "content": "tool private output"},
    ])
    collect = Collection(tmp_path, "grok")
    collect.grok()
    bundle = tmp_path / "grok.zip"
    collect.write(bundle)
    archive = ConversationArchive(GatewayStore(tmp_path / "history.sqlite3"))
    preview = archive.reconcile(bundle, preview=True)
    assert preview["provider"] == "grok" and preview["messages"] == 2
    assert collect.counts["redactions"] == 1
    for count in ("added", "unchanged"):
        assert archive.reconcile(bundle, preview=False, expected_sha256=preview["sha256"])[count] == 1
    recent = archive.search("blue")[0]
    assert recent["provider"] == "grok"
    assert archive.search("synthetic") == archive.search("fixture_secret_value") == archive.search("private") == []


def test_claude_keeps_branch_and_excludes_tool_records(tmp_path):
    sid = "31034567-abcd-abcd-abcd-0123456789ab"
    f = tmp_path / ".claude/projects/project" / (sid + ".jsonl")
    def row(node, parent, role, content):
        return dict(type=role, uuid=node, parentUuid=parent, sessionId=sid, message={"content": content})
    write_jsonl(f, [
        row("root", None, "user", "Question"),
        row("tool", "root", "assistant", [{"type": "tool_use", "text": "omit"}]),
        row("response", "tool", "assistant", "First answer"),
        row("retry", "root", "assistant", "Second answer"),
    ])
    collector = Collection(tmp_path, "claude-code")
    collector.claude_code()
    graph = collector.histories[sid]["mapping"]
    assert graph["root"]["children"] == ["response", "retry"]
    assert "tool" not in graph


def test_cursor_sqlite_transcript_does_not_read_other_storage(tmp_path):
    root = Path(tmp_path) / "Library/Application Support/Cursor/User/globalStorage"
    root.mkdir(parents=True)
    with sqlite3.connect(root / "state.vscdb") as c:
        c.execute("CREATE TABLE cursorDiskKV (key TEXT, value TEXT)")
        c.executemany("INSERT INTO cursorDiskKV VALUES (?,?)", [
            ("bubbleId:fixture:user", json.dumps({"type": 1, "bubbleId": "user", "text": "First", "createdAt": 1})),
            ("bubbleId:fixture:assistant", json.dumps({"type": 2, "bubbleId": "assistant", "text": "Second", "createdAt": 2})),
            ("auth:fixture", "not transcript JSON"),
        ])
    collector = Collection(tmp_path, "cursor")
    collector.cursor()
    graph = collector.histories["fixture"]["mapping"]
    assert list(graph) == ["user", "assistant"]
    assert collector.counts["unreadable"] == 0
