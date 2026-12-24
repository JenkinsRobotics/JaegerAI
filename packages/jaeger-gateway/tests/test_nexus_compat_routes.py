"""Regression tests for Nexus compat Gateway routes, media resolution, and lazy runtime collaborators."""

from __future__ import annotations

from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, ModuleToggleRegistry, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.nexus_media_compat import resolve_compat_state_dir
from jaeger_gateway.runtime import ModularGatewayRuntime


@pytest.mark.asyncio
async def test_nexus_compat_auth_external_history_and_status_codes(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    submitted: list[dict] = []

    class _CompatCoord(RunCoordinator):
        def submit(self, session_id: str, prompt: str, **kwargs):  # type: ignore[override]
            submitted.append({"session_id": session_id, "prompt": prompt, **kwargs})
            return super().submit(session_id, prompt, **kwargs)

    coord = _CompatCoord(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    main_sid = store.main_chat_session()["session_id"]
    store.append_message(main_sid, "user", "local owner note")
    ext = store.create_session(title="External Telegram", metadata={"source": "external_channel"})
    store.append_message(ext["session_id"], "user", "secret external channel message")

    uploads_dir = tmp_path / "uploads" / main_sid
    uploads_dir.mkdir(parents=True, exist_ok=True)
    (uploads_dir / "bad.exe").write_bytes(b"MZ")

    auth = GatewayAuthPolicy(
        tokens={
            "owner-loopback-tok": "owner:loopback",
            "owner-remote-tok": "owner:token",
            "agent-tok": "agent:reader",
        },
        allow_loopback_unauthenticated=False,
    )
    routing_state = {"reasoning_effort": "medium"}
    exec_state = {"autonomy_mode": "workspace_sandbox"}

    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=auth,
        routing_provider=lambda: {"routing": dict(routing_state)},
        routing_updater=lambda upd: routing_state.update(upd) or {"routing": dict(routing_state)},
        execution_mode_getter=lambda: dict(exec_state),
        execution_mode_setter=lambda **kw: exec_state.update({k: v for k, v in kw.items() if v is not None}) or dict(exec_state),
    )
    agent_hdr = {"Authorization": "Bearer agent-tok"}
    remote_owner_hdr = {"Authorization": "Bearer owner-remote-tok"}
    local_owner_hdr = {"Authorization": "Bearer owner-loopback-tok"}

    try:
        async with TestClient(TestServer(app)) as client:
            for path in ("/agent/steer", "/agent/interrupt", "/agent/new", "/composer/effort", "/composer/permission", "/api/modules", "/deck/action"):
                resp = await client.post(path, headers=agent_hdr, json={"text": "hi", "value": "high", "action": "mode.cycle"})
                assert resp.status == 403, f"expected 403 on {path}, got {resp.status}"

            # Non-local owner cannot change execution mode (/composer/permission)
            perm_remote = await client.post("/composer/permission", headers=remote_owner_hdr, json={"value": "full_access"})
            assert perm_remote.status == 403
            perm_local = await client.post("/composer/permission", headers=local_owner_hdr, json={"value": "workspace_sandbox"})
            assert perm_local.status == 200

            # External channel history is hidden from non-local callers
            hist_agent = await client.get("/agent/history", headers=agent_hdr)
            assert hist_agent.status == 200
            agent_msgs = (await hist_agent.json())["messages"]
            assert any(m["content"] == "local owner note" for m in agent_msgs)
            assert not any("secret external channel message" in m["content"] for m in agent_msgs)

            hist_local = await client.get("/agent/history", headers=local_owner_hdr)
            assert hist_local.status == 200
            local_msgs = (await hist_local.json())["messages"]
            assert any("secret external channel message" in m["content"] for m in local_msgs)

            # /agent/text sets owner_schedule_proposal_allowed=owner_local_only(request)
            r_agent = await client.post("/agent/text", headers=agent_hdr, json={"text": "from agent"})
            assert r_agent.status == 202
            r_local = await client.post("/agent/message", headers=local_owner_hdr, json={"text": "from local"})
            assert r_local.status == 202
            assert submitted[0]["owner_schedule_proposal_allowed"] is False
            assert submitted[1]["owner_schedule_proposal_allowed"] is True

            # Positional status regression checks (must return 404/403 cleanly, never 500 TypeError)
            missing_up = await client.get(f"/agent/upload/{main_sid}/missing.png", headers=local_owner_hdr)
            assert missing_up.status == 404
            bad_up = await client.get(f"/agent/upload/{main_sid}/bad.exe", headers=local_owner_hdr)
            assert bad_up.status == 403
            bad_ctrl = await client.post("/composer/nonexistent", headers=local_owner_hdr, json={})
            assert bad_ctrl.status == 404

            # /agent/media redirect preserves query string
            redir = await client.get(f"/agent/media/{main_sid}/clip.mp4?download=1&v=2", allow_redirects=False)
            assert redir.status == 302
            assert redir.headers["Location"] == f"/v1/media/{main_sid}/clip.mp4?download=1&v=2"
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_nexus_compat_modules_and_deck_action_overlay_side_effects(tmp_path: Path) -> None:
    from jaeger_orchestration import ResourceGovernor

    store = GatewayStore(tmp_path / "gw_mods.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    governor = ResourceGovernor()
    registry = ModuleToggleRegistry(tmp_path)
    events: list[tuple[str, dict]] = []

    class _Bus:
        def publish(self, name: str, payload: dict) -> None:
            events.append((name, payload))

    droid_calls: list[str] = []

    class _Droid:
        def __init__(self) -> None:
            self._awake = False

        def observe(self) -> dict:
            return {"awake": self._awake, "sleeping": not self._awake}

        def wake(self, reason: str = "") -> dict:
            droid_calls.append(f"wake:{reason}")
            self._awake = True
            return {"ok": True, "awake": True}

        def sleep(self, reason: str = "") -> dict:
            droid_calls.append(f"sleep:{reason}")
            self._awake = False
            return {"ok": True, "awake": False, "sleeping": True}

    vision_state = {"running": False}
    lv_calls: list[str] = []
    lv_ctrl = {
        "status": lambda: {"status": {"running": vision_state["running"]}},
        "start": lambda **_kw: (lv_calls.append("start"), vision_state.update(running=True), {"ok": True})[2],
        "stop": lambda **_kw: (lv_calls.append("stop"), vision_state.update(running=False), {"ok": True})[2],
    }

    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        governor=governor,
        modules_registry=registry,
        global_bus=_Bus(),
        droid_embodiment=_Droid(),
        live_vision_controller=lv_ctrl,
    )
    try:
        async with TestClient(TestServer(app)) as client:
            r0 = await client.get("/api/modules")
            assert r0.status == 200
            d0 = await r0.json()
            assert d0["modules"]["camera_gimbal"]["available"] is True
            assert d0["modules"]["live_vision"]["available"] is True

            assert (await client.put("/v1/perception/policy", json={"camera_enabled": True})).status == 200
            r1 = await client.post("/api/modules", json={"preset": "droid"})
            assert r1.status == 200
            d1 = await r1.json()
            assert d1["preset"] == "droid"
            assert "wake:module_enabled" in droid_calls
            assert "start" in lv_calls
            assert d1["side_effects"]["camera_gimbal"]["ok"] is True

            r2 = await client.post("/deck/action", json={"action": "preset.apply", "args": {"preset": "privacy"}})
            assert r2.status == 200
            d2 = await r2.json()
            assert d2["preset"] == "privacy"
            assert "sleep:module_disabled" in droid_calls
            assert "stop" in lv_calls
            assert d2["side_effects"]["camera_gimbal"]["ok"] is True
            assert any(name == "module.state_changed" for name, _ in events)

            r3 = await client.post("/deck/action", json={"action": "mode.cycle"})
            assert r3.status == 200
            d3 = await r3.json()
            assert d3["preset"] == "assistant"
            assert d3["modules"]["camera_gimbal"]["available"] is True
    finally:
        coord.close()


def test_resolve_compat_state_dir_prefers_store_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client
    import threading
    from jaeger_gateway.nexus_http_compat import _NexusHTTPServer, build_nexus_handler

    store = GatewayStore(tmp_path / "gw.sqlite3")
    screen = SimpleNamespace(bridge=SimpleNamespace(store=store))
    assert resolve_compat_state_dir(screen=screen) == tmp_path.resolve()

    media_file = tmp_path / "media" / "sess_1" / "hello.png"
    media_file.parent.mkdir(parents=True, exist_ok=True)
    media_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    upload_file = tmp_path / "uploads" / "sess_1" / "pic.png"
    upload_file.parent.mkdir(parents=True, exist_ok=True)
    upload_file.write_bytes(b"\x89PNG\r\n\x1a\n")

    handler_cls = build_nexus_handler(
        screen,
        screen_dir_fn=lambda: tmp_path,
        faces_file_fn=lambda _p: None,
        clean_transcript_fn=lambda s: s,
        spellcheck_check_fn=lambda _s: {},
        spellcheck_learn_fn=lambda _s: {},
    )
    httpd = _NexusHTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
        conn.request("GET", "/agent/media/sess_1/hello.png")
        r1 = conn.getresponse()
        assert r1.status == 200 and r1.read() == b"\x89PNG\r\n\x1a\n"
        conn.request("GET", "/agent/upload/sess_1/pic.png")
        r2 = conn.getresponse()
        assert r2.status == 200 and r2.read() == b"\x89PNG\r\n\x1a\n"
        conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    env_dir = tmp_path / "env_state"
    monkeypatch.setenv("JAEGER_STATE_DIR", str(env_dir))
    assert resolve_compat_state_dir(screen=SimpleNamespace()) == env_dir.resolve()


def test_object_new_modular_gateway_runtime_lazy_collaborators() -> None:
    rt = object.__new__(ModularGatewayRuntime)
    lazy_dir: Path | None = None
    try:
        assert rt.store is not None
        assert rt.governor is not None
        assert rt.routing is not None
        assert rt.authorized_tasks is not None
        assert rt.board is not None
        assert rt.task_board is not None
        assert rt.initiative is not None
        lazy_dir = rt.state_dir
        assert lazy_dir != (Path.home() / ".jaeger").resolve()

        ws = rt._workspace_for_session("sess_jaeger_chat")
        assert isinstance(ws, Path)
        assert rt._has_live_ui() is False
        assert rt._build_active_model() is not None
        rt._dispatch_due_scheduled_job()
        assert hasattr(rt, "nonexistent_collaborator") is False
    finally:
        rt.close()
        if lazy_dir is not None and lazy_dir.name.startswith("jaeger_lazy_rt_"):
            shutil.rmtree(lazy_dir, ignore_errors=True)
