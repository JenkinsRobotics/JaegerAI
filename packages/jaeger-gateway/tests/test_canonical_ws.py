"""Real loopback integration tests for canonical `/v1/rpc/ws` JSON-RPC transport.

Verifies zero-mock WebSocket behavior:
  1. Two simultaneous clients attach to one session, stream deltas + completion with
     `authority_epoch` + per-event `execution_generation` (gen 1 stays 1, gen 2 stays 2).
  2. Generation-fenced `prompt.stop` rejects missing/stale generations and aborts active run.
  3. Caller authorization parity with HTTP (non-owner blocked with 4003; external_channel
     sessions and schedule-proposal approvals hidden from non-owner-local callers).
  4. Approval `request.respond` verifies matching `session_id` and `execution_generation`
     before resolving, leaving mismatched approvals pending.
  5. Truthful `prompt.submit` forwards attachments + model override and refuses invalid inputs.
  6. Real Gateway restart across two instances sharing one SQLite DB emits a fresh
     `authority_epoch`, marks `snapshot_required`, and delivers new boot seq=1 deltas.
  7. Droid safety/status `/v1/ws` coexists with `/v1/rpc/ws` with zero collision.
"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from typing import Any

from aiohttp import ClientSession
from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.clarifications import register_clarification_tool
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_loop import AgentLoop
from jaeger_models.router import CallableModel
from jaeger_tools import ToolRegistry
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.tool_workspace import ToolWorkspace


async def _rpc(ws: Any, req_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        msg = await ws.receive_json(timeout=5.0)
        if msg.get("id") == req_id:
            return msg


async def _wait_for_event(ws: Any, event_name: str, *, timeout: float = 15.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = max(0.05, deadline - asyncio.get_running_loop().time())
        msg = await ws.receive_json(timeout=remaining)
        if msg.get("method") == "event" and msg.get("params", {}).get("event") == event_name:
            return msg


@pytest.mark.asyncio
async def test_clarification_survives_reconnect_and_is_owner_generation_fenced(tmp_path: Path) -> None:
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    runtime = SimpleNamespace(store=store, hub=hub, tools=ToolRegistry(workspace=tmp_path))
    register_clarification_tool(runtime)

    def provider(messages, _kwargs):
        if messages[-1]["role"] == "tool":
            answer = json.loads(messages[-1]["content"])
            return {"content": ", ".join(answer["selected_labels"])}
        return {"tool_calls": [{"id": "choice", "name": "ask_user", "arguments": {
            "question": "Which fixture?", "allow_freeform": False,
            "options": [{"id": "first", "label": "First"}, {"id": "second", "label": "Second"}],
        }}]}

    def execute(sid, prompt, _gen, _hub):
        loop = AgentLoop(model=CallableModel("fixture", provider), tools=runtime.tools, session_id=sid)
        answer = loop.run_turn(prompt)
        return {**answer, "ok": answer["verdict"] == "complete"}

    coordinator = runtime.coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub,
                             auth=GatewayAuthPolicy(tokens={"observer": "guest:fixture"}, allow_loopback_unauthenticated=True))
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                sid = (await _rpc(ws, "create", "session.create", {"title": "Fixture"}))["result"]["handle"]["session_id"]
                await _rpc(ws, "send", "prompt.submit", {"session_id": sid, "input_id": "ask", "prompt": "Ask me"})
                opened = (await _wait_for_event(ws, "request.open"))["params"]["payload"]["prompt"]
            async with client.ws_connect(f"{CANONICAL_WS_PATH}?token=observer") as guest:
                snapshot = (await _rpc(guest, "resume", "session.resume", {"session_id": sid}))["result"]
                assert snapshot["open_requests"] == []
                replay = (await _rpc(guest, "replay", "session.events.since", {"session_id": sid, "after_seq": 0}))["result"]
                assert not any(event["event"] == "request.open" for event in replay["events"])
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                resumed = (await _rpc(ws, "resume", "session.resume", {"session_id": sid}))["result"]
                assert resumed["open_requests"] == [opened]
                params = {"prompt_id": opened["prompt_id"], "session_id": sid,
                          "execution_generation": opened["execution_generation"], "payload": {"selected_ids": ["second"]}}
                stale = await _rpc(ws, "stale", "request.respond", {**params, "execution_generation": opened["execution_generation"] + 1})
                assert stale["result"]["status"] == "stale_generation"
                invalid = await _rpc(ws, "bad", "request.respond", {**params, "payload": {"selected_ids": ["invalid"]}})
                assert invalid["error"]["code"] == 4001
                assert (await _rpc(ws, "answer", "request.respond", params))["result"]["ok"]
                complete = await _wait_for_event(ws, "message.complete")
                assert complete["params"]["payload"]["content"] == "Second"
                assert (await _rpc(ws, "retry", "request.respond", params))["result"]["ok"]
                assert (await _rpc(ws, "final", "session.resume", {"session_id": sid}))["result"]["open_requests"] == []
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_two_clients_stream_and_preserves_per_event_generations(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        ev_hub.publish(sid, "text.delta", {"delta": f"gen{gen}:{prompt}", "step": 1}, generation=gen)
        return {"ok": True, "content": f"gen{gen}:{prompt}"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws1, client.ws_connect(CANONICAL_WS_PATH) as ws2:
                ready1 = await _wait_for_event(ws1, "gateway.ready")
                await _wait_for_event(ws2, "gateway.ready")
                epoch = ready1["params"]["authority_epoch"]
                assert epoch >= 1

                sid = (await _rpc(ws1, "c1", "session.create", {"title": "MultiGen"}))["result"]["handle"]["session_id"]
                await _rpc(ws2, "r1", "session.resume", {"session_id": sid})

                # Turn 1 (generation 1)
                a1 = await _rpc(ws1, "p1", "prompt.submit", {"session_id": sid, "input_id": "in_1", "prompt": "one"})
                assert a1["result"]["admitted"] is True
                ev1 = await _wait_for_event(ws1, "message.complete")
                ev2 = await _wait_for_event(ws2, "message.complete")
                assert ev1["params"]["payload"]["content"] == "gen1:one"
                assert ev2["params"]["payload"]["content"] == "gen1:one"

                # Turn 2 (generation 2) on the same session
                a2 = await _rpc(ws1, "p2", "prompt.submit", {"session_id": sid, "input_id": "in_2", "prompt": "two"})
                assert a2["result"]["admitted"] is True
                ev3 = await _wait_for_event(ws1, "message.complete")
                assert ev3["params"]["payload"]["content"] == "gen2:two"

                # Duplicate input_id replays; conflicting payload refuses
                dup = await _rpc(ws1, "p3", "prompt.submit", {"session_id": sid, "input_id": "in_1", "prompt": "one"})
                assert dup["result"]["admitted"] is True and dup["result"]["replayed"] is True
                conflict = await _rpc(ws1, "p4", "prompt.submit", {"session_id": sid, "input_id": "in_1", "prompt": "changed"})
                assert conflict["result"]["admitted"] is False and conflict["result"]["refusal_reason"]

            # Reconnect and verify generation 1 events STILL carry generation=1 and gen 2 carry generation=2
            async with client.ws_connect(CANONICAL_WS_PATH) as ws3:
                await _wait_for_event(ws3, "gateway.ready")
                hello = await _rpc(
                    ws3,
                    "h1",
                    "client.hello",
                    {"client_id": "viewer_3", "authority_epoch": epoch, "watermarks": {sid: 0}},
                )
                events = hello["result"]["replays"][0]["events"]
                deltas = [e for e in events if e["event"] == "message.delta"]
                assert [(d["payload"]["delta"], d["execution_generation"], d["payload"]["execution_generation"]) for d in deltas] == [
                    ("gen1:one", 1, 1),
                    ("gen2:two", 2, 2),
                ]
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_generation_fenced_stop_and_strict_validation(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    started = threading.Event()
    stopped = threading.Event()

    def execute(sid: str, _prompt: str, _gen: int, _ev_hub: SessionEventHub) -> dict[str, Any]:
        started.set()
        mb = coordinator.get_active_mailbox(sid)
        assert mb is not None
        assert mb.abort_event.wait(5.0)
        stopped.set()
        return {"ok": False, "verdict": "loop_halted", "content": "Stopped"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Stop Test"}))["result"]["handle"]["session_id"]

                bad_stop = await _rpc(ws, "s0", "prompt.stop", {"session_id": sid})
                assert bad_stop["error"]["code"] == 4001

                await _rpc(ws, "p1", "prompt.submit", {"session_id": sid, "input_id": "in_stop", "prompt": "hold"})
                assert await asyncio.to_thread(started.wait, 3.0)
                active_gen = coordinator.active_generation(sid)
                assert active_gen >= 1

                stale = await _rpc(ws, "s1", "prompt.stop", {"session_id": sid, "execution_generation": active_gen + 99})
                assert stale["result"]["ok"] is False
                assert "stale_generation" in stale["result"]["detail"]
                assert not stopped.is_set()

                ok_stop = await _rpc(ws, "s2", "prompt.stop", {"session_id": sid, "execution_generation": active_gen})
                assert ok_stop["result"]["ok"] is True
                assert await asyncio.to_thread(stopped.wait, 3.0)
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_authorization_parity_and_approval_session_generation_guards(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    resolved_callbacks: list[tuple[str, str, str]] = []
    auth = GatewayAuthPolicy(
        tokens={"guest-secret": "guest:remote", "owner-remote": "owner:token"},
        allow_loopback_unauthenticated=True,
    )

    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda _s, _p, _g, _h: {"ok": True, "content": "ok"})
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            auth=auth,
            on_approval_resolved=lambda aid, dec, sid: resolved_callbacks.append((aid, dec, sid)),
        )
        async with TestClient(TestServer(app)) as client:
            sid_main = store.create_session(title="Owner Session")["session_id"]
            sid_other = store.create_session(title="Other Session")["session_id"]
            sid_ext = store.create_session(title="Telegram DM", metadata={"source": "external_channel"})["session_id"]
            appr = store.create_approval(sid_main, "shell", "Run `ls`?", execution_generation=3)
            sched_appr = store.create_approval(sid_main, "schedule-proposal", '{"prompt":"hi","due_at":1}', execution_generation=1)

            # 1. Non-owner actor (`guest:remote`) is blocked from owner mutations & approvals (4003)
            async with client.ws_connect(f"{CANONICAL_WS_PATH}?token=guest-secret") as guest_ws:
                await _wait_for_event(guest_ws, "gateway.ready")
                assert (await _rpc(guest_ws, "g1", "session.create", {"title": "Denied"}))["error"]["code"] == 4003
                assert (await _rpc(guest_ws, "g2", "session.mutate", {"session_id": sid_main, "title": "Hack"}))["error"]["code"] == 4003
                assert (await _rpc(guest_ws, "g3", "prompt.stop", {"session_id": sid_main, "execution_generation": 1}))["error"]["code"] == 4003
                assert (await _rpc(guest_ws, "g4", "request.respond", {"prompt_id": appr["approval_id"], "session_id": sid_main, "execution_generation": 3, "payload": {"decision": "approve"}}))["error"]["code"] == 4003
                # External-channel sessions are hidden from non-owner-local callers
                assert (await _rpc(guest_ws, "g5", "session.resume", {"session_id": sid_ext}))["error"]["code"] == 4004
                listed = await _rpc(guest_ws, "g6", "session.list", {})
                assert all(s["session_id"] != sid_ext for s in listed["result"]["sessions"])

            # 2. Remote owner (`owner:token`, not loopback) cannot see or resolve schedule-proposal approvals
            async with client.ws_connect(f"{CANONICAL_WS_PATH}?token=owner-remote") as remote_owner_ws:
                await _wait_for_event(remote_owner_ws, "gateway.ready")
                hello = await _rpc(remote_owner_ws, "ro1", "client.hello", {"client_id": "rem", "watermarks": {sid_main: 0}})
                open_ids = [r["prompt_id"] for r in hello["result"]["open_requests"]]
                assert appr["approval_id"] in open_ids
                assert sched_appr["approval_id"] not in open_ids
                sched_res = await _rpc(
                    remote_owner_ws,
                    "ro2",
                    "request.respond",
                    {"prompt_id": sched_appr["approval_id"], "session_id": sid_main, "execution_generation": 1, "payload": {"decision": "approve"}},
                )
                assert sched_res["result"]["ok"] is False
                assert sched_res["result"]["status"] == "not_found"

            # 3. Local owner verifies session_id and execution_generation checks on request.respond
            async with client.ws_connect(CANONICAL_WS_PATH) as owner_ws:
                await _wait_for_event(owner_ws, "gateway.ready")
                hello = await _rpc(owner_ws, "a0", "client.hello", {"client_id": "owner", "watermarks": {sid_main: 0}})
                open_requests = {request["prompt_id"]: request for request in hello["result"]["open_requests"]}
                assert open_requests[sched_appr["approval_id"]]["approval"]["choices"] == ["approve", "deny"]
                wrong_sess = await _rpc(
                    owner_ws,
                    "a1",
                    "request.respond",
                    {"prompt_id": appr["approval_id"], "session_id": sid_other, "execution_generation": 3, "payload": {"decision": "approve"}},
                )
                assert wrong_sess["result"] == {"ok": False, "prompt_id": appr["approval_id"], "status": "session_mismatch"}
                assert store.get_approval(appr["approval_id"])["status"] == "pending"

                wrong_gen = await _rpc(
                    owner_ws,
                    "a2",
                    "request.respond",
                    {"prompt_id": appr["approval_id"], "session_id": sid_main, "execution_generation": 1, "payload": {"decision": "approve"}},
                )
                assert wrong_gen["result"] == {"ok": False, "prompt_id": appr["approval_id"], "status": "stale_generation"}
                assert store.get_approval(appr["approval_id"])["status"] == "pending"

                right = await _rpc(
                    owner_ws,
                    "a3",
                    "request.respond",
                    {"prompt_id": appr["approval_id"], "session_id": sid_main, "execution_generation": 3, "payload": {"decision": "approve"}},
                )
                assert right["result"]["ok"] is True
                assert resolved_callbacks == [(appr["approval_id"], "approved", sid_main)]

            # 4. Droid `/v1/ws` coexists untouched
            async with client.ws_connect("/v1/ws") as droid_ws:
                assert (await droid_ws.receive_json(timeout=3.0))["type"] == "hello"
                await droid_ws.send_json({"type": "ping"})
                assert (await droid_ws.receive_json(timeout=3.0))["type"] == "pong"
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_truthful_submit_attachments_and_model_override(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    captured: list[dict[str, Any]] = []

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
        captured.append({"sid": sid, "prompt": prompt, "client_controls": run_ctx.get("client_controls")})
        return {"ok": True, "content": "received"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Attachments"}))["result"]["handle"]["session_id"]

                # Missing attachment payload fails closed (never silently succeeds)
                bad_att = await _rpc(
                    ws,
                    "b1",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "bad_att_1",
                        "prompt": "read this",
                        "attachments": [{"name": "ghost.txt"}],
                    },
                )
                assert bad_att["result"]["admitted"] is False
                assert "attachment_missing_payload" in (bad_att["result"]["refusal_reason"] or "")
                assert captured == []

                # Valid inline attachment + model override are faithfully forwarded to coordinator/executor
                b64 = base64.b64encode(b"alpha=42\nbeta=99\n").decode("ascii")
                good = await _rpc(
                    ws,
                    "g1",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "good_1",
                        "offline_only": True,
                        "prompt": "check config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": b64}],
                        "model": "gpt-5.4-mini",
                    },
                )
                assert good["result"]["admitted"] is True
                await _wait_for_event(ws, "message.complete")
                assert len(captured) == 1
                assert "[Attached file: notes.txt" in captured[0]["prompt"]
                assert "alpha=42" in captured[0]["prompt"]
                assert captured[0]["client_controls"] == {"model": "gpt-5.4-mini", "offline_only": True}
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_real_restart_recovery_across_epochs(tmp_path: Path) -> None:
    db_path = tmp_path / "gateway.sqlite3"

    # Boot 1: create session, stream turn 1, persist messages to SQLite, then shut down cleanly
    store1 = GatewayStore(db_path)
    hub1 = SessionEventHub()

    def exec1(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        ev_hub.publish(sid, "text.delta", {"delta": f"boot1:{prompt}"}, generation=gen)
        return {"ok": True, "content": f"boot1:{prompt}"}

    coord1 = RunCoordinator(store=store1, hub=hub1, executor=exec1)
    try:
        app1 = create_gateway_app(store=store1, coordinator=coord1, hub=hub1)
        async with TestClient(TestServer(app1)) as client1:
            async with client1.ws_connect(CANONICAL_WS_PATH) as ws1:
                ready1 = await _wait_for_event(ws1, "gateway.ready")
                epoch1 = ready1["params"]["authority_epoch"]
                sid = (await _rpc(ws1, "c1", "session.create", {"title": "Restart Survive"}))["result"]["handle"]["session_id"]
                await _rpc(ws1, "p1", "prompt.submit", {"session_id": sid, "input_id": "b1_req", "prompt": "before"})
                done1 = await _wait_for_event(ws1, "message.complete")
                boot1_watermark = done1["params"]["seq"]
                assert boot1_watermark >= 2
    finally:
        coord1.close()

    # Wait 5ms so millisecond authority_epoch is strictly distinct on Boot 2
    await asyncio.sleep(0.01)

    # Boot 2: fresh store, fresh hub (seq restarts at 1), fresh coordinator over SAME SQLite DB
    store2 = GatewayStore(db_path)
    hub2 = SessionEventHub()

    def exec2(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        ev_hub.publish(sid, "text.delta", {"delta": f"boot2:{prompt}"}, generation=gen)
        return {"ok": True, "content": f"boot2:{prompt}"}

    coord2 = RunCoordinator(store=store2, hub=hub2, executor=exec2)
    try:
        app2 = create_gateway_app(store=store2, coordinator=coord2, hub=hub2)
        async with TestClient(TestServer(app2)) as client2:
            async with client2.ws_connect(CANONICAL_WS_PATH) as ws2:
                ready2 = await _wait_for_event(ws2, "gateway.ready")
                epoch2 = ready2["params"]["authority_epoch"]
                assert epoch2 != epoch1

                # Reconnecting with boot 1's epoch & watermark signals snapshot_required
                hello = await _rpc(
                    ws2,
                    "h2",
                    "client.hello",
                    {"client_id": "reconn", "authority_epoch": epoch1, "watermarks": {sid: boot1_watermark}},
                )
                replay = hello["result"]["replays"][0]
                assert replay["authority_epoch"] == epoch2
                assert replay["snapshot_required"] is True

                # Hydrate durable history from SQLite and run a new boot-2 turn starting at seq=1
                resumed = await _rpc(ws2, "r2", "session.resume", {"session_id": sid})
                assert any("before" in m["content"] for m in resumed["result"]["messages"])

                await _rpc(ws2, "p2", "prompt.submit", {"session_id": sid, "input_id": "b2_req", "prompt": "after"})
                delta2 = await _wait_for_event(ws2, "message.delta")
                assert delta2["params"]["authority_epoch"] == epoch2
                assert delta2["params"]["seq"] <= boot1_watermark  # Proves boot-2 seq restarted low
                assert delta2["params"]["payload"]["delta"] == "boot2:after"
    finally:
        coord2.close()


@pytest.mark.asyncio
async def test_canonical_ws_process_crash_preserves_interrupted_turn_without_reexecuting(tmp_path):
    child = """
import asyncio
import sys
import threading
from pathlib import Path
from aiohttp import web
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app

root = Path(sys.argv[1])
store = GatewayStore(root / 'gateway.sqlite3')
hub = SessionEventHub()

def execute(session_id, prompt, generation, hub):
    with (root / 'executions').open('a', encoding='utf-8') as log:
        log.write(prompt + '\\n')
    hub.publish(session_id, 'text.delta', {'delta': 'started: ' + prompt}, generation=generation)
    if prompt == 'interrupted turn':
        threading.Event().wait(60)
    return {'ok': True, 'content': 'done: ' + prompt}

async def serve():
    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    runner = web.AppRunner(create_gateway_app(store=store, coordinator=coordinator, hub=hub))
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 0).start()
    print(runner.addresses[0][1], flush=True)
    await asyncio.Event().wait()

asyncio.run(serve())
"""

    async def boot() -> tuple[asyncio.subprocess.Process, str]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-c",
            child,
            str(tmp_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdout is not None
        try:
            raw_port = await asyncio.wait_for(process.stdout.readline(), 30.0)
            if not raw_port:
                err = (await process.stderr.read()).decode("utf-8", "replace") if process.stderr else ""
                raise AssertionError(f"gateway child exited before printing port (rc={process.returncode}): {err}")
            port = int(raw_port)
        except (TimeoutError, ValueError):
            if process.returncode is None:
                process.kill()
            await process.wait()
            raise
        return process, f"http://127.0.0.1:{port}{CANONICAL_WS_PATH}"

    first, url = await boot()
    async with ClientSession() as client:
        try:
            async with client.ws_connect(url) as socket:
                ready = await _wait_for_event(socket, "gateway.ready")
                old_epoch = ready["params"]["authority_epoch"]
                created = await _rpc(socket, "create", "session.create", {"title": "Crash fixture"})
                sid = created["result"]["handle"]["session_id"]
                original = {"session_id": sid, "input_id": "crash-turn", "prompt": "interrupted turn"}
                assert (await _rpc(socket, "submit", "prompt.submit", original))["result"]["admitted"]
                delta = await _wait_for_event(socket, "message.delta")
                assert delta["params"]["payload"]["delta"] == "started: interrupted turn"
                first.kill()
                assert await asyncio.wait_for(first.wait(), 15.0) != 0
        finally:
            if first.returncode is None:
                first.kill()
                await first.wait()

        second, url = await boot()
        try:
            async with client.ws_connect(url) as socket:
                ready = await _wait_for_event(socket, "gateway.ready")
                assert ready["params"]["authority_epoch"] != old_epoch
                resumed = await _rpc(socket, "resume", "session.resume", {"session_id": sid})
                history = [message["content"] for message in resumed["result"]["messages"]]
                assert any("Gateway restarted during this run" in content for content in history)
                assert (await _rpc(socket, "replay", "prompt.submit", original))["result"]["replayed"]
                next_turn = {**original, "input_id": "new-turn", "prompt": "new turn"}
                await _rpc(socket, "new", "prompt.submit", next_turn)
                complete = await _wait_for_event(socket, "message.complete")
                assert complete["params"]["payload"]["content"] == "done: new turn"
        finally:
            if second.returncode is None:
                second.terminate()
                await second.wait()

    assert (tmp_path / "executions").read_text(encoding="utf-8").splitlines() == ["interrupted turn", "new turn"]


@pytest.mark.asyncio
async def test_canonical_ws_replay_and_live_subscription_share_one_cursor_no_dropped_chunk(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda _s, p, _g, _h: {"ok": True, "content": p})
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            sid = store.create_session(title="Gapless")["session_id"]
            gen = hub.open_generation(sid, request_id="r_gap")
            ev1 = hub.publish(sid, "text.delta", {"delta": "chunk-1"}, generation=gen)
            assert ev1["seq"] == 1

            # Inject event 2 immediately after replay_snapshot reads [event 1] and BEFORE
            # client.hello subscribes the live pump — reproducing the classic replay/subscribe race.
            orig_snapshot = hub.replay_snapshot
            injected = {"done": False}

            def racing_snapshot(session_id: str, after_seq: int = 0) -> tuple[list[dict[str, Any]], int, int]:
                result = orig_snapshot(session_id, after_seq=after_seq)
                if session_id == sid and not injected["done"]:
                    injected["done"] = True
                    hub.publish(sid, "text.delta", {"delta": "chunk-2"}, generation=gen)
                return result

            hub.replay_snapshot = racing_snapshot  # type: ignore[method-assign]

            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                ready = await _wait_for_event(ws, "gateway.ready")
                epoch = ready["params"]["authority_epoch"]
                hello = await _rpc(
                    ws,
                    "h_race",
                    "client.hello",
                    {"client_id": "race_viewer", "authority_epoch": epoch, "watermarks": {sid: 0}},
                )
                replay = hello["result"]["replays"][0]
                assert replay["snapshot_required"] is False
                assert replay["latest_seq"] == 1
                assert [e["payload"]["delta"] for e in replay["events"]] == ["chunk-1"]

                # Event 2 MUST arrive immediately via the live pump starting from cursor=1!
                live_ev2 = await _wait_for_event(ws, "message.delta")
                assert live_ev2["params"]["seq"] == 2
                assert live_ev2["params"]["payload"]["delta"] == "chunk-2"

            # Stale high watermark without authority_epoch must flag snapshot_required and reset cursor
            hub.replay_snapshot = orig_snapshot  # type: ignore[method-assign]
            async with client.ws_connect(CANONICAL_WS_PATH) as ws_stale:
                await _wait_for_event(ws_stale, "gateway.ready")
                hello_stale = await _rpc(
                    ws_stale,
                    "h_stale",
                    "client.hello",
                    {"client_id": "stale_viewer", "watermarks": {sid: 999}},
                )
                replay_stale = hello_stale["result"]["replays"][0]
                assert replay_stale["snapshot_required"] is True
                assert replay_stale["latest_seq"] == 2
                hub.publish(sid, "text.delta", {"delta": "chunk-3"}, generation=gen)
                live_ev3 = await _wait_for_event(ws_stale, "message.delta")
                assert live_ev3["params"]["seq"] == 3
                assert live_ev3["params"]["payload"]["delta"] == "chunk-3"
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_idempotent_file_and_model_retry_writes_once_and_detects_conflicts(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    executions: list[dict[str, Any]] = []

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
        executions.append({"prompt": prompt, "client_controls": run_ctx.get("client_controls")})
        return {"ok": True, "content": "done"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    tiny_png_a = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    ).decode("ascii")
    tiny_png_b = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    ).decode("ascii")
    file_a_b64 = base64.b64encode(b"alpha=42\n").decode("ascii")
    file_b_b64 = base64.b64encode(b"alpha=99\n").decode("ascii")

    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "IdemFiles"}))["result"]["handle"]["session_id"]
                uploads_dir = tmp_path / "uploads" / sid

                # 1. First submit with file + image + model writes uploads exactly once
                first = await _rpc(
                    ws,
                    "s1",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": file_a_b64}],
                        "images": [f"data:image/png;base64,{tiny_png_a}"],
                        "model": "gpt-5.4-mini",
                    },
                )
                assert first["result"]["admitted"] is True
                assert first["result"]["replayed"] is False
                await _wait_for_event(ws, "message.complete")

                files_after_first = sorted(p.name for p in uploads_dir.iterdir())
                assert len(files_after_first) == 2
                assert len(executions) == 1
                assert executions[0]["client_controls"] == {"model": "gpt-5.4-mini"}

                # 2. Exact retry with same input_id, prompt, file, image, and model replays with ZERO new files
                retry = await _rpc(
                    ws,
                    "s2",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [
                            {
                                "name": "notes.txt",
                                "mime_type": "text/plain",
                                "data_base64": f"data:text/plain;base64,{file_a_b64}",
                            }
                        ],
                        "images": [tiny_png_a],
                        "model": "gpt-5.4-mini",
                    },
                )
                assert retry["result"]["admitted"] is True
                assert retry["result"]["replayed"] is True
                assert sorted(p.name for p in uploads_dir.iterdir()) == files_after_first
                assert len(executions) == 1

                # 3. Changing ONLY model under the same input_id MUST conflict (and write ZERO files)
                bad_model = await _rpc(
                    ws,
                    "s3",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": file_a_b64}],
                        "images": [tiny_png_a],
                        "model": "qwen3:8b",
                    },
                )
                assert bad_model["result"]["admitted"] is False
                assert "already used" in (bad_model["result"]["refusal_reason"] or "")
                assert sorted(p.name for p in uploads_dir.iterdir()) == files_after_first

                # 4. Dropping model to None under the same input_id MUST also conflict
                no_model = await _rpc(
                    ws,
                    "s4",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": file_a_b64}],
                        "images": [tiny_png_a],
                    },
                )
                assert no_model["result"]["admitted"] is False
                assert sorted(p.name for p in uploads_dir.iterdir()) == files_after_first

                # 5. Changing file content under the same filename & input_id MUST conflict (and write ZERO files)
                bad_content = await _rpc(
                    ws,
                    "s5",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": file_b_b64}],
                        "images": [tiny_png_a],
                        "model": "gpt-5.4-mini",
                    },
                )
                assert bad_content["result"]["admitted"] is False
                assert sorted(p.name for p in uploads_dir.iterdir()) == files_after_first

                # 6. Changing image content under the same input_id MUST conflict (and write ZERO files)
                bad_img = await _rpc(
                    ws,
                    "s6",
                    "prompt.submit",
                    {
                        "session_id": sid,
                        "input_id": "idem_file_1",
                        "prompt": "inspect config",
                        "attachments": [{"name": "notes.txt", "mime_type": "text/plain", "data_base64": file_a_b64}],
                        "images": [tiny_png_b],
                        "model": "gpt-5.4-mini",
                    },
                )
                assert bad_img["result"]["admitted"] is False
                assert sorted(p.name for p in uploads_dir.iterdir()) == files_after_first
                assert len(executions) == 1
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_file_send_lost_ack_midstream_reconnect_recovers_exactly_once(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    chunk1_emitted = threading.Event()
    release_turn = threading.Event()
    runs = 0

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        nonlocal runs
        runs += 1
        assert "payload=verified" in prompt
        ev_hub.publish(sid, "text.delta", {"delta": "first-half "}, generation=gen)
        chunk1_emitted.set()
        assert release_turn.wait(5.0)
        ev_hub.publish(sid, "text.delta", {"delta": "second-half"}, generation=gen)
        return {"ok": True, "content": "first-half second-half"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    file_b64 = base64.b64encode(b"payload=verified\n").decode("ascii")
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            sid = store.create_session(title="LostAckRecovery")["session_id"]
            uploads_dir = tmp_path / "uploads" / sid
            submit_params = {
                "session_id": sid,
                "input_id": "lost_ack_1",
                "prompt": "verify spec",
                "attachments": [{"name": "spec.txt", "mime_type": "text/plain", "data_base64": file_b64}],
                "model": "gpt-5.4-mini",
            }

            # 1. Client 1 sends file turn and disconnects BEFORE reading the RPC acknowledgment
            async with client.ws_connect(CANONICAL_WS_PATH) as ws1:
                ready1 = await _wait_for_event(ws1, "gateway.ready")
                epoch = ready1["params"]["authority_epoch"]
                await ws1.send_json({"jsonrpc": "2.0", "id": "drop_1", "method": "prompt.submit", "params": submit_params})
                assert await asyncio.to_thread(chunk1_emitted.wait, 3.0)
                # Drop ws1 immediately without waiting for the prompt.submit ACK

            # 2. Client 2 reconnects mid-stream, replays chunk 1, retries the unacked file submit, and completes
            async with client.ws_connect(CANONICAL_WS_PATH) as ws2:
                await _wait_for_event(ws2, "gateway.ready")
                hello = await _rpc(
                    ws2,
                    "h_rec",
                    "client.hello",
                    {"client_id": "recovered_ui", "authority_epoch": epoch, "watermarks": {sid: 0}},
                )
                replay = hello["result"]["replays"][0]
                assert replay["snapshot_required"] is False
                replayed_deltas = [e["payload"]["delta"] for e in replay["events"] if e["event"] == "message.delta"]
                assert replayed_deltas == ["first-half "]

                # Retry the exact same unacknowledged submission from durable client journal
                retried = await _rpc(ws2, "retry_1", "prompt.submit", submit_params)
                assert retried["result"]["admitted"] is True
                assert retried["result"]["replayed"] is True

                # Release the in-flight turn -> second delta + completion stream seamlessly over live pump
                release_turn.set()
                live_delta = await _wait_for_event(ws2, "message.delta")
                assert live_delta["params"]["payload"]["delta"] == "second-half"
                complete = await _wait_for_event(ws2, "message.complete")
                assert complete["params"]["payload"]["content"] == "first-half second-half"

            assert runs == 1
            assert len(list(uploads_dir.iterdir())) == 1
            msgs = store.list_messages(sid)
            assert [m["role"] for m in msgs] == ["user", "assistant"]
            assert msgs[1]["content"] == "first-half second-half"
    finally:
        release_turn.set()
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_failed_attachment_write_retry_returns_recorded_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    runs = 0

    def execute(_sid: str, _prompt: str, _gen: int, _ev_hub: SessionEventHub) -> dict[str, Any]:
        nonlocal runs
        runs += 1
        return {"ok": True, "content": "should_not_run"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    file_b64 = base64.b64encode(b"fail-write=1\n").decode("ascii")
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "WriteFail"}))["result"]["handle"]["session_id"]

                # Force Path.write_bytes to fail on the upload write
                orig_write_bytes = Path.write_bytes
                writes_attempted = 0

                def failing_write_bytes(self: Path, data: bytes) -> int:
                    nonlocal writes_attempted
                    if "uploads" in self.parts:
                        writes_attempted += 1
                        raise OSError("simulated disk full during upload")
                    return orig_write_bytes(self, data)

                monkeypatch.setattr(Path, "write_bytes", failing_write_bytes)

                payload = {
                    "session_id": sid,
                    "input_id": "write_fail_1",
                    "prompt": "inspect broken upload",
                    "attachments": [{"name": "doc.txt", "mime_type": "text/plain", "data_base64": file_b64}],
                }
                first = await _rpc(ws, "p1", "prompt.submit", payload)
                assert first["result"]["admitted"] is False
                assert first["result"]["replayed"] is False
                assert "simulated disk full" in (first["result"]["refusal_reason"] or "")
                assert writes_attempted == 1
                assert runs == 0

                # Restore normal writes — retrying the SAME input_id MUST STILL return the recorded failure
                # (never admitted: true and never executing a turn or writing files).
                monkeypatch.setattr(Path, "write_bytes", orig_write_bytes)
                retry = await _rpc(ws, "p2", "prompt.submit", payload)
                assert retry["result"]["admitted"] is False
                assert retry["result"]["replayed"] is True
                assert "simulated disk full" in (retry["result"]["refusal_reason"] or "")
                assert runs == 0
                assert store.list_messages(sid) == []
                uploads_dir = tmp_path / "uploads" / sid
                assert not uploads_dir.exists() or list(uploads_dir.iterdir()) == []
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_session_agent_model_and_workspace_survive_reconnect_and_reach_next_turn(tmp_path):
    store, hub = GatewayStore(tmp_path / "state.db"), SessionEventHub()
    ran = threading.Event()
    observed = []
    enabled = {"coder"}

    def execute(sid, prompt, generation, events):
        context = ACTIVE_RUN_CONTEXT.get()
        observed.append((context["agent_id"], context["client_controls"]["model"], store.get_session(sid)["workspace"]))
        ran.set()
        return {"verdict": "complete", "content": "done"}

    coord = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(store=store, hub=hub, coordinator=coord, agent_available=enabled.__contains__,
                             tool_workspace=ToolWorkspace(tmp_path))
    project = str(tmp_path.resolve())
    model = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                assert "error" in await _rpc(ws, "0", "session.create", {"agent_id": "missing"})
                first = await _rpc(ws, "1", "session.create", {"model": "qwen3.5:9b", "agent_id": "coder"})
                chat = first["result"]["handle"]
                assert chat["model"] == "qwen3.5:9b"
                assert chat["agent_id"] == "coder"
                sid = chat["session_id"]
                changed = await _rpc(ws, "2", "session.mutate", {
                    "session_id": sid, "workspace": project, "model": model, "expected_revision": chat["revision"],
                })
                assert changed["result"]["model"] == model
                rejected = await _rpc(ws, "3", "session.mutate", {
                    "session_id": sid, "workspace": str(tmp_path / "missing"), "model": "ignored",
                })
                assert "error" in rejected
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                current = (await _rpc(ws, "4", "session.resume", {"session_id": sid}))["result"]["handle"]
                assert current["model"] == model and current["workspace"] == project
                await _rpc(ws, "5", "prompt.submit", {"session_id": sid, "prompt": "check", "input_id": "one"})
                assert await asyncio.to_thread(ran.wait, 2)
                assert current["agent_id"] == "coder"
                assert observed == [("coder", model, project)]
                enabled.clear()
                refused = await _rpc(ws, "6", "prompt.submit", {"session_id": sid, "prompt": "again", "input_id": "two"})
                assert refused["result"]["refusal_reason"] == "agent_unavailable"
                assert not refused["result"]["admitted"]
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_workbench_directory_is_bounded_on_create_switch_and_resume(tmp_path):
    from jaeger_gateway.authorized_tasks import AuthorizedGrantStore

    root = tmp_path / "root"
    project = root / "Project 你好"
    project.mkdir(parents=True)
    elsewhere = tmp_path / "read only"
    elsewhere.mkdir()
    grants = AuthorizedGrantStore(tmp_path / "grants")
    grants.grant_folder(elsewhere, operations=["read_content"])
    (root / "link").symlink_to(elsewhere, target_is_directory=True)
    (root / ".ssh").mkdir()
    store, hub = GatewayStore(tmp_path / "state.db"), SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, hub=hub, coordinator=coord, tool_workspace=ToolWorkspace(root),
                             authorized_tasks=SimpleNamespace(grants=grants))
    try:
        async with TestClient(TestServer(app)) as client:
            browse = await client.get("/v1/workspace/fs/list", params={"path": str(elsewhere)},
                                      headers={"Sec-Fetch-Site": "same-origin"})
            assert browse.status == 200
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                unsafe = [elsewhere, root / "link", root / ".ssh", root / "missing", root / ".." / elsewhere.name]
                for path in unsafe:
                    response = await _rpc(ws, "new", "session.create", {"workspace": str(path)})
                    assert "error" in response
                assert not store.list_sessions()
                created = (await _rpc(ws, "new", "session.create", {"workspace": str(root)}))["result"]["handle"]
                sid = created["session_id"]
                for path in unsafe:
                    rejected = await _rpc(ws, "switch", "session.mutate", {"workspace": str(path), "session_id": sid})
                    assert "error" in rejected and store.get_session(sid)["workspace"] == str(root)
                moved = await _rpc(ws, "move", "session.mutate", {"workspace": str(project), "session_id": sid})
                assert moved["result"]["workspace"] == str(project)
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                resumed = await _rpc(ws, "resume", "session.resume", {"session_id": sid})
                assert resumed["result"]["handle"]["workspace"] == str(project)
                project.rename(root / "moved")
                project.symlink_to(elsewhere, target_is_directory=True)
                refused = await _rpc(ws, "send", "prompt.submit", {"session_id": sid, "input_id": "late", "prompt": "hello"})
                assert not refused["result"]["admitted"]
                assert store.get_request("late") is None
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_large_jpeg_then_queued_text_survives_socket_reconnect(
    tmp_path: Path,
) -> None:
    # A 2x2 grayscale JPEG with legal COM segments to exercise the transport
    # without a platform-specific encoder dependency or a multi-MiB fixture.
    tiny = base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwg"
        "JC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAACAAIBAREA/8QAFAABAAAAAAAAAAAAAAAA"
        "AAAACP/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AP7//2Q=="
    )
    comment = b"\xff\xfe\xff\xff" + bytes(65533)
    jpeg = tiny[:2] + comment * 80 + tiny[2:]
    assert 4 * 1024**2 < len(jpeg) <= 6 * 1024**2
    encoded = base64.b64encode(jpeg).decode("ascii")
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    release = threading.Event()
    calls = []

    def execute(sid, prompt, generation, events, images):
        calls.append((prompt, images))
        if prompt == "inspect":
            assert release.wait(15)
        return {"ok": True, "content": "done"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                sid = (await _rpc(ws, "create", "session.create", {"title": "JPEG"}))[
                    "result"
                ]["handle"]["session_id"]
                photo = {
                    "session_id": sid,
                    "input_id": "photo",
                    "prompt": "inspect",
                    "images": [encoded],
                }
                assert (await _rpc(ws, "first", "prompt.submit", photo))["result"][
                    "admitted"
                ]
                text = {"session_id": sid, "input_id": "text", "prompt": "follow up"}
                assert (await _rpc(ws, "second", "prompt.submit", text))["result"][
                    "queued"
                ]
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                assert (await _rpc(ws, "retry", "prompt.submit", text))["result"][
                    "replayed"
                ]
                release.set()
                async with asyncio.timeout(10):
                    while (
                        coordinator.queue_state(sid)["active"]
                        or coordinator.queue_state(sid)["count"]
                    ):
                        await asyncio.sleep(0.01)
                assert [prompt for prompt, _ in calls] == ["inspect", "follow up"]
                assert calls[0][1] == [encoded]
                assert not calls[1][1]
                (saved,) = (tmp_path / "uploads" / sid).iterdir()
                assert saved.read_bytes() == jpeg
    finally:
        release.set()
        coordinator.close()
