"""Exercise the editing contract from domain selection through the guarded write."""

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import AutonomyMode
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models.providers import _to_openai_tools
from jaeger_tools import SearchReplaceEditor, ToolRegistry, register_builtin_tools


@pytest.fixture
def registry(tmp_path):
    tools = ToolRegistry(
        workspace=tmp_path,
        policy=PolicyEngine(),
        sandbox=UnconfinedSandbox(),
        autonomy_mode=AutonomyMode.FULL_ACCESS,
    )
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    return tools


@pytest.mark.parametrize(
    "request_text",
    [
        "Rename the imported function and its calls in app.py.",
        "Refactor the workspace so the helper has a clearer name.",
        "Edit the file to change just the second line.",
    ],
)
def test_active_edit_tool_explains_scope_after_schema_conversion(
    registry, request_text
):
    catalog = {t["name"]: t for t in registry.list_tools()}
    plan = DomainToolsetRouter().select(request_text, available_tools=catalog)
    assert "edit_file" in plan.active_tools and len(plan.active_tools) <= 24
    definition = _to_openai_tools([catalog["edit_file"]])[0]["function"]
    properties = definition["parameters"]["properties"]
    assert "unique" in properties["target"]["description"]
    assert "every" in properties["replace_all"]["description"]
    assert "import" in properties["replace_all"]["description"]
    assert "empty" in properties["replacement"]["description"]


@pytest.mark.parametrize("option", [False, "false", "no", "off", 2, ["true"]])
def test_ambiguous_edit_needs_an_explicit_boolean(registry, tmp_path, option):
    path = tmp_path / "notes.txt"
    original = "Alpha one\nAlpha two\n"
    path.write_text(original)
    args = {
        "path": path.name,
        "target": "Alpha",
        "replacement": "Beta",
        "replace_all": option,
    }
    result = registry.execute("edit_file", args)
    assert not result.ok and path.read_text() == original
    assert "replace_all" in result.error
    assert not SearchReplaceEditor().apply(path, args).ok
    assert path.read_text() == original


def test_combined_rename_preserves_lint_and_only_changes_one_file(registry, tmp_path):
    source = "from helpers import compute\n\nprint(compute(1))\n"
    module, other = tmp_path / "app.py", tmp_path / "other.py"
    module.write_text(source)
    other.write_text(source)
    args = {"path": module.name, "target": "compute", "replacement": "calculate"}
    result = registry.execute("edit_file", args)
    assert not result.ok and module.read_text() == source
    result = registry.execute("edit_file", {**args, "replace_all": True})
    assert result.ok, result.error
    assert module.read_text() == source.replace("compute", "calculate")
    assert other.read_text() == source


def test_unique_context_can_delete_one_of_two_lines(registry, tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("Alpha one\nAlpha two\n")
    result = registry.execute(
        "edit_file", {"path": notes.name, "target": "Alpha two\n", "replacement": ""}
    )
    assert result.ok and notes.read_text() == "Alpha one\n"
