import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from jaeger_gateway import GatewayStore, ModularGatewayRuntime


def test_office_presence_only_reports_corroborated_exchanges(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    ids = {"coder", "researcher"}
    sent = store.send_agent_message(from_agent="coder", to_agent="researcher", body="private request")
    assert store.office_message_presence(ids, time.time()) == {"unread": {"researcher": 1}, "handoffs": []}
    store.ack_agent_message(sent["message_id"], acked_by="researcher")
    assert store.office_message_presence(ids, time.time()) == {"unread": {}, "handoffs": []}
    store.ack_agent_message(sent["message_id"], acked_by="researcher", reply_body="private reply")
    result = store.office_message_presence(ids, time.time())
    assert result["handoffs"][0]["participants"] == ["coder", "researcher"]
    assert "private" not in json.dumps(result)
    assert store.office_message_presence(ids, time.time() + 41)["handoffs"] == []
    assert store.office_message_presence({"coder"}, time.time())["handoffs"] == []


def test_autodream_presence_tracks_the_actual_cycle(tmp_path, monkeypatch):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    engine = runtime.autodream
    entered, release = threading.Event(), threading.Event()
    seed = engine._seed_cognition_graph

    def pause_in_real_cycle(**kwargs):
        entered.set()
        assert release.wait(3)
        return seed(**kwargs)

    monkeypatch.setattr(engine, "_seed_cognition_graph", pause_in_real_cycle)
    try:
        assert not engine.active
        with ThreadPoolExecutor() as pool:
            run = pool.submit(engine.run_cycle)
            try:
                assert entered.wait(3)
                assert engine.active
                assert runtime._office_state()["agents"][0]["activity"] == "dreaming"
            finally:
                release.set()
            assert run.result()["ok"]
        assert not engine.active
        assert runtime._office_state()["agents"][0]["activity"] != "dreaming"
    finally:
        runtime.close()
