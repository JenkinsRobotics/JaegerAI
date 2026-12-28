"""D1 regression: specialist memory tools are active on normal worker tool sets (F-020).

Exercises the real worker path: ModularGatewayRuntime._build_subagent_loop builds the
child registry and the _SubagentToolsetRouter, and AgentLoop.run_turn applies the
router before the first model call. Assertions read the tool schemas actually sent
to the model and the system prompt actually sent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models.router import ReplayModel


def _run(tmp_path: Path, role: str, *, read_only: bool = False):
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        replay = ReplayModel([{"content": "done", "tool_calls": []}])
        rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: replay  # type: ignore[method-assign]
        profile = None
        if read_only:
            from jaeger_contracts.types import SandboxProfile
            profile = SandboxProfile(workspace=tmp_path, allow_network=False, read_only_default=True)
        loop = rt._build_subagent_loop(f"sub_{role}_d1", role, profile, is_autonomous=True)
        registered = set(loop._tools._tools)  # noqa: SLF001
        res = loop.run_turn("Implement the requested change and report back.")
        assert res["content"] == "done"
        call = replay.calls[-1]
        sent = [t["name"] for t in call["kwargs"]["tools"]]
        prompt = call["messages"][0]["content"]
        return registered, sent, prompt
    finally:
        rt.close()


@pytest.mark.parametrize("role", ["coder", "researcher", "systems_principal", "research_strategist"])
def test_memory_tools_active_for_normal_workers(tmp_path: Path, role: str) -> None:
    registered, sent, prompt = _run(tmp_path, role)
    # Realistic inventory: progressive routing only kicks in above the threshold.
    assert len(registered) > 16, f"inventory too small to exercise the cap: {len(registered)}"
    assert len(sent) <= 16, f"cap exceeded: {len(sent)}"
    assert "specialist_memory_recall" in sent, sorted(sent)
    assert "specialist_memory_record" in sent, sorted(sent)
    assert "specialist_memory_recall" in prompt
    assert "save it with `specialist_memory_record`" in prompt


def test_read_only_worker_keeps_recall_but_not_record(tmp_path: Path) -> None:
    registered, sent, prompt = _run(tmp_path, "coder", read_only=True)
    assert "specialist_memory_record" not in registered
    assert "specialist_memory_recall" in sent, sorted(sent)
    assert "specialist_memory_record" not in sent
    assert "specialist_memory_recall" in prompt
    assert "specialist_memory_record" not in prompt
