"""Real command failures must remain visible to the next provider invocation."""

import shlex
import sys

import pytest
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec, register_builtin_tools


@pytest.fixture
def registry(tmp_path):
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    return tools


def feedback(tools, name, args):
    provider = ReplayModel(
        [
            {"tool_calls": [{"id": "verify", "name": name, "arguments": args}]},
            {"content": "I stopped to inspect the result."},
        ]
    )
    result = AgentLoop(model=provider, tools=tools).run_turn("Inspect the local check")
    [row] = [m for m in provider.calls[1]["messages"] if m.get("role") == "tool"]
    assert row["tool_call_id"] == "verify"
    assert result["tool_calls"][0]["ok"] is False
    return row["content"]


@pytest.mark.parametrize("name", ["shell", "execute_code", "tool_call"])
def test_nonzero_command_reports_both_streams_to_provider(tmp_path, registry, name):
    script = "print('suite 17 started')\nassert 5 == 6, 'expected 6 but got 5'"
    (tmp_path / "check.py").write_text(script)
    if name == "shell":
        cmd = (
            f'& "{sys.executable}" -B check.py'
            if sys.platform == "win32"
            else f"{shlex.quote(sys.executable)} -B check.py"
        )
        args = {"command": cmd}
    elif name == "execute_code":
        args = {"code": script}
    else:
        args = {"name": "execute_code", "arguments": {"code": script}}
    reply = feedback(registry, name, args)
    assert "exit code 1" in reply
    assert "suite 17 started" in reply
    assert "AssertionError: expected 6 but got 5" in reply


def test_large_failure_keeps_first_and_last_diagnostics_but_redacts_before_clipping(
    registry,
):
    args = {
        "code": """
import sys
print('first failing case')
print('AUTH_TOKEN=' + 'fake-canary-value-' * 480)
print('x' * 20000)
print('last failing case')
print('\\x1b[31mPASSWORD=canary-secret-97\\x1b[0m', file=sys.stderr)
print('traceback end', file=sys.stderr)
sys.exit(7)
"""
    }
    reply = feedback(registry, "execute_code", args)
    assert "first failing case" in reply and "last failing case" in reply
    assert "traceback end" in reply
    assert "fake-canary" not in reply and "canary-secret" not in reply
    assert "\x1b" not in reply and len(reply) <= 9000
    failure = registry.execute("execute_code", args)
    assert failure.error == "exit code 7"
    assert "canary-secret" not in str(failure)
    assert failure.metadata["returncode"] == 7


def test_arbitrary_failed_tool_data_does_not_become_provider_context(registry):
    registry.register(
        ToolSpec(
            name="connector",
            description="Non-process fixture",
            schema={},
            handler=lambda _: ToolResult(
                "connector",
                False,
                output="private response",
                error="denied",
                metadata={"returncode": 1},
            ),
        )
    )
    assert feedback(registry, "connector", {}) == "ERROR: denied"


def test_quiet_failure_remains_a_failure(registry):
    assert (
        feedback(registry, "execute_code", {"code": "raise SystemExit(4)"})
        == "ERROR: exit code 4"
    )
