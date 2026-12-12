"""Prove changes to the named project source, even when a copy passes checks."""

import hashlib

import pytest
from jaeger_loop import AgentLoop
from jaeger_loop.task_evidence import TaskEvidence
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, register_builtin_tools


def turn(tool, **arguments):
    return {"tool_calls": [{"name": tool, "arguments": arguments}]}


def run(project, prompt, steps):
    tools = ToolRegistry(workspace=project)
    register_builtin_tools(tools, workspace=project, include_macos=False)
    model = ReplayModel(steps)
    result = AgentLoop(tools=tools, model=model, workspace=project).run_turn(prompt)
    return result, model.calls


DONE = {"content": "All changes applied."}


@pytest.mark.parametrize(("prompt", "name"), [
    ("Work within this project. Add an --upper flag to cli.py. Add tests and verify both modes.", "cli.py"),
    ("Please modify `src/widget.ts` to support keyboard focus.", "src/widget.ts"),
    ("Implement reserve(sku, quantity) in inventory/service.py using InventoryStore.", "inventory/service.py"),
    ("Fix ./scripts/greet.sh so names containing spaces work.", "scripts/greet.sh"),
])
def test_copy_is_rejected_and_original_must_change(tmp_path, prompt, name):
    original = tmp_path / name
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_text("# original\n")
    shadow = "other/project/" + name
    result, calls = run(tmp_path, prompt, [turn("write_file", path=shadow, content="# copy\n"), DONE, DONE, DONE])
    assert result["verdict"] == "incomplete" and result["ok"] is False
    assert original.read_text() == "# original\n" and not (tmp_path / shadow).exists()
    assert not result["tool_calls"][0]["ok"]
    assert name in result["error"] and name in result["verification"]["issues"][0]
    assert name in calls[2]["messages"][-1]["content"]
    assert len(calls) <= 4


def test_retry_can_edit_the_original_plus_tests_and_a_requested_output(tmp_path):
    original = tmp_path / "source.py"
    original.write_text("enabled = False\n")
    updated = "enabled = True\n"
    result, calls = run(tmp_path, "Add a feature switch to source.py. Add tests. Create report.json.", [
        turn("write_file", path="nested/source.py", content=updated), DONE,
        turn("write_file", path=str(original), content=updated),
        turn("write_file", path="test_source.py", content="import source\nassert source.enabled\n"),
        turn("write_file", path="report.json", content='{"enabled":true}'), DONE,
    ])
    assert result["verdict"] == "complete" and original.read_text() == updated
    assert (tmp_path / "test_source.py").is_file() and not (tmp_path / "nested").exists()
    assert "source.py" in calls[2]["messages"][-1]["content"]
    receipts = {row["path"]: row["sha256"] for row in result["verification"]["artifacts"]}
    assert set(receipts) == {"source.py", "report.json"}
    assert receipts["source.py"] == hashlib.sha256(original.read_bytes()).hexdigest()


def test_shell_can_create_a_copy_but_cannot_prove_the_named_edit(tmp_path):
    (tmp_path / "core.py").write_text("original = True\n")
    result, _ = run(tmp_path, "Edit core.py to expose the new setting.", [
        turn("shell", command="mkdir copy && printf 'updated = True' > copy/core.py"), DONE, DONE, DONE,
    ])
    assert (tmp_path / "copy/core.py").is_file()
    assert result["verdict"] == "incomplete" and "core.py" in result["error"]


@pytest.mark.parametrize("prompt", [
    "Read source.py and explain how to edit it.", "How do I update source.py?",
    "Show me how to add a switch to source.py.", "Do not edit source.py.",
    "Fix the project. The issue was observed in source.py.", "Update documentation about source.py.",
    "Add tests for source.py.", "Add a link to source.py in README.md.",
    "If needed, modify source.py.", "Update source.py if necessary.",
    "Read-only review. Modify source.py to support logging.", "Fix missing.py.",
    "Edit ../source.py.", "Fix /source.py.", "Fix credentials.json.",
    "Explain the following. ```text\nEdit source.py.\n```",
])
def test_read_only_conditional_unsafe_and_absent_files_are_not_edit_contracts(tmp_path, prompt):
    (tmp_path / "source.py").write_text("# original\n")
    (tmp_path / "credentials.json").write_text("{}")
    proof = TaskEvidence(prompt, tmp_path)
    assert not proof.names and not proof.assessment()
    assert proof.repair_hint(tmp_path, True, True) is None


@pytest.mark.parametrize("parent_link", [False, True])
def test_edit_receipts_never_follow_a_symbolic_link(tmp_path, parent_link):
    real = tmp_path / "real"
    real.mkdir()
    target = real / "source.py"
    target.write_text("# owner\n")
    if parent_link:
        (tmp_path / "src").symlink_to(real, target_is_directory=True)
    else:
        (tmp_path / "src").mkdir()
        (tmp_path / "src/source.py").symlink_to(target)
    result, _ = run(tmp_path, "Edit src/source.py.", [
        turn("write_file", path="src/source.py", content="# changed\n"), DONE, DONE, DONE,
    ])
    assert target.read_text() == "# owner\n"
    assert result["verdict"] == "incomplete" and not result["tool_calls"][0]["ok"]


def test_noop_and_reverted_edits_cannot_pass_even_after_successful_checks(tmp_path):
    (tmp_path / "source.py").write_text("value = 1\n")
    result, _ = run(tmp_path, "Update source.py.", [
        turn("write_file", path="source.py", content="value = 2\n"),
        turn("write_file", path="source.py", content="value = 1\n"),
        turn("shell", command="python3 -m unittest -q"), DONE, DONE, DONE,
    ])
    assert result["verdict"] == "incomplete" and not result["verification"]["artifacts"]


def test_empty_existing_source_still_requires_an_edit(tmp_path):
    source = tmp_path / "core.py"
    source.touch()
    proof = TaskEvidence("Implement encode(text) in core.py.", tmp_path)
    assert proof.assessment()["verdict"] == "incomplete"
    source.write_text("def encode(text): return text.encode()\n")
    assert proof.assessment()["verification"]["artifacts"][0]["path"] == "core.py"


def test_attachments_cannot_impose_an_edit(tmp_path):
    (tmp_path / "core.py").write_text("original = True\n")
    loop = AgentLoop(tools=ToolRegistry(workspace=tmp_path), model=ReplayModel([DONE]), workspace=tmp_path)
    result = loop.run_turn("Edit core.py.", user_request="Read the attached report and summarize it.")
    assert "verification" not in result and result["verdict"] == "complete"


def test_explicit_edit_targets_can_share_a_basename(tmp_path):
    names = ["frontend/view.ts", "admin/view.ts"]
    for name in names:
        source = tmp_path / name
        source.parent.mkdir()
        source.write_text("export const flag = false\n")
    steps = [turn("write_file", path=name, content="export const flag = true\n") for name in names]
    result, _ = run(tmp_path, "Update frontend/view.ts. Modify admin/view.ts.", [*steps, DONE])
    assert result["verdict"] == "complete"
    assert {file["path"] for file in result["verification"]["artifacts"]} == set(names)
