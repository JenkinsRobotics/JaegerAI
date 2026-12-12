"""Reject a visible answer if its local project work cannot be proved."""

import json
import sqlite3
from contextlib import closing

import pytest

from dev.benchmark.installed_chat_smoke import verify_persistence


@pytest.fixture
def project(tmp_path):
    db = tmp_path / "trial ?1.sqlite3"
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(
            """
            CREATE TABLE requests (session_id, status, admitted_prompt, result_json);
            CREATE TABLE messages (session_id, role, content);
            INSERT INTO messages VALUES ('session', 'assistant', 'LOCAL-123');
            """
        )
        result = {
            "verdict": "complete",
            "content": "LOCAL-123",
            "tool_calls": [
                {"tool": "read_file", "ok": True, "arguments": {"path": "dispatch.txt"}}
            ],
        }
        conn.execute(
            "INSERT INTO requests VALUES ('session', 'completed', 'read file', ?)",
            (json.dumps(result),),
        )
        conn.commit()
    return db, result


def test_accepts_one_completed_read(project):
    db, _ = project
    assert verify_persistence(db, "LOCAL-123") == {
        "completed": True,
        "persisted": True,
        "tools": ["read_file"],
    }


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE requests SET status='running'",
        "INSERT INTO requests SELECT * FROM requests",
        "UPDATE requests SET admitted_prompt='return LOCAL-123'",
        "UPDATE requests SET admitted_prompt=NULL",
        "UPDATE messages SET session_id='wrong'",
        "UPDATE messages SET role='tool'",
        "UPDATE messages SET content='different'",
        "INSERT INTO messages SELECT * FROM messages",
    ],
)
def test_rejects_incomplete_or_misattributed_answers(project, change):
    db, _ = project
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(change)
        conn.commit()
    with pytest.raises(RuntimeError):
        verify_persistence(db, "LOCAL-123")


@pytest.mark.parametrize(
    "fault", ["wrong file", "failed read", "web", "halt", "wrong answer"]
)
def test_rejects_unverified_tool_work(project, fault):
    db, result = project
    calls = result["tool_calls"]
    if fault == "wrong file":
        calls[0]["arguments"]["path"] = "decoy.txt"
    elif fault == "failed read":
        calls[0]["ok"] = False
    elif fault == "web":
        calls.append({"tool": "web_search", "ok": False})
    elif fault == "halt":
        result["verdict"] = "halted"
    else:
        result["content"] = "different"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("UPDATE requests SET result_json=?", (json.dumps(result),))
        conn.commit()
    with pytest.raises(RuntimeError):
        verify_persistence(db, "LOCAL-123")


def test_pinned_primary_and_distinct_ordinary_then_offline_answers(project, tmp_path):
    from dev.benchmark.installed_chat_smoke import verify_primary

    model = "omlx:fixture"
    path = tmp_path / "model_routing.json"
    path.write_text(json.dumps({"primary": model, "primary_pinned": True}))
    verify_primary(tmp_path, model)
    with pytest.raises(RuntimeError):
        verify_primary(tmp_path, "omlx:wrong")
    path.write_text(json.dumps({"primary": model}))
    with pytest.raises(RuntimeError):
        verify_primary(tmp_path, model)

    db, _ = project
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "INSERT INTO requests(rowid,session_id,status,admitted_prompt,result_json) VALUES (0,'session','completed','Hello',?)",
            (json.dumps({"verdict": "complete", "content": "CHAT-123"}),),
        )
        conn.execute(
            "INSERT INTO messages(rowid,session_id,role,content) VALUES (0,'session','assistant','CHAT-123')"
        )
        conn.commit()
    assert verify_persistence(db, "LOCAL-123", ("Hello", "CHAT-123"))["persisted"]
    with pytest.raises(RuntimeError):
        verify_persistence(db, "LOCAL-123", ("Other", "CHAT-123"))


@pytest.fixture
def wire(monkeypatch):
    """Exercise HTTP parsing and incremental delivery without binding or dialing sockets."""
    import io
    from types import SimpleNamespace

    from dev.benchmark import installed_omlx_relay as relay

    calls = []
    stream = b'data: {"model":"fixture","choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n'
    state = SimpleNamespace(calls=calls, body=stream, stream=stream, status=200)

    class Connection:
        def __init__(self, host, port, timeout):
            self.target = (host, port)

        def request(self, method, path, body=None, headers=None):
            calls.append((self.target, method, path, headers, body))

        def getresponse(self):
            response = io.BytesIO(state.body)
            response.status = state.status
            # Split model identity and SSE lines across independent HTTP reads.
            response.read1 = lambda _: response.read(7)
            return response

        def close(self):
            return

    def request(path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        token = server.token if token is None else token
        raw = (
            f"{method} {path} HTTP/1.0\r\nAuthorization: Bearer {token}\r\nContent-Length: {len(data)}\r\n\r\n".encode()
            + data
        )
        writes = []
        client = SimpleNamespace(
            makefile=lambda *args: io.BytesIO(raw),
            sendall=lambda chunk: writes.append(bytes(chunk)),
        )
        server.RequestHandlerClass(client, ("127.0.0.1", 1), server)
        state.writes = writes
        return b"".join(writes)

    monkeypatch.setattr(relay.http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(relay.OmlxRelay, "server_bind", lambda _: None)
    monkeypatch.setattr(relay.OmlxRelay, "server_activate", lambda _: None)
    with relay.OmlxRelay("fixture", "synthetic-test-only") as server:
        state.request = request
        state.server = server
        state.payload = {
            "model": "fixture",
            "messages": [{"role": "user", "content": "Hello"}],
            "stream": True,
        }
        yield state


def test_omlx_relay_streams_and_attributes_only_the_current_prompt(wire):
    from dev.benchmark.installed_omlx_relay import CHAT

    wire.server.watch("Hello")
    reply = wire.request(CHAT, wire.payload)
    assert reply.endswith(wire.stream) and len(wire.writes) > 3
    assert b"synthetic-test-only" not in reply
    assert wire.calls[0][:3] == (("127.0.0.1", 8000), "POST", CHAT)
    assert wire.calls[0][3]["Authorization"] == "Bearer synthetic-test-only"
    assert wire.server.verify() == 1
    wire.server.watch("Hello")
    wire.payload["messages"].append({"role": "user", "content": "other"})
    wire.request(CHAT, wire.payload)
    with pytest.raises(RuntimeError):
        wire.server.verify()


def test_omlx_relay_rejects_wrong_target_and_redirects(wire):
    from dev.benchmark.installed_omlx_relay import CHAT

    for path in (
        "/api/chat",
        CHAT + "?model=other",
        "/admin/api/models/fixture/unload",
    ):
        assert b"403" in wire.request(path, wire.payload)
    assert b"403" in wire.request(CHAT, wire.payload, "wrong")
    assert b"422" in wire.request(CHAT, {**wire.payload, "model": "other"})
    assert b"403" in wire.request("/admin/api/models", token="wrong")
    assert not wire.calls
    wire.status = 307
    reply = wire.request(CHAT, wire.payload)
    assert b"502" in reply and wire.body not in reply and len(wire.calls) == 1


def test_ollama_preflight_and_readonly_residency_never_receive_omlx_key(wire):
    from dev.benchmark.installed_omlx_relay import ollama_preflight

    wire.body = b'{"models":[{"name":"resident"}]}'
    with pytest.raises(RuntimeError):
        ollama_preflight()
    wire.body = b'{"models":[]}'
    assert ollama_preflight()
    assert wire.request("/api/ps").endswith(wire.body)
    assert len(wire.calls) == 3
    for target, method, path, headers, _ in wire.calls:
        assert (target, method, path) == (("127.0.0.1", 11434), "GET", "/api/ps")
        assert "Authorization" not in (headers or {})


def test_omlx_evidence_excludes_missing_wrong_mixed_or_partial_responses(wire):
    from dev.benchmark.installed_omlx_relay import confirmed_response

    assert confirmed_response(
        b'{"model":"fixture","choices":[{}]}', "fixture", streaming=False
    )
    for body in (
        b"",
        wire.stream.replace(b"fixture", b"other"),
        wire.stream.replace(b"[DONE]", b""),
        b'data: {"model":"other"}\n' + wire.stream,
    ):
        assert not confirmed_response(body, "fixture", streaming=True)
