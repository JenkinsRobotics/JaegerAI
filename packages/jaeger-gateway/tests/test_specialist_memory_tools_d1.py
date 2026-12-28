"""D1 regression: the combined specialist memory tool is active on normal worker tool sets (F-020).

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

_COMMON_CORE = ("read_file", "write_file", "shell", "load_workspace_skill", "edit_file", "search_files")
# Tools that were active for each role at f97146aa4 (before memory tools were pinned)
# and must stay active alongside the single specialist_memory slot.
_ROLE_CORE = {
    "coder": ("apply_patch", "glob", "repo_map"),
    "researcher": ("web_search", "web_fetch", "search_files"),
    "systems_principal": ("self_health", "apply_patch", "glob"),
    "research_strategist": ("web_search", "web_fetch", "search_files"),
}
# The one tool per role that the single memory slot displaces versus f97146aa4.
_DISPLACED = {
    "coder": "repo_map",
    "researcher": "apply_patch",
    # BUG-022: systems_principal pins apply_patch again and gives up load_workspace_skill.
    "systems_principal": "load_workspace_skill",
    "research_strategist": "apply_patch",
}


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
        specs = dict(loop._tools._tools)  # noqa: SLF001
        res = loop.run_turn("Implement the requested change and report back.")
        assert res["content"] == "done"
        call = replay.calls[-1]
        sent = [t["name"] for t in call["kwargs"]["tools"]]
        prompt = call["messages"][0]["content"]
        return registered, sent, prompt, specs, loop
    finally:
        rt.close()


@pytest.mark.parametrize("role", ["coder", "researcher", "systems_principal", "research_strategist"])
def test_memory_tool_and_core_tools_active_for_normal_workers(tmp_path: Path, role: str) -> None:
    registered, sent, prompt, _specs, _loop = _run(tmp_path, role)
    # Realistic inventory: progressive routing only kicks in above the threshold.
    assert len(registered) > 16, f"inventory too small to exercise the cap: {len(registered)}"
    assert len(sent) <= 16, f"cap exceeded: {len(sent)}"
    assert "specialist_memory" in sent, sorted(sent)
    assert "specialist_memory_recall" not in registered
    assert "specialist_memory_record" not in registered
    for name in _COMMON_CORE:
        if name == _DISPLACED[role]:
            continue
        if name == "search_files" or name in sent or name in registered:
            assert name in sent, (name, sorted(sent))
    for name in _ROLE_CORE[role]:
        if name == _DISPLACED[role]:
            continue
        assert name in sent, (name, sorted(sent))
    assert "search_files" in sent, sorted(sent)
    if role in ("coder", "systems_principal"):
        assert "glob" in sent, sorted(sent)
    # Exactly the documented displacement versus f97146aa4.
    assert _DISPLACED[role] not in sent, sorted(sent)
    assert "specialist_memory" in prompt
    assert "mode `record`" in prompt
    assert "specialist_memory_record" not in prompt
    assert "specialist_memory_recall" not in prompt


def test_read_only_worker_memory_tool_is_recall_only(tmp_path: Path) -> None:
    registered, sent, prompt, specs, _loop = _run(tmp_path, "coder", read_only=True)
    assert "specialist_memory" in registered
    assert "specialist_memory" in sent, sorted(sent)
    assert "specialist_memory_record" not in registered
    assert "specialist_memory_recall" not in registered
    spec = specs["specialist_memory"]
    assert spec.read_only is True
    assert spec.schema["properties"]["mode"]["enum"] == ["recall"]
    denied = spec.handler({"mode": "record", "content": "must not be saved"})
    assert denied.ok is False
    assert "specialist_memory" in prompt
    assert "mode `record`" not in prompt


def test_combined_tool_records_and_recalls(tmp_path: Path) -> None:
    _registered, _sent, _prompt, specs, _loop = _run(tmp_path, "coder")
    spec = specs["specialist_memory"]
    rec = spec.handler({"mode": "record", "content": "Use pytest -q", "key": "test_cmd"})
    assert rec.ok is True
    out = spec.handler({"mode": "recall", "query": "pytest"})
    assert out.ok is True
    assert [n["key"] for n in out.output["notes"]] == ["test_cmd"]
    # content without a mode records; no arguments recalls.
    assert spec.handler({"content": "Second note", "key": "second"}).ok is True
    assert spec.handler({}).output["count"] == 2


def test_systems_principal_keeps_apply_patch_with_memory_and_search_tools(tmp_path: Path) -> None:
    """BUG-022: systems_principal keeps apply_patch active alongside specialist_memory, search_files and glob."""
    registered, sent, _prompt, _specs, _loop = _run(tmp_path, "systems_principal")
    assert "apply_patch" in registered
    assert len(sent) <= 16, f"cap exceeded: {len(sent)}"
    for name in ("apply_patch", "specialist_memory", "search_files", "glob", "edit_file", "self_health"):
        assert name in sent, (name, sorted(sent))
    # The slot given up is the skill loader; the deferred tool stays registered.
    assert "load_workspace_skill" in registered
    assert "load_workspace_skill" not in sent, sorted(sent)
