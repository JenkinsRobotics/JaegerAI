"""Regression tests for role-scoped progressive subagent tool routing (<= 16 schemas)."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_models.router import ReplayModel


def test_subagent_loop_caps_active_tool_schemas_and_keeps_role_tools(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        replay = ReplayModel([{"content": "done", "tool_calls": []}])
        rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: replay  # type: ignore[method-assign]
        loop = rt._build_subagent_loop("sub_ops_1", "ops", None, is_autonomous=True)
        res = loop.run_turn("Check disk space on unas over SSH and clean /tmp caches.")
        assert res["content"] == "done"

        sent_tools = replay.calls[-1]["kwargs"]["tools"]
        sent_names = {t["name"] for t in sent_tools}
        # Never dump all ~200+ tool schemas into a subagent step!
        assert len(sent_tools) <= 16, f"Expected <= 16 active tools, got {len(sent_tools)}: {sorted(sent_names)}"
        assert "report_to_parent" in sent_names
        assert "tool_search" in sent_names
        assert "shell" in sent_names or "remote_exec" in sent_names
        # Irrelevant domain schemas must be deferred
        assert not any(n.startswith("minecraft_") for n in sent_names)
        assert not any(n.startswith("youtube_") for n in sent_names)
        assert not any(n.startswith("homekit_") for n in sent_names)
        # Deferred catalog in system prompt must be compact (< 600 chars), not a 5,700-char wall
        sys_prompt = replay.calls[-1]["messages"][0]["content"]
        assert len(sys_prompt) < 3500, f"Subagent system prompt bloated: {len(sys_prompt)} chars"
    finally:
        rt.close()


def test_domain_toolset_router_routes_dynamic_remote_host_aliases() -> None:
    router = DomainToolsetRouter(extra_domain_keywords={"remote_nodes": ("unas", "gpu-box")})
    avail = [
        "remote_hosts", "remote_discover", "remote_connect", "remote_exec",
        "shell", "read_file", "web_search", "tool_search", "tool_describe", "tool_call",
        "minecraft_move", "youtube_watch_video",
    ]
    for phrasing in (
        "Check free space on unas",
        "Clean old backups on my NAS drive",
        "Run nvidia-smi on gpu-box",
    ):
        plan = router.select(phrasing, available_tools=avail, max_active=16)
        assert "remote_nodes" in plan.domains, f"Failed to route remote_nodes for: {phrasing}"
        assert "remote_exec" in plan.active_tools
        assert "remote_hosts" in plan.active_tools
