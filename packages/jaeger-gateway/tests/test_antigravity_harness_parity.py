"""Regression tests for Phase 1 & Phase 2 Antigravity harness parity improvements."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_contracts import AutonomyMode, ToolResult
from jaeger_loop import AgentLoop
from jaeger_memory.context_guard import ContextBudget, ContextGuard
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, register_builtin_tools


def test_read_file_paging_footer_and_edit_file_visible_diff(tmp_path: Path) -> None:
    target = tmp_path / "sample.py"
    target.write_text("\n".join(f"x_{i} = {i}" for i in range(1, 26)) + "\n", encoding="utf-8")

    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, include_macos=False)

    # Paged read includes explicit line range and next offset guidance
    r_page = reg.execute("read_file", {"path": "sample.py", "offset": 1, "limit": 5})
    assert r_page.ok
    assert "Showing lines 1-5 of 25" in r_page.output
    assert "offset=6" in r_page.output

    # Edit returns visible unified diff in output (not just metadata)
    r_edit = reg.execute(
        "edit_file",
        {"path": "sample.py", "target": "x_3 = 3", "replacement": "x_3 = 300"},
    )
    assert r_edit.ok
    assert "```diff" in r_edit.output
    assert "-x_3 = 3" in r_edit.output
    assert "+x_3 = 300" in r_edit.output


def test_glob_search_files_and_repo_map_work_on_authorized_external_repo(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ext_repo = tmp_path / "external_repo"
    ext_repo.mkdir()
    (ext_repo / "module_a.py").write_text("def unique_sentinel_fn():\n    return 42\n", encoding="utf-8")

    # Even in WORKSPACE_SANDBOX, an explicit extra_read_root (like rt._runtime_source_root) is searchable!
    reg = ToolRegistry(workspace=ws, autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX)
    register_builtin_tools(reg, workspace=ws, extra_read_roots=(ext_repo,), include_macos=False)

    r_glob = reg.execute("glob", {"pattern": "**/*.py", "path": str(ext_repo)})
    assert r_glob.ok and "module_a.py" in r_glob.output

    r_search = reg.execute("search_files", {"pattern": "unique_sentinel_fn", "subpath": str(ext_repo)})
    assert r_search.ok and "unique_sentinel_fn" in r_search.output

    r_map = reg.execute("repo_map", {"subpath": str(ext_repo)})
    assert r_map.ok and "module_a.py" in r_map.output


def test_parallel_read_batch_counts_as_one_exploration_step(tmp_path: Path) -> None:
    for idx in range(6):
        (tmp_path / f"f{idx}.txt").write_text(f"val={idx}\n", encoding="utf-8")

    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, include_macos=False)

    # One step issues 6 parallel read_file calls; with max_read_stall=3 this MUST NOT trip STRATEGY SHIFT!
    model = ReplayModel([
        {
            "content": "",
            "tool_calls": [
                {"id": f"c{idx}", "name": "read_file", "arguments": {"path": f"f{idx}.txt"}}
                for idx in range(6)
            ],
        },
        {"content": "Read all 6 files cleanly."},
    ])
    loop = AgentLoop(model=model, tools=reg, workspace=tmp_path)
    res = loop.run_turn("Inspect all six files.", max_steps=6, max_read_stall=3)
    assert res["verdict"] == "complete"
    assert not any("STRATEGY SHIFT" in str(m.get("content") or "") for m in res["messages"])


def test_context_guard_preserves_user_prompt_past_nudges_and_compacts_single_deep_turn() -> None:
    guard = ContextGuard(ContextBudget(ctx_window=1400, reserve_for_completion=300, safety_margin=100))
    msgs: list[dict[str, Any]] = [{"role": "user", "content": "ORIGINAL_USER_GOAL: fix the auth bug"}]
    for i in range(8):
        msgs.append({
            "role": "assistant",
            "content": f"Step {i} analysis " + ("a" * 350),
            "tool_calls": [{"id": f"tc_{i}", "name": "read_file", "arguments": {"path": f"f{i}.py"}}],
        })
        msgs.append({"role": "tool", "tool_call_id": f"tc_{i}", "name": "read_file", "content": f"body {i} " + ("b" * 700)})
    msgs.append({"role": "user", "content": "STRATEGY SHIFT: synthetic nudge", "_synthetic_nudge": True})
    msgs.append({"role": "assistant", "content": "Final step analysis", "tool_calls": [{"id": "tc_last", "name": "read_file", "arguments": {"path": "last.py"}}]})
    msgs.append({"role": "tool", "tool_call_id": "tc_last", "name": "read_file", "content": "latest observation"})

    trim = guard.trim_to_fit(msgs, system_prompt="sys", tools=())
    assert trim.dropped_count > 0
    # Original user goal MUST remain pinned, NOT evicted by the synthetic nudge!
    assert any("ORIGINAL_USER_GOAL" in str(m.get("content") or "") for m in trim.messages)


def test_roomlink_youtube_tools_return_tool_result(tmp_path: Path) -> None:
    from jaeger_gateway.compat.hermes.phone_roomlink_runtime import register_roomlink_extra_tools

    reg = ToolRegistry(workspace=tmp_path)
    from jaeger_gateway import ModularGatewayRuntime

    register_roomlink_extra_tools(reg, state_dir=tmp_path)
    assert reg.get_spec("youtube_latest_playlist_video") is None
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.plugin_runtime.install("youtube-director")
        assert rt.plugin_runtime.set_enabled("youtube-director", True)["loaded"]
        register_roomlink_extra_tools(reg, state_dir=rt.state_dir, runtime=rt)
        res = reg.execute("youtube_latest_playlist_video", {})
        assert isinstance(res, ToolResult)
        assert res.ok is False and "required" in (res.error or "")
        rt.plugin_runtime.set_enabled("youtube-director", False)
        assert reg.get_spec("youtube_latest_playlist_video") is None
    finally:
        rt.close()
