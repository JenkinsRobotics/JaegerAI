"""Comprehensive privacy kill-switch audit & regression suite for ALL capture paths.

Verifies that ``routes_perception_controls.py`` (``camera_enabled=False`` / ``microphone_enabled=False``)
blocks EVERY camera, microphone, vision inference, and people-recognition entry point fail-closed
across HTTP routes, WebSockets, module toggles, Stream Deck actions, and runtime/tool helpers,
with ZERO underlying hardware or inference calls when disabled.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    ModuleToggleRegistry,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.compat.hermes.phone_api_local_models import (
    _register_audio_stream_routes,
)
from jaeger_gateway.routes_perception_controls import register_perception_control_routes
from jaeger_gateway.runtime_modules.people_watch_service import (
    identify_room_people,
    remember_person,
)
from jaeger_gateway.runtime_modules.vision_camera_service import (
    capture_droid_frame,
    capture_fresh_droid_jpeg,
    identify_droid_objects,
    live_vision_start,
    look_at_droid,
)


class _RecordingCaptureStack:
    """In-memory fake capture/vision/mic/people stack recording any leaked invocation."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.vision_running = False
        self.voice_running = False

    def observe(self) -> dict[str, Any]:
        return {"awake": True, "sleeping": False, "camera": "ready", "estop_latched": False, "pose": {"tracking": False}}

    def status(self) -> dict[str, Any]:
        return self.observe()

    def wake(self, reason: str = "") -> dict[str, Any]:
        self.calls.append(f"droid.wake:{reason}")
        return {"ok": True, "awake": True}

    def sleep(self, reason: str = "") -> dict[str, Any]:
        self.calls.append(f"droid.sleep:{reason}")
        return {"ok": True, "awake": False, "sleeping": True}

    def act(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(f"droid.act:{action}")
        return {"ok": True, "action": action}

    def capture_frame(self, **_kw: Any) -> dict[str, Any]:
        self.calls.append("droid.capture_frame")
        return {"ok": True, "frame_id": "f1"}

    def latest_detections(self) -> dict[str, Any]:
        self.calls.append("droid.latest_detections")
        return {"faces": [{"name": "Alice"}], "objects": [{"label": "cup"}]}

    async def stream_camera(self):
        self.calls.append("droid.stream_camera")
        yield b"\xff\xd8\xff\xd9"

    def looker(self, question: str) -> dict[str, Any]:
        self.calls.append(f"vision.look:{question}")
        return {"observation": "a desk"}

    def identify_objects(self) -> dict[str, Any]:
        self.calls.append("vision.identify_objects")
        return {"ok": True, "objects": [{"label": "laptop"}]}

    def live_vision_ctrl(self) -> dict[str, Any]:
        def _start(**_kw: Any) -> dict[str, Any]:
            self.calls.append("live_vision.start")
            self.vision_running = True
            return {"ok": True, "running": True}

        def _stop(reason: str = "") -> dict[str, Any]:
            self.calls.append(f"live_vision.stop:{reason}")
            self.vision_running = False
            return {"ok": True, "running": False}

        return {"status": lambda: {"running": self.vision_running}, "start": _start, "stop": _stop}

    def people_ctrl(self) -> dict[str, Any]:
        def _scan(**_kw: Any) -> dict[str, Any]:
            self.calls.append("people.scan")
            return {"ok": True, "total_faces": 1, "faces": [{"name": "Alice"}]}

        def _enroll(**kw: Any) -> dict[str, Any]:
            self.calls.append(f"people.enroll:cam={kw.get('enroll_camera')}")
            return {"ok": True, "name": kw.get("name"), "enroll_camera": kw.get("enroll_camera")}

        return {"list": list, "last_scan": lambda: None, "scan": _scan, "enroll": _enroll, "forget": lambda _pid: True}

    def headless_voice(self) -> Any:
        stack = self

        class _Voice:
            running = property(lambda _s: stack.voice_running)
            muted = property(lambda _s: False)

            def start(self, **_kw: Any) -> dict[str, Any]:
                stack.calls.append("voice.start")
                stack.voice_running = True
                return {"ok": True, "running": True}

            def stop(self, reason: str = "") -> dict[str, Any]:
                stack.calls.append(f"voice.stop:{reason}")
                stack.voice_running = False
                return {"ok": True, "running": False}

            def status(self) -> dict[str, Any]:
                return {"running": stack.voice_running, "muted": False}

        return _Voice()

    def voice_presence(self) -> Any:
        return SimpleNamespace(
            on_heard_transcript=lambda text, **_kw: (
                self.calls.append(f"voice_presence.hear:{text}") or SimpleNamespace(to_dict=lambda: {"accepted": True})
            ),
            snapshot=lambda: {"state": "idle"},
        )

    def watch_along_ctrl(self) -> dict[str, Any]:
        return {
            "status": lambda: {"running": False},
            "ingest_media": lambda _b: {"ok": True},
            "room_check": lambda _b: (self.calls.append("watch.room_check") or {"ok": True, "accepted": True}),
            "recall": lambda _q, **_kw: {"evidence": []},
        }

    def expression_sync(self) -> Any:
        doa = SimpleNamespace(
            update=lambda az, **_kw: (self.calls.append(f"doa.update:{az}") or {"azimuth_deg": az}),
            status=lambda: {"azimuth_deg": 0.0},
        )
        blender = SimpleNamespace(set_gaze_offset=lambda **_kw: self.calls.append("blender.gaze"))
        return SimpleNamespace(doa=doa, blender=blender, status=dict)

    def transcribe(self, raw: bytes, **_kw: Any) -> dict[str, Any]:
        self.calls.append(f"stt.transcribe:{len(raw)}")
        return {"transcript": "hello world", "text": "hello world"}


def _build_audit_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    stack = _RecordingCaptureStack()
    monkeypatch.setattr("jaeger_gateway.server.transcribe_clip", stack.transcribe)
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store, hub=hub, executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt}
    )
    auth = GatewayAuthPolicy(
        tokens={"owner-tok": "owner:loopback", "guest-tok": "agent:reader"},
        allow_loopback_unauthenticated=True,
    )
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=auth,
        modules_registry=ModuleToggleRegistry(tmp_path),
        droid_embodiment=stack,
        droid_actor=stack.act,
        droid_looker=stack.looker,
        droid_object_identifier=stack.identify_objects,
        live_vision_controller=stack.live_vision_ctrl(),
        watch_along_controller=stack.watch_along_ctrl(),
        people_controller=stack.people_ctrl(),
        voice_presence=stack.voice_presence(),
        droid_os={"headless_voice": stack.headless_voice(), "expression_sync": stack.expression_sync()},
    )
    return app, coord, stack


@pytest.mark.asyncio
async def test_all_camera_vision_and_people_paths_blocked_fail_closed_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, coord, stack = _build_audit_app(tmp_path, monkeypatch)
    try:
        async with TestClient(TestServer(app)) as client:
            pol = (await (await client.get("/v1/perception/policy")).json())["policy"]
            assert pol["camera_enabled"] is False
            assert pol["microphone_enabled"] is False
            assert pol["raw_media_local_only"] is True
            assert pol["allow_cloud_media_upload"] is False
            assert pol["voice_face_auth_allowed"] is False

            camera_posts = [
                ("/v1/droid/capture", {}),
                ("/v1/droid/live-vision/start", {}),
                ("/v1/droid/look", {"question": "what is on the desk?"}),
                ("/v1/droid/identify-objects", {}),
                ("/v1/droid/people/scan", {"center_on_primary": True}),
                ("/v1/droid/people/enroll", {"name": "Alice"}),  # default enroll_camera=True
            ]
            for path, body in camera_posts:
                resp = await client.post(path, json=body)
                data = await resp.json()
                assert resp.status == 403, f"Expected 403 on {path}, got {resp.status}: {data}"
                assert data["ok"] is False and data["error"] == "camera_disabled"

            det_resp = await client.get("/v1/droid/detections")
            assert det_resp.status == 403 and (await det_resp.json())["error"] == "camera_disabled"

            stream_resp = await client.get("/v1/droid/camera-stream")
            assert stream_resp.status == 503 and (await stream_resp.json())["error"] == "camera_disabled"

            # Module toggles and compat /api/modules MUST NOT bypass camera kill-switch
            mod_resp = await client.post("/v1/system/modules", json={"preset": "droid"})
            assert (await mod_resp.json())["side_effects"]["live_vision"]["error"] == "camera_disabled"

            await client.post("/v1/system/modules/live_vision", json={"enabled": False})
            mod_one_on = await client.post("/v1/system/modules/live_vision", json={"enabled": True})
            assert (await mod_one_on.json())["side_effects"]["live_vision"]["error"] == "camera_disabled"

            await client.post("/api/modules", json={"preset": "privacy"})
            api_mod = await client.post("/api/modules", json={"preset": "droid"})
            assert (await api_mod.json())["side_effects"]["live_vision"]["error"] == "camera_disabled"

            for act in ("droid.live_vision_toggle", "droid.camera_on", "droid.wake_ritual"):
                dk = await client.post("/deck/action", json={"action": act})
                assert dk.status == 403, f"Expected 403 on deck action {act}, got {dk.status}"

            leaked = [
                c
                for c in stack.calls
                if c.startswith(("droid.capture_frame", "droid.stream_camera", "droid.latest_detections", "vision.", "live_vision.start", "people."))
            ]
            assert leaked == [], f"Camera/vision/people calls leaked: {leaked}"

            # Text-only profile enrollment (enroll_camera=False) does not touch camera
            text_enroll = await client.post("/v1/droid/people/enroll", json={"name": "Bob", "enroll_camera": False})
            assert text_enroll.status == 200 and "people.enroll:cam=False" in stack.calls
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_all_microphone_and_audio_capture_paths_blocked_fail_closed_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, coord, stack = _build_audit_app(tmp_path, monkeypatch)
    try:
        async with TestClient(TestServer(app)) as client:
            r_voice = await client.post("/v1/droid/voice/start")
            assert r_voice.status == 403 and (await r_voice.json())["error"] == "microphone_disabled"

            for path in ("/v1/droid/transcribe", "/v1/voice/transcribe", "/agent/audio", "/agent/transcribe"):
                r = await client.post(path, data=b"fake-pcm-audio")
                assert r.status == 403, f"Expected 403 on {path}, got {r.status}"
                assert (await r.json())["error"] == "microphone_disabled"

            b64_audio = base64.b64encode(b"fake-mp3-audio").decode("ascii")
            r_chat_stt = await client.post(
                "/api/audio/transcribe", json={"data_url": f"data:audio/mpeg;base64,{b64_audio}"}
            )
            assert r_chat_stt.status == 403 and (await r_chat_stt.json())["error"] == "microphone_disabled"

            r_ws_stt = await client.get("/api/audio/transcribe-stream")
            assert r_ws_stt.status in (401, 403)

            r_hear = await client.post("/v1/presence/voice/hear", json={"transcript": "hey jaeger"})
            assert r_hear.status == 403 and (await r_hear.json())["error"] == "microphone_disabled"

            r_room = await client.post("/v1/watch/room-check", json={"text": "hello room"})
            assert r_room.status == 403 and (await r_room.json())["error"] == "microphone_disabled"

            r_doa = await client.post("/v1/droid/doa", json={"azimuth_deg": 25.0})
            assert r_doa.status == 403 and (await r_doa.json())["error"] == "microphone_disabled"

            r_dup = await client.post("/deck/action", json={"action": "duplex.toggle"})
            assert r_dup.status == 403 and (await r_dup.json())["error"] == "microphone_disabled"

            leaked = [
                c
                for c in stack.calls
                if c.startswith(("voice.start", "stt.", "voice_presence.", "watch.room_check", "doa."))
            ]
            assert leaked == [], f"Microphone/STT calls leaked: {leaked}"
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_policy_opt_in_isolation_live_revocation_and_security_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, coord, stack = _build_audit_app(tmp_path, monkeypatch)
    try:
        async with TestClient(TestServer(app)) as client:
            denied = await client.put(
                "/v1/perception/policy", headers={"Authorization": "Bearer guest-tok"}, json={"camera_enabled": True}
            )
            assert denied.status == 403
            assert (await client.put("/v1/perception/policy", json={"camera_enabled": "yes"})).status == 400

            # Enable camera -> unlocks camera/vision/people while mic stays blocked; biometric auth stays False
            en_cam = await client.put(
                "/v1/perception/policy", json={"camera_enabled": True, "voice_face_auth_allowed": True}
            )
            pol_cam = (await en_cam.json())["policy"]
            assert pol_cam["camera_enabled"] is True and pol_cam["microphone_enabled"] is False
            assert pol_cam["voice_face_auth_allowed"] is False

            assert (await client.post("/v1/droid/look", json={"question": "desk"})).status == 200
            assert (await client.post("/v1/droid/live-vision/start", json={})).status == 200
            assert (await client.post("/v1/droid/people/scan", json={})).status == 200
            assert (await client.get("/v1/droid/detections")).status == 200
            assert (await client.post("/v1/droid/voice/start")).status == 403

            # Revoke camera -> stops live_vision immediately & re-blocks all camera paths
            assert (await client.put("/v1/perception/policy", json={"camera_enabled": False})).status == 200
            assert "live_vision.stop:permission_revoked" in stack.calls
            assert (await client.post("/v1/droid/look", json={"question": "desk"})).status == 403

            # Enable mic -> unlocks mic/STT while camera stays blocked, then revoke stops voice
            assert (await client.put("/v1/perception/policy", json={"microphone_enabled": True})).status == 200
            assert (await client.post("/v1/droid/voice/start")).status == 200
            assert (await client.post("/v1/droid/transcribe", data=b"audio")).status == 200
            assert (await client.post("/v1/droid/capture")).status == 403

            assert (await client.put("/v1/perception/policy", json={"microphone_enabled": False})).status == 200
            assert "voice.stop:permission_revoked" in stack.calls
            assert (await client.post("/v1/droid/transcribe", data=b"audio")).status == 403
    finally:
        coord.close()


def test_direct_runtime_and_tool_capture_helpers_fail_closed_when_camera_disabled(tmp_path: Path) -> None:
    """Agent tool calls bypassing HTTP routes MUST still obey perception_policy.json fail-closed."""
    calls: list[str] = []
    fake_rt = SimpleNamespace(
        state_dir=tmp_path,
        _shared_droid_camera=False,
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": False}),
        droid=SimpleNamespace(
            observe=lambda: {"awake": True, "sleeping": False, "estop_latched": False},
            capture_frame=lambda **_kw: (calls.append("droid.capture_frame") or {"ok": True}),
            shared_camera_sample=lambda: (calls.append("droid.shared_camera_sample") or None),
        ),
        live_vision=SimpleNamespace(
            running=False,
            status=lambda: {"running": False},
            start=lambda **_kw: (calls.append("live_vision.start") or {"running": True}),
        ),
        people=SimpleNamespace(
            list_people=list,
            detect_and_identify=lambda _j: calls.append("people.detect"),
            enroll_face_from_frame=lambda *a, **kw: (calls.append("people.enroll_face") or {"ok": True}),
            register_person_profile=lambda **kw: {"ok": True, "name": kw["name"]},
        ),
        vision=SimpleNamespace(latest_frame=lambda: None),
        identity=SimpleNamespace(update=lambda **_kw: None),
        memory=SimpleNamespace(remember=lambda *a, **kw: None),
    )

    assert live_vision_start(fake_rt)["error"] == "camera_disabled"
    assert capture_droid_frame(fake_rt)["error"] == "camera_disabled"
    assert identify_room_people(fake_rt)["error"] == "camera_disabled"
    assert remember_person(fake_rt, name="Alice", enroll_camera=True)["error"] == "camera_disabled"

    with pytest.raises(RuntimeError, match="camera_disabled"):
        capture_fresh_droid_jpeg(fake_rt)
    with pytest.raises(RuntimeError, match="camera_disabled"):
        identify_droid_objects(fake_rt)
    with pytest.raises(RuntimeError, match="camera_disabled"):
        look_at_droid(fake_rt, "what is visible?")
    assert calls == [], f"Runtime capture calls leaked: {calls}"

    assert remember_person(fake_rt, name="Alice", enroll_camera=False)["ok"] is True
    assert calls == []

    (tmp_path / "perception_policy.json").write_text(json.dumps({"camera_enabled": True}), encoding="utf-8")
    assert capture_droid_frame(fake_rt)["ok"] is True
    assert calls == ["droid.capture_frame"]


@pytest.mark.asyncio
async def test_authenticated_phone_transcribe_stream_ws_blocked_when_mic_disabled(tmp_path: Path) -> None:
    """Authenticated /api/audio/transcribe-stream MUST fail closed with 403 when microphone_enabled=False."""
    stt_calls: list[int] = []
    app = web.Application()
    register_perception_control_routes(app, state_dir=tmp_path)

    async def _allow_auth(_req: web.Request) -> str:
        return "phone-device-1"

    _register_audio_stream_routes(
        app,
        require_auth=_allow_auth,
        custom_synth=lambda _t, **_kw: b"",
        transcribe_clip_fn=lambda raw, **_kw: (stt_calls.append(len(raw)) or {"text": "heard it"}),
    )

    async with TestClient(TestServer(app)) as client:
        blocked = await client.get("/api/audio/transcribe-stream")
        assert blocked.status == 403 and (await blocked.json())["error"] == "microphone_disabled"
        assert stt_calls == []

        (tmp_path / "perception_policy.json").write_text(json.dumps({"microphone_enabled": True}), encoding="utf-8")
        async with client.ws_connect("/api/audio/transcribe-stream") as ws:
            await ws.send_bytes(b"pcm-audio-chunk")
            await ws.send_json({"type": "commit"})
            msg = await ws.receive_json()
            assert msg["type"] == "transcript" and msg["text"] == "heard it"
        assert stt_calls == [len(b"pcm-audio-chunk")]
