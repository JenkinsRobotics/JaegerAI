from __future__ import annotations

import base64
import struct

from jaeger_ai.interfaces.nexus.live_turn import CancelScope, LiveMultimodalMetrics, SmartTurnEndpointer


def test_cancel_scope_drops_stale_generations_and_tracks_metrics() -> None:
    scope = CancelScope()
    metrics = LiveMultimodalMetrics()
    g0 = scope.new_response()
    assert not scope.is_stale(g0)

    g1 = scope.cancel()
    assert g1 != g0
    assert scope.is_stale(g0) is True
    assert scope.is_stale(g1) is False
    assert scope.discarding is True

    scope.note_stale_drop()
    metrics.record("stale_speech_dropped", stage="pre_tts", generation=g0)
    snap = metrics.snapshot(cancel_scope=scope)
    assert snap["cancel_scope"]["stale_drops"] == 1
    assert snap["latest"]["stale_speech_dropped"] == 1


def test_smart_turn_endpointer_classifies_speech_then_silence() -> None:
    ep = SmartTurnEndpointer()
    # 0.6s of speech amplitude followed by 0.4s of silence
    speech = [6000 if (i % 40) < 20 else -6000 for i in range(9600)]
    silence = [0] * 6400
    raw = struct.pack(f"<{len(speech) + len(silence)}h", *(speech + silence))
    res = ep.evaluate_pcm16(base64.b64encode(raw).decode("ascii"), trailing_silence_ms=700, use_model=False)
    assert res["complete"] is True
    assert res["probability"] >= 0.65


def test_smart_turn_calls_feature_extractor_and_onnx() -> None:
    from types import SimpleNamespace
    import pytest

    np = pytest.importorskip("numpy")

    ep = SmartTurnEndpointer.__new__(SmartTurnEndpointer)
    ep._model_path = None

    def features(audio, **kwargs):
        assert audio.shape == (128_000,)
        assert kwargs["do_normalize"] is True
        return SimpleNamespace(input_features=np.zeros((1, 80, 800), dtype=np.float32))

    def run(_output, inputs):
        assert inputs["input_features"].shape == (1, 80, 800)
        return [np.asarray([[0.9]])]

    ep._features = features
    ep._session = SimpleNamespace(run=run)
    res = ep.evaluate_pcm16(base64.b64encode(bytes(3200)).decode("ascii"))
    assert (res["mode"], res["complete"]) == ("onnx", True)


def test_host_partial_transcription_is_off_callback_and_latest_only() -> None:
    import threading
    from types import SimpleNamespace
    from jaeger_ai.interfaces.nexus.host_duplex import HostFullDuplexController

    entered = threading.Event()
    release = threading.Event()
    second = threading.Event()
    seen = []

    def transcribe(pcm):
        seen.append(base64.b64decode(pcm))
        if len(seen) == 1:
            entered.set()
            assert release.wait(2)
        else:
            second.set()
        return "heard"

    controller = HostFullDuplexController(SimpleNamespace(transcribe=transcribe))
    worker = threading.Thread(target=controller._stt_loop, daemon=True)
    worker.start()
    try:
        controller._on_partial_pcm(b"first")
        assert entered.wait(2)
        controller._on_partial_pcm(b"obsolete")
        controller._on_partial_pcm(b"latest")
        assert controller.partial_replaced == 1
        release.set()
        assert second.wait(2)
        assert seen == [b"first", b"latest"]
    finally:
        release.set()
        with controller._stt_ready:
            controller._stop_ev.set()
            controller._stt_ready.notify()
        worker.join(timeout=2)


def test_shared_camera_preserves_capture_timestamp_and_closes_on_estop() -> None:
    import time
    from jaeger_droid import HostDroidEmbodiment
    from jaeger_vision import RollingFrameBuffer

    ts = time.time()
    class Camera:
        stopped = False

        def start(self):
            return True

        def latest_sample(self, **_kwargs):
            return b"test-frame", ts

        def stop(self):
            self.stopped = True

    camera = Camera()
    frames = RollingFrameBuffer()
    body = HostDroidEmbodiment(vision_buffer=frames, camera_stream_factory=lambda: camera)
    assert body.shared_camera_sample() == (b"test-frame", ts)
    assert body.shared_camera_sample() == (b"test-frame", ts)
    assert frames.latest_frame().captured_at == ts
    assert frames.stats()["total_ingested"] == 1
    body.estop()
    assert camera.stopped
    assert body.shared_camera_sample() is None
