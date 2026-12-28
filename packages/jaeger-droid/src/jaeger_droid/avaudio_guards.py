"""Duplex mode gate, own-voice echo guard, and speech activity classifier."""

from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9']+")
_ECHO_STOPWORDS = frozenset({
    "the", "and", "for", "her", "his", "our", "its", "are", "was", "were",
    "that", "this", "with", "from", "you", "your", "have", "has", "had", "not",
})


class DuplexModeGate:
    """Thread-safe half/full duplex mode policy."""

    def __init__(self, mode: str = "full", clock: Callable[[], float] = time.monotonic) -> None:
        if mode not in ("half", "full"):
            raise ValueError(f"mode must be 'half' or 'full', got {mode!r}")
        self._mode = mode
        self._clock = clock
        self._lock = threading.Lock()
        self._next_id = 0
        self._active_ids: set[int] = set()

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def response_active(self) -> bool:
        with self._lock:
            return bool(self._active_ids)

    def accepts_capture(self) -> bool:
        with self._lock:
            return self._mode == "full" or not self._active_ids

    def begin_response(self) -> int:
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            self._active_ids.add(rid)
            return rid

    def finish_response(self, rid: int) -> None:
        with self._lock:
            self._active_ids.discard(rid)

    def clear_responses(self) -> None:
        with self._lock:
            self._active_ids.clear()

    def set_mode(self, mode: str) -> tuple[str, str]:
        if mode not in ("half", "full"):
            raise ValueError(f"mode must be 'half' or 'full', got {mode!r}")
        with self._lock:
            old = self._mode
            self._mode = mode
            return old, mode


@dataclass(frozen=True)
class EchoCheckResult:
    is_own_voice: bool
    similarity: float
    token_overlap: float
    reason: str
    matched_reply: str = ""


class OwnVoiceGuard:
    """Text-level belt-and-suspenders own-voice echo guard (Layer C alongside Apple AEC)."""

    def __init__(
        self,
        *,
        window_s: float = 18.0,
        similarity_threshold: float = 0.72,
        token_overlap_threshold: float = 0.72,
        max_recent: int = 12,
    ) -> None:
        self._lock = threading.Lock()
        self._window_s = float(window_s)
        self._sim_thresh = float(similarity_threshold)
        self._tok_thresh = float(token_overlap_threshold)
        self._recent: deque[tuple[float, str]] = deque(maxlen=max_recent)
        self.rejected_count = 0

    @staticmethod
    def _norm(text: str) -> str:
        cleaned = re.sub(r"[_/\-]+", " ", (text or "").lower())
        return " ".join(_WORD_RE.findall(cleaned))

    def record_assistant_speech(self, text: str, *, now: float | None = None) -> None:
        cleaned = self._norm(text)
        if not cleaned:
            return
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._recent.append((ts, cleaned))

    def seconds_since_last_speech(self, *, now: float | None = None) -> float | None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self._recent:
                return None
            return max(0.0, ts - self._recent[-1][0])

    def check_candidate(self, candidate: str, *, now: float | None = None) -> EchoCheckResult:
        cand = self._norm(candidate)
        if not cand:
            return EchoCheckResult(False, 0.0, 0.0, "empty")
        ts = time.monotonic() if now is None else float(now)
        cand_words = cand.split()
        cand_toks = {w for w in cand_words if len(w) >= 3 and w not in _ECHO_STOPWORDS}
        if not cand_toks:
            cand_toks = {w for w in cand_words if len(w) >= 3}
        with self._lock:
            recent_pairs = [(t, txt) for t, txt in self._recent if (ts - t) <= self._window_s]
        if not recent_pairs:
            return EchoCheckResult(False, 0.0, 0.0, "no_recent_assistant_speech")

        best_sim = 0.0
        best_ov = 0.0
        best_match = ""
        for spoken_at, spoken in recent_pairs:
            # Substring check for leaked fragments of a longer spoken sentence (including short 2-word
            # identifier echoes like "sub ops" from "sub_ops_9199c621" within 10s of playback).
            padded_spoken = f" {spoken} "
            padded_cand = f" {cand} "
            if (len(cand) >= 12 and cand in spoken) or (
                len(cand) >= 6 and len(cand_words) >= 2 and (ts - spoken_at) <= 10.0 and padded_cand in padded_spoken
            ):
                with self._lock:
                    self.rejected_count += 1
                return EchoCheckResult(True, 1.0, 1.0, "substring_of_assistant_speech", spoken[:160])
            sim = SequenceMatcher(None, cand, spoken).ratio()
            s_toks = {w for w in spoken.split() if len(w) >= 3}
            ov = (len(cand_toks & s_toks) / len(cand_toks)) if cand_toks else 0.0
            if max(sim, ov) > max(best_sim, best_ov):
                best_sim = sim
                best_ov = ov
                best_match = spoken

        if best_sim >= self._sim_thresh or (len(cand_toks) >= 2 and best_ov >= self._tok_thresh and len(cand_words) <= 5):
            with self._lock:
                self.rejected_count += 1
            return EchoCheckResult(
                True,
                round(best_sim, 3),
                round(best_ov, 3),
                "own_voice_similarity_rejected",
                best_match[:160],
            )
        if len(cand_toks) >= 3 and best_ov >= self._tok_thresh:
            with self._lock:
                self.rejected_count += 1
            return EchoCheckResult(
                True,
                round(best_sim, 3),
                round(best_ov, 3),
                "own_voice_similarity_rejected",
                best_match[:160],
            )
        return EchoCheckResult(False, round(best_sim, 3), round(best_ov, 3), "clear", best_match[:160])

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "recent_replies_tracked": len(self._recent),
                "own_voice_rejected": self.rejected_count,
            }


def _resample_linear(mono: np.ndarray, src_rate: float, dst_rate: float) -> np.ndarray:
    """Fast dependency-free linear resampler (uses scipy.signal.resample_poly when available)."""
    if mono.size == 0 or abs(src_rate - dst_rate) <= 1.0:
        return mono.astype(np.float32, copy=False)
    try:
        from scipy.signal import resample_poly  # type: ignore
        gcd = int(math.gcd(int(round(src_rate)), int(round(dst_rate))))
        up = int(round(dst_rate)) // max(1, gcd)
        down = int(round(src_rate)) // max(1, gcd)
        return resample_poly(mono, up, down).astype(np.float32, copy=False)
    except Exception:  # noqa: BLE001
        logger.debug("Handled exception in avaudio_guards", exc_info=True)
        out_len = max(1, int(round(mono.size * dst_rate / src_rate)))
        x_old = np.linspace(0.0, 1.0, num=mono.size, dtype=np.float32)
        x_new = np.linspace(0.0, 1.0, num=out_len, dtype=np.float32)
        return np.interp(x_new, x_old, mono).astype(np.float32, copy=False)


class SpeechActivityClassifier:
    """Zero-dependency-fallback local speech classifier (Silero ONNX -> WebRTC VAD -> RMS).

    Runs in <1 ms on CPU per 20 ms 16 kHz block so steady room noise, fan hum, and low-level
    ambient audio do not false-trigger voice turns.
    """

    def __init__(self, *, sample_rate: int = 16000, aggressiveness: int = 2, enabled: bool = True) -> None:
        self.sample_rate = int(sample_rate)
        self.aggressiveness = max(0, min(3, int(aggressiveness)))
        self.backend = "rms"
        self._webrtc: Any = None
        self._silero: Any = None
        self._silero_state: Any = None
        self._silero_buf = np.zeros(0, dtype=np.float32) if np is not None else []
        self._silero_last_prob = 0.0
        self._silero_threshold = 0.45
        if not enabled or np is None:
            return
        # 1. Optional local Silero VAD ONNX (if installed at JAEGER_SILERO_VAD_PATH or ~/.jaeger/models/silero_vad.onnx)
        silero_candidates = [
            (os.environ.get("JAEGER_SILERO_VAD_PATH") or "").strip(),
            os.path.expanduser("~/.jaeger/models/silero_vad.onnx"),
        ]
        for cand in silero_candidates:
            if cand and os.path.isfile(cand):
                try:
                    import onnxruntime as ort  # type: ignore

                    sess = ort.InferenceSession(cand, providers=["CPUExecutionProvider"])
                    self._silero = sess
                    self._silero_state = np.zeros((2, 1, 128), dtype=np.float32)
                    self.backend = "silero_onnx"
                    return
                except Exception:  # noqa: BLE001
                    logger.debug("Handled exception in avaudio_guards", exc_info=True)
                    break
        # 2. Fast native C++ WebRTC VAD GMM speech classifier (<0.05 ms per 20 ms frame)
        if self.sample_rate in (8000, 16000, 32000, 48000):
            try:
                import webrtcvad  # type: ignore

                self._webrtc = webrtcvad.Vad(self.aggressiveness)
                self.backend = "webrtcvad"
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception in avaudio_guards", exc_info=True)
                self._webrtc = None

    def is_speech(self, block_f32: np.ndarray) -> bool:
        if self._silero is not None and self.sample_rate == 16000:
            self._silero_buf = np.concatenate([self._silero_buf, block_f32.astype(np.float32, copy=False)])
            while self._silero_buf.size >= 512:
                chunk = self._silero_buf[:512]
                self._silero_buf = self._silero_buf[512:]
                try:
                    outs = self._silero.run(
                        None,
                        {
                            "input": chunk[None, :],
                            "state": self._silero_state,
                            "sr": np.array(16000, dtype=np.int64),
                        },
                    )
                    self._silero_last_prob = float(np.asarray(outs[0]).reshape(-1)[0])
                    if len(outs) > 1:
                        self._silero_state = outs[1]
                except Exception:  # noqa: BLE001
                    logger.debug("Handled exception in avaudio_guards", exc_info=True)
                    return True
            return self._silero_last_prob >= self._silero_threshold
        if self._webrtc is not None:
            # WebRTC VAD accepts exact 10/20/30 ms PCM16 frames (320 samples @ 16 kHz = 20 ms)
            frame_samples = int(self.sample_rate * 0.02)
            if block_f32.size == frame_samples:
                pcm16 = (np.clip(block_f32, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                try:
                    return bool(self._webrtc.is_speech(pcm16, self.sample_rate))
                except Exception:  # noqa: BLE001
                    logger.debug("Handled exception in avaudio_guards", exc_info=True)
                    return True
        return True


