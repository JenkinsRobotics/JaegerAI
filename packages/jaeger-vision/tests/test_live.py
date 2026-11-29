"""Tests for the live camera reasoning loop (fully injected, no camera/model needed)."""

from __future__ import annotations

import hashlib
import time

from jaeger_vision import LiveVisionReasoner, RollingFrameBuffer


def _make_reasoner(events: list, *, frames: list[bytes], labels: list[str] | None = None):
    buf = RollingFrameBuffer(max_frames=6)
    it_frames = iter(frames)
    # Labels are keyed by frame digest: identical frames are skipped by the scene-change
    # gate, so a per-call iterator would misalign labels with the frames that trigger them.
    label_by_digest = {
        hashlib.sha256(raw).hexdigest()[:16]: label
        for raw, label in zip(frames, labels or [])
    }
    reasoner = LiveVisionReasoner(
        buffer=buf,
        publish=lambda event, payload: events.append((event, dict(payload))),
        capture_fn=lambda: next(it_frames, None),
        describe_fn=lambda raw: label_by_digest.get(hashlib.sha256(raw).hexdigest()[:16], "a scene"),
        poll_interval_s=0.01,
        min_scene_gap_s=0.0,
        clock=time.time,
    )
    return reasoner, buf


def test_loop_labels_scene_changes_and_publishes_events() -> None:
    events: list = []
    frames = [b"\xff\xd8frame1", b"\xff\xd8frame1", b"\xff\xd8frame2"]
    reasoner, buf = _make_reasoner(
        events, frames=frames, labels=["desk with laptop", "desk with laptop", "person entered"]
    )
    reasoner.start()
    # Wait until all 3 frames are ingested AND the scene-change label for frame 3 lands.
    deadline = time.time() + 5
    while time.time() < deadline:
        st = reasoner.status()
        if st["frames_seen"] >= 3 and st["labels_emitted"] >= 3:
            break
        time.sleep(0.02)
    reasoner.stop()

    obs = [p for e, p in events if e == "vision.observation"]
    assert [e for e, _ in events if e == "vision.started"] == ["vision.started"]
    assert any(e == "vision.stopped" for e, _ in events)
    # min_scene_gap_s=0 means every frame is labeled: 2 identical + 1 changed.
    assert len(obs) == 3
    assert [o["label"] for o in obs] == ["desk with laptop", "desk with laptop", "person entered"]
    assert [o["scene_changed"] for o in obs] == [True, False, True]
    assert reasoner.status()["frames_seen"] == 3
    assert buf.stats()["total_ingested"] == 3


def test_loop_survives_capture_and_model_errors() -> None:
    events: list = []
    calls = {"n": 0}

    def flaky_capture() -> bytes | None:
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            return None
        return b"\xff\xd8ok"

    def flaky_describe(raw: bytes) -> str:
        if calls["n"] < 4:
            raise RuntimeError("model busy")
        return "labeled"

    reasoner, _ = _make_reasoner(events, frames=[])
    reasoner._capture_fn = flaky_capture
    reasoner._describe_fn = flaky_describe
    reasoner.start()
    deadline = time.time() + 5
    while time.time() < deadline and reasoner.status()["labels_emitted"] < 1:
        time.sleep(0.02)
    reasoner.stop()

    status = reasoner.status()
    assert status["labels_emitted"] == 1
    assert status["errors"] >= 2  # capture misses + model failure both counted
    assert status["running"] is False
    assert any(e == "vision.observation" and p["label"] == "labeled" for e, p in events)


def test_start_is_idempotent_and_stop_without_start_is_safe() -> None:
    events: list = []
    reasoner, _ = _make_reasoner(events, frames=[b"\xff\xd8x"])
    assert reasoner.stop()["running"] is False
    reasoner.start()
    first_thread = reasoner._thread
    reasoner.start()  # second call must not spawn another thread
    assert reasoner._thread is first_thread
    reasoner.stop()
    assert reasoner.running is False


def test_estop_pauses_the_loop() -> None:
    events: list = []
    reasoner, _ = _make_reasoner(events, frames=[b"\xff\xd8x"])
    estop = {"active": True}
    reasoner._estop_check = lambda: estop["active"]
    reasoner.start()
    time.sleep(0.15)
    assert reasoner.status()["frames_seen"] == 0
    assert any(e == "vision.paused" for e, _ in events)
    estop["active"] = False
    deadline = time.time() + 5
    while time.time() < deadline and reasoner.status()["frames_seen"] < 1:
        time.sleep(0.02)
    reasoner.stop()
    assert reasoner.status()["frames_seen"] >= 1
