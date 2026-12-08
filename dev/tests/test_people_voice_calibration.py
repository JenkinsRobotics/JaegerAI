"""Verification tests for multi-person face/voice ID, multi-engine TTS, and Her OS1 calibration."""

from __future__ import annotations

import pytest

from jaeger_cognition.identity import IdentityStore
from jaeger_droid.people import DetectedFace, PeopleRegistry, RoomPeopleScan
from jaeger_loop.loop import _CORE_DIRECT_TOOLS


def test_core_direct_tools_include_people_and_calibration():
    assert "identify_room_people" in _CORE_DIRECT_TOOLS
    assert "remember_person" in _CORE_DIRECT_TOOLS
    assert "save_operator_calibration" in _CORE_DIRECT_TOOLS
    assert "session_list" in _CORE_DIRECT_TOOLS
    assert "session_delete" in _CORE_DIRECT_TOOLS


def test_session_audit_and_safe_delete_protects_primary(tmp_path):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.store import GatewayStore

    store = GatewayStore(tmp_path / "gw.sqlite3")
    store.create_session(session_id="sess_jaeger_chat", title="Jaeger Chat")
    store.append_message("sess_jaeger_chat", "user", "hello")
    store.create_session(session_id="sess_empty", title="Vision E2E Test")
    store.create_session(session_id="sess_smoke", title="Post-fix smoke test")
    store.append_message("sess_smoke", "user", "ping")
    store.append_message("sess_smoke", "assistant", "pong")
    store.create_session(session_id="sess_real", title="Robotics Design Notes")
    for i in range(6):
        store.append_message("sess_real", "user", f"step {i}")

    dummy = object.__new__(ModularGatewayRuntime)
    dummy.store = store
    audit = dummy._list_sessions_audit(limit=50)
    assert audit["summary"]["total"] == 4
    assert audit["summary"]["primary"] == 1
    assert audit["summary"]["likely_junk"] == 2
    assert audit["summary"]["conversation"] == 1

    # Attempt to purge junk AND explicitly pass protected sess_jaeger_chat -> must refuse protected!
    res = dummy._delete_sessions_safe(session_ids=["sess_jaeger_chat"], purge_likely_junk=True)
    assert res["ok"] is True
    assert res["deleted_count"] == 2
    deleted_ids = {d["session_id"] for d in res["deleted"]}
    assert deleted_ids == {"sess_empty", "sess_smoke"}
    assert any(s["session_id"] == "sess_jaeger_chat" and s["reason"] == "protected_or_active" for s in res["skipped"])

    remaining = {r["session_id"] for r in store.list_sessions_with_counts(limit=50)}
    assert remaining == {"sess_jaeger_chat", "sess_real"}


def test_identity_store_persists_voice_engine_and_os1_calibration(tmp_path):
    store = IdentityStore(tmp_path)
    updated = store.update(
        owner_name="Alex",
        ai_name="Jaeger",
        voice_engine="chatterbox_turbo",
        voice_id="default",
        calibration={
            "architecture_mode": "co_builder",
            "social_style": "warm_casual",
            "candor": "brutally_honest",
            "autonomy_posture": "draft_and_prep",
            "bond_notes": "Challenge weak assumptions directly.",
            "completed_at": 1700000000.0,
        },
    )
    assert updated.voice_engine == "chatterbox_turbo"
    assert updated.owner_name == "Alex"
    reloaded = IdentityStore(tmp_path).get()
    assert reloaded.voice_engine == "chatterbox_turbo"
    assert reloaded.calibration["candor"] == "brutally_honest"
    prompt = store.compile_system_prompt()
    assert "architecture=co_builder" in prompt
    assert "candor=brutally_honest" in prompt
    assert "Challenge weak assumptions directly." in prompt


def test_unnamed_first_boot_prompt_does_not_force_jaeger(tmp_path):
    from jaeger_cognition.characters import compile_layered_system_prompt

    store = IdentityStore(tmp_path)
    store.update(ai_name="", owner_name="Owner")
    reloaded = IdentityStore(tmp_path).get()
    assert reloaded.ai_name == ""

    prompt = store.compile_system_prompt()
    assert "You are Jaeger" not in prompt
    assert "Do NOT call yourself 'Jaeger'" in prompt
    assert "save_operator_calibration" in prompt

    layered = compile_layered_system_prompt(reloaded)
    assert "You are Jaeger" not in layered
    assert "do NOT call yourself 'Jaeger'" in layered

    # Setting a user-chosen name + unit designation compiles cleanly without hardcoding
    store.update(ai_name="Ares", unit_id="JX-002")
    named = IdentityStore(tmp_path).get()
    assert named.ai_name == "Ares"
    assert named.unit_id == "JX-002"
    assert "You are Ares (JaegerAI unit JX-002)" in store.compile_system_prompt()
    assert "You are Ares (JaegerAI unit JX-002)" in compile_layered_system_prompt(named)


def test_people_registry_multi_person_enrollment_matching_and_forget(tmp_path):
    np = pytest.importorskip("numpy")
    reg = PeopleRegistry(state_dir=tmp_path)
    p1 = reg.register_person_profile(name="Alex", role="owner", notes="Builder")
    p2 = reg.register_person_profile(name="Sam", role="friend", notes="Designer")
    assert p1["ok"] and p2["ok"]

    # Attach distinct L2-normalized synthetic 128-D face embeddings
    v1 = np.zeros(128, dtype=np.float32)
    v1[0] = 1.0
    v2 = np.zeros(128, dtype=np.float32)
    v2[1] = 1.0
    pid1 = p1["person"]["person_id"]
    pid2 = p2["person"]["person_id"]
    with reg._lock:
        assert reg._append_embedding_locked(pid1, "face", v1, 8) == 1
        assert reg._append_embedding_locked(pid2, "face", v2, 8) == 1

        # Slightly perturbed vector matches Alex, not Sam
        q1 = v1.copy()
        q1[2] = 0.25
        m_pid, m_meta, score = reg._match_embedding_locked(q1, "face", 0.38)
        assert m_pid == pid1
        assert m_meta["name"] == "Alex"
        assert score > 0.9

        # Slightly perturbed vector matches Sam
        q2 = v2.copy()
        q2[3] = 0.2
        m_pid2, m_meta2, score2 = reg._match_embedding_locked(q2, "face", 0.38)
        assert m_pid2 == pid2
        assert m_meta2["name"] == "Sam"
        assert score2 > 0.9

        # Orthogonal unknown face stays unrecognized
        q3 = np.zeros(128, dtype=np.float32)
        q3[50] = 1.0
        u_pid, u_meta, _ = reg._match_embedding_locked(q3, "face", 0.38)
        assert u_pid is None and u_meta is None

    people = reg.list_people()
    assert [p["name"] for p in people] == ["Alex", "Sam"]  # owner sorted first
    assert reg.forget_person("Sam") is True
    assert [p["name"] for p in reg.list_people()] == ["Alex"]


def test_room_people_scan_summary_for_multiple_people():
    scan = RoomPeopleScan(
        ts=100.0,
        frame_size=(1280, 720),
        faces=[
            DetectedFace(
                slot=1,
                bbox=(100, 120, 180, 180),
                cx=0.2,
                cy=0.3,
                dx=-0.3,
                dy=-0.2,
                area_ratio=0.05,
                det_score=0.98,
                matched=True,
                person_id="alex",
                name="Alex",
                role="owner",
                confidence=0.81,
                position_label="left",
            ),
            DetectedFace(
                slot=2,
                bbox=(780, 140, 160, 160),
                cx=0.72,
                cy=0.32,
                dx=0.22,
                dy=-0.18,
                area_ratio=0.04,
                det_score=0.94,
                matched=False,
                position_label="right",
            ),
        ],
    )
    assert scan.total_faces == 2
    assert [f.name for f in scan.known_faces] == ["Alex"]
    assert len(scan.unknown_faces) == 1
    assert scan.primary_offset == (-0.3, -0.2)
    summary = scan.summary_text()
    assert "2 person(s) visible" in summary
    assert "Alex (owner) on the left" in summary
    assert "unrecognized person #2 on the right" in summary


def test_voice_worker_catalog_and_voice_resolution():
    from jaeger_ai.interfaces.nexus.voice_worker import ENGINE_CATALOG, _MultiEngineTTS

    assert set(ENGINE_CATALOG.keys()) == {"chatterbox_turbo", "qwen3_tts", "dia", "kokoro"}
    assert ENGINE_CATALOG["chatterbox_turbo"]["recommended"] is True
    # Test cross-engine voice resolution without loading model weights
    dummy = object.__new__(_MultiEngineTTS)
    assert dummy._resolve_voice("qwen3_tts", "male") == "ryan"
    assert dummy._resolve_voice("qwen3_tts", "female") == "serena"
    assert dummy._resolve_voice("kokoro", "male") == "am_michael"
    assert dummy._resolve_voice("kokoro", "af_heart") == "af_heart"
    assert dummy._resolve_voice("chatterbox_turbo", "nonexistent") == "default"


def test_person_overlay_object_detector_and_snapshot():
    np = pytest.importorskip("numpy")
    cv2 = pytest.importorskip("cv2")
    from jaeger_droid.person_overlay import COCO_CLASSES, PersonOverlay

    assert len(COCO_CLASSES) == 80
    captured = []
    overlay = PersonOverlay(on_detections=lambda snap: captured.append(snap))
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    out = overlay.render(buf.tobytes())
    assert len(out) > 100
    snap = overlay.snapshot()
    assert "objects" in snap and "faces" in snap
    assert snap["frame_size"] == [640, 360]
    assert len(captured) >= 1


def test_extract_reply_visuals_mermaid_and_authorized_artifacts():
    from jaeger_gateway.visuals import extract_reply_visuals, is_authorized_artifact_url

    assert is_authorized_artifact_url("/v1/library/shot.png") is True
    assert is_authorized_artifact_url("/agent/media/sess1/frame.jpg") is True
    assert is_authorized_artifact_url("https://example.com/tracker.png") is False
    assert is_authorized_artifact_url("/v1/library/../secret.txt") is False

    reply = (
        "When you speak during a worker run, voice routes into three paths.\n\n"
        "```mermaid\n"
        "flowchart LR\n"
        "  Mic[Mic] --> StopSpeaking[Stop speaking]\n"
        "  Mic --> Steer[Steer worker]\n"
        "  Mic --> StopWork[Stop work]\n"
        "```\n\n"
        "![local preview](/v1/library/capture.png)\n"
        "![tracker](https://example.com/tracker.png)\n"
    )
    visuals = extract_reply_visuals(reply)
    assert len(visuals) == 2
    assert visuals[0]["kind"] == "mermaid"
    assert visuals[0]["title"] == "Flow diagram"
    assert "StopWork" in visuals[0]["source"]
    assert visuals[0]["fallback_text"]
    assert visuals[1]["kind"] == "artifact"
    assert visuals[1]["url"] == "/v1/library/capture.png"


