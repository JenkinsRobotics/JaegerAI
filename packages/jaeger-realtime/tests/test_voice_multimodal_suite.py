"""Comprehensive tests for multi-engine voice registry, duplex policy, certification harness, and multimodal I/O."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
import soundfile as sf
from jaeger_realtime import (
    CertificationThresholds,
    EngineCapability,
    EngineProbeResult,
    FullDuplexVoiceBridge,
    LocalMultimodalClient,
    SynthesisResult,
    TranscriptionResult,
    VoiceEngineRegistry,
    build_default_voice_registry,
    prepare_image_input,
    resolve_duplex_mode,
    resolve_multimodal_model,
    run_certification,
    sample_video_frames,
)
from PIL import Image


class _StubTts:
    def __init__(self, name: str, *, available: bool = True, fail: bool = False) -> None:
        self.capability = EngineCapability(name=name, kind="tts", model_id=f"stub/{name}", streaming=True)
        self._available = available
        self._fail = fail

    def probe(self) -> EngineProbeResult:
        return EngineProbeResult(
            name=self.capability.name,
            kind="tts",
            model_id=self.capability.model_id,
            available=self._available,
            reason="ok" if self._available else "stub_unavailable",
            streaming=True,
        )

    def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0) -> SynthesisResult:
        if self._fail:
            raise RuntimeError(f"{self.capability.name}_boom")
        return SynthesisResult(
            engine=self.capability.name,
            model_id=self.capability.model_id,
            audio=np.zeros(1600, dtype=np.float32),
            sample_rate=24000,
            latency_ms=1.0,
        )

    def synthesize_stream(
        self, text: str, *, voice: str | None = None, speed: float = 1.0
    ) -> Iterator[tuple[Any, int]]:
        if self._fail:
            raise RuntimeError(f"{self.capability.name}_stream_boom")
        yield np.zeros(800, dtype=np.float32), 24000
        yield np.zeros(800, dtype=np.float32), 24000


class _StubStt:
    def __init__(self, name: str, *, available: bool = True, fail: bool = False, text: str = "hello") -> None:
        self.capability = EngineCapability(name=name, kind="stt", model_id=f"stub/{name}")
        self._available = available
        self._fail = fail
        self._text = text

    def probe(self) -> EngineProbeResult:
        return EngineProbeResult(
            name=self.capability.name,
            kind="stt",
            model_id=self.capability.model_id,
            available=self._available,
            reason="ok" if self._available else "stub_unavailable",
        )

    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult:
        if self._fail:
            raise RuntimeError(f"{self.capability.name}_boom")
        return TranscriptionResult(
            engine=self.capability.name,
            model_id=self.capability.model_id,
            text=self._text,
            latency_ms=1.0,
        )


def test_engine_registry_preference_and_automatic_fallback() -> None:
    reg = VoiceEngineRegistry(tts_preference=("broken", "missing", "backup"), stt_preference=("bad_stt", "good_stt"))
    reg.register_tts(_StubTts("broken", available=True, fail=True))
    reg.register_tts(_StubTts("missing", available=False))
    reg.register_tts(_StubTts("backup", available=True))
    reg.register_stt(_StubStt("bad_stt", available=True, fail=True))
    reg.register_stt(_StubStt("good_stt", available=True, text="fallback worked"))

    syn = reg.synthesize("hello world")
    assert syn.engine == "backup"
    assert syn.fallback_chain == ("broken", "backup")

    eng_name, stream = reg.synthesize_stream("hello stream")
    assert eng_name == "backup"
    assert len(list(stream)) == 2

    tr = reg.transcribe(np.zeros(1600, dtype=np.float32))
    assert tr.engine == "good_stt"
    assert tr.text == "fallback worked"
    assert tr.fallback_chain == ("bad_stt", "good_stt")


def test_default_voice_registry_probes_all_families() -> None:
    reg = build_default_voice_registry()
    probed = reg.probe_all()
    assert {r.name for r in probed["tts"]} == {"kokoro", "chatterbox_turbo", "qwen3_tts"}
    assert {r.name for r in probed["stt"]} == {"moonshine", "whisper"}
    assert {r.name for r in probed["s2s"]} == set()


def test_duplex_policy_default_on_when_certified_and_fallback_otherwise(tmp_path: Path) -> None:
    missing = tmp_path / "missing_cert.json"
    d_missing = resolve_duplex_mode(receipt_path=missing, env={})
    assert d_missing.mode == "half_duplex"
    assert d_missing.certified is False

    failed = tmp_path / "failed_cert.json"
    failed.write_text(json.dumps({"passed": False}), encoding="utf-8")
    d_failed = resolve_duplex_mode(receipt_path=failed, env={})
    assert d_failed.mode == "half_duplex"
    assert d_failed.reason == "certification_failed"

    passed = tmp_path / "passed_cert.json"
    passed.write_text(json.dumps({"passed": True, "mode": "real", "path": "acoustic"}), encoding="utf-8")
    d_ok = resolve_duplex_mode(receipt_path=passed, aec_available=True, env={})
    assert d_ok.mode == "full_duplex"
    assert d_ok.reason == "certified_default_on"

    # Fallback if AEC unavailable even when certified
    d_no_aec = resolve_duplex_mode(receipt_path=passed, aec_available=False, env={})
    assert d_no_aec.mode == "half_duplex"
    assert d_no_aec.reason == "aec_unavailable"

    # Explicit env override
    d_override = resolve_duplex_mode(receipt_path=passed, env={"JAEGER_VOICE_DUPLEX_MODE": "half_duplex"})
    assert d_override.mode == "half_duplex"

    # Bridge helper returns dict with same decision
    bridge_mode = FullDuplexVoiceBridge.default_duplex_mode(receipt_path=str(passed), aec_available=True)
    assert bridge_mode["mode"] == "full_duplex"


def test_synthetic_certification_harness_writes_passing_receipt(tmp_path: Path) -> None:
    out = tmp_path / "cert_receipt.json"
    receipt = asyncio.run(
        run_certification(
            mode="synthetic",
            turns=5,
            barge_in_trials=3,
            thresholds=CertificationThresholds(max_barge_in_p95_ms=500.0, min_turns=5),
            output_path=out,
        )
    )
    assert receipt.passed is True
    assert receipt.echo_self_interrupt_rate == 0.0
    assert receipt.multi_turn_pass_rate == 1.0
    assert out.is_file()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["passed"] is True
    synthetic_decision = resolve_duplex_mode(receipt_path=out, env={})
    assert synthetic_decision.mode == "half_duplex"
    assert synthetic_decision.reason == "certification_not_real_mode:synthetic"


def test_multimodal_image_video_prep_and_omlx_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Create a real test image
    img_path = tmp_path / "sample.png"
    img = Image.new("RGB", (1600, 900), color=(40, 120, 220))
    img.save(img_path)

    prep = prepare_image_input(img_path, max_dim=512)
    assert max(prep.width, prep.height) == 512
    assert prep.data_url.startswith("data:image/jpeg;base64,")
    assert prep.byte_size > 100

    # Create a real short test video (12 frames @ 6 fps = 2.0s)
    vid_path = tmp_path / "sample.mp4"
    writer = cv2.VideoWriter(str(vid_path), cv2.VideoWriter_fourcc(*"mp4v"), 6.0, (160, 120))
    for i in range(12):
        frame = np.full((120, 160, 3), fill_value=(i * 20) % 255, dtype=np.uint8)
        writer.write(frame)
    writer.release()

    sampled = sample_video_frames(vid_path, max_frames=4, max_dim=160)
    assert len(sampled.frames) == 4
    assert sampled.total_frames >= 12
    assert all(f.data_url.startswith("data:image/jpeg;base64,") for f in sampled.frames)

    # Local stub oMLX OpenAI-compatible server to test dynamic model resolution + image/video calls
    captured_payloads: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/v1/models":
                body = json.dumps({"data": [{"id": "local-vlm-dynamic-4bit"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            captured_payloads.append(data)
            resp = {"choices": [{"message": {"content": f"saw {len(data['messages'][0]['content']) - 1} images"}}]}
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        monkeypatch.delenv("JAEGER_MULTIMODAL_MODEL", raising=False)
        monkeypatch.delenv("JAEGER_VISION_MODEL", raising=False)
        base = f"http://127.0.0.1:{port}"
        model_id, reason = resolve_multimodal_model(base_url=base, state_dir=tmp_path)
        assert model_id == "local-vlm-dynamic-4bit"
        assert reason == "omlx_discovered_vision"

        client = LocalMultimodalClient(base_url=base, state_dir=tmp_path)
        probe = client.probe()
        assert probe.available is True
        assert probe.model == "local-vlm-dynamic-4bit"

        img_res = client.analyze_image(img_path, "What color is this?")
        assert img_res.ok is True
        assert img_res.image_count == 1
        assert img_res.text == "saw 1 images"

        vid_res = client.analyze_video(vid_path, "What happens?", max_frames=4)
        assert vid_res.ok is True
        assert vid_res.image_count == 4
        assert vid_res.text == "saw 4 images"
        assert len(captured_payloads) == 2
    finally:
        srv.shutdown()
        srv.server_close()


class _FailingStt(_StubStt):
    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult:
        raise RuntimeError(f"{self.capability.name}_forced_failure")


def _tone_24k() -> Any:
    t = np.arange(24000, dtype=np.float32) / 24000.0
    return (0.2 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)


def test_duplex_policy_only_real_receipts_certify(tmp_path: Path) -> None:
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"passed": True, "mode": "real", "path": "acoustic"}), encoding="utf-8")
    d_real = resolve_duplex_mode(receipt_path=real, aec_available=True, env={})
    assert d_real.mode == "full_duplex"
    assert d_real.reason == "certified_default_on"
    assert d_real.certified is True

    synthetic = tmp_path / "synthetic.json"
    synthetic.write_text(json.dumps({"passed": True, "mode": "synthetic"}), encoding="utf-8")
    d_syn = resolve_duplex_mode(receipt_path=synthetic, aec_available=True, env={})
    assert d_syn.mode == "half_duplex"
    assert d_syn.reason == "certification_not_real_mode:synthetic"
    assert d_syn.certified is False

    untyped = tmp_path / "untyped.json"
    untyped.write_text(json.dumps({"passed": True}), encoding="utf-8")
    d_untyped = resolve_duplex_mode(receipt_path=untyped, aec_available=True, env={})
    assert d_untyped.mode == "half_duplex"
    assert d_untyped.reason == "certification_not_real_mode:missing"


def test_whisper_adapter_resamples_24khz_audio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from jaeger_realtime.engine_adapters import WhisperFallbackSttAdapter

    seen: dict[str, Any] = {}

    class _FakeWhisper:
        def transcribe(self, path: str) -> list[Any]:
            data, sr = sf.read(path)
            seen["sr"] = sr
            seen["samples"] = len(data)
            return [type("Seg", (), {"text": " twenty four k"})()]

    ggml = tmp_path / "ggml-base.en.bin"
    ggml.write_bytes(b"stub")
    adapter = WhisperFallbackSttAdapter()
    monkeypatch.setattr(adapter, "_find_cached_ggml", lambda: ggml)
    adapter._model = _FakeWhisper()

    res = adapter.transcribe(_tone_24k(), sample_rate=24000)
    assert res.engine == "whisper"
    assert res.text == "twenty four k"
    assert seen["sr"] == 16000
    assert abs(seen["samples"] - 16000) <= 2

    wav24 = tmp_path / "tts_24k.wav"
    sf.write(str(wav24), _tone_24k(), 24000)
    res2 = adapter.transcribe(str(wav24))
    assert res2.text == "twenty four k"
    assert seen["sr"] == 16000


def test_whisper_adapter_wraps_bare_exception_as_runtime_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from jaeger_realtime.engine_adapters import WhisperFallbackSttAdapter

    class _BareBoom:
        def transcribe(self, path: str) -> list[Any]:
            raise Exception("WAV file must be 16000 Hz")  # noqa: TRY002 - simulates pywhispercpp

    ggml = tmp_path / "ggml-base.en.bin"
    ggml.write_bytes(b"stub")
    adapter = WhisperFallbackSttAdapter()
    monkeypatch.setattr(adapter, "_find_cached_ggml", lambda: ggml)
    adapter._model = _BareBoom()
    with pytest.raises(RuntimeError, match="whisper_transcribe_failed"):
        adapter.transcribe(_tone_24k(), sample_rate=24000)


def test_registry_24khz_stt_failover_to_whisper_or_clean_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from jaeger_realtime.engine_adapters import WhisperFallbackSttAdapter

    class _FakeWhisper:
        def transcribe(self, path: str) -> list[Any]:
            return [type("Seg", (), {"text": "fallback ok"})()]

    ggml = tmp_path / "ggml-base.en.bin"
    ggml.write_bytes(b"stub")
    whisper = WhisperFallbackSttAdapter()
    monkeypatch.setattr(whisper, "_find_cached_ggml", lambda: ggml)
    whisper._model = _FakeWhisper()

    reg = VoiceEngineRegistry(stt_preference=("primary_stt", "moonshine", "whisper"))
    reg.register_stt(_FailingStt("primary_stt"))
    reg.register_stt(_StubStt("moonshine", available=False))
    reg.register_stt(whisper)
    res = reg.transcribe(_tone_24k(), sample_rate=24000)
    assert res.engine == "whisper"
    assert res.text == "fallback ok"
    assert res.fallback_chain == ("primary_stt", "whisper")

    class _BareBoom:
        def transcribe(self, path: str) -> list[Any]:
            raise Exception("WAV file must be 16000 Hz")  # noqa: TRY002 - simulates pywhispercpp

    whisper._model = _BareBoom()
    with pytest.raises(RuntimeError, match="All STT engines failed"):
        reg.transcribe(_tone_24k(), sample_rate=24000)
