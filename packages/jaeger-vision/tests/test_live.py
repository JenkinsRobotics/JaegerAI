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


def test_camera_stream_auto_reconnects_after_ffmpeg_eof(monkeypatch) -> None:
    import io
    import shutil
    from jaeger_vision.live import CameraStream

    class FakeProc:
        def __init__(self, payload: bytes) -> None:
            self.stdout = io.BytesIO(payload)
            self._rc: int | None = None

        def poll(self) -> int | None:
            return self._rc

        def terminate(self) -> None:
            self._rc = 0

        def kill(self) -> None:
            self._rc = -9

        def wait(self, timeout: float | None = None) -> int:
            self._rc = 0 if self._rc is None else self._rc
            return self._rc

    spawns = {"n": 0}

    def fake_spawn(self, ffmpeg: str):
        spawns["n"] += 1
        return FakeProc(f"\xff\xd8FRAME-{spawns['n']}\xff\xd9".encode("latin1"))

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)
    monkeypatch.setattr(CameraStream, "_spawn_ffmpeg", fake_spawn)

    cam = CameraStream("0", auto_reconnect=True, max_consecutive_restarts=4)
    assert cam.start() is True
    try:
        deadline = time.time() + 4.0
        while time.time() < deadline and cam.restart_count < 1:
            time.sleep(0.05)
        assert cam.restart_count >= 1
        assert spawns["n"] >= 2
        latest = cam.latest()
        assert latest is not None and latest.startswith(b"\xff\xd8FRAME-")
    finally:
        cam.stop()


def test_presence_sentry_stranger_enrollment_and_away_mode_alerts() -> None:
    from jaeger_vision import PresenceSentry

    now = {"t": 100.0}
    privacy_off = {"val": False}
    alerts: list[str] = []
    prompts: list[str] = []

    sentry = PresenceSentry(
        stranger_frames_threshold=3,
        stranger_cooldown_s=60.0,
        sentry_cooldown_s=30.0,
        privacy_off_check=lambda: privacy_off["val"],
        on_stranger=lambda p: prompts.append(p.suggested_prompt),
        on_sentry_alert=lambda a, _jpg: alerts.append(a.reason),
        clock=lambda: now["t"],
    )

    unknown = [{"recognized": False, "name": ""}]
    # Requires 3 consecutive frames before politely greeting a stranger
    assert sentry.evaluate(faces=unknown)["stranger_prompt"] is None
    assert sentry.evaluate(faces=unknown)["stranger_prompt"] is None
    res3 = sentry.evaluate(faces=unknown)
    assert res3["stranger_prompt"] is not None and len(prompts) == 1
    assert alerts == []  # Sentry away mode is OFF by default

    # Cooldown suppresses immediate repeat prompt
    now["t"] = 110.0
    assert sentry.evaluate(faces=unknown)["stranger_prompt"] is None

    # Arming Sentry mode emits motion/person alerts with snapshot flag
    sentry.set_sentry_armed(True)
    res_alert = sentry.evaluate(faces=unknown, scene_changed=True, snapshot_jpeg=b"\xff\xd8JPG\xff\xd9")
    assert res_alert["sentry_alert"] is not None
    assert res_alert["sentry_alert"].has_snapshot is True
    assert alerts == ["person_detected"]

    # Privacy-off suppresses all evaluations fail-closed
    privacy_off["val"] = True
    now["t"] = 200.0
    sup = sentry.evaluate(faces=unknown, scene_changed=True)
    assert sup["suppressed"] == "safety_or_privacy" and sup["sentry_alert"] is None
