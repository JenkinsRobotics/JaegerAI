"""Regression tests for Pillar 3: direct-execution default, hard-stop, and zero silent LLM burn."""

from __future__ import annotations

from types import SimpleNamespace

from jaeger_loop import AgentLoop, CancelScope


class _EmptyTools:
    def list_tools(self):
        return []


class _CountingModel:
    name = "counting-test"

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        fn = self._responses.pop(0)
        return fn(messages, kwargs) if callable(fn) else fn


def test_hard_stop_never_injects_continue_nudge_or_extra_model_call(tmp_path) -> None:
    scope = CancelScope()

    def _first_call(_messages, _kwargs):
        # User clicks Stop just as the first model call returns.
        scope.cancel("owner_stop")
        return {"content": "Partial answer", "tool_calls": [], "usage": {}}

    model = _CountingModel([_first_call, {"content": "Must never run", "tool_calls": [], "usage": {}}])
    loop = AgentLoop(model=model, tools=_EmptyTools(), workspace=tmp_path)
    result = loop.run_turn("Write a file", cancel_scope=scope)
    assert model.calls == 1
    assert result["verdict"] in ("interrupted", "cancelled", "loop_halted")


def test_direct_execution_default_runs_single_turn_without_hidden_background_calls(tmp_path) -> None:
    model = _CountingModel([{"content": "Direct answer.", "tool_calls": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}}])
    loop = AgentLoop(model=model, tools=_EmptyTools(), workspace=tmp_path)
    result = loop.run_turn("Explain what is in this folder")
    assert result["content"] == "Direct answer."
    assert result["verdict"] == "complete"
    assert model.calls == 1


def test_runtime_truth_block_encourages_direct_execution_by_default(tmp_path) -> None:
    from jaeger_gateway.runtime_modules.turn_context_builder import live_runtime_truth_block

    rt = SimpleNamespace(
        _boot_git_commit="abcdef123456",
        _boot_app_version="0.0.9",
        _autonomy_mode=SimpleNamespace(value="full_access"),
        _elevated_mode=False,
        sandbox=SimpleNamespace(name="workspace"),
        workspace=tmp_path,
        remote_hosts=SimpleNamespace(list_public=lambda: []),
        bot_roster=SimpleNamespace(render_prompt_roster=lambda: ""),
        _drain_state={},
        agent_bus=None,
    )
    block = live_runtime_truth_block(rt)
    assert "Direct execution by default" in block
    assert "unless the owner explicitly asks to delegate" in block
