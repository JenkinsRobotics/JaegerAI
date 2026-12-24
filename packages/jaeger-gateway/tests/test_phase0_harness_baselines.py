"""Phase 0 red-baseline regressions for JaegerAI execution harness and safety/readiness fixes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.model_failure import ProviderBoundary
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    load_unified_skill,
    search_unified_skills,
)
from jaeger_gateway.runtime_modules.session_lifecycle import (
    session_fork,
    session_rewind,
)
from jaeger_gateway.runtime_modules.turn_context_builder import (
    collect_hysteresis_history,
)
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_models.http_transport import ModelCallCancelled
from jaeger_skills.workspace import WorkspaceSkillStore


def test_task_continuity_store_lifecycle_and_invalidation(tmp_path: Path) -> None:
    """Hermes + Jaeger persistence & invalidation contract on existing GatewayStore."""
    db_path = tmp_path / "gateway.sqlite3"
    store = GatewayStore(db_path)
    ws_a = str(tmp_path / "repo_a")
    ws_b = str(tmp_path / "repo_b")
    sess = store.create_session(title="Coding Session", workspace=ws_a)
    sid = sess["session_id"]

    msg1_id = store.append_message(sid, "user", "Inspect loop.py and fix the compaction bug")
    msg2_id = store.append_message(sid, "assistant", "I found the bug. Should I apply the fix?")

    task = {
        "task_id": "task_001",
        "domain": "coding_workspace",
        "workspace": ws_a,
        "originating_request_id": "req_001",
        "originating_message_id": int(msg1_id),
        "status": "active",
    }
    ok, rev1 = store.set_active_task(sid, task, expected_task_revision=0)
    assert ok is True and rev1 == 1

    # Persists across SQLite reopen.
    reopened = GatewayStore(db_path)
    loaded = reopened.get_active_task(sid)
    assert loaded is not None
    assert loaded["task_id"] == "task_001"
    assert loaded["domain"] == "coding_workspace"
    assert loaded["workspace"] == ws_a
    assert loaded["task_revision"] == 1

    # Stale revision rejected (late-worker CAS guard).
    ok_stale, _ = reopened.set_active_task(sid, {**task, "task_id": "task_late"}, expected_task_revision=0)
    assert ok_stale is False

    # Unrelated sidebar preference edit preserves active_task without bumping task_revision.
    assert reopened.update_session_preferences(sid, model="codex:gpt-6-sol", workspace=None, pinned=True) is True
    after_pref = reopened.get_active_task(sid)
    assert after_pref is not None and after_pref["task_id"] == "task_001" and after_pref["task_revision"] == 1

    # Fork MUST NOT inherit active_task.
    rt = SimpleNamespace(store=reopened, _session_modes={}, _turn_diffs={}, shadow_checkpoints=None, workspace=Path(ws_a))
    fork_res = session_fork(rt, sid)
    assert fork_res["ok"] is True
    fork_sid = fork_res["session"]["session_id"]
    assert reopened.get_active_task(fork_sid) is None

    # Rewind past originating message MUST clear stale active_task.
    msg3_id = reopened.append_message(sid, "user", "Second task prompt")
    ok2, rev2 = reopened.set_active_task(
        sid,
        {**task, "task_id": "task_002", "originating_message_id": int(msg3_id)},
        expected_task_revision=1,
    )
    assert ok2 is True and rev2 == 2
    rt_rewind = SimpleNamespace(
        store=reopened,
        _session_modes={},
        _turn_diffs={},
        shadow_checkpoints=SimpleNamespace(list_checkpoints=lambda _ws, limit=20: []),
        workspace=Path(ws_a),
    )
    rewind_res = session_rewind(rt_rewind, sid, message_id=int(msg2_id))
    assert rewind_res["ok"] is True
    assert reopened.get_active_task(sid) is None

    # Workspace change via update_session_preferences MUST clear active_task in the same transaction.
    ok3, rev3 = reopened.set_active_task(sid, {**task, "task_id": "task_003"}, expected_task_revision=3)
    assert ok3 is True and rev3 == 4
    assert reopened.update_session_preferences(sid, model=None, workspace=ws_b) is True
    assert reopened.get_active_task(sid) is None

    # Late worker trying to clear mismatched task_id is rejected.
    ok4, _ = reopened.set_active_task(sid, {**task, "task_id": "task_004", "workspace": ws_b}, expected_task_revision=5)
    assert ok4 is True
    assert reopened.clear_active_task(sid, expected_task_id="task_003") is False
    assert reopened.get_active_task(sid)["task_id"] == "task_004"
    assert reopened.clear_active_task(sid, expected_task_id="task_004") is True
    assert reopened.get_active_task(sid) is None


def test_followup_coding_turn_preserves_tools_and_agents_md_via_task_continuity(tmp_path: Path) -> None:
    """Two-turn coding continuity preserves active coding tools + reloads AGENTS.md; topic shift & guest clear it."""
    from jaeger_gateway.runtime_modules.turn_runner import (
        resolve_turn_toolset_and_context,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "AGENTS.md").write_text("# Repo Rules\nRun pytest before committing.\n", encoding="utf-8")
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sid = store.create_session(title="Dev", workspace=str(repo))["session_id"]
    avail = ["read_file", "edit_file", "write_file", "shell", "search_files", "glob", "tool_search", "tool_describe", "tool_call", "ask_user"]

    # Turn 1: explicit coding prompt -> activates coding_workspace and records active task.
    plan1, ctx1, active1 = resolve_turn_toolset_and_context(
        store=store,
        session_id=sid,
        prompt="Inspect loop.py and fix the compaction bug",
        turn_workspace=repo,
        available_tools=avail,
        guest=False,
        needs_target=False,
        request_id="req_1",
    )
    assert {"read_file", "edit_file", "shell"} <= set(plan1.active_tools)
    assert "AGENTS.md" in ctx1
    assert active1 is not None and active1["domain"] == "coding_workspace"

    # Turn 2: natural approval follow-up -> keeps coding tools active and reloads AGENTS.md from disk.
    plan2, ctx2, _ = resolve_turn_toolset_and_context(
        store=store,
        session_id=sid,
        prompt="Yes, go ahead and apply that fix",
        turn_workspace=repo,
        available_tools=avail,
        guest=False,
        needs_target=False,
        request_id="req_2",
    )
    assert {"read_file", "edit_file", "shell"} <= set(plan2.active_tools)
    assert "AGENTS.md" in ctx2

    # Guest turn MUST NOT receive AGENTS.md or bypass available_tools gate.
    plan_guest, ctx_guest, _ = resolve_turn_toolset_and_context(
        store=store,
        session_id=sid,
        prompt="Yes, go ahead and apply that fix",
        turn_workspace=repo,
        available_tools=["ask_user", "tool_search"],
        guest=True,
        needs_target=False,
        request_id="req_guest",
    )
    assert "edit_file" not in plan_guest.active_tools
    assert ctx_guest == ""

    # Explicit topic shift clears coding task continuity.
    plan_shift, ctx_shift, _ = resolve_turn_toolset_and_context(
        store=store,
        session_id=sid,
        prompt="New topic: what is the weather in Tokyo tomorrow?",
        turn_workspace=repo,
        available_tools=avail,
        guest=False,
        needs_target=False,
        request_id="req_shift",
    )
    assert "coding_workspace" not in plan_shift.domains
    assert ctx_shift == ""
    assert store.get_active_task(sid) is None


def test_cross_turn_tool_execution_replay_reconstructs_prior_actions(tmp_path: Path) -> None:
    """Turn 2 history reconstruction includes compact summary of Turn 1 tool calls & outcomes."""
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sid = store.create_session(title="Replay", workspace=str(tmp_path))["session_id"]
    store.append_message(sid, "user", "Check loop.py and run tests")
    store.append_message(
        sid,
        "assistant",
        "I inspected loop.py and ran pytest; test_x failed.",
        metadata={
            "request_id": "req_t1",
            "tool_trace": [
                {"name": "read_file", "args": "path=packages/jaeger-loop/src/jaeger_loop/loop.py", "ok": True, "summary": "read 120 lines"},
                {"name": "shell", "args": "command=pytest -q", "ok": False, "summary": "AssertionError in test_x"},
            ],
        },
    )
    store.append_message(sid, "user", "Fix test_x now")
    rt = SimpleNamespace(
        store=store,
        _verbatim_anchors={},
        workspace=tmp_path,
        state_dir=tmp_path,
        tools=SimpleNamespace(list_tools=list),
        _autonomy_mode=SimpleNamespace(value="full_access"),
        sandbox=SimpleNamespace(name="unconfined"),
        _boot_app_version="0.0.9",
        _boot_git_commit="test",
    )
    recent_newest, _digest = collect_hysteresis_history(
        rt, sid, "Fix test_x now", "Fix test_x now", None
    )
    joined = "\n".join(str(m.get("content") or "") for m in recent_newest)
    assert "read_file" in joined
    assert "AssertionError in test_x" in joined


def test_provider_boundary_does_not_convert_model_cancellation_to_provider_failed() -> None:
    """User Stop (ModelCallCancelled) must propagate cleanly rather than becoming ProviderFailed."""
    boundary = ProviderBoundary()
    with pytest.raises(ModelCallCancelled):
        boundary.on_model_call(SimpleNamespace(), lambda _ctx: (_ for _ in ()).throw(ModelCallCancelled("stopped")))


def test_sse_middleware_streams_text_on_ordinary_coding_read_and_test_turns(tmp_path: Path) -> None:
    """Ordinary coding/test turns mentioning file paths and pytest must stream text.delta live."""
    from jaeger_loop import AgentLoop
    from jaeger_models import CallableModel
    from jaeger_models.providers import _emit_delta
    from jaeger_tools import ToolRegistry, register_builtin_tools

    (tmp_path / "loop.py").write_text("x = 1\n", encoding="utf-8")
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    hub = SessionEventHub()
    gen = hub.open_generation("sess_stream")

    def _provider(_messages: Any, _opts: Any) -> dict[str, Any]:
        _emit_delta("text", "Hello live stream")
        return {"content": "Hello live stream", "streamed": True, "tool_calls": []}

    AgentLoop(
        model=CallableModel("fixture/stream", _provider),
        tools=tools,
        session_id="sess_stream",
        workspace=tmp_path,
        middlewares=[_SseLoopMiddleware("sess_stream", generation=gen, hub=hub)],
    ).run_turn("Inspect loop.py and run pytest to see what fails.")

    events = hub.replay_after("sess_stream", after_seq=0)
    assert any(
        ev.get("event") == "text.delta" and ev.get("payload", {}).get("delta") == "Hello live stream"
        for ev in events
    )


def test_put_approval_mode_invokes_enforced_mode_setter_and_health_is_truthful(tmp_path: Path) -> None:
    """PUT /v1/approvals/mode enforces real execution mode, and /health reports degraded when a subsystem is unhealthy."""
    from jaeger_gateway.coordinator import RunCoordinator

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_a, **_kw: {"content": "ok"})
    applied_modes: list[str] = []

    def _mode_setter(mode: str | None = None, **_kw: Any) -> dict[str, Any]:
        applied_modes.append(str(mode or ""))
        return {"ok": True, "autonomy_mode": str(mode or "ask_on_write")}

    class _FakeSupervisor:
        def snapshot(self) -> list[dict[str, Any]]:
            return [
                {"name": "scheduler", "healthy": True, "enabled": True, "detail": "running"},
                {"name": "integrations", "healthy": False, "enabled": True, "detail": "hung (startup_timeout)"},
            ]

        async def start_all(self) -> None:
            return None

        def start_all_nonblocking(self) -> None:
            return None

        def stop_all(self, timeout_s: float = 1.5) -> None:
            return None

    async def _run() -> None:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            execution_mode_setter=_mode_setter,
            subsystem_supervisor=_FakeSupervisor(),
        )
        async with TestClient(TestServer(app)) as client:
            res = await client.put("/v1/approvals/mode", json={"mode": "safe"})
            assert res.status == 200
            body = await res.json()
            assert body["ok"] is True
            assert applied_modes, "PUT /v1/approvals/mode was a placebo and never called mode_setter!"
            assert applied_modes[-1] == "ask_on_write"

            # Hermes approval modes (manual/smart/off) MUST also be accepted and enforced!
            for hermes_mode, expected_autonomy in (("manual", "ask_on_write"), ("smart", "workspace_sandbox"), ("off", "full_access")):
                r_hm = await client.put("/v1/approvals/mode", json={"mode": hermes_mode})
                assert r_hm.status == 200
                b_hm = await r_hm.json()
                assert b_hm["ok"] is True and b_hm["mode"] == hermes_mode and b_hm["autonomy_mode"] == expected_autonomy
                assert applied_modes[-1] == expected_autonomy

            hres = await client.get("/health")
            assert hres.status == 200
            hbody = await hres.json()
            assert hbody["all_green"] is False
            assert hbody["status"] == "degraded"
            assert hbody["approval_mode"] == "off"

    asyncio.run(_run())


def test_skills_store_and_unified_loader_support_multifile_shared_skills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Skills directories with helper scripts/references must be searchable and loadable from shared ~/.agents/skills."""
    shared_root = tmp_path / "shared_agents"
    skill_dir = shared_root / "skills" / "demo-craft"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")
    (skill_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-craft\ndescription: Demo multi-file skill with helper scripts.\n---\n# Demo Craft\nUse scripts/helper.py.\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("JAEGER_SHARED_SKILLS_DIR", str(shared_root / "skills"))
    store = WorkspaceSkillStore(shared_root)
    hits = store.search(query="demo-craft", limit=5)
    assert any(h.name == "demo-craft" for h in hits)
    loaded = store.load("demo-craft")
    assert "Use scripts/helper.py." in loaded

    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws", minecraft_skills=None)
    rt.state_dir.mkdir()
    rt.workspace.mkdir()
    unified_hits = search_unified_skills(rt, query="demo-craft", limit=5)
    assert any(r["name"] == "demo-craft" for r in unified_hits["results"])
    unified_text = load_unified_skill(rt, name="demo-craft")
    assert "Use scripts/helper.py." in unified_text
