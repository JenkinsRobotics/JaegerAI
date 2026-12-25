"""Regression tests for industry-standard prompt hygiene, <1,800-token core budget & single system message."""

from __future__ import annotations

from pathlib import Path

from jaeger_contracts import AutonomyMode
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models.router import ReplayModel
from jaeger_tools.remote_exec import RemoteHostConfig


def test_main_chat_prompt_is_lean_honest_and_uses_single_system_message(tmp_path: Path) -> None:
    # Seed a repo-like AGENTS.md in workspace so we prove non-coding turns don't dump it
    (tmp_path / "AGENTS.md").write_text("# Repo Guide\n## Golden Rules\nDo not leak repo rules into personal chat.\n", encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt._autonomy_mode = AutonomyMode.FULL_ACCESS
        rt._elevated_mode = True
        rt.remote_hosts.upsert(RemoteHostConfig(alias="unas", hostname="192.168.1.50", user="root"))
        rt.model = ReplayModel([{"content": "Checking unas now.", "tool_calls": []}])

        sid = rt.store.main_chat_session()["session_id"]
        rt.store.append_message(sid, "user", "earlier message")
        rt.store.append_message(sid, "assistant", "earlier reply")

        _, fut = rt.coordinator.submit(sid, "How much free space is left on unas?")
        res = fut.result(timeout=15)
        assert res["content"] == "Checking unas now."

        sent_msgs = rt.model.calls[-1]["messages"]
        sent_tools = rt.model.calls[-1]["kwargs"]["tools"]
        sent_tool_names = {t["name"] for t in sent_tools}

        # 1. STRICTLY ONE role="system" message (never mid-conversation role="system"!)
        system_msgs = [m for m in sent_msgs if m.get("role") == "system"]
        assert len(system_msgs) == 1, f"Expected exactly 1 system message, got {len(system_msgs)}"

        sys_text = system_msgs[0]["content"]
        # 2. Lean static prompt budget (< 7,200 chars ~= 1,800 tokens, down from 21,357 chars)
        assert len(sys_text) < 7200, f"System prompt still bloated: {len(sys_text)} chars"
        # 3. Volatile clock lives in trailing user <system-reminder>, NEVER in static msg[0]
        assert "Current local date/time:" not in sys_text
        assert sent_msgs[-1]["role"] == "user"
        assert "<system-reminder>" in sent_msgs[-1]["content"]
        assert "Current local date/time:" in sent_msgs[-1]["content"]
        assert "How much free space is left on unas?" in sent_msgs[-1]["content"]

        # 4. Zero irrelevant repo/hardware walls on a personal NAS query
        assert "Golden Rules" not in sys_text
        assert "Insta360 Link 2" not in sys_text
        assert "4-tier self-build" not in sys_text

        # 5. Zero self-contradictions or lies about deferred tools
        assert "Live callable tools:" not in sys_text
        assert "Never use `task_board_add`" not in sys_text
        assert "Say it is only a suggestion" not in sys_text

        # 6. Configured remote host alias routed remote_nodes tools automatically
        assert "remote_exec" in sent_tool_names
        assert "unas" in sys_text
    finally:
        rt.close()


def test_coding_turn_loads_project_context_block(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Repo Guide\n## Golden Rules\nAlways run pytest.\n", encoding="utf-8")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.model = ReplayModel([{"content": "Reading loop.py.", "tool_calls": []}])
        sid = rt.store.main_chat_session()["session_id"]
        _, fut = rt.coordinator.submit(sid, "Fix the bug in packages/jaeger-loop/src/jaeger_loop/loop.py")
        fut.result(timeout=15)
        sys_text = rt.model.calls[-1]["messages"][0]["content"]
        assert "Golden Rules" in sys_text
    finally:
        rt.close()


def test_fresh_hermes_comparison_has_capability_evidence(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / 'state', workspace=tmp_path)
    try:
        rt.model = ReplayModel([{'content': 'Checking.', 'tool_calls': []}])
        sid = rt.store.main_chat_session()['session_id']
        _, fut = rt.coordinator.submit(sid, 'Mwhat’s your thoughts against Herme’s agents')
        fut.result(timeout=15)
        tail = rt.model.calls[-1]['messages'][-1]['content']
        assert 'Capability evidence:' in tail
        assert 'search_workspace_skills' in tail.split('Capability evidence:')[1]
    finally:
        rt.close()


def test_assessment_respects_scope_and_skips_unrelated_chat() -> None:
    from jaeger_gateway.prompt_composer import compose_self_assessment

    assert not compose_self_assessment('Compare two camera lenses', ['memory_list'])
    for question in ('What can you do?', 'Jaeger vs Hermes', 'I thought you had those skills', 'Do you already have those skills?'):
        text = compose_self_assessment(question, ['memory_list', 'private_extension'])
        assert 'memory_list' in text
        assert 'private_extension' not in text
        assert 'search_workspace_skills' not in text
        assert 'unknown' in text
