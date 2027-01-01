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


@pytest.mark.parametrize("indent", ["    ", "  ", "\t"])
def test_full_indented_block_replacing_unindented_search_does_not_duplicate_prefix(tmp_path, indent):
    from jaeger_tools.editors import lint_guarded_edit
    path = tmp_path / "logic.py"
    before = "def choose(x):\n" + indent + "x = abs(x)\n"
    path.write_text(before + indent + "return x\n")
    block = f"{indent}if x:\n{indent}{indent}return x\n{indent}return 0"
    result = lint_guarded_edit(path, SearchReplaceEditor(), {"target": "return x", "replacement": block}, workspace=tmp_path)
    assert result.ok, result.message
    assert path.read_text() == before + block + "\n"


def test_preserve_indentation_in_multiline_strings(tmp_path):
    path = tmp_path / "literal.py"
    path.write_text('text = """\n    hello\n"""\n')
    assert SearchReplaceEditor().apply(path, {"target": "hello", "replacement": "    second\n    line"}).ok
    assert path.read_text() == 'text = """\n        second\n    line\n"""\n'
