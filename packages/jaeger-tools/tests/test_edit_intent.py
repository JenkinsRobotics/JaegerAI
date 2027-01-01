"""Incomplete replacements must never act as deletions."""
import pytest

from jaeger_tools import SearchReplaceEditor, ToolRegistry, register_builtin_tools


@pytest.mark.parametrize("payload", [
    {"path": "data.txt", "target": "old"},
    {"path": "data.txt", "old_string": "old", "new_string": None},
    {"path": "data.txt", "replacement": "new"},
    {"path": "data.txt", "edits": [{"target": "old", "replacement": "temp"}, {"target": "temp"}]},
])
def test_incomplete_edit_keeps_original_and_names_repair(tmp_path, payload):
    path = tmp_path / "data.txt"
    path.write_text("old value\n")
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    outcome = tools.execute("edit_file", payload)
    assert not outcome.ok
    assert path.read_text() == "old value\n"
    assert "target" in outcome.error and "replacement" in outcome.error


def test_explicit_empty_replacement_remains_a_deletion(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("remove me\nkeep me\n")
    assert SearchReplaceEditor().apply(path, {"target": "remove me\n", "replacement": ""}).ok
    assert path.read_text() == "keep me\n"
