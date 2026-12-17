"""An unnamed tool_call bridge payload is attributed only when exactly one tool fits.

Regression for JRAEF A1 pilot 1 (team-e10628): qwen3:14b sent read_file's arguments
under the bridge name "tool_call" eight times and the turn halted.
"""

from pathlib import Path

from jaeger_tools import ToolRegistry, register_builtin_tools
from jaeger_tools.arg_coercion import extract_tool_call, infer_tool_name

SCHEMAS = {
    "read_file": {"type": "object", "properties": {"path": {}, "limit": {}, "offset": {}}, "required": ["path"]},
    "write_file": {"type": "object", "properties": {"path": {}, "content": {}}, "required": ["path", "content"]},
    "glob": {"type": "object", "properties": {"pattern": {}, "path": {}}, "required": ["pattern"]},
    "tool_call": {"type": "object", "properties": {"name": {}, "arguments": {}}, "required": ["name"]},
}


def test_unique_fit_is_inferred():
    assert infer_tool_name({"path": "a", "limit": 10, "offset": 0}, SCHEMAS) == ("read_file", ["read_file"])
    name, args, err = extract_tool_call({"path": "a.txt", "limit": 5}, SCHEMAS)
    assert (name, args, err) == ("read_file", {"path": "a.txt", "limit": 5}, None)


def test_ambiguous_or_unknown_keys_are_not_guessed():
    schemas = {**SCHEMAS, "stat_file": {"type": "object", "properties": {"path": {}}, "required": ["path"]}}
    name, args, err = extract_tool_call({"path": "a.txt"}, schemas)
    assert name == "" and args == {} and "read_file, stat_file" in err
    assert extract_tool_call({"path": "a", "mode": "x"}, SCHEMAS)[0] == ""
    assert extract_tool_call({}, SCHEMAS)[0] == ""
    # Without schemas the old contract is unchanged.
    assert extract_tool_call({"path": "a.txt"})[0] == ""


def test_named_payloads_are_unchanged():
    assert extract_tool_call({"name": "glob", "arguments": {"pattern": "*.py"}}, SCHEMAS) == ("glob", {"pattern": "*.py"}, None)


def _registry(tmp_path: Path):
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, include_macos=False, include_process_tools=False)
    return reg


def test_bridge_dispatches_inferred_tool_through_registry(tmp_path):
    (tmp_path / "packet.json").write_text('{"input_sha256": "abc"}')
    reg = _registry(tmp_path)
    res = reg.execute("tool_call", {"path": str(tmp_path / "packet.json"), "limit": 1000, "offset": 0})
    assert res.ok, res.error
    assert "input_sha256" in res.output


def test_inferred_call_keeps_workspace_boundary(tmp_path):
    inner = tmp_path / "ws"
    inner.mkdir()
    (tmp_path / "secret.txt").write_text("outside")
    reg = _registry(inner)
    res = reg.execute("tool_call", {"path": str(tmp_path / "secret.txt")})
    assert not res.ok
    assert "outside" not in (res.output or "")
