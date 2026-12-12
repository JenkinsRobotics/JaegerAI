"""The real child process, after policy and environment preparation, owns the receipt."""

import hashlib
import os
import sys
from types import SimpleNamespace

import pytest
from jaeger_contracts import DecisionKind, PolicyVerdict
from jaeger_tools import ToolRegistry, register_builtin_tools

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX shell and process groups"
)


class WorkspaceOnly:
    workspace_only = True
    name = "fixture"

    def prepare(self, argv, profile):
        return SimpleNamespace(argv=argv)


@pytest.fixture(autouse=True)
def controlled_env(monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("PYTHON", "BASH", "LD_", "DYLD_")) or key in {
            "ENV",
            "SHELLOPTS",
        }:
            monkeypatch.delenv(key)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("PATH", f"{os.path.dirname(sys.executable)}:/usr/bin:/bin")


def _tools(tmp_path, restricted=False, policy=None):
    tools = ToolRegistry(
        workspace=tmp_path,
        sandbox=WorkspaceOnly() if restricted else None,
        policy=policy,
    )
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    return tools


def _digest(cwd, source):
    return hashlib.sha256(f"{cwd.resolve()}\0{source}".encode()).hexdigest()


@pytest.mark.parametrize("restricted", [False, True])
@pytest.mark.parametrize("tool", ["shell", "execute_code"])
@pytest.mark.parametrize("status", [0, 7])
def test_approved_input_and_actual_cwd(tmp_path, restricted, tool, status):
    (tmp_path / "child").mkdir()
    code = f"print(19); raise SystemExit({status})  # approved-canary"
    command = f""" python3 -B -c 'import os; assert os.path.basename(os.getcwd()) == "child"; {code}'  """
    if tool == "shell":
        approved = {"command": command, "cwd": "./child/../child"}
        proposed = {"command": "echo original"}
        expected = _digest(tmp_path / "child", command)
    else:
        approved = {"code": code}
        proposed = {"code": "print('original')"}
        expected = _digest(tmp_path, code)

    class Policy:
        def evaluate(self, proposal):
            return PolicyVerdict(DecisionKind.MODIFY, authorized_arguments=approved)

    result = _tools(tmp_path, restricted, Policy()).execute(tool, proposed)
    assert result.ok == (status == 0) and "19" in result.output, result.error
    assert result.metadata["returncode"] == status
    assert result.metadata["process_input_sha256"] == expected
    assert result.metadata["python_assertions_enabled"] is True
    assert "approved-canary" not in str(result.metadata) and str(tmp_path) not in str(
        result.metadata
    )
    assert ("stdout_size" in result.metadata) == (status == 0)


@pytest.mark.parametrize(
    "tool, args",
    [
        ("execute_code", {"code": "assert False"}),
        ("shell", {"command": 'python3 -u -c "assert False"'}),
    ],
)
def test_optimization_uses_child_environment(tmp_path, monkeypatch, tool, args):
    monkeypatch.setenv("PYTHONOPTIMIZE", "1")
    optimized = _tools(tmp_path).execute(tool, args)
    assert optimized.ok and optimized.metadata["python_assertions_enabled"] is False
    checked = _tools(tmp_path, restricted=True).execute(tool, args)
    assert not checked.ok and "AssertionError" in checked.output
    assert checked.metadata["python_assertions_enabled"] is True


@pytest.mark.parametrize(
    "key",
    [
        "PYTHONOPTIMIZE",
        "PYTHONPATH",
        "PYTHONUSERBASE",
        "PYTHONSAFEPATH",
        "PYTHONPYCACHEPREFIX",
        "BASH_ENV",
        "ENV",
    ],
)
def test_inherited_overrides_are_ineligible(tmp_path, monkeypatch, key):
    monkeypatch.setenv(
        key, "0" if key == "PYTHONOPTIMIZE" else str(tmp_path / "absent")
    )
    result = _tools(tmp_path).execute("shell", {"command": "python3 -c 'assert 1'"})
    assert result.ok and result.metadata["python_assertions_enabled"] is False


@pytest.mark.parametrize("restricted", [False, True])
@pytest.mark.parametrize("count", [2, 16_100])
def test_execute_code_raw_stdout_before_trimming_and_clipping(
    tmp_path, restricted, count
):
    data = b"  " + b"x" * count + b"\r\n"
    source = f"import sys; sys.stdout.buffer.write(b'  ' + b'x' * {count} + b'\\r\\n')"
    result = _tools(tmp_path, restricted).execute("execute_code", {"code": source})
    assert result.ok and result.output == "x" * min(count, 16_000)
    assert result.truncated == (count > 16_000)
    assert result.metadata["stdout_sha256"] == hashlib.sha256(data).hexdigest()
    assert result.metadata["stdout_size"] == len(data)


def test_empty_stdout_and_clipped_stderr_do_not_claim_complete_output(tmp_path):
    source = "import sys; sys.stderr.write('x'*16001)"
    result = _tools(tmp_path).execute("execute_code", {"code": source})
    assert result.ok and not result.output and result.truncated
    assert len(result.metadata["stderr"]) == 16_000
    assert (
        "stdout_size" not in result.metadata and "stdout_sha256" not in result.metadata
    )


@pytest.mark.parametrize(
    "prefix", ["python3 -O", "python3 -OO", "PYTHONOPTIMIZE=1 python3"]
)
def test_direct_optimization_cannot_receive_assertion_credit(tmp_path, prefix):
    result = _tools(tmp_path).execute(
        "shell", {"command": f"{prefix} -c 'assert False'"}
    )
    assert result.ok and result.metadata["python_assertions_enabled"] is False


def test_unrecognized_interpreter_directory_is_not_trusted(tmp_path, monkeypatch):
    (tmp_path / "python3").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path))
    result = _tools(tmp_path).execute("shell", {"command": "python3 -c 'print(1)'"})
    assert result.ok and result.output == "1"
    assert result.metadata["python_assertions_enabled"] is False


def test_sandbox_chdir_overrides_host_cwd_and_unknown_wrappers_are_ineligible(tmp_path):
    from jaeger_authority.sandbox import LinuxBwrapSandbox
    from jaeger_contracts import SandboxProfile
    from jaeger_tools.process_evidence import process_receipt
    from jaeger_tools.registry import workspace_shell_env

    child = tmp_path / "child"
    child.mkdir()
    actual = ("/bin/sh", "-c", "python3 -c 'assert True'")
    env = workspace_shell_env(tmp_path)
    prepared = LinuxBwrapSandbox(workspace_only=True).prepare(
        actual, SandboxProfile(workspace=tmp_path)
    )
    receipt = process_receipt(actual, prepared.argv, child, env, prepared.backend)
    assert receipt["process_input_sha256"] == _digest(tmp_path, actual[-1])
    unknown = process_receipt(actual, ("other", *actual), child, env, "other")
    assert unknown["python_assertions_enabled"] is False


def test_timeout_does_not_expose_argv_or_report_partial_stdout(tmp_path):
    tools = ToolRegistry(workspace=tmp_path, sandbox=WorkspaceOnly())
    tools.register_shell_tool(timeout_s=0.1)
    command = "printf 'private-canary'; exec sleep 3"
    result = tools.execute("shell", {"command": command})
    assert not result.ok and "timed out" in result.error
    assert "private-canary" not in str(result)
    assert result.metadata["process_input_sha256"] == _digest(tmp_path, command)
    assert "stdout_size" not in result.metadata and "returncode" not in result.metadata


@pytest.mark.parametrize("restricted", [False, True])
@pytest.mark.parametrize("tool", ["execute_code", "shell"])
def test_invisible_stderr_remains_distinguishable_from_clean_output(
    tmp_path, restricted, tool
):
    source = r'import sys; print("OK"); sys.stderr.buffer.write(b" \r\n")'
    args = (
        {"command": f"python3 -c '{source}'"} if tool == "shell" else {"code": source}
    )
    result = _tools(tmp_path, restricted).execute(tool, args)
    assert result.ok and result.output == "OK"
    assert result.metadata["stderr_size"] == 3
    assert result.metadata["stdout_sha256"] == hashlib.sha256(b"OK\n").hexdigest()
