"""Bridge tools are only shown to the model when something is actually deferred.

Regression for JRAEF A1 pilot 1 (team-e10628): with every tool already direct, a tool
literally named "tool_call" made qwen3:14b emit read_file arguments under that name.
"""

from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel

BRIDGE = {"tool_search", "tool_describe", "tool_call"}


class Tools:
    def __init__(self, names):
        self._rows = [{"name": n, "description": n, "schema": {"type": "object", "properties": {}}} for n in names]

    def list_tools(self, *a, **k):
        return list(self._rows)

    def get_spec(self, name):
        return None

    def execute(self, name, arguments):
        raise AssertionError("not called")


def _visible(loop):
    return {t["name"] for t in loop._model_tool_schemas()}


def test_small_direct_catalog_hides_bridge():
    names = ["read_file", "write_file", "shell", *BRIDGE]
    loop = AgentLoop(model=ReplayModel([{"content": "ok"}]), tools=Tools(names))
    assert _visible(loop) == {"read_file", "write_file", "shell"}
    model = ReplayModel([{"content": "ok"}])
    AgentLoop(model=model, tools=Tools(names)).run_turn("hello")
    sent = {t["name"] for t in model.calls[0]["kwargs"]["tools"]}
    assert not sent & BRIDGE and "read_file" in sent


def test_progressive_catalog_keeps_bridge():
    names = ["read_file", "write_file", "shell", *BRIDGE] + [f"extra_{i}" for i in range(30)]
    loop = AgentLoop(model=ReplayModel([{"content": "ok"}]), tools=Tools(names), progressive_tools=True)
    assert {"tool_search", "tool_call"} <= _visible(loop)
    assert "extra_0" not in _visible(loop)
