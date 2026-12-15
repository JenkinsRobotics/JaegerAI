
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
