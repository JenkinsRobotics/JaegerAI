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
    AgentLoop(model=model, tools=Tools(names)).run_turn("read sample.txt")
    sent = {t["name"] for t in model.calls[0]["kwargs"]["tools"]}
    assert not sent & BRIDGE and "read_file" in sent


def test_progressive_catalog_keeps_bridge():
    names = ["read_file", "write_file", "shell", *BRIDGE] + [f"extra_{i}" for i in range(30)]
    loop = AgentLoop(model=ReplayModel([{"content": "ok"}]), tools=Tools(names), progressive_tools=True)
    assert {"tool_search", "tool_call"} <= _visible(loop)
    assert "extra_0" not in _visible(loop)


class RecordingTools(Tools):
    def __init__(self, names):
        super().__init__(names)
        self.executed = []
        for row in self._rows:
            if row["name"] == "read_file":
                row["schema"] = {"type": "object", "properties": {"path": {}, "limit": {}}, "required": ["path"]}

    def execute(self, name, arguments):
        from jaeger_contracts import ToolResult

        self.executed.append((name, dict(arguments)))
        return ToolResult(tool_name=name, ok=True, output="contents")


def test_bridge_call_to_visible_tool_runs_as_that_tool():
    names = ["read_file", "write_file", "shell", *BRIDGE] + [f"extra_{i}" for i in range(30)]
    tools = RecordingTools(names)
    model = ReplayModel([
        {"tool_calls": [{"id": "a", "name": "tool_call", "arguments": {"path": "x.txt", "limit": 5}}]},
        {"tool_calls": [{"id": "b", "name": "tool_call", "arguments": {"name": "read_file", "arguments": {"path": "y.txt"}}}]},
        {"content": "done"},
    ])
    result = AgentLoop(model=model, tools=tools, progressive_tools=True).run_turn("read the files")
    assert tools.executed == [("read_file", {"path": "x.txt", "limit": 5}), ("read_file", {"path": "y.txt"})]
    assert [c["tool"] for c in result["tool_calls"]] == ["read_file", "read_file"]


def test_bridge_call_to_hidden_tool_still_goes_through_bridge():
    names = ["read_file", "write_file", "shell", *BRIDGE] + [f"extra_{i}" for i in range(30)]
    tools = RecordingTools(names)
    model = ReplayModel([
        {"tool_calls": [{"id": "a", "name": "tool_call", "arguments": {"name": "extra_7", "arguments": {}}}]},
        {"content": "done"},
    ])
    AgentLoop(model=model, tools=tools, progressive_tools=True).run_turn("use extra")
    assert tools.executed == [("tool_call", {"name": "extra_7", "arguments": {}})]
