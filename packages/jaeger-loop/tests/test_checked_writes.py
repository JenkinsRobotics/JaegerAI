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


@pytest.mark.parametrize("script,confirmed", [
    (SKIP + "\nunittest.main()\n", False),
    ("import unittest\nunittest.TextTestRunner().run(unittest.TestSuite())\n", False),
    (TEST + "\nunittest.main()\n", True),
    ("assert 2 + 3 == 5\n", True),
])
def test_direct_python_script_checks_reported_unittest_outcomes(tmp_path, script, confirmed):
    (tmp_path / "test_ledger.py").write_text(script)
    _, result = run(tmp_path, "Create ledger.py and verify it.", [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        call("shell", command="python3 -B test_ledger.py"),
    ])
    assert all(call["ok"] for call in result["tool_calls"])
    assert result["verdict"] == ("complete" if confirmed else "incomplete")


@pytest.mark.parametrize("reverse", [True, False])
def test_direct_python_runner_cannot_hide_one_failed_suite_behind_another(tmp_path, reverse):
    suites = ["unittest.FunctionTestCase(lambda: None)", "unittest.FunctionTestCase(fail)"]
    if reverse:
        suites.reverse()
    (tmp_path / "test_ledger.py").write_text(
        "import unittest\ndef fail(): raise AssertionError('unresolved')\n"
        + "".join(f"unittest.TextTestRunner().run({case})\n" for case in suites)
    )
    _, result = run(tmp_path, "Create ledger.py and verify it.", [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        call("shell", command="python3 test_ledger.py"),
    ])
    assert result["tool_calls"][-1]["ok"] is True
    assert result["verdict"] == "incomplete"


@pytest.mark.parametrize("failure_first", [True, False])
@pytest.mark.parametrize("recovery", ["none", "other", "both"])
def test_required_check_and_another_failing_target_each_need_a_pass(tmp_path, failure_first, recovery):
    (tmp_path / "ledger.py").write_text("balance = 0\n")
    (tmp_path / "test_required.py").write_text(TEST)
    (tmp_path / "test_balance.py").write_text(
        "import unittest, ledger\nclass Suite(unittest.TestCase):\n"
        "    def test_balance(self): self.assertEqual(ledger.balance, 2)\n"
    )
    required = call("shell", command="python3 -m unittest -q test_required")["tool_calls"][0]
    other = call("shell", command="python3 -m unittest -q test_balance")["tool_calls"][0]
    steps = [
        call("write_file", path="ledger.py", content="balance = 1\n"),
        {"tool_calls": [other, required] if failure_first else [required, other]},
    ]
    if recovery != "none":
        steps += [call("write_file", path="ledger.py", content="balance = 2\n"),
                  {"tool_calls": [required, other] if recovery == "both" else [other]}]
    _, result = run(tmp_path, "Fix ledger.py. Run python3 -m unittest -q test_required.", steps)
    assert [t["ok"] for t in result["tool_calls"]][1:3] == [not failure_first, failure_first]
    assert result["verdict"] == ("complete" if recovery == "both" else "incomplete")


def test_failed_probe_is_not_an_additional_test_obligation(tmp_path):
    (tmp_path / "test_required.py").write_text(TEST)
    required = call("shell", command="python3 -m unittest -q test_required")["tool_calls"][0]
    probe = call("shell", command="python3 -c 'raise SystemExit(1)'")["tool_calls"][0]
    _, result = run(tmp_path, "Fix the module. Run python3 -m unittest -q test_required.", [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        {"tool_calls": [required, probe]},
    ])
    assert [t["ok"] for t in result["tool_calls"]] == [True, True, False]
    assert result["verdict"] == "complete"


def test_unconfirmed_attempt_cannot_reuse_previous_required_pass(tmp_path):
    proof = TaskEvidence("Fix the module. Run python3 -m unittest -q.", tmp_path)
    args = {"command": proof.command}
    passed = ToolResult("shell", True, "-" * 70 + "\nRan 1 test in 0.001s\n\nOK", metadata={"returncode": 0})
    proof.on_tool_call(None, "shell", args, lambda *_: passed)
    proof.on_tool_call(None, "shell", args, lambda *_: ToolResult("shell", False, error="Timed out"))
    assert proof.assessment()["verdict"] == "incomplete"
    proof.on_tool_call(None, "shell", args, lambda *_: passed)
    assert not proof.assessment().get("error")


def test_rerunning_only_the_failed_target_recovers_when_no_further_edit(tmp_path):
    (tmp_path / "test_required.py").write_text(TEST)
    (tmp_path / "test_retry.py").write_text(
        "import unittest\nfrom pathlib import Path\n"
        "class Retry(unittest.TestCase):\n"
        "    def test_retry(self):\n"
        "        seen = Path('first_attempt')\n"
        "        if not seen.exists():\n"
        "            seen.touch()\n"
        "            self.fail('first attempt')\n"
    )
    required = call("shell", command="python3 -m unittest -q test_required")
    retry = call("shell", command="python3 -m unittest -q test_retry")
    _, result = run(tmp_path, "Fix the module. Run python3 -m unittest -q test_required.", [
        call("write_file", path="ledger.py", content="balance = 2\n"),
        {"tool_calls": required["tool_calls"] + retry["tool_calls"]},
        retry,
    ])
    assert [t["ok"] for t in result["tool_calls"]] == [True, True, False, True]
    assert result["verdict"] == "complete"
