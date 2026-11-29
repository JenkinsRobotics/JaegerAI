import pytest

from jaeger_gateway.store import GatewayStore
from jaeger_gateway.work_review import change, snapshot


def test_focus_and_coaching_are_durable_without_overwriting_source(tmp_path):
    db = tmp_path / "gateway.sqlite"
    store = GatewayStore(db)
    source = {"kind": "reminder", "source_id": "apple-1", "title": "Review renewal"}
    change(store, {"action": "review", **source, "state": "next", "next_action": "Call the office",
                   "area": "Home", "need": "stability", "due": "2027-01-02", "risk": "Renewal lapses",
                   "project": "goal:home"})
    log = {"action": "focus", **source, "minutes": 20, "entry_id": "focus-1"}
    change(store, log)
    change(store, log)
    change(store, {"action": "review", **source, "state": "waiting", "area": "Work", "need": "mastery"})
    change(store, {"action": "coaching", "style": "brief", "instructions": "Use a short example.",
                   "areas": ["Home", "Work"], "reviewed": True})
    saved = snapshot(GatewayStore(db))
    assert [(item["kind"], item["source_id"], item["state"]) for item in saved["items"]] == [("reminder", "apple-1", "waiting")]
    assert [(item["area"], item["need"], item["minutes"]) for item in saved["focus"]] == [("Home", "stability", 20)]
    assert saved["coaching"]["instructions"] == "Use a short example."
    assert saved["coaching"]["reviewed_at"] is not None


def test_capture_has_no_required_category_and_next_requires_an_action(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    saved = change(store, {"action": "capture", "source_id": "one", "title": "Inbox thought"})
    [item] = saved["items"]
    assert item["state"] == "inbox" and item["need"] == ""
    with pytest.raises(ValueError, match="Write a next action"):
        change(store, {**item, "action": "review", "state": "next"})
    with pytest.raises(ValueError, match="Choose a life area"):
        change(store, {**item, "action": "focus", "entry_id": "unclassified", "minutes": 10})
    assert snapshot(store)["focus"] == []
