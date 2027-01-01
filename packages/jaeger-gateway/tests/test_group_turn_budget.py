from types import SimpleNamespace

from jaeger_gateway.client_controls import ClientControls
from jaeger_gateway.runtime_modules.group_tool_executor import group_turn_budget


def test_group_effort_and_client_limits(monkeypatch):
    monkeypatch.delenv("JAEGER_MAX_STEPS", raising=False)
    monkeypatch.delenv("JAEGER_MAX_TOOL_CALLS", raising=False)
    settings = SimpleNamespace(reasoning_effort="high")
    rt = SimpleNamespace(routing=SimpleNamespace(load=lambda: settings))
    assert group_turn_budget(rt, ClientControls(), True) == {"max_steps": 40, "max_tool_calls": 40}
    assert group_turn_budget(rt, ClientControls(), False)["max_steps"] == 16
    small = ClientControls(max_iterations=5, max_tool_calls=6)
    assert group_turn_budget(rt, small, True) == {"max_steps": 5, "max_tool_calls": 6}
    settings.reasoning_effort = "none"
    assert group_turn_budget(rt, ClientControls(), True) == {"max_steps": 12, "max_tool_calls": 16}
