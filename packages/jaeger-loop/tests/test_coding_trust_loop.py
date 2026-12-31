"""Tests for machine verification receipts, verify commands, and immediate hard-stop safety."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_contracts import ModelProfile, ToolResult
from jaeger_loop import AgentLoop, CancelScope
from jaeger_loop.verification_commands import direct_test_command
from jaeger_loop.verification_receipt import TurnVerificationReceipt


def test_verification_commands_recognizes_health_typecheck_and_verify(tmp_path: Path) -> None:
    assert direct_test_command("shell", {"command": "python3 scripts/check_health.py"}, tmp_path) is True
    assert direct_test_command("shell", {"command": "./jaeger verify"}, tmp_path) is True
    assert direct_test_command("shell", {"command": "tsc --noEmit"}, tmp_path) is True
    assert direct_test_command("shell", {"command": "ruff check packages/"}, tmp_path) is True
    assert direct_test_command("shell", {"command": "npm run typecheck"}, tmp_path) is True


def test_verification_receipt_separates_unit_tests_health_and_live_verified(tmp_path: Path) -> None:
    r = TurnVerificationReceipt(workspace=tmp_path)
    r.record_tool("edit_file", {"path": "app.py"}, ok=True)
    assert r.unit_tests_passed is False
    assert r.live_verified is False
    assert r.unverified_edits == ["app.py"]

    # Unit test passes, but live_verified must STAY False!
    r.record_tool("shell", {"command": "pytest -q tests/test_app.py"}, ok=True, returncode=0)
    assert r.unit_tests_passed is True
    assert r.live_verified is False
    assert r.unverified_edits == []

    # Health check passes
    r.record_tool("shell", {"command": "python3 scripts/check_health.py"}, ok=True, returncode=0)
    assert r.health_checks_passed is True

    # A health command cannot certify a feature, even with a commit string.
    r.record_tool(
        "shell",
        {"command": "curl -fsS http://127.0.0.1:33418/health"},
        ok=True,
        returncode=0,
        output='LIVE OK: commit=3374a37c7 all_green=True',
    )
    assert r.live_verified is False
    assert r.to_dict()["probe_command_succeeded"] is True
    assert r.to_dict()["probe_reported_commit"] == "3374a37c7"
    assert r.to_dict()["live_commit"] is None
    r.record_tool("shell", {"command": "curl -f http://localhost:33418/health"}, ok=False, returncode=22)
    assert not r.to_dict()["probe_command_succeeded"]
    assert r.to_dict()["probe_reported_commit"] is None

    # A subsequent edit invalidates prior passes until re-verified!
    r.record_tool("edit_file", {"path": "app.py"}, ok=True)
    assert r.unit_tests_passed is False
    assert r.health_checks_passed is False
    assert r.live_verified is False
    assert r.unverified_edits == ["app.py"]


def test_hard_stop_after_tool_batch_never_calls_model_again(tmp_path: Path) -> None:
    class _CountingModel:
        def __init__(self) -> None:
            self.calls = 0

        @property
        def name(self) -> str:
            return "test-model"

        def profile(self, model_id: str) -> ModelProfile:
            return ModelProfile(model_id=model_id, provider="test", context_window=32_000)

        def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return {
                "content": "",
                "tool_calls": [{"id": "c1", "name": "shell", "arguments": {"command": "pytest -q"}}],
                "finish_reason": "tool_calls",
            }

    cancel = CancelScope()

    class _CancellingTools:
        def list_tools(self) -> list[dict[str, Any]]:
            return [{"name": "shell", "description": "run shell", "read_only": False}]

        def execute(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
            # User hits Stop while tool is running
            cancel.cancel("user pressed stop")
            return ToolResult(tool_name=name, ok=True, output="ok", metadata={"returncode": 0})

    model = _CountingModel()
    loop = AgentLoop(model=model, tools=_CancellingTools(), workspace=tmp_path)
    out = loop.run_turn("run tests", max_steps=5, max_tool_calls=4, cancel_scope=cancel)
    assert model.calls == 1, f"Expected immediate hard stop with 1 model call, got {model.calls}"
    assert out["verdict"] == "loop_halted"


def test_test_mentions_do_not_verify(tmp_path: Path) -> None:
    for cmd in ("echo pytest", "pytest --collect-only", "pytest && true"):
        receipt = TurnVerificationReceipt(workspace=tmp_path)
        receipt.record_tool("shell", {"command": cmd}, ok=True, returncode=0)
        assert not receipt.unit_tests_passed, cmd
