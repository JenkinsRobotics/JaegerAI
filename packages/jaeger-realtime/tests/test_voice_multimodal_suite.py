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
    assert {r.name for r in probed["stt"]} == {"parakeet", "moonshine", "whisper"}
    assert {r.name for r in probed["s2s"]} == {"moshiko", "lfm3_omni"}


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
    passed.write_text(json.dumps({"passed": True}), encoding="utf-8")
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
    assert resolve_duplex_mode(receipt_path=out, env={}).mode == "full_duplex"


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
