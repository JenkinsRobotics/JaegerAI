"""A successful shell invocation alone cannot prove an edited project passed tests."""

import sys

import sys
import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop, TaskConvergenceController
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec


def edited(workspace):
    controller = TaskConvergenceController("Fix the module", workspace=workspace)
    controller.record_tool_result("edit_file", {"path": "app.py"})
    return controller


@pytest.mark.parametrize("command", [
    "ls", "git diff", "echo pytest", "printf '%s' 'npm test'", "python -c 'print(42)'",
    "pytest | tail", "pytest || true", "pytest; true", "pytest && echo ok", "pytest\ntrue",
    "pytest --help", "pytest --collect-only", "python3 -m unittest --version", "cargo test --no-run",
    "node --test-only", "npm run testing", "npm test --if-present", "pytest $(echo tests)", "pytest '",
    "pytest -V", "pytest --fixtures", "pytest --collectonly",
])
def test_unrelated_or_unattributed_command_is_not_a_test_pass(tmp_path, command):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": command}, ok=True, returncode=0)
    assert not guard.force_synthesis_reason()
    assert guard.needs_verification
    assert "targeted test" in guard.maybe_finish_nudge()
    assert guard.maybe_finish_nudge() is None


@pytest.mark.parametrize("command", [
    "pytest -q tests/test_api.py", ".venv/bin/python3 -m pytest -k 'test_one or test_two'",
    "python3 -m unittest -q test_app", "npm run test", "pnpm test --run", "node --test test.js",
    "cargo test -q", "go test ./...", "swift test", "bun test", "uv run pytest -v",
])
def test_direct_zero_exit_then_another_edit_invalidates_the_pass(tmp_path, command):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": command}, ok=True, returncode=0)
    assert not guard.needs_verification
    assert "successful targeted test" in guard.force_synthesis_reason()
    guard.record_tool_result("write_file", {"path": "app.py"})
    assert guard.needs_verification and not guard.force_synthesis_reason()


@pytest.mark.parametrize(("ok", "code"), [(True, None), (True, False), (True, "0"), (True, 2), (False, 0)])
def test_missing_or_contradictory_process_status_stays_pending(tmp_path, ok, code):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": "pytest"}, ok=ok, returncode=code)
    assert guard.needs_verification and not guard.force_synthesis_reason()


def test_unknown_cwd_remote_or_code_string_cannot_verify_this_workspace(tmp_path):
    guard = edited(tmp_path)
    for tool, arguments in [
        ("shell", {"command": "pytest", "cwd": ".."}),
        ("remote_exec", {"command": "pytest"}),
        ("execute_code", {"code": "pytest"}),
    ]:
        guard.record_tool_result(tool, arguments, ok=True, returncode=0)
        assert guard.needs_verification and not guard.force_synthesis_reason()


def test_diagnostics_after_failure_do_not_erase_it(tmp_path):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": "pytest -q"}, ok=False, returncode=2)
    guard.record_tool_result("shell", {"command": "git diff"}, ok=True, returncode=0)
    assert "exit code 2" in guard.maybe_finish_nudge()
    assert guard.needs_verification and not guard.force_synthesis_reason()


def test_an_unrelated_passing_check_cannot_clear_a_failure(tmp_path):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": "pytest test_a.py"}, ok=False, returncode=1)
    guard.record_tool_result("shell", {"command": "pytest test_b.py"}, ok=True, returncode=0)
    assert guard.needs_verification and not guard.force_synthesis_reason()
    assert guard.missing_test_result("All passed.")
    assert "exit code 1" in guard.maybe_finish_nudge()
    guard.record_tool_result("shell", {"command": "pytest test_a.py"}, ok=True, returncode=0)
    assert not guard.needs_verification and guard.force_synthesis_reason()


def test_test_rerun_is_bound_to_the_working_directory(tmp_path):
    guard = edited(tmp_path)
    for folder in ("first", "second"):
        (tmp_path / folder).mkdir()
    guard.record_tool_result("shell", {"command": "pytest", "cwd": "first"}, ok=False, returncode=2)
    guard.record_tool_result("shell", {"command": "pytest", "cwd": "second"}, ok=True, returncode=0)
    assert guard.needs_verification
    guard.record_tool_result("shell", {"command": "pytest", "cwd": "./first"}, ok=True, returncode=0)
    assert not guard.needs_verification


@pytest.mark.parametrize(("code", "missing", "retry", "verified"), [
    (127, True, "python3 -m unittest test_app", True),
    (127, True, "python3 -m unittest test_other", False),
    (127, False, "python3 -m unittest test_app", False),
    (1, False, "python3 -m unittest test_app", False),
])
def test_missing_python_is_distinct_from_a_test_failure(tmp_path, code, missing, retry, verified):
    guard = edited(tmp_path)
    guard.record_tool_result(
        "shell", {"command": "python -m unittest test_app"},
        ok=False, returncode=code, missing_python=missing,
    )
    assert guard.needs_verification and not guard.force_synthesis_reason()
    guard.record_tool_result("shell", {"command": retry}, ok=True, returncode=0)
    assert guard.needs_verification is not verified


@pytest.mark.skipif(sys.platform == "win32", reason="Uses the POSIX shell's command lookup")
def test_unavailable_python_can_be_retried_with_python3_using_real_diagnostics(tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text("version = 1\n")
    (tmp_path / "test_app.py").write_text(
        "import unittest, app\nclass T(unittest.TestCase):\n"
        "    def test_version(self): self.assertEqual(app.version, 2)\n"
    )
    (tmp_path / "python3").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path))
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    def write(args):
        (tmp_path / "app.py").write_text("version = 2\n")
        return ToolResult("write_file", True, "written")

    tools.register(ToolSpec(name="write_file", description="Write.", schema={}, handler=write, tier="write_local"))
    model = ReplayModel([
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "app.py"}}]},
        {"tool_calls": [{"name": "shell", "arguments": {"command": "python -m unittest test_app"}}]},
        {"tool_calls": [{"name": "shell", "arguments": {"command": "python3 -m unittest test_app"}}]},
        {"content": "Passed with python3."},
    ])
    result = AgentLoop(workspace=tmp_path, tools=tools, model=model, verify_after_edit=True).run_turn(
        "Fix app.py and run tests."
    )
    assert [t["ok"] for t in result["tool_calls"]] == [True, False, True]
    assert result["verdict"] == "complete" and len(model.calls) == 4


def test_showing_a_diff_does_not_undo_a_passing_check(tmp_path):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": "pytest"}, ok=True, returncode=0)
    guard.record_tool_result("shell", {"command": "git diff --stat"}, ok=True, returncode=0)
    assert not guard.needs_verification
    guard.record_tool_result("shell", {"command": "git diff --stat; touch app.py"}, ok=True, returncode=0)
    assert guard.needs_verification


def test_individual_checks_do_not_force_a_final_answer_after_one_pass(tmp_path):
    guard = TaskConvergenceController("Run tests separately for each module.", workspace=tmp_path)
    guard.record_tool_result("edit_file", {"path": "app.py"})
    guard.record_tool_result("shell", {"command": "pytest test_a.py"}, ok=True, returncode=0)
    assert not guard.force_synthesis_reason()
    guard.record_tool_result("shell", {"command": "pytest test_b.py"}, ok=True, returncode=0)
    assert not guard.needs_verification


def test_prose_edits_do_not_restrict_available_tools(tmp_path):
    guard = TaskConvergenceController(workspace=tmp_path)
    for path in ("README.md", "notes.txt", "guide.md"):
        guard.record_tool_result("write_file", {"path": path})
    assert not guard.must_verify_now and not guard.maybe_finish_nudge()


def test_no_generic_reminder_for_edit_only_or_disabled_tools(tmp_path):
    guard = edited(tmp_path)
    assert guard.maybe_finish_nudge(verify_edits=False) is None
    assert guard.maybe_finish_nudge(has_verify_tool=False) is None
    assert guard.needs_verification and guard.finish_nudges_used == 0


def test_explicit_custom_check_receipt_supersedes_generic_reminder(tmp_path):
    guard = TaskConvergenceController(
        "Run python3 check.py then fix app.py and rerun.", workspace=tmp_path,
    )
    args = {"command": "python3 check.py"}

    def run(code):
        result = ToolResult("shell", code == 0, metadata={"returncode": code})
        guard.evidence.on_tool_call(None, "shell", args, lambda *_: result)
        guard.record_tool_result("shell", args, ok=result.ok, returncode=code)

    run(1)
    guard.record_tool_result("edit_file", {"path": "app.py"})
    assert "python3 check.py" in guard.maybe_finish_nudge()
    run(0)
    assert guard.evidence.assessment()["verification"]["issues"] == []
    assert guard.maybe_finish_nudge() is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell syntax")
@pytest.mark.parametrize("suffix", ["", " 2>&1"])
def test_masked_failure_in_a_real_shell_does_not_preempt_repair(tmp_path, suffix):
    (tmp_path / "test_app.py").write_text(
        "import unittest, app\nclass T(unittest.TestCase):\n"
        "    def test_version(self): self.assertEqual(app.version, 2)\n"
    )
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    def write(args):
        (tmp_path / "app.py").write_text(args["content"])
        return ToolResult("write_file", True, "written")

    tools.register(ToolSpec(name="write_file", description="Write.", schema={}, handler=write, tier="write_local"))

    def call(name, **arguments):
        return {"tool_calls": [{"name": name, "arguments": arguments}]}

    check = "python3 -m unittest -q test_app"
    model = ReplayModel([
        call("write_file", path="app.py", content="version = 1"),
        call("shell", command=check + " 2>&1 | tail -n 4"),
        {"content": "All tests passed."},
        call("write_file", path="app.py", content="version = 2"),
        call("shell", command=check + suffix),
        {"content": "Checked the repaired version."},
    ])
    out = AgentLoop(workspace=tmp_path, tools=tools, model=model, verify_after_edit=True).run_turn("Fix the module.")
    assert "FAILED" in model.calls[2]["messages"][-1]["content"]
    assert out["content"] == "Checked the repaired version."
    assert (tmp_path / "app.py").read_text() == "version = 2"
    assert [entry["ok"] for entry in out["tool_calls"]] == [True] * 4


@pytest.mark.parametrize("prefix", ["cd . && ", "cd ./&&", "cd\t.  &&\t"])
def test_noop_cd_keeps_the_same_test_identity(tmp_path, prefix):
    guard = edited(tmp_path)
    test = "python3 -m unittest packages.billing.test_money -v"
    guard.record_tool_result("shell", {"command": prefix + test}, ok=False, returncode=1)
    guard.record_tool_result("shell", {"command": "python3 -m unittest other"}, ok=True, returncode=0)
    assert guard.needs_verification
    guard.record_tool_result("shell", {"command": test}, ok=True, returncode=0)
    assert not guard.needs_verification
    guard.record_tool_result("edit_file", {"path": "app.py"})
    guard.record_tool_result("shell", {"command": prefix + test}, ok=True, returncode=0)
    assert not guard.needs_verification


@pytest.mark.parametrize("test", [
    "cd . && python3 -m unittest packages.billing.test_money -v",
    "pytest -q test_cost.py",
    "node --test",
])
def test_trailing_stderr_merge_preserves_the_same_receipt(tmp_path, test):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": test + " 2>&1"}, ok=False, returncode=1)
    guard.record_tool_result("shell", {"command": "go test ./..."}, ok=True, returncode=0)
    assert guard.needs_verification
    guard.record_tool_result("shell", {"command": test}, ok=True, returncode=0)
    assert not guard.needs_verification
    guard.record_tool_result("edit_file", {"path": "app.py"})
    guard.record_tool_result("shell", {"command": test + "\t2>&1"}, ok=True, returncode=0)
    assert not guard.needs_verification


@pytest.mark.parametrize("command", [
    "cd .. && pytest", "cd ./other && pytest", "cd . || pytest", "cd . ; pytest",
    "cd . && pytest || true", "cd . && pytest && echo ok", "cd . && pytest | head",
    "cd . && echo pytest", "cd . && pytest --collect-only", "cd . &&\npytest",
    "pytest 2>&1 | tail", "pytest 2>&1 || true", "pytest > result 2>&1",
    "pytest --version 2>&1", "pytest 2>&1 2>&1", "pytest 2>&1 && echo ok",
    "pytest '2>&1'", r"pytest\ 2>&1", "pytest -q2>&1", "pytest 2>results",
])
def test_noop_cd_never_credits_other_chains(tmp_path, command):
    guard = edited(tmp_path)
    guard.record_tool_result("shell", {"command": command}, ok=True, returncode=0)
    assert guard.needs_verification and not guard.force_synthesis_reason()
