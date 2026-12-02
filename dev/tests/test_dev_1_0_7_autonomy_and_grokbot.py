"""Regression tests for dev/1.0.7 P0 stability + P1 Grok-Bot Contacts, DMs, Library, and Permissions."""

from __future__ import annotations

from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_authority.destructive import shell_command_reason
from jaeger_contracts import ToolResult
from jaeger_gateway import ModularGatewayRuntime
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry, ToolSpec


def test_p0_destructive_blocks_mail_binary_and_sandbox_check() -> None:
    reason_mail = shell_command_reason("/System/Applications/Mail.app/Contents/MacOS/Mail --help")
    assert reason_mail is not None
    assert "Seatbelt" in reason_mail

    reason_sb = shell_command_reason("python3 -c 'import ctypes; lib.sandbox_check(1, b\"file-read\", 0)'")
    assert reason_sb is not None
    assert "sandbox_check" in reason_sb


def test_p0_agent_loop_returns_tool_calls_history(tmp_path: Path) -> None:
    reg = ToolRegistry(workspace=tmp_path)
    reg.register(
        ToolSpec(
            name="echo_tool",
            description="Echo",
            schema={"type": "object", "properties": {"msg": {"type": "string"}}},
            handler=lambda args: ToolResult("echo_tool", True, output=str(args.get("msg") or "")),
            read_only=True,
        )
    )
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "tc1", "name": "echo_tool", "arguments": {"msg": "hello"}}]},
        {"content": "All done.", "tool_calls": []},
    ])
    loop = AgentLoop(model=model, tools=reg, session_id="sess_test")
    res = loop.run_turn("Run echo_tool once")
    assert res["verdict"] == "complete"
    assert isinstance(res.get("tool_calls"), list)
    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["tool"] == "echo_tool"
    assert res["tool_calls"][0]["arguments"] == {"msg": "hello"}


def test_p0_extract_turn_evidence_parses_loop_arguments_key() -> None:
    ev = ModularGatewayRuntime._extract_turn_evidence(  # noqa: SLF001
        {
            "steps": 2,
            "content": "Checked status",
            "tool_calls": [
                {"tool": "shell", "arguments": {"command": "git status"}, "ok": True},
                {"tool": "edit_file", "arguments": {"path": "a.py"}, "ok": True},
            ],
        }
    )
    assert ev.ok_tool_calls == 2
    assert ev.mutating_tool_calls == 1
    assert ev.readonly_poll_only is False


def test_p0_subagent_loop_creates_isolated_scratch_and_injects_goal_id(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
        rt._subagent_meta["sub_test_1"] = {"agent_id": "sub_test_1", "role": "coder", "goal_id": "goal_alpha"}  # noqa: SLF001
        loop = rt._build_subagent_loop("sub_test_1", "coder", None, is_autonomous=True)  # noqa: SLF001
        expected_scratch = tmp_path / "state" / "agent-workspaces" / "coder"
        assert expected_scratch.is_dir()
        assert str(expected_scratch) in loop._system_prompt  # noqa: SLF001

        res = loop._tools.execute("check_back", {"when": "in 10 minutes", "note": "Check build status"})  # noqa: SLF001
        assert res.ok is True
        pending = rt.check_backs.list_items(status="pending")
        assert len(pending) == 1
        assert pending[0].goal_id == "goal_alpha"
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_p1_bots_dm_and_artifacts_http_routes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "aether-video" / "outputs").mkdir(parents=True, exist_ok=True)
    sample_report = ws / "aether-video" / "outputs" / "demo_summary.md"
    sample_report.write_text("# Demo Report\nReady.\n", encoding="utf-8")
    secret_env = ws / ".env"
    secret_env.write_text("SECRET=1\n", encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    app = rt.build_app()
    try:
        async with TestClient(TestServer(app)) as client:
            r_bots = await client.get("/v1/bots")
            assert r_bots.status == 200
            d_bots = await r_bots.json()
            assert d_bots["ok"] is True
            bot_ids = [b["bot_id"] for b in d_bots["bots"]]
            assert "coder" in bot_ids
            assert "researcher" in bot_ids

            r_msgs = await client.get("/v1/bots/coder/messages")
            assert r_msgs.status == 200
            d_msgs = await r_msgs.json()
            assert d_msgs["ok"] is True
            assert d_msgs["session_id"] == "sess_bot_coder"
            assert d_msgs["messages"] == []

            # Bot DM messages MUST NEVER leak into Main Chat (/v1/sessions/sess_jaeger_chat/messages)
            rt.store.main_chat_session()
            rt.store.append_message("sess_jaeger_chat", "user", "Hello Jaeger")
            rt._append_bot_dm_message("coder", "assistant", "PRIVATE_BOT_DM_ONLY")  # noqa: SLF001
            r_main = await client.get("/v1/sessions/sess_jaeger_chat/messages?page=latest")
            assert r_main.status == 200
            d_main = await r_main.json()
            main_texts = [str(m.get("content") or "") for m in d_main.get("messages") or []]
            assert any("Hello Jaeger" in t for t in main_texts)
            assert not any("PRIVATE_BOT_DM_ONLY" in t for t in main_texts)

            r_art = await client.get("/v1/artifacts")
            assert r_art.status == 200
            d_art = await r_art.json()
            assert d_art["ok"] is True
            names = [a["filename"] for a in d_art["artifacts"]]
            assert "demo_summary.md" in names

            # Fail-closed file serving: allowed artifact works, .env is blocked
            r_ok = await client.get(f"/v1/artifacts/file?path={sample_report}")
            assert r_ok.status == 200
            assert "Demo Report" in await r_ok.text()

            r_denied = await client.get(f"/v1/artifacts/file?path={secret_env}")
            assert r_denied.status == 404
    finally:
        rt.close()


def test_p0_runtime_upgrade_preserves_recent_verbatim_chat_history(tmp_path: Path) -> None:
    """Gateway restarts / new git commits must NOT wipe recent verbatim chat history."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        sid = rt.store.main_chat_session()["session_id"]
        rt.store.append_message(sid, "user", "Make sure my trip videos are safe on the NAS")
        rt.store.append_message(sid, "assistant", "Checked — locating your trip videos now.")
        sig_v1 = {
            "autonomy_mode": "workspace_sandbox",
            "sandbox": "macos_seatbelt",
            "version": "1.0.6",
            "boot_commit": "aaaa1111",
            "tools_visible_count": 118,
        }
        s1 = rt.store.sync_single_thread_context(sid, runtime_signature=sig_v1, idle_gap_s=14400.0)
        assert s1["auto_rolled"] is False
        assert s1["reset_after_id"] == 0

        # Simulate Gateway restart onto a newer commit with more tools: verbatim history MUST survive!
        sig_v2 = {
            "autonomy_mode": "workspace_sandbox",
            "sandbox": "macos_seatbelt",
            "version": "1.0.7",
            "boot_commit": "bbbb2222",
            "tools_visible_count": 120,
        }
        rt.store.append_message(sid, "user", "What did I just ask you to do?")
        s2 = rt.store.sync_single_thread_context(
            sid,
            runtime_signature=sig_v2,
            idle_gap_s=14400.0,
            current_prompt="What did I just ask you to do?",
        )
        assert s2["auto_rolled"] is False
        assert s2["reset_after_id"] == 0
    finally:
        rt.close()
