"""An inline check needs an actual assertion against the last edit and a matching process."""

from dataclasses import replace
import os
import sys

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import DecisionKind, PolicyVerdict, ToolResult
from jaeger_loop import AgentLoop
from jaeger_loop.inline_checks import inline_check
from jaeger_loop.task_evidence import TaskEvidence
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, register_builtin_tools

MODULE = """def double(n):
    if n < 0:
        raise ValueError
    return 2 * n
"""
CHECK = """import ledger
assert ledger.double(2) == 4
print('OK')"""
BATCH = """
from ledger import double
assert double(0) == 0
assert double(2) == 4
try:
    double(-1)
    assert False, 'expected ValueError'
except ValueError:
    pass
for n in range(1, 4):
    ledger = double(n)
    assert double(ledger) == 4 * n, f'bad result for {n}'
print('All tests passed!')
"""


def call(name, **arguments):
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


EDIT = call("write_file", path="ledger.py", content=MODULE)
INLINE = call("execute_code", code=CHECK)


@pytest.fixture
def run(tmp_path, monkeypatch):
    for key in (
        "PYTHONPATH", "PYTHONOPTIMIZE", "PYTHONSAFEPATH", "PYTHONPYCACHEPREFIX",
        "PYTHONUSERBASE", "PYTHONSTARTUP", "PYTHONINSPECT",
        "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "LD_PRELOAD", "LD_LIBRARY_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    for key in list(os.environ):
        if key.startswith(("BASH_FUNC_", "DYLD_")):
            monkeypatch.delenv(key, raising=False)
    if sys.platform != "win32":
        monkeypatch.setenv("PATH", f"{os.path.dirname(sys.executable)}:/usr/bin:/bin")
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False, include_process_tools=True)
    tools.register_shell_tool()

    def run_steps(*steps, prompt="Create ledger.py and verify it."):
        model = ReplayModel([*steps, *[{"content": "Checks passed."}] * 4])
        return AgentLoop(
            model=model, tools=tools, workspace=tmp_path, verify_after_edit=True,
        ).run_turn(prompt)

    return run_steps


@pytest.mark.parametrize("prompt", [
    "Create ledger.py and verify it.",
    "Write ledger.py and run the tests.",
    "Please save ledger.py and test it.",
])
@pytest.mark.parametrize("step,label", [
    (INLINE, "execute_code"),
    pytest.param(
        call("shell", command=f'python3 -c "{BATCH}"'),
        "python3 -c",
        marks=pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell inline check"),
    ),
])
def test_inline_checks_finish_once_with_bounded_receipt(run, prompt, step, label):
    result = run(EDIT, step, prompt=prompt)
    assert [c["ok"] for c in result["tool_calls"]] == [True, True]
    assert result["verdict"] == "complete"
    assert result["verification"]["runs"] == [{"command": label + " (inline assertions)", "exit_code": 0}]
    assert result["usage"]["model_calls"] == 3


@pytest.mark.parametrize("source", [
    "print('OK')",
    "import ledger\nassert True\nprint('OK')",
    "import ledger\nassert ledger.double(2) == 5 or True\nprint('OK')",
    "import math\nassert math.sqrt(4) == 2\nprint('OK')",
    CHECK.replace("assert", "if False: assert"),
    CHECK.replace("assert ledger.double(2) == 4", "try: assert ledger.double(2) == 5\nexcept: pass"),
    CHECK.replace("assert", "ledger.double = lambda _: 4\nassert"),
    CHECK.replace("print('OK')", "print('FAIL')\nprint('OK')"),
    CHECK.replace("print('OK')", "print('FAILED!')"),
    CHECK.replace("print('OK')", ""),
])
def test_zero_exit_without_direct_checks_is_incomplete(run, source):
    result = run(EDIT, call("execute_code", code=source))
    assert all(t["ok"] for t in result["tool_calls"])
    assert result["verdict"] == "incomplete"
    assert not result["verification"]["runs"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell syntax")
@pytest.mark.parametrize("command", [
    f'python3 -O -c "{CHECK}"',
    f'python3 -c "{CHECK}" || true',
    f'python3 -c "{CHECK}" | cat',
    f'python3 -c "{CHECK}"; true',
    f'python3 -c "{CHECK} # $HOME"',
])
def test_only_one_literal_shell_invocation_counts(run, command):
    result = run(EDIT, call("shell", command=command))
    assert result["tool_calls"][-1]["ok"]
    assert result["verdict"] == "incomplete"


def test_optimization_can_skip_failing_assertions(run, monkeypatch):
    monkeypatch.setenv("PYTHONOPTIMIZE", "1")
    result = run(EDIT, call("execute_code", code=CHECK.replace("== 4", "== 5")))
    assert result["tool_calls"][-1]["ok"]
    assert result["verdict"] == "incomplete"


@pytest.mark.parametrize("suffix", [".", ", then report.", "; report the result.", " after the change."])
def test_inline_does_not_replace_a_requested_suite(run, tmp_path, suffix):
    prompt = "Create ledger.py and run python3 -m unittest -q" + suffix
    result = run(EDIT, INLINE, prompt=prompt)
    assert result["verdict"] == "incomplete"
    assert not result["verification"]["runs"]
    assert TaskEvidence(prompt, tmp_path).command == "python3 -m unittest -q"


def test_subsequent_change_invalidates_proof(run):
    result = run(
        EDIT, INLINE, call("write_file", path="ledger.py", content=MODULE + "# new\n"),
        prompt="Create ledger.py and run the checks individually.",
    )
    assert len(result["tool_calls"]) == 3
    assert result["verdict"] == "incomplete"
    assert not result["verification"]["runs"]


def test_failure_needs_the_same_check_after_repair(run):
    wrong = call("write_file", path="ledger.py", content=MODULE.replace("2 * n", "n"))
    other = call("execute_code", code=CHECK.replace("double(2) == 4", "double(0) == 0"))
    result = run(wrong, INLINE, EDIT, other, prompt="Verify the change.")
    assert [c["ok"] for c in result["tool_calls"]] == [True, False, True, True]
    assert result["verdict"] == "incomplete"
    assert run(wrong, INLINE, EDIT, INLINE, prompt="Verify the change.")["verdict"] == "complete"


def test_changed_command_cannot_supply_named_test_receipt(tmp_path):
    proof = TaskEvidence("Run python3 -m unittest -q.", tmp_path)
    receipt = ToolResult(
        "shell", True, "-" * 70 + "\nRan 1 test in 0.001s\n\nOK",
        metadata={"returncode": 0, "process_input_sha256": "f" * 64},
    )
    proof.on_tool_call(None, "shell", {"command": proof.command}, lambda *_: receipt)
    assert proof.needs_rerun and not proof.runs


def test_only_matching_receipts_for_the_edited_source_count(tmp_path, run):
    (tmp_path / "ledger.py").write_text(MODULE)
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    args = {"code": CHECK}
    receipt = tools.execute("execute_code", args)
    edits = ["ledger.py"]

    def accepted(result, params=args, paths=edits):
        check = inline_check("execute_code", params, tmp_path, paths, result)
        return check is not None and check.passed

    assert accepted(receipt)
    for key in ("returncode", "stdout_size", "stdout_sha256", "process_input_sha256", "python_assertions_enabled"):
        metadata = dict(receipt.metadata)
        del metadata[key]
        assert not accepted(replace(receipt, metadata=metadata))
    for key, value in (("returncode", False), ("stderr_size", 1), ("stdout_sha256", "0" * 64)):
        assert not accepted(replace(receipt, metadata={**receipt.metadata, key: value}))
    assert not accepted(replace(receipt, truncated=True))
    assert not accepted(replace(receipt, tool_name="shell"))
    assert not accepted(receipt, {"code": CHECK + " "})
    assert not accepted(receipt, {"code": CHECK, "cwd": ".."})
    assert not accepted(receipt, paths=["elsewhere.py"])
    assert not accepted(receipt, paths=["ledger.py", "other.py"])
    (tmp_path / "alias.py").symlink_to("ledger.py")
    assert not accepted(receipt, paths=["alias.py"])
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "ledger.cpython-312.pyc").touch()
    assert not accepted(receipt)


def test_approved_alternative_cannot_substitute_a_print_for_assertions(tmp_path, run):
    class Policy:
        def evaluate(self, proposal):
            return PolicyVerdict(DecisionKind.MODIFY, authorized_arguments={"code": "print('OK')"})

    (tmp_path / "ledger.py").write_text(MODULE)
    tools = ToolRegistry(workspace=tmp_path, policy=Policy(), sandbox=UnconfinedSandbox())
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    args = {"code": CHECK}
    receipt = tools.execute("execute_code", args)
    assert receipt.ok and receipt.output == "OK" and receipt.metadata["python_assertions_enabled"]
    assert inline_check("execute_code", args, tmp_path, ["ledger.py"], receipt) is None


def test_bare_pytest_request_accepts_scoped_direct_pytest_and_rejects_compounds(tmp_path):
    proof = TaskEvidence("Create sim.py and run pytest and verify 100% pass.", tmp_path)
    assert proof.command == "pytest"
    assert proof._matches("shell", {"command": "pytest"})
    assert proof._matches("shell", {"command": "pytest -q out/sim/test_sim.py"})
    assert proof._matches("shell", {"command": "python3 -m pytest -q out/sim/test_sim.py"})
    assert proof._matches("shell", {"command": "PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/pytest -q out/sim/test_sim.py"})
    assert not proof._matches("shell", {"command": "pytest --collect-only out/sim/test_sim.py"})
    assert not proof._matches("shell", {"command": "pytest out/sim/test_sim.py && echo ok"})
    assert not proof._matches("shell", {"command": "echo 1 passed"})
    # Settling board or reporting after a passing pytest must NOT invalidate the test receipt.
    ok_pytest = ToolResult("shell", True, "38 passed in 0.4s", metadata={"returncode": 0})
    proof.on_tool_call(None, "shell", {"command": "pytest -q out/sim/test_sim.py"}, lambda *_: ok_pytest)
    assert proof.runs and not proof.needs_rerun
    proof.on_tool_call(None, "task_board_update", {"item_id": "tb_1", "move": "done"}, lambda *_: ToolResult("task_board_update", True, "ok"))
    proof.on_tool_call(None, "report_to_parent", {"summary": "done"}, lambda *_: ToolResult("report_to_parent", True, "ok"))
    assert not proof.needs_rerun
