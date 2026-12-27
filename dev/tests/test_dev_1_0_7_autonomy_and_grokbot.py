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


def test_p0_subagent_loop_creates_isolated_scratch_and_injects_goal_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_CACHE_DIR", str(tmp_path / "cache"))
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
        rt._subagent_meta["sub_test_1"] = {"agent_id": "sub_test_1", "role": "coder", "goal_id": "goal_alpha"}  # noqa: SLF001
        loop = rt._build_subagent_loop("sub_test_1", "coder", None, is_autonomous=True)  # noqa: SLF001
        expected_scratch = tmp_path / "cache" / "agent-workspaces" / "coder"
        assert expected_scratch.is_dir()
        assert str(expected_scratch) in loop._system_prompt  # noqa: SLF001
        assert str(tmp_path / "state" / "agent-workspaces") not in loop._system_prompt  # noqa: SLF001

        res = loop._tools.execute("check_back", {"when": "in 10 minutes", "note": "Check build status"})  # noqa: SLF001
        assert res.ok is True
        pending = rt.check_backs.list_items(status="pending")
        assert len(pending) == 1
        assert pending[0].goal_id == "goal_alpha"
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_p1_bots_dm_and_artifacts_http_routes(tmp_path: Path) -> None:
    ws = tmp_path / ".cache" / "ws"
    (ws / "outputs").mkdir(parents=True, exist_ok=True)
    sample_report = ws / "outputs" / "demo_summary.md"
    sample_report.write_text("# Demo Report\nReady.\n", encoding="utf-8")
    hidden = ws / "outputs" / ".private" / "hidden.md"
    hidden.parent.mkdir()
    hidden.write_text("hidden", encoding="utf-8")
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
            assert "hidden.md" not in names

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


@pytest.mark.asyncio
async def test_107_audit_artifact_confinement_xss_and_owner_auth(tmp_path: Path) -> None:
    """Artifacts must block state secrets/profiles, sandbox HTML/SVG, and enforce owner auth."""
    from jaeger_gateway.auth import GatewayAuthPolicy

    ws = tmp_path / "ws"
    state = tmp_path / "state"
    (ws / "outputs").mkdir(parents=True, exist_ok=True)
    html_art = ws / "outputs" / "preview.html"
    html_art.write_text("<html><script>alert(1)</script></html>", encoding="utf-8")
    (ws / ".env.local").write_text("SECRET=1\n", encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=state, workspace=ws)
    try:
        rt.identity.owner_model.set_entry("private_note", "preferences", "Keep local", use_in_chat=False)
        (state / "mcp_servers.json").write_text('{"env":{"API_KEY":"secret"}}', encoding="utf-8")
        (state / "credentials.json").write_text('{"token":"secret"}', encoding="utf-8")

        # State-dir secrets & profile MUST NEVER resolve via artifact endpoint
        assert rt.resolve_artifact_file(str(state / "owner_profile.json")) is None
        assert rt.resolve_artifact_file(str(state / "mcp_servers.json")) is None
        assert rt.resolve_artifact_file(str(state / "credentials.json")) is None
        assert rt.resolve_artifact_file(str(ws / ".env.local")) is None

        # Owner request serves HTML as sandboxed attachment with nosniff
        app_owner = rt.build_app()
        async with TestClient(TestServer(app_owner)) as client:
            r_html = await client.get(f"/v1/artifacts/file?path={html_art}")
            assert r_html.status == 200
            assert r_html.headers.get("X-Content-Type-Options") == "nosniff"
            assert "attachment" in (r_html.headers.get("Content-Disposition") or "")
            assert r_html.headers.get("Content-Security-Policy") == "sandbox"

        # Non-owner bearer token MUST get 403 on artifacts, bot DM, and permission rule deletion
        auth = GatewayAuthPolicy(
            allow_loopback_unauthenticated=False,
            tokens={"scoped-tok": "client:scoped"},
        )
        app_scoped = rt.build_app(auth=auth)
        headers = {"Authorization": "Bearer scoped-tok"}
        async with TestClient(TestServer(app_scoped)) as client:
            assert (await client.get("/v1/artifacts", headers=headers)).status == 403
            assert (await client.get(f"/v1/artifacts/file?path={html_art}", headers=headers)).status == 403
            assert (await client.post("/v1/bots/coder/chat", json={"message": "hi"}, headers=headers)).status == 403
            assert (await client.delete("/v1/permissions/rules/r1", headers=headers)).status == 403
    finally:
        rt.close()


def test_107_audit_completion_case_insensitive_and_windows_fallback(tmp_path: Path) -> None:
    """Completion contracts block case-variant secrets & WAL files, and Windows fallback verifies safely."""
    from jaeger_contracts.completion import normalize_completion
    from jaeger_tools.workspace_receipts import _check_file_windows_fallback

    for bad in ("Secrets.json", "ID_RSA", "Owner_Profile.JSON", "gateway.db-wal", "state.sqlite3-shm"):
        with pytest.raises(ValueError):
            normalize_completion({"artifacts": [bad]})

    with pytest.raises(ValueError):
        normalize_completion({"artifacts": ["report.json", "Report.json"]})

    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "invoice.json").write_text('{"tax_total": 62.4}', encoding="utf-8")
    receipt = _check_file_windows_fallback(
        tmp_path,
        "out/invoice.json",
        [{"path": "out/invoice.json", "pointer": "/tax_total", "equals": 62.4}],
    )
    assert receipt["path"] == "out/invoice.json"
    assert receipt["size_bytes"] > 0
    assert receipt["verified_checks"] == [{"kind": "json_equals", "pointer": "/tax_total"}]

    outside = tmp_path.parent / f"outside-{tmp_path.name}.txt"
    outside.write_text("secret", encoding="utf-8")
    link = tmp_path / "out" / "link.txt"
    link.symlink_to(outside)
    try:
        with pytest.raises(ValueError):
            _check_file_windows_fallback(tmp_path, "out/link.txt", [])
    finally:
        outside.unlink(missing_ok=True)


def test_107_audit_autonomy_hardening_and_owner_model_bounds(tmp_path: Path) -> None:
    """Verify normalized board moves, actor isolation, paused-plan check-backs, cursor, and owner profile."""
    from jaeger_cognition.owner_model import OwnerModel
    from jaeger_gateway.stream import SessionEventHub
    from jaeger_orchestration.task_board import BoardError

    # 1. OwnerModel writes cleanly into a new directory and preserves max-length shared entries in chat_context
    om = OwnerModel(tmp_path / "nested" / "state")
    long_val = "A" * 1450
    om.set_entry("long_pref", "preferences", long_val, use_in_chat=True)
    ctx = om.chat_context()
    assert long_val in ctx

    # 2. SessionEventHub.history_cursor skips trailing scheduled.result after completed foreground turn
    hub = SessionEventHub()
    gen = hub.open_generation("sess_a", request_id="req1")
    hub.publish("sess_a", "run.started", {"request_id": "req1"}, generation=gen)
    hub.publish("sess_a", "run.completed", {"request_id": "req1"}, generation=gen)
    hub.publish_scheduled_result(session_id="sess_a", job_id="job1", message_id=99, content="Done", created_at=1.0)
    assert hub.history_cursor("sess_a") == 3

    # 3. TaskBoard normalized move='DONE', cross-worker isolation, paused plan check-backs & terminal pause block
    rt = ModularGatewayRuntime(state_dir=tmp_path / "gw_state", workspace=tmp_path / "gw_ws")
    try:
        plan = rt.task_board.suggest_plan(
            source={"kind": "requested", "session_id": "sess_jaeger_chat", "request_id": "r1", "message_id": 1},
            title="Check plan",
            reason="Owner asked",
            items=[{
                "key": "s1", "title": "Produce file", "for_bot": "coder",
                "brief": "Write out.txt", "completion": {"artifacts": ["out.txt"]},
            }],
        )
        started = rt.task_board.move_plan(plan["id"], "run")
        item_id = started["item_ids"][0]
        rt.task_board.move(item_id, "take", actor_kind="dispatcher", bot_id="coder")

        # Worker calling move="DONE" (uppercase) MUST hit pending_verification, not complete
        res_done = rt._task_board_update(item_id=item_id, move="DONE", actor_kind="bot", actor_id="coder")  # noqa: SLF001
        assert res_done["ok"] is True
        assert res_done.get("pending_verification") is True
        assert rt.task_board.get(item_id).state == "working"

        # Another worker (ops) MUST NOT mutate coder's active item
        res_impersonate = rt._task_board_update(item_id=item_id, move="failed", actor_kind="bot", actor_id="ops", text="nope")  # noqa: SLF001
        assert res_impersonate["ok"] is False

        # Pausing plan prevents due check-backs for that plan from firing
        rt.task_board.move_plan(plan["id"], "pause")
        cb = rt.check_backs.schedule(when="in 1 minute", note="Check render", goal_id=plan["id"])
        due = rt.check_backs.claim_due(now=cb.due_at + 10, durable_handoff=True, skip_goal_ids=rt.task_board.paused_plan_ids())
        assert due == []

        # Terminal blocked plan MUST NOT be pausable
        rt.task_board.move_plan(plan["id"], "resume")
        rt.task_board.move(item_id, "failed", actor_kind="owner", text="failed")
        with pytest.raises(BoardError):
            rt.task_board.move_plan(plan["id"], "pause")

        # 4. Soak sample short-circuits min_interval_s before touching store.health_check
        calls = {"n": 0}
        orig_hc = rt.store.health_check

        def counted_hc(*args, **kwargs):
            calls["n"] += 1
            return orig_hc(*args, **kwargs)

        rt.store.health_check = counted_hc  # type: ignore[method-assign]
        assert rt._record_soak_sample(min_interval_s=300.0) is False  # noqa: SLF001
        assert calls["n"] == 0
    finally:
        rt.close()
