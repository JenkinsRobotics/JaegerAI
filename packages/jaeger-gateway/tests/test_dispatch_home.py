import pytest
from jaeger_gateway.compat.hermes.phone_profiles import home_id
from jaeger_gateway.dispatch import promote
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID


def test_switch(tmp_path):
    db = tmp_path / "gateway.db"
    store = GatewayStore(db)
    old = store.main_chat_session()["session_id"]
    new = store.create_session()["session_id"]
    for sid in (old, new):
        store.append_message(sid, "user", sid)
    promote(store, new, expected=old)
    store = GatewayStore(db)
    assert store.main_chat_session()["session_id"] == home_id("default", store) == new
    assert home_id("other", store) == "sess_phone_home_other"
    assert store.get_session(old)["status"] == "archived"
    assert not store.delete_session(new)
    assert new not in store.auto_archive_sessions(now=9000000000)
    for sid in (old, new):
        assert [m["content"] for m in store.list_messages(sid)] == [sid]
    promote(store, old, expected=new)
    assert store.dispatch_id == old
    assert store.get_session(old)["status"] == "idle"


def test_reject(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    new = store.create_session(metadata={"private": True})["session_id"]
    for expected in (old, "stale"):
        with pytest.raises(ValueError):
            promote(store, new, expected=expected)
    assert store.dispatch_id == MAIN_CHAT_SESSION_ID
    assert store.get_session(old)["status"] == "idle"
