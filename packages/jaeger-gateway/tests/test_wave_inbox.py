import pytest


def box(tmp_path, **overrides):
    from jaeger_gateway.navigation_inbox import InboxStore

    scope = dict(owner_id="o", connection_id="c", profile_id="p")
    return InboxStore(tmp_path / "inbox.sqlite", **(scope | overrides))


def deliver(store, delivery_id="d", **changes):
    fields = dict(session_id="s", job_name="Report", delivered_at=100, result="done")
    return store.deliver(delivery_id=delivery_id, **(fields | changes))


def test_durable_delivery_and_side_effect_free_reads(tmp_path):
    from jaeger_gateway.navigation_inbox import read_inbox

    store = box(tmp_path)
    assert not list(tmp_path.iterdir())
    with pytest.raises(NotImplementedError):
        read_inbox(store, {})
    assert not list(tmp_path.iterdir())
    store.initialize()
    assert read_inbox(store, {}) == {"items": []}
    assert store.unread_count() == 0
    assert deliver(store) == "d"
    reopened = box(tmp_path)
    key = {"delivery_id": "d", "session_id": "s"}
    assert read_inbox(reopened, {}) == {"items": [dict(
        key, job_name="Report", delivered_at=100, preview="done", unread=True, running=False
    )]}
    assert read_inbox(reopened, key) == dict(key, result="done", running=False)
    assert store.unread_count() == 1
