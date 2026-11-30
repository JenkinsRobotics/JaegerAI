"""Tests for Live Chat camera streaming, gimbal look_around/follow, and SSE event translation."""
from __future__ import annotations

import time

from jaeger_ai.interfaces.nexus import gateway as nexus_gw
from jaeger_droid.host_droid import HostDroidEmbodiment
from jaeger_vision import LiveVisionReasoner, RollingFrameBuffer


def test_host_droid_look_around_and_relative_nudge_fail_closed_under_sleep_and_estop():
    droid = HostDroidEmbodiment(probe_on_init=False, auto_park_enabled=False)
    droid._dispatch_gimbal_hw = lambda **kw: True  # type: ignore[method-assign]

    # Asleep -> fail closed
    droid.sleep(reason="test")
    assert droid.act("look_around")["ok"] is False
    assert droid.act("look_at", {"pan_delta": 15})["ok"] is False

    # Wake -> relative pan_delta / tilt_delta work
    assert droid.wake(reason="test")["ok"] is True
    r1 = droid.act("look_at", {"pan_delta": 20, "tilt_delta": -10})
    assert r1["ok"] is True
    assert r1["pose"]["pan_deg"] == 20.0
    assert r1["pose"]["tilt_deg"] == -10.0

    # Look around launches multi-waypoint scan and stops cleanly on sleep or estop
    r2 = droid.act("look_around", {"span_deg": 40, "dwell_s": 0.35})
    assert r2["ok"] is True
    assert len(r2["waypoints"]) == 5
    droid.estop(reason="test_estop")
    assert droid.act("look_around")["ok"] is False
    assert droid.observe()["scanning"] is False


def test_live_vision_reuses_hot_shared_frame_buffer():
    buf = RollingFrameBuffer(max_frames=4, max_total_mb=8.0)
    buf.push_frame(b"\xff\xd8fake-jpeg-data\xff\xd9", source="host_cam:0")
    events: list[tuple[str, dict]] = []
    reasoner = LiveVisionReasoner(
        buffer=buf,
        publish=lambda ev, payload: events.append((ev, dict(payload))),
        describe_fn=lambda _raw: "A person at a desk.",
        poll_interval_s=0.2,
        min_scene_gap_s=0.0,
    )
    grabbed = reasoner._grab_frame("0")
    assert grabbed == b"\xff\xd8fake-jpeg-data\xff\xd9"


def test_nexus_gateway_translates_camera_state_and_vision_observation():
    cam = nexus_gw.translate("camera.state", {
        "action": "track_person",
        "awake": True,
        "sleeping": False,
        "camera": "streaming",
        "tracking": True,
        "scanning": False,
        "live_vision": True,
        "pose": {"pan_deg": 12.0, "tilt_deg": 4.0, "zoom": 1.0},
        "ts": time.time(),
    })
    assert len(cam) == 1
    assert cam[0]["event"] == "camera_state"
    assert cam[0]["awake"] is True
    assert cam[0]["tracking"] is True
    assert cam[0]["liveVision"] is True

    obs = nexus_gw.translate("vision.observation", {
        "frame_id": 42,
        "label": "A person holding a coffee mug near a monitor.",
        "ts": time.time(),
    })
    assert len(obs) == 1
    assert obs[0]["event"] == "vision_obs"
    assert obs[0]["frameId"] == 42
    assert "coffee mug" in obs[0]["label"]
