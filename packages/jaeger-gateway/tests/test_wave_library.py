
from jaeger_gateway.store import GatewayStore


def test_scoped_uploads(tmp_path):
    from jaeger_gateway.navigation_library import read_library

    one, two = (GatewayStore(tmp_path / name) for name in ("one.db", "two.db"))
    sid = "sess_jaeger_chat"
    for store in (one, two):
        store.create_session(session_id=sid, title="/private/title")
    one.append_message(sid, "user", "private", metadata={"images": [
        {"session_id": sid, "mime": "image/png", "path": "/private/a", "name": "private.png"},
    ]})
    two.create_session(session_id='external', title='hidden', metadata={'source': 'external_channel'})
    two.append_message('external', 'user', '', metadata={'images': [
        {'session_id': 'external', 'mime': 'image/png'}]})
    assert read_library(two, {}) == {"items": []}
    result = read_library(one, {})
    assert result == read_library(one, {})
    assert "private" not in str(result)
    item, = result["items"]
    assert item["sessionId"] == sid and item["kind"] == "image"
    assert item["id"] and item["label"] and item["value"].endswith(".png")
    assert isinstance(item["sessionTitle"], str)
    assert item["timestamp"] == int(one.list_messages(sid)[0]["created_at"] * 1000)


def test_session_diagrams_are_reopenable_and_scoped(tmp_path):
    import pytest
    from jaeger_gateway.navigation_library import read_library
    from jaeger_gateway.visuals import extract_reply_visuals

    path = tmp_path / "sessions.db"
    store = GatewayStore(path)
    answer = "Private note\n```mermaid\nflowchart TD\nA --> B\n```\n```mermaid\nsequenceDiagram\nA->>B: Hi\n```"
    visuals = extract_reply_visuals(answer)
    for sid in ("chat-a", "chat-b", "sess_subagent_test", "external", "sess_job_test"):
        meta = {"source": "external_channel"} if sid == "external" else {}
        store.create_session(session_id=sid, title="private title", metadata=meta)
        store.append_message(sid, "assistant", answer, metadata={"visuals": visuals})
    store.append_message("chat-a", "user", answer, metadata={"visuals": visuals})
    store.append_message("chat-a", "assistant", answer, metadata={"visuals": visuals, "source": "bot_dm"})
    rows = read_library(store, {})["items"]
    assert len(rows) == 4 and len({r["id"] for r in rows}) == 4
    assert "private" not in str(rows).lower() and "A --> B" not in str(rows)
    reopened = GatewayStore(path)
    assert rows == read_library(reopened, {})["items"]
    for row in rows:
        assert row["kind"] == "diagram"
        params = dict(id=row["id"], sessionId=row["sessionId"], preview="diagram")
        assert read_library(reopened, params)["text"] in {v["source"] for v in visuals}
        with pytest.raises(KeyError):
            read_library(reopened, {**params, "sessionId": "chat-a" if row["sessionId"] == "chat-b" else "chat-b"})
    for sid in ("external", "sess_subagent_test", "sess_job_test"):
        message = store.list_messages(sid)[0]
        with pytest.raises(KeyError):
            read_library(reopened, dict(id=f"diagram-{message['id']}-0", sessionId=sid, preview="diagram"))


def test_diagram_extraction_matches_nexus_fence_boundaries():
    from jaeger_gateway.visuals import extract_reply_visuals

    source = "graph TD\nA --> B"
    fenced = "```mermaid\n" + source + "\n```"
    assert extract_reply_visuals("````markdown\n" + fenced + "\n````") == []
    assert extract_reply_visuals("~~~~mermaid\n" + source + "\n~~~") == []
    visual, = extract_reply_visuals("  ~~~~ Mermaid\n" + source + "\n  ~~~~")
    assert visual["source"] == source
