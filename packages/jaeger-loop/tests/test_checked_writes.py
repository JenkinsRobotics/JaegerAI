"""Check test outcomes separately from writes and process exits."""

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop
from jaeger_loop.task_evidence import TaskEvidence
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec, register_builtin_tools


def call(name, **arguments):
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


def project(root):
    tools = ToolRegistry(workspace=root, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    register_builtin_tools(tools, workspace=root, include_macos=False, include_process_tools=False)
    tools.register_shell_tool()
    return tools


def run(root, prompt, steps, tools=None):
    model = ReplayModel([*steps, *[{"content": "All tests passed."}] * 4])
    result = AgentLoop(
        model=model, tools=tools or project(root), workspace=root, verify_after_edit=True,
    ).run_turn(prompt)
    return model, result


TEST = (
    "import unittest\n"
    "class Suite(unittest.TestCase):\n"
    "    def test_sum(self): self.assertEqual(1 + 1, 2)\n"
)
SKIP = TEST.replace("    def", "    @unittest.skip('disabled')\n    def")


@pytest.mark.parametrize("prompt", [
    "Create ledger.py and run the tests.",
    "Fix the module. Run python3 -m unittest -q.",
    "Repair the ledger and run python3 -m unittest -q.",
])
@pytest.mark.parametrize("contents", ["", SKIP, TEST])
def test_real_unittest_exit_zero_needs_non_skipped_work(tmp_path, prompt, contents):
    (tmp_path / "test_ledger.py").write_text(contents)
    _, result = run(tmp_path, prompt, [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        call("shell", command="python3 -m unittest -q"),
    ])
    # Python versions differ on the exit status of a completely empty run.
    assert [t["tool"] for t in result["tool_calls"]] == ["write_file", "shell"]
    if contents:
        assert all(t["ok"] for t in result["tool_calls"])
    if contents == TEST:
        assert result["verdict"] == "complete"
    else:
        assert result["verdict"] == "incomplete"
        assert "All tests passed." not in result["content"]
        assert result["verification"]["issues"]


@pytest.mark.parametrize("marker,expected", [(False, False), (True, True), (None, True), (0, True)])
def test_exact_check_after_unchanged_write(tmp_path, marker, expected):
    proof = TaskEvidence("Fix the module. Run python3 -m unittest -q.", tmp_path)
    receipt = ToolResult(
        "shell", True, "-" * 70 + "\nRan 1 test in 0.001s\n\nOK", metadata={"returncode": 0}
    )
    proof.on_tool_call(None, "shell", {"command": proof.command}, lambda *_: receipt)
    assert not proof.needs_rerun
    result = ToolResult("write_file", True, "saved", metadata={"changed": marker})
    proof.on_tool_call(None, "write_file", {"path": "data.py"}, lambda *_: result)
    assert proof.needs_rerun is expected


def test_unchanged_is_a_real_tool_result_but_no_new_edit(tmp_path):
    tools = ToolRegistry(workspace=tmp_path)
    tools.register_shell_tool()
    tools.register(ToolSpec(
        name="write_file", description="Write.", schema={}, tier="write_local",
        handler=lambda _: ToolResult("write_file", True, "Unchanged", metadata={"changed": False}),
    ))
    model, result = run(
        tmp_path, "Check the module.",
        [call("write_file", path="inventory.py", content=""), {"content": "No changes."}], tools,
    )
    assert result["verdict"] == "complete" and result["content"] == "No changes."
    assert len(model.calls) == 2
    assert result["tool_calls"][0]["ok"] is True
    assert model.calls[1]["messages"][-1]["content"] == "Unchanged"


def test_unchanged_cannot_satisfy_requested_edit_or_clear_pending_test(tmp_path):
    (tmp_path / "ledger.py").write_text("balance = 1\n")
    same = call("write_file", path="ledger.py", content="balance = 1\n")
    _, result = run(tmp_path, "Edit ledger.py.", [same])
    assert result["verdict"] == "incomplete"
    changed = call("write_file", path="ledger.py", content="balance = 2\n")
    _, result = run(tmp_path, "Edit ledger.py and verify it.", [changed, changed])
    assert result["verdict"] == "incomplete"


def test_correction_after_zero_tests_can_finish(tmp_path):
    model, result = run(tmp_path, "Create ledger.py and verify it.", [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        call("shell", command="python3 -m unittest -q"),
        call("write_file", path="test_ledger.py", content=TEST),
        call("shell", command="python3 -m unittest -q"),
    ])
    assert [entry["tool"] for entry in result["tool_calls"]] == ["write_file", "shell"] * 2
    assert result["verdict"] == "complete"
    assert len(model.calls) == 5


@pytest.mark.parametrize("prompt", [
    "Create ledger.py and verify it.",
    "Write ledger.py. Run the tests.",
    "Please save the script as ledger.py and test it.",
])
def test_confirmed_new_source_moves_to_a_real_check(tmp_path, prompt):
    (tmp_path / "test_ledger.py").write_text(TEST)
    model, result = run(tmp_path, prompt, [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        call("shell", command="python3 -m unittest -q"),
    ])
    after_write = model.calls[1]["messages"]
    assert "bytes verified" in next(m["content"] for m in after_write if m["role"] == "tool")
    assert "already saved" in after_write[-1]["content"]
    assert "one test" in after_write[-1]["content"]
    assert result["verdict"] == "complete" and len(result["tool_calls"]) == 2


@pytest.mark.parametrize("prompt", [
    "Create ledger.py and create audit.py. Run the tests.",
    "Write ledger.py. Do not run tests.",
    "Create ledger.py and verify each step separately.",
])
def test_other_requested_work_is_preserved(tmp_path, prompt):
    model, _ = run(tmp_path, prompt, [
        call("write_file", path="ledger.py", content="balance = 2\n"),
    ])
    assert "already saved" not in model.calls[1]["messages"][-1]["content"]
    assert "write_file" in {t["name"] for t in model.calls[1]["kwargs"]["tools"]}
