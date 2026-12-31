"""Archive tests use synthetic history and an isolated Gateway database."""
import io
import json
from zipfile import ZipFile, ZipInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.conversation_archive import ConversationArchive
from jaeger_gateway.server import create_gateway_app


def export_bytes(updated=20, text="hidden blue envelope"):
    def node(parent, children, text, role):
        return {"parent": parent, "children": children, "message": {
            "author": {"role": role}, "create_time": 12,
            "content": {"parts": [text]},
            "metadata": {"attachments": [{"id": "file-abc"}, {"id": "file-missing"}]} if role == "user" else {},
        }}
    chat = {"id": "a", "title": "A mystery", "create_time": 10, "update_time": updated,
            "is_archived": True, "current_node": "active", "mapping": {
                "root": node(None, ["active", "other"], text, "user"),
                "active": node("root", [], "Look in the desk", "assistant"),
                "other": node("root", [], "Look in the piano", "assistant"),
            }}
    data = io.BytesIO()
    fixed_time = (2026, 1, 1, 0, 0, 0)
    with ZipFile(data, "w") as out:
        out.writestr(ZipInfo("conversations-001.json", date_time=fixed_time), json.dumps([chat]))
        out.writestr(ZipInfo("conversations-002.json", date_time=fixed_time), json.dumps([chat]))
        out.writestr(ZipInfo("nested/file-abc-map.txt", date_time=fixed_time), "keep original")
        out.writestr(ZipInfo("projects/index.json", date_time=fixed_time), "{}")
    return data.getvalue()


def test_reconcile_history(tmp_path):
    store = GatewayStore(tmp_path / "app.db")
    session = store.create_session(title="Never modified")
    archive = ConversationArchive(store)
    path = tmp_path / "export.zip"
    original = export_bytes()
    path.write_bytes(original)
    audit = archive.reconcile(path, preview=True)
    assert audit["conversations"] == audit["branch_points"] == audit["archived"] == 1
    assert audit["messages"] == 3 and audit["attachments_unavailable"] == 1
    assert audit["extras_inventory"]["projects"] == 1 and archive.search("") == []
    with pytest.raises(ValueError, match="differs"):
        archive.reconcile(path, preview=False, expected_sha256="no")
    first = archive.reconcile(path, preview=False, expected_sha256=audit["sha256"])
    assert first["added"] == first["attachments_imported"] == 1
    assert archive.reconcile(path, preview=False, expected_sha256=audit["sha256"])["batch"] is None
    revision = archive.search("blue")[0]["revision"]
    thread = archive.read(revision)
    assert [(m["node"], m["active"]) for m in thread["messages"]] == [("root", 1), ("active", 1), ("other", 0)]
    assert archive.attachment(thread["attachments"][0]["id"])["data"] == b"keep original"
    path.write_bytes(export_bytes(30, "hidden red envelope"))
    latest = archive.reconcile(path, preview=True)
    second = archive.reconcile(path, preview=False, expected_sha256=latest["sha256"])
    assert second["revised"] == 1 and archive.search("blue") == []
    path.write_bytes(original)
    assert archive.reconcile(path, preview=True)["older"] == 1
    assert not archive.rollback(first["batch"]) and archive.rollback(second["batch"])
    assert archive.search("blue")[0]["revision"] == revision
    assert archive.rollback(first["batch"]) and archive.search("") == []
    assert store.get_session(session["session_id"])["title"] == "Never modified"
    assert path.read_bytes() == original


def test_selected_codex_rollout_excludes_internal_records(tmp_path):
    archive = ConversationArchive(GatewayStore(tmp_path / "app.db"))
    path = tmp_path / "codex.zip"
    rows = [
        {"type": "session_meta", "payload": {"id": "01234567-abcd-abcd-abcd-0123456789ab", "cwd": "/private"}},
        {"type": "response_item", "payload": {"type": "function_call_output", "output": "discard this"}},
        {"type": "response_item", "timestamp": "2026-12-05T10:00:00Z", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "Review the telescope."}]}},
    ]
    with ZipFile(path, "w") as out:
        out.writestr("sessions/rollout-fixture.jsonl", "\n".join(map(json.dumps, rows)))
        out.writestr("auth.json", '{"secret":"do not import"}')
    audit = archive.reconcile(path, preview=True)
    assert audit["provider"] == "codex" and audit["messages"] == 1
    archive.reconcile(path, preview=False, expected_sha256=audit["sha256"])
    assert len(archive.search("telescope")) == 1
    assert archive.search("discard") == archive.search("secret") == []


def test_invalid_zip_does_not_leave_a_partial_batch(tmp_path):
    archive = ConversationArchive(GatewayStore(tmp_path / "app.db"))
    path = tmp_path / "broken.zip"
    with ZipFile(path, "w") as out, ZipFile(io.BytesIO(export_bytes())) as good:
        out.writestr("conversations.json", good.read("conversations-001.json"))
        out.writestr("conversations-002.json", '[{"id":"bad"}]')
    import hashlib
    with pytest.raises(ValueError, match="valid message tree"):
        archive.reconcile(path, preview=False, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    assert archive.search("") == archive.batches() == []


@pytest.mark.asyncio
async def test_archive_http(tmp_path):
    store = GatewayStore(tmp_path / "app.db")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    class Memory:
        facts = {}

        def remember(self, key, value, *, subject, category):
            self.facts[key] = (value, subject, category)

    memory = Memory()
    app = create_gateway_app(store=store, hub=hub, coordinator=coordinator, memory_store=memory)
    async with TestClient(TestServer(app)) as client:
        base = "/v1/conversation-archive"
        assert (await client.get(f"{base}/search")).status == 403
        assert (await client.get(f"{base}/search", headers={"X-Jaeger-Import": "1", "Origin": "https://example.org"})).status == 403
        headers = {"X-Jaeger-Import": "1", "Content-Type": "application/zip"}
        payload = export_bytes()
        preview = await client.post(f"{base}/preview", data=payload, headers=headers)
        assert preview.status == 200, await preview.text()
        headers["X-Jaeger-Export-SHA256"] = (await preview.json())["sha256"]
        receipt = await client.post(f"{base}/import", data=payload, headers=headers)
        assert receipt.status == 200, await receipt.text()
        hits = await (await client.get(f"{base}/search?q=envelope", headers=headers)).json()
        thread = await client.get(f"{base}/thread/{hits['results'][0]['revision']}", headers=headers)
        assert thread.status == 200
        detail = await thread.json()
        item = detail["attachments"][0]
        download = await client.get(f"{base}/attachment/{item['id']}", headers=headers)
        assert download.headers["Content-Disposition"].startswith("attachment;")
        assert await download.read() == b"keep original"
        assert not memory.facts
        user = next(m for m in detail["messages"] if m["role"] == "user")
        bot = next(m for m in detail["messages"] if m["role"] == "assistant")
        fact = {"label": "Clue", "value": "User confirmed the envelope clue.", "category": "personal_context"}
        owner = {"X-Jaeger-Import": "1"}
        assert (await client.post(f"{base}/memory/{user['id']}", json=fact, headers=owner)).status == 400
        fact["confirmed"] = True
        assert (await client.post(f"{base}/memory/{bot['id']}", json=fact, headers=owner)).status == 404
        assert (await client.post(f"{base}/memory/{user['id']}", json=fact, headers=owner)).status == 201
        assert list(memory.facts.values()) == [(fact["value"], "user", "personal_context")]
        batch = (await receipt.json())["batch"]
        assert (await client.delete(f"{base}/batches/{batch}", headers=headers)).status == 200
        assert len(memory.facts) == 1
