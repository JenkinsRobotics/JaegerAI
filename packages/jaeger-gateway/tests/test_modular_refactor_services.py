"""Unit tests for extracted Gateway modular services: diagnostics_service, prompt_composer & multimodal_turn."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway.diagnostics_service import assess_state_dir, build_capability_truth
from jaeger_gateway.multimodal_turn import PanTiltLandmarkMap, attach_hot_vision_frame
from jaeger_gateway.prompt_composer import compose_capability_tail, compose_core_prompt, compose_domain_prompt


def test_diagnostics_service_flags_temp_state_dir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    temp_info = assess_state_dir(tmp_path / "jaeger-ai-1.0.6-temp")
    assert temp_info["is_temp_state_dir"] is True
    assert len(temp_info["warnings"]) == 1

    truth = build_capability_truth(SimpleNamespace(state_dir=tmp_path, droid=None, tools=None))
    tail = compose_capability_tail(truth)
    assert "state_dir=" in tail and "droid_ptz=" in tail


def test_prompt_composer_scrubs_unexposed_tool_names() -> None:
    core = compose_core_prompt()
    assert "<core_operating_rules>" in core
    # Only desk_light active; prompt should NOT backtick-quote missing homekit_set
    dom = compose_domain_prompt(("home_control", "media_browser"), active_tools=("desk_light", "audio_output"))
    assert "`desk_light`" in dom and "`audio_output`" in dom
    assert "`send_chat_media`" not in dom


def test_multimodal_turn_hot_frame_attachment_and_pan_tilt_landmarks(tmp_path: Path) -> None:
    fake_frame = SimpleNamespace(raw_bytes=b"\xff\xd8HOTFRAME\xff\xd9")
    hub = SimpleNamespace(latest_frame=lambda max_age_s=2.5: fake_frame)
    droid = SimpleNamespace(observe=lambda: {"sleeping": False, "estop_latched": False, "privacy_off": False})
    rt = SimpleNamespace(estop_latch=SimpleNamespace(engaged=False), droid=droid, camera_hub=hub)

    imgs, attached, reason = attach_hot_vision_frame(rt, prompt="what do you see?", images=[], voice_mode=False)
    assert attached is True and reason == "attached_hot_frame" and len(imgs) == 1

    # Casual text prompt with voice_mode=False does NOT attach unnecessary frames
    imgs2, attached2, _ = attach_hot_vision_frame(rt, prompt="what is 2 + 2?", images=[], voice_mode=False)
    assert attached2 is False and imgs2 == []

    # Live voice turn automatically fuses hot frame
    imgs3, attached3, _ = attach_hot_vision_frame(rt, prompt="tell me about that", images=[], voice_mode=True)
    assert attached3 is True and len(imgs3) == 1

    # Fail-closed under E-Stop!
    rt.estop_latch.engaged = True
    imgs4, attached4, reason4 = attach_hot_vision_frame(rt, prompt="what do you see?", images=[], voice_mode=True)
    assert attached4 is False and reason4 == "estop_engaged" and imgs4 == []

    # Persistent pan/tilt spatial landmark map
    lm = PanTiltLandmarkMap(tmp_path / "spatial_landmarks.json")
    lm.record_landmark(pan_deg=-44.0, tilt_deg=2.0, description="Main Mac Studio desk & LG monitor", objects=["monitor", "desk"])
    lm.record_landmark(pan_deg=-86.0, tilt_deg=0.0, description="Wooden staircase handrail", objects=["stairs"])
    assert "Mac Studio desk" in lm.summarize_room()

    # Survives restart cleanly
    lm2 = PanTiltLandmarkMap(tmp_path / "spatial_landmarks.json")
    hit = lm2.lookup_sector(pan_deg=-45.0, tilt_deg=0.0)
    assert hit is not None and "desk" in hit["description"].lower()
