"""A process receipt describes exact stdout bytes, independently of display text."""

import hashlib
import sys
from types import SimpleNamespace

import pytest
from jaeger_tools import ToolRegistry

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Exercises POSIX shell and process groups"
)


@pytest.fixture(params=[False, True], ids=["ordinary", "workspace-only"])
def shell(tmp_path, request):
    class WorkspaceOnly:
        name = "fixture"
        workspace_only = True

        def prepare(self, argv, profile):
            assert profile.workspace == tmp_path.resolve() and not profile.allow_network
            return SimpleNamespace(argv=argv)

    registry = ToolRegistry(
        workspace=tmp_path, sandbox=WorkspaceOnly() if request.param else None
    )
    registry.register_shell_tool()
    return lambda command: registry.execute("shell", {"command": command})


@pytest.mark.parametrize(
    "data",
    [
        b"alpha",
        b"alpha\n",
        b"  alpha\r\nbeta\rfinal\r\n",
        b"\t\n",
        b"\xff\xf0\x9f\x8c\x99\x00\r\n",
    ],
)
def test_success_receipt_precedes_decoding_and_trimming(shell, data, tmp_path):
    octets = "".join(f"\\{byte:03o}" for byte in data)
    result = shell(f"printf '{octets}'")
    assert result.ok, result.error
    assert (
        result.output
        == data.decode("utf-8", "replace")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )
    assert result.metadata == {
        "returncode": 0,
        "unsandboxed": False,
        "process_input_sha256": hashlib.sha256(
            f"{tmp_path.resolve()}\0printf '{octets}'".encode()
        ).hexdigest(),
        "python_assertions_enabled": False,
        "stdout_size": len(data),
        "stdout_sha256": hashlib.sha256(data).hexdigest(),
    }


def test_stderr_is_displayed_but_never_hashed(shell):
    result = shell("printf 'message\\n'; printf 'warning\\r\\n' >&2")
    assert result.ok and result.output == "message\n\nwarning"
    assert result.metadata["stdout_size"] == 8
    assert result.metadata["stdout_sha256"] == hashlib.sha256(b"message\n").hexdigest()
    assert "warning" not in str(result.metadata)


@pytest.mark.parametrize(
    "command", ["true", "printf 'warning' >&2", "printf 'discarded'; exit 7"]
)
def test_no_success_receipt_for_empty_or_failed_stdout(shell, command):
    result = shell(command)
    assert (
        "stdout_sha256" not in result.metadata and "stdout_size" not in result.metadata
    )
    if "exit 7" in command:
        assert not result.ok and result.error == "exit code 7"
        assert result.metadata["process_diagnostic"] and "discarded" in result.output
    else:
        assert result.ok


def test_workspace_timeout_has_no_partial_receipt_and_keeps_text_api(tmp_path):
    import subprocess

    from jaeger_tools.registry import run_workspace_command, workspace_shell_env

    receipt = {}
    env = workspace_shell_env(tmp_path)
    with pytest.raises(subprocess.TimeoutExpired):
        run_workspace_command(
            ["/bin/sh", "-c", "printf 'partial'; exec sleep 2"],
            cwd=tmp_path,
            env=env,
            timeout=0.05,
            receipt=receipt,
        )
    assert not receipt
    # Callers may still request the text interface without a receipt.
    proc = run_workspace_command(
        ["/bin/sh", "-c", "printf 'out\\r\\n'; printf 'err\\r' >&2"],
        cwd=tmp_path,
        env=env,
        timeout=5,
    )
    assert proc.stdout == "out\n" and proc.stderr == "err\n"
