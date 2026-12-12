"""Non-mocked end-to-end and Hypothesis stateful tests for Agent DMs,
delegate_task handoffs, live SessionEventHub SSE delivery, and Focus thread invariants.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from pathlib import Path

os.environ.setdefault("HYPOTHESIS_STORAGE_DIRECTORY", str(Path(tempfile.gettempdir()) / "jaeger-hypothesis"))

try:
    from hypothesis import HealthCheck, settings
    from hypothesis.configuration import set_hypothesis_home_dir
    from hypothesis.stateful import RuleBasedStateMachine, precondition, rule
    import hypothesis.strategies as st

    set_hypothesis_home_dir(str(Path(tempfile.gettempdir()) / "jaeger-hypothesis"))
    _HAS_HYPOTHESIS = True
except ImportError:  # pragma: no cover - optional dev dependency
    _HAS_HYPOTHESIS = False

from jaeger_gateway.runtime import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, ModularGatewayRuntime
from jaeger_models import ReplayModel


def test_direct_bot_dm_records_assignment_and_publishes_hub_sse(tmp_path: Path) -> None:
    """Direct Agent DM must persist assignment under sess_bot_<id>, surface it in
    get_bot_messages(), and publish live `bot.dm` events onto SessionEventHub.
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        sub_model = ReplayModel([{"content": "Build checked and all green."}])
        runtime._background_model = lambda *, is_autonomous=False, routing_snapshot=None: sub_model  # type: ignore[method-assign]

        sid = runtime._ensure_bot_dm_session("coder")
        before_events = runtime.hub._stream.read_since(sid, after_seq=0)
        before_seq = before_events[-1].seq if before_events else 0

        resp = runtime.send_bot_dm("coder", {"message": "Audit the gateway build"})
        assert resp["ok"] is True
        assert resp["session_id"] == sid
        assert resp["action"] == "dispatched"

        # Wait for the background specialist worker to settle cleanly.
        deadline = time.monotonic() + 10.0
        dm_snapshot = {}
        while time.monotonic() < deadline:
            dm_snapshot = runtime.get_bot_messages("coder", limit=50)
            assistant_texts = [m["content"] for m in dm_snapshot.get("messages", []) if m.get("role") == "assistant"]
            if any("Build checked and all green." in t for t in assistant_texts):
                break
            time.sleep(0.05)

        assert dm_snapshot.get("ok") is True
        # Regression check: assignments MUST appear in get_bot_messages (not filtered out by requester='chief').
        assert len(dm_snapshot.get("assignments") or []) >= 1
        assert dm_snapshot["assignments"][0]["requester"] == sid
        assistant_texts = [m["content"] for m in dm_snapshot.get("messages", []) if m.get("role") == "assistant"]
        assert any("Build checked and all green." in t for t in assistant_texts)

        # Regression check: SessionEventHub on sess_bot_coder MUST receive `bot.dm` events for live Studio refresh.
        after_events = runtime.hub._stream.read_since(sid, after_seq=before_seq)
        event_names = [e.event_type for e in after_events]
        assert "bot.dm" in event_names
    finally:
        runtime.close()


def test_background_delegate_task_mirrors_to_bot_dm_and_hands_off_to_main_chat(tmp_path: Path) -> None:
    """`delegate_task(role='coder', wait=False)` must mirror to `sess_bot_coder`,
    persist a completion handoff into `sess_jaeger_chat`, and publish live hub events on both.
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        runtime.store.main_chat_session()
        sub_model = ReplayModel([{"content": "Fixed the SSE handoff cleanly."}])
        runtime._background_model = lambda *, is_autonomous=False, routing_snapshot=None: sub_model  # type: ignore[method-assign]

        spawned = runtime._delegate_task(
            task="Verify SSE handoff",
            role="coder",
            read_only=True,
            wait=False,
            title="Verify SSE handoff",
        )
        aid = spawned["agent_id"]
        res = runtime.subagents.await_result(aid, timeout=10.0)
        assert res.get("verdict") == "complete"

        # Give _on_done callback a brief moment to flush SQLite + hub events.
        deadline = time.monotonic() + 5.0
        main_msgs = []
        while time.monotonic() < deadline:
            main_msgs = runtime.store.list_messages(MAIN_CHAT_SESSION_ID, limit=20)
            if any("Fixed the SSE handoff cleanly." in m["content"] for m in main_msgs):
                break
            time.sleep(0.05)

        # 1. Main Chat received persisted async handoff message + live subagent.completed hub event.
        assert any("@coder handoff" in m["content"] and "Fixed the SSE handoff cleanly." in m["content"] for m in main_msgs)
        main_events = [e.event_type for e in runtime.hub._stream.read_since(MAIN_CHAT_SESSION_ID, after_seq=0)]
        assert "subagent.completed" in main_events

        # 2. Coder Direct DM mirrored both delegation and completion + live bot.dm hub event.
        bot_dm = runtime.get_bot_messages("coder", limit=20)
        dm_contents = [m["content"] for m in bot_dm["messages"]]
        assert any("Delegated from Jaeger: Verify SSE handoff" in c for c in dm_contents)
        assert any("Fixed the SSE handoff cleanly." in c for c in dm_contents)
        bot_events = [e.event_type for e in runtime.hub._stream.read_since("sess_bot_coder", after_seq=0)]
        assert "bot.dm" in bot_events

        # 3. Internal agent log still records spawn + completion.
        agent_log = runtime.store.list_messages(AGENT_SESSION_ID, limit=20)
        assert any(aid in m["content"] for m in agent_log)
    finally:
        runtime.close()


if _HAS_HYPOTHESIS:

    class JaegerSessionAndDMStateMachine(RuleBasedStateMachine):
        """Hypothesis stateful invariant test over Focus threads + Bot DM persistence + hub SSE delivery."""

        def __init__(self) -> None:
            super().__init__()
            import tempfile
            self._tmp = tempfile.TemporaryDirectory(prefix="jaeger_hyp_")
            root = Path(self._tmp.name)
            ws = root / "ws"
            ws.mkdir()
            self.runtime = ModularGatewayRuntime(state_dir=root / "state", workspace=ws, portable_core=True)
            self.runtime.store.main_chat_session()
            self.runtime.store.create_session(session_id="sess_job_series_keep", title="Scheduled Job keep")
            self.focus_ids: set[str] = set()
            self.bot_dm_counts: dict[str, int] = {"coder": 0, "ops": 0, "researcher": 0, "creator": 0}

        @rule(title=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 ", min_size=1, max_size=24))
        def create_focus_thread(self, title: str) -> None:
            clean = title.strip() or "Focus topic"
            sess = self.runtime.store.create_session(title=clean)
            sid = sess["session_id"]
            self.runtime.store.append_message(sid, "user", f"hello {clean}")
            self.focus_ids.add(sid)
            audit = self.runtime._list_sessions_audit(only_focus_threads=True)
            assert {s["session_id"] for s in audit["sessions"]} == self.focus_ids

        @rule(bot_id=st.sampled_from(["coder", "ops", "researcher", "creator"]), body=st.text(alphabet="abcdefg ", min_size=2, max_size=30))
        def post_bot_dm_message(self, bot_id: str, body: str) -> None:
            clean = body.strip() or "ping"
            sid = self.runtime._ensure_bot_dm_session(bot_id)
            before = self.runtime.hub._stream.read_since(sid, after_seq=0)
            before_seq = before[-1].seq if before else 0
            msg_id = self.runtime._append_bot_dm_message(bot_id, "assistant", clean)
            assert msg_id is not None
            self.bot_dm_counts[bot_id] += 1
            snap = self.runtime.get_bot_messages(bot_id, limit=200)
            assert len(snap["messages"]) == self.bot_dm_counts[bot_id]
            after = self.runtime.hub._stream.read_since(sid, after_seq=before_seq)
            assert any(e.event_type == "bot.dm" for e in after)

        @precondition(lambda self: bool(self.focus_ids))
        @rule()
        def purge_all_focus_threads_preserves_core_and_bots(self) -> None:
            res = self.runtime._delete_sessions_safe(delete_all_focus_threads=True, dry_run=False)
            assert res["deleted_count"] == len(self.focus_ids)
            self.focus_ids.clear()
            remaining = {s["session_id"] for s in self.runtime.store.list_sessions(limit=200)}
            assert MAIN_CHAT_SESSION_ID in remaining
            assert "sess_job_series_keep" in remaining
            for bot_id, cnt in self.bot_dm_counts.items():
                if cnt > 0:
                    assert f"sess_bot_{bot_id}" in remaining

        def teardown(self) -> None:
            self.runtime.close()
            self._tmp.cleanup()

    TestJaegerStatefulInvariants = JaegerSessionAndDMStateMachine.TestCase
    TestJaegerStatefulInvariants.settings = settings(
        max_examples=12,
        stateful_step_count=10,
        deadline=None,
        database=None,
        suppress_health_check=[HealthCheck.too_slow],
    )


def test_session_event_hub_async_waiters_scale_and_cleanup() -> None:
    """40 concurrent async SSE waiters wake immediately from a background thread
    publish without consuming thread-pool workers, and clean up on cancellation.
    """
    import threading
    from jaeger_gateway.stream import SessionEventHub

    async def scenario() -> None:
        hub = SessionEventHub()
        sid = "sess_sse_scale_test"
        hub.open_generation(sid)

        waiters = [asyncio.create_task(hub.wait_for_events_async(sid, 0, timeout=5.0)) for _ in range(40)]
        await asyncio.sleep(0.02)
        assert hub.has_waiters()
        assert len(hub._async_waiters.get(sid, set())) == 40  # noqa: SLF001

        def bg_publish() -> None:
            hub.publish(sid, "bot.dm", {"bot_id": "coder", "preview": "hello"})

        t = threading.Thread(target=bg_publish)
        t.start()
        t.join(timeout=2.0)

        results = await asyncio.wait_for(asyncio.gather(*waiters), timeout=2.0)
        assert all(len(r) == 1 and r[0]["event"] == "bot.dm" for r in results)
        assert sid not in hub._async_waiters  # noqa: SLF001

        # Cancellation must also clean up waiter entries immediately.
        dangling = asyncio.create_task(hub.wait_for_events_async(sid, 1, timeout=10.0))
        await asyncio.sleep(0.02)
        dangling.cancel()
        try:
            await dangling
        except asyncio.CancelledError:
            pass
        assert sid not in hub._async_waiters  # noqa: SLF001

    asyncio.run(scenario())


def test_mcp_connect_all_survives_cancelled_error_and_mcp_manage_tool_works(tmp_path: Path) -> None:
    """Failing streamable_http MCP servers raising CancelledError/BaseExceptionGroup must
    never crash connect_all() or /v1/mcp/reload, and mcp_manage must be registered.
    """
    from jaeger_mcp.client import LiveMCPManager, MCPServerConfig

    bad_cfg = MCPServerConfig(
        name="bad_remote",
        transport="streamable_http",
        url="https://example.invalid/mcp",
        headers={"Authorization": "Bearer super-secret-token-xyz"},
        enabled=True,
    )
    mgr = LiveMCPManager([bad_cfg])

    async def boom(_cfg: MCPServerConfig) -> list[dict]:
        raise asyncio.CancelledError("401 unauthorized Bearer super-secret-token-xyz")

    mgr._connect_one = boom  # type: ignore[method-assign]
    try:
        tools = mgr.connect_all()
        assert tools == []
        health = mgr.list_servers_health()
        assert len(health) == 1
        assert health[0]["connected"] is False
        assert health[0]["last_checked_at"] > 0
        assert "super-secret-token-xyz" not in health[0]["error"]
        assert "CancelledError" in health[0]["error"]
    finally:
        mgr.close()

    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        status_res = runtime._mcp_manage_tool({"action": "status"})
        assert status_res["ok"] is True
        presets_res = runtime._mcp_manage_tool({"action": "presets"})
        assert presets_res["ok"] is True
        assert any(p.get("preset_id") == "playwright" for p in presets_res["presets"])
    finally:
        runtime.close()
