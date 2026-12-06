"""Live voice turn control: generation-stamped CancelScope, local Smart Turn ONNX, and telemetry.

CancelScope adapts the generation-counter + discard-guard pattern from
Hugging Face's Apache-2.0 ``speech-to-speech`` (``pipeline/cancel_scope.py``).
SmartTurnEndpointer optionally runs Pipecat's BSD-2-Clause ``smart-turn-v3.2-cpu.onnx``
locally via ``onnxruntime`` with a clean zero-dependency fallback.
"""

from __future__ import annotations

import base64
from collections import deque
import math
import os
from pathlib import Path
import struct
import threading
import time
from typing import Any


class CancelScope:
    """Generation-stamped cancellation scope preventing stale TTS/LLM audio after barge-in."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._gen: int = 0
        self._discarding: bool = False
        self._discarded_generation: int | None = None
        self._last_cancel_ts: float = 0.0
        self.stale_drops: int = 0

    @property
    def generation(self) -> int:
        with self._lock:
            return self._gen

    @property
    def discarding(self) -> bool:
        with self._lock:
            return self._discarding

    def cancel(self) -> int:
        """Increment generation and enable discard guard; returns the new active generation."""
        with self._lock:
            self._discarded_generation = self._gen
            self._gen = (self._gen + 1) & 0xFFFFFFFF
            self._discarding = True
            self._last_cancel_ts = time.time()
            return self._gen

    def new_response(self) -> int:
        """Start a fresh response turn and clear the discard guard."""
        with self._lock:
            self._discarding = False
            self._discarded_generation = None
            return self._gen

    def is_stale(self, gen: int | None) -> bool:
        """Return True if *gen* was superseded by a newer barge-in cancellation."""
        if gen is None:
            return False
        with self._lock:
            return int(gen) != self._gen

    def note_stale_drop(self) -> int:
        with self._lock:
            self.stale_drops += 1
            return self.stale_drops

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "generation": self._gen,
                "discarding": self._discarding,
                "last_cancel_ts": self._last_cancel_ts,
                "stale_drops": self.stale_drops,
            }


def _find_smart_turn_onnx() -> Path | None:
    env = (os.environ.get("JAEGER_SMART_TURN_ONNX") or "").strip()
    candidates = [
        Path(env).expanduser() if env else None,
        Path.home() / ".jaeger/models/smart-turn/smart-turn-v3.2-cpu.onnx",
        Path.home() / "GitHub/pipecat/src/pipecat/audio/turn/smart_turn/data/smart-turn-v3.2-cpu.onnx",
    ]
    for cand in candidates:
        if cand is not None and cand.is_file():
            return cand
    return None


class SmartTurnEndpointer:
    """Lightweight end-of-turn detector distinguishing mid-thought pauses from finished turns."""

    def __init__(self, model_path: Path | None = None) -> None:
        self._model_path = model_path or _find_smart_turn_onnx()
        self._session: Any = None
        self._features: Any = None
        self._mode = "heuristic"
        self._load_error = ""
        if self._model_path is not None and self._model_path.is_file():
            try:
                import onnxruntime as ort  # type: ignore[import-not-found]
                from transformers import WhisperFeatureExtractor

                so = ort.SessionOptions()
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                so.inter_op_num_threads = 1
                so.intra_op_num_threads = 1
                so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                self._features = WhisperFeatureExtractor(chunk_length=8)
                self._session = ort.InferenceSession(str(self._model_path), sess_options=so,
                                                     providers=["CPUExecutionProvider"])
                self._mode = "onnx_available"
            except Exception as exc:  # noqa: BLE001
                self._load_error = str(exc)

    def evaluate_pcm16(self, pcm_b64: str, *, trailing_silence_ms: float = 0.0,
                       use_model: bool = True) -> dict[str, Any]:
        """Classify whether the speaker has completed their turn (local, zero-network)."""
        t0 = time.monotonic()
        try:
            raw = base64.b64decode(pcm_b64, validate=True) if pcm_b64 and len(pcm_b64) <= 1_200_000 else b""
        except Exception:  # noqa: BLE001
            raw = b""
        n_samples = len(raw) // 2
        duration_ms = round((n_samples / 16000.0) * 1000.0, 1)
        if n_samples < 800:
            return {
                "complete": False,
                "probability": 0.1,
                "duration_ms": duration_ms,
                "mode": "insufficient_audio",
                "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
            }
        if use_model and self._session is not None and self._features is not None:
            try:
                import numpy as np

                audio = np.frombuffer(raw[:n_samples * 2], dtype="<i2")[-128_000:].astype(np.float32) / 32768
                audio = np.pad(audio, (128_000 - audio.size, 0))
                features = self._features(audio, sampling_rate=16000, do_normalize=True,
                                          return_tensors="np").input_features
                probability = float(self._session.run(None, {"input_features": features})[0].item())
                if math.isfinite(probability) and 0 <= probability <= 1:
                    return {"complete": probability > 0.5, "probability": probability, "duration_ms": duration_ms,
                            "mode": "onnx", "latency_ms": round((time.monotonic() - t0) * 1000.0, 2)}
            except Exception as exc:  # noqa: BLE001
                self._load_error = f"{type(exc).__name__}: {exc}"
        # Compute energy contour on the last 400ms vs preceding speech to detect falling finality.
        samples = struct.unpack(f"<{n_samples}h", raw[: n_samples * 2])
        tail_n = min(n_samples, 6400)  # 400ms @ 16kHz
        head = samples[:-tail_n] if n_samples > tail_n else samples
        tail = samples[-tail_n:]
        rms_head = math.sqrt(sum(s * s for s in head) / max(1, len(head))) / 32768.0
        rms_tail = math.sqrt(sum(s * s for s in tail) / max(1, len(tail))) / 32768.0
        energy_drop = rms_tail < max(0.015, rms_head * 0.45)

        prob = 0.25
        if duration_ms >= 450 and energy_drop:
            prob += 0.35
        if trailing_silence_ms >= 550:
            prob += 0.25
        if trailing_silence_ms >= 850:
            prob += 0.15
        prob = min(0.99, round(prob, 3))
        return {
            "complete": prob >= 0.65,
            "probability": prob,
            "duration_ms": duration_ms,
            "trailing_silence_ms": round(float(trailing_silence_ms), 1),
            "mode": "heuristic",
            "onnx_path": str(self._model_path) if self._model_path else None,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }


class LiveMultimodalMetrics:
    """In-memory ring buffer tracking stage-by-stage live voice + vision acceptance metrics."""

    def __init__(self, *, max_events: int = 80) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._latest: dict[str, Any] = {
            "stt_ms": None,
            "llm_first_token_ms": None,
            "tts_first_audio_ms": None,
            "end_to_first_audio_ms": None,
            "barge_in_to_silence_ms": None,
            "frame_age_ms": None,
            "vision_ms": None,
            "stale_speech_dropped": 0,
            "utterance_started_at": 0.0,
        }

    def record(self, kind: str, **fields: Any) -> None:
        now = time.time()
        with self._lock:
            self._events.append({"ts": now, "kind": kind, **fields})
            for key in (
                "stt_ms",
                "llm_first_token_ms",
                "tts_first_audio_ms",
                "end_to_first_audio_ms",
                "barge_in_to_silence_ms",
                "frame_age_ms",
                "vision_ms",
                "utterance_started_at",
            ):
                if key in fields and fields[key] is not None:
                    self._latest[key] = fields[key]
            if kind == "stale_speech_dropped":
                self._latest["stale_speech_dropped"] = int(self._latest.get("stale_speech_dropped", 0)) + 1

    def snapshot(self, *, cancel_scope: CancelScope | None = None) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "latest": dict(self._latest),
                "cancel_scope": cancel_scope.snapshot() if cancel_scope else None,
                "recent": list(self._events)[-20:],
            }
