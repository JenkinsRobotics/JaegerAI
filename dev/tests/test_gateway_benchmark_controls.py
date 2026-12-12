"""Use request-bound results and explicit privacy controls in installed tests."""

import pytest

from dev.benchmark import installed_agent_comparison as comparison
from dev.benchmark import installed_gateway_battery as installed
from dev.scripts import gateway_turn as gateway


@pytest.mark.parametrize("offline", [True, False])
@pytest.mark.parametrize("saved", ["correct", "missing", "duplicate"])
def test_selects_only_the_completed_request(monkeypatch, tmp_path, offline, saved):
    submitted = {}

    def fake_call(_base, method, path, body=None):
        if path == "/v1/sessions":
            return {"session": {"session_id": "sid"}}
        if method == "POST" and path.endswith("/runs"):
            submitted.update(body)
            return {}
        assert method == "GET" and path.endswith("/messages?page=latest")
        rows = [
            {
                "role": "assistant",
                "metadata": {"request_id": submitted["request_id"]},
                "content": "correct",
            }
        ] * {"correct": 1, "missing": 0, "duplicate": 2}[saved]
        rows.append(
            {
                "role": "assistant",
                "metadata": {"request_id": "other"},
                "content": "wrong",
            }
        )
        return {"messages": rows}

    def events(*_):
        yield "run.completed", {"request_id": submitted["request_id"]}

    monkeypatch.setattr(gateway, "call", fake_call)
    monkeypatch.setattr(gateway, "stream", events)
    result = gateway.run_turn("loopback", "read", str(tmp_path), offline_only=offline)
    if offline:
        assert submitted["client_controls"] == {"offline_only": True}
    else:
        assert "client_controls" not in submitted
    assert result["status"] == ("completed" if saved == "correct" else "unconfirmed")
    assert result["answer"] == ("correct" if saved == "correct" else "")


def test_resume_stays_restricted_even_without_offline_prompt(tmp_path, monkeypatch):
    calls = []

    def submit(*args, **kwargs):
        calls.append(kwargs)
        return {"session": "sid", "answer": "ok", "status": "completed"}

    monkeypatch.setattr(comparison, "run_turn", submit)
    monkeypatch.setattr(comparison, "call", lambda *_: {})
    comparison.run_jaeger("unused", "resume", "start", tmp_path / "project")
    assert [c.get("offline_only") for c in calls] == [True, True]


def test_only_the_managed_server_fixture_needs_loopback():
    from jaeger_gateway.client_controls import offline_scope

    tasks = installed.battery.TASKS
    scopes = {t.id: offline_scope(comparison.TOOL_PREAMBLE + t.prompt) for t in tasks}
    assert {k: v for k, v in scopes.items() if v != "offline"} == {
        "background_server": "loopback"
    }
