"""Gateway & CLI model regression tests for continuous multi-step Jaeger chat sessions."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from jaeger_gateway import ModularGatewayRuntime
from jaeger_models.cli_subscription import CliSubscriptionModel
from jaeger_models.structured_tools import render_tools_protocol_block


def test_turn_budget_profile_supports_antigravity_grade_multistep_sessions(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JAEGER_MAX_STEPS", raising=False)
    monkeypatch.delenv("JAEGER_MAX_TOOL_CALLS", raising=False)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        rt.routing.update(reasoning_effort="medium")
        med = rt._turn_budget_profile()  # noqa: SLF001
        assert med["max_tool_calls"] >= 120
        assert med["max_steps"] >= 64
        assert med["extra_slices"] >= 3

        rt.routing.update(reasoning_effort="high")
        high = rt._turn_budget_profile()  # noqa: SLF001
        assert high["max_tool_calls"] >= 180
        assert high["max_steps"] >= 80

        monkeypatch.setenv("JAEGER_MAX_TOOL_CALLS", "300")
        assert rt._turn_budget_profile()["max_tool_calls"] == 300  # noqa: SLF001
    finally:
        rt.close()


def test_structured_tools_protocol_forbids_native_cli_tool_hijack() -> None:
    block = render_tools_protocol_block([
        {"name": "edit_file", "description": "Edit file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    ])
    low = block.lower()
    assert "<jaeger_tool_calls>" in block
    assert "do not invoke" in low or "never call" in low
    assert "built-in" in low or "native" in low


def test_cli_subscription_closes_stdin_to_prevent_interactive_approval_hangs() -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = (
        '{"status":"SUCCESS","response":"OK","usage":{"input_tokens":10,"output_tokens":2}}',
        "",
    )
    with patch("jaeger_models.cli_subscription.find_agy_binary", return_value="/usr/local/bin/agy"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=fake_proc) as popen_mock:
        res = CliSubscriptionModel("agy-gemini:gemini-4-neon-high", timeout_s=30.0).complete(
            [{"role": "user", "content": "Hello"}],
        )
    assert res["content"] == "OK"
    assert popen_mock.call_args.kwargs.get("stdin") == subprocess.DEVNULL
