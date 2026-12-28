"""Native macOS Apple AVAudioEngine Full-Duplex I/O with Hardware Voice Processing AEC.

Combines the proven Jenkins Robotics audio building blocks inside standalone ``jaeger-droid``
(zero ``jaeger_os`` / ``jaeger_ai`` / PortAudio dependencies):
  - Single unified ``AVAudioEngine`` hosting BOTH ``inputNode`` (``setVoiceProcessingEnabled_(True)``
    for FaceTime-grade Apple AEC + Noise Suppression + AGC) AND ``AVAudioPlayerNode`` ->
    ``mainMixerNode`` so Apple's Voice Processing AudioUnit gets a sample-accurate internal
    far-end echo reference.
  - ``DuplexModeGate`` (half / full duplex mode policy).
  - ``OwnVoiceGuard`` (3-way self-echo & barge-in protection: Apple hardware AEC +
    rolling assistant-reply similarity guard + 250 ms TTS start-grace + 200 ms sustained-voice
    barge-in debounce).
  - Adaptive RMS VAD + ``CrossSensorSurpriseGate`` + 350 ms pre-roll ring buffer + ~1 Hz partial
    utterance callback + instant sample-level ``interrupt_playback()`` (< 5 ms hardware cutoff).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
import math
import os
import queue
import re
import sys
import threading
import time
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover — optional on headless / Portable Core installs
    np = None  # type: ignore[assignment]

from .sensory_gate import VETO, CrossSensorSurpriseGate
import logging

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9']+")
_ECHO_STOPWORDS = frozenset({
    "the", "and", "for", "her", "his", "our", "its", "are", "was", "were",
    "that", "this", "with", "from", "you", "your", "have", "has", "had", "not",
})


def _default_coreaudio_device(direction: str) -> int | None:
    """Return the HAL default ID without modifying global routes."""
    import ctypes as c

    class Address(c.Structure):
        _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

    def fourcc(value: bytes) -> int:
        return int.from_bytes(value, "big")

    hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    addr = Address(fourcc(b"dIn " if direction == "input" else b"dOut"), fourcc(b"glob"), 0)
    size, value = c.c_uint32(4), c.c_uint32()
    status = hal.AudioObjectGetPropertyData(c.c_uint32(1), c.byref(addr), 0, None, c.byref(size), c.byref(value))
    return value.value if status == 0 and value.value else None


def list_coreaudio_devices() -> dict[str, Any]:
    """Enumerate macOS Core Audio HAL devices (non-destructive, zero route mutation)."""
    if sys.platform != "darwin":
        return {"ok": True, "default_input": None, "default_output": None, "devices": []}
    try:
        import ctypes as c
        import objc  # type: ignore

        class Address(c.Structure):
            _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

        def fourcc(val: bytes) -> int:
            return int.from_bytes(val, "big")

        hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

        def get_u32(obj: int, sel: bytes, scope: bytes = b"glob") -> int | None:
            addr = Address(fourcc(sel), fourcc(scope), 0)
            sz, val = c.c_uint32(4), c.c_uint32()
            st = hal.AudioObjectGetPropertyData(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz), c.byref(val))
            return int(val.value) if st == 0 else None

        def get_str(obj: int, sel: bytes) -> str:
            addr = Address(fourcc(sel), fourcc(b"glob"), 0)
            sz, ptr = c.c_uint32(8), c.c_void_p()
            st = hal.AudioObjectGetPropertyData(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz), c.byref(ptr))
            if st != 0 or not ptr.value:
                return ""
            return str(objc.objc_object(c_void_p=ptr.value))

        def has_scope(obj: int, scope: bytes) -> bool:
            addr = Address(fourcc(b"stm#"), fourcc(scope), 0)
            sz = c.c_uint32(0)
            st = hal.AudioObjectGetPropertyDataSize(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz))
            return st == 0 and sz.value > 0

        addr = Address(fourcc(b"dev#"), fourcc(b"glob"), 0)
        sz = c.c_uint32(0)
        hal.AudioObjectGetPropertyDataSize(1, c.byref(addr), 0, None, c.byref(sz))
        n = sz.value // 4
        ids = (c.c_uint32 * n)()
        hal.AudioObjectGetPropertyData(1, c.byref(addr), 0, None, c.byref(sz), ids)
        def_in = get_u32(1, b"dIn ")
        def_out = get_u32(1, b"dOut")
        devices: list[dict[str, Any]] = []
        for dev_id in ids:
            did = int(dev_id)
            tr = get_u32(did, b"tran")
            tr_str = tr.to_bytes(4, "big").decode("ascii", "replace").strip() if tr else ""
            devices.append({
                "id": did,
                "name": get_str(did, b"lnam") or f"Device {did}",
                "transport": tr_str,
                "is_virtual": tr_str == "virt",
                "has_input": has_scope(did, b"inpt"),
                "has_output": has_scope(did, b"outp"),
                "default_input": did == def_in,
                "default_output": did == def_out,
            })
        return {"ok": True, "default_input": def_in, "default_output": def_out, "devices": devices}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "devices": []}


def find_internal_speaker_device(devices_info: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the built-in Mac internal speaker Core Audio device (without touching system defaults)."""
    info = devices_info if isinstance(devices_info, dict) else list_coreaudio_devices()
    devices = info.get("devices") if isinstance(info, dict) else None
    if not isinstance(devices, list):
        return None
    bltn_outputs = [
        d for d in devices
        if isinstance(d, dict)
        and d.get("has_output")
        and not d.get("is_virtual")
        and str(d.get("transport") or "").strip().lower() == "bltn"
    ]
    for d in bltn_outputs:
        if "speaker" in str(d.get("name") or "").lower():
            return d
    return bltn_outputs[0] if bltn_outputs else None


def set_default_coreaudio_output(device_id: int) -> dict[str, Any]:
    """Switch macOS system default Core Audio output device via HAL (for Safari/media; Jaeger voice stays internal)."""
    if sys.platform != "darwin":
        return {"ok": False, "error": "macOS Core Audio only"}
    import ctypes as c

    class Address(c.Structure):
        _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

    def fourcc(value: bytes) -> int:
        return int.from_bytes(value, "big")

    info = list_coreaudio_devices()
    devices = info.get("devices") or []
    match = next((d for d in devices if int(d.get("id") or 0) == int(device_id) and d.get("has_output")), None)
    if match is None:
        return {"ok": False, "error": f"No Core Audio output device with id {device_id}", "devices": devices}

    hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    addr = Address(fourcc(b"dOut"), fourcc(b"glob"), 0)
    val = c.c_uint32(int(device_id))
    status = hal.AudioObjectSetPropertyData(c.c_uint32(1), c.byref(addr), 0, None, c.c_uint32(4), c.byref(val))
    actual = _default_coreaudio_device("output")
    return {
        "ok": status == 0 and actual == int(device_id),
        "status": int(status),
        "device_id": int(device_id),
        "device_name": str(match.get("name") or ""),
        "default_output": actual,
    }


def avaudio_available() -> bool:
    if np is None:
        return False
    try:
        import AVFoundation  # type: ignore  # noqa: F401
        return hasattr(AVFoundation, "AVAudioEngine")
    except Exception:  # noqa: BLE001
        return False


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
                    break
        # 2. Fast native C++ WebRTC VAD GMM speech classifier (<0.05 ms per 20 ms frame)
        if self.sample_rate in (8000, 16000, 32000, 48000):
            try:
                import webrtcvad  # type: ignore

                self._webrtc = webrtcvad.Vad(self.aggressiveness)
                self.backend = "webrtcvad"
            except Exception:  # noqa: BLE001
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
                    return True
        return True


class NativeFullDuplexAudio:
    """Single-AVAudioEngine full-duplex capture (with Apple AEC) + low-latency playback."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        playback_rate: int = 24000,
        block_ms: int = 20,
        voice_processing: bool = True,
        prefer_internal_speakers: bool = True,
        input_device_id: int | None = None,
        output_device_id: int | None = None,
        barge_in_ms: int = 150,
        tts_start_grace_ms: int = 180,
        silence_hangover_ms: int = 460,
        endpoint_probe_ms: int = 260,
        min_speech_ms: int = 260,
        max_speech_ms: int = 14000,
        pre_roll_ms: int = 360,
        partial_interval_ms: int = 900,
        input_watchdog_timeout_s: float = 6.0,
        playback_stuck_grace_s: float = 2.0,
        vad_threshold: float | None = None,
        on_utterance: Callable[[bytes], None] | None = None,
        on_partial: Callable[[bytes], None] | None = None,
        on_endpoint_probe: Callable[[bytes, int, float], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
        on_vad_state: Callable[[str], None] | None = None,
        surprise_gate: CrossSensorSurpriseGate | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.playback_rate = int(playback_rate)
        self.block_ms = int(block_ms)
        self.block_samples = max(160, int(self.sample_rate * self.block_ms / 1000))
        self.voice_processing = bool(voice_processing)
        env_internal = (os.environ.get("JAEGER_DUPLEX_PREFER_INTERNAL_SPEAKERS") or "").strip().lower()
        if env_internal in ("0", "false", "no", "off"):
            self.prefer_internal_speakers = False
        elif env_internal in ("1", "true", "yes", "on"):
            self.prefer_internal_speakers = True
        else:
            self.prefer_internal_speakers = bool(prefer_internal_speakers)
        self.input_device_id = input_device_id
        self.output_device_id = output_device_id
        self._selected_device_ids: dict[str, int] = {}
        self._device_route_modes: dict[str, str] = {}
        self._output_device_name = ""
        self._split_audio_routing = False
        self._other_audio_ducking = "off"
        self._aec_error = ""
        self.barge_in_ms = int(barge_in_ms)
        self.tts_start_grace_s = float(tts_start_grace_ms) / 1000.0
        self.silence_hangover_ms = int(silence_hangover_ms)
        self.endpoint_probe_ms = max(120, int(endpoint_probe_ms))
        self.min_speech_ms = int(min_speech_ms)
        self.max_speech_ms = int(max_speech_ms)
        self._input_watchdog_timeout_s = max(2.0, float(input_watchdog_timeout_s))
        self._playback_stuck_grace_s = max(0.5, float(playback_stuck_grace_s))
        self.pre_roll_blocks = max(3, int(math.ceil(pre_roll_ms / max(1, self.block_ms))))
        self.partial_interval_s = max(0.35, float(partial_interval_ms) / 1000.0)
        if vad_threshold is not None:
            self.vad_threshold = max(0.0015, float(vad_threshold))
        else:
            env_vad = (os.environ.get("JAEGER_DUPLEX_VAD_THRESHOLD") or "").strip()
            try:
                self.vad_threshold = max(0.002, float(env_vad)) if env_vad else 0.009
            except ValueError:
                self.vad_threshold = 0.009

        self._on_utterance = on_utterance
        self._on_partial = on_partial
        self._on_endpoint_probe = on_endpoint_probe
        self._endpoint_revision = 0
        self._endpoint_sent = False
        self._endpoint_result: tuple[int, bool] | None = None
        self._on_barge_in = on_barge_in
        self._on_vad_state = on_vad_state
        self.surprise_gate = surprise_gate or CrossSensorSurpriseGate()
        self.mode_gate = DuplexModeGate("full")

        self._lock = threading.Lock()
        self._engine: Any = None
        self._play_engine: Any = None
        self._player: Any = None
        self._play_fmt: Any = None
        self._hw_rate: float = 48000.0
        self._hw_channels: int = 1
        self._running = False
        self._vp_active = False

        # Playback state
        self._play_q: queue.Queue[tuple[int, np.ndarray] | None] = queue.Queue()
        self._pending_player_stop: float | None = None
        self._play_worker: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._stop_ev = threading.Event()
        self._queued_buffers = 0
        self._pending_cbs: list[Any] = []
        self._playing = False
        self._tts_started_at = 0.0
        self._playback_ended_at = 0.0
        self._play_deadline_mono = 0.0
        self.no_aec_cooldown_s = 0.75
        self._tap_token = object()
        self._play_epoch = 0
        self._last_input_cb_at = 0.0
        self._input_callbacks = 0
        self._last_watchdog_restart_at = 0.0

        # VAD + pre-roll state
        self._carry = np.zeros(0, dtype=np.float32) if np is not None else []
        self._pre_roll: deque[np.ndarray] = deque(maxlen=self.pre_roll_blocks)
        self._speech_chunks: list[np.ndarray] = []
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._effective_hangover_ms = float(self.silence_hangover_ms)
        self._barge_loud_ms = 0.0
        self._last_partial_at = 0.0
        self._noise_floor = 0.0018
        self._vad_state = "off"
        vad_env_aggr = (os.environ.get("JAEGER_DUPLEX_VAD_AGGRESSIVENESS") or "2").strip()
        try:
            vad_aggr = int(vad_env_aggr)
        except ValueError:
            vad_aggr = 2
        vad_cls_enabled = (os.environ.get("JAEGER_DUPLEX_SPEECH_VAD") or "1").strip().lower() not in ("0", "false", "off")
        self._speech_vad = SpeechActivityClassifier(
            sample_rate=self.sample_rate,
            aggressiveness=vad_aggr,
            enabled=vad_cls_enabled,
        )

        # Live telemetry
        self.barge_in_count = 0
        self.utterances_emitted = 0
        self.mic_vetoes = 0
        self.vad_non_speech_drops = 0
        self.last_rms = 0.0
        self.last_interrupt_ms: float | None = None
        self.last_error = ""
        self.watchdog_restarts = 0
        self.stuck_playback_recoveries = 0

    @property
    def running(self) -> bool:
        return self._running

    @property
    def is_playing(self) -> bool:
        self.check_playback_stuck()
        with self._lock:
            return self._playing or self._queued_buffers > 0

    def check_playback_stuck(self, *, now: float | None = None) -> bool:
        """Auto-clear stuck ``_playing=True`` if CoreAudio dropped a buffer completion callback."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not (self._playing or self._queued_buffers > 0):
                return False
            if not self._play_q.empty():
                return False
            if self._play_deadline_mono <= 0.0 or ts <= self._play_deadline_mono:
                return False
            self._queued_buffers = 0
            self._playing = False
            self._playback_ended_at = ts
            self._play_deadline_mono = 0.0
            self.stuck_playback_recoveries += 1
            return True

    def check_input_stall(self, *, now: float | None = None) -> bool:
        """Return True if the live CoreAudio input tap has stopped firing beyond the watchdog threshold."""
        ts = time.monotonic() if now is None else float(now)
        if not self._running or self._last_input_cb_at <= 0.0:
            return False
        return (ts - self._last_input_cb_at) > self._input_watchdog_timeout_s

    def _start_watchdog_locked(self) -> None:
        self._last_input_cb_at = time.monotonic()
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop,
                name="jaeger-duplex-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def _watchdog_loop(self) -> None:
        while not self._stop_ev.wait(1.0):
            if self._stop_ev.is_set():
                return
            self.check_playback_stuck()
            now = time.monotonic()
            stalled = (not self._running) or self.check_input_stall(now=now)
            if stalled and (now - self._last_watchdog_restart_at) >= max(5.0, self._input_watchdog_timeout_s):
                self._last_watchdog_restart_at = now
                self._restart_audio_engines()

    def _restart_audio_engines(self) -> bool:
        """Self-heal silent AVAudioEngine stalls (e.g. CoreAudio route/config change)."""
        if self._stop_ev.is_set():
            return False
        try:
            self.watchdog_restarts += 1
            self.last_error = "input_tap_stalled_restarting"
            self._teardown_engines_only()
            # Re-run full engine setup cleanly without spawning duplicate worker threads
            self._running = False
            self.start()
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"watchdog_restart_failed: {exc}"
            return False

    def _teardown_engines_only(self) -> None:
        with self._lock:
            player, play_engine, engine = self._player, self._play_engine, self._engine
            self._engine = None
            self._play_engine = None
            self._player = None
            self._play_fmt = None
            self._vp_active = False
            self._split_audio_routing = False
            self._tap_token = object()
            if hasattr(self, "_play_q"):  # Allow teardown of partially initialized audio.
                self._invalidate_playback_locked(time.monotonic())
            self._pending_player_stop = None
            self._pending_cbs.clear()
        # Playback failures must never prevent microphone shutdown.
        for device in (player, play_engine):
            if device is not None:
                try:
                    device.stop()
                except Exception:
                    logger.warning("Playback stop failed", exc_info=True)
        if engine is not None:
            try:
                engine.inputNode().removeTapOnBus_(0)
            except Exception:
                logger.warning("Input tap removal failed", exc_info=True)
            try:
                engine.stop()
            except Exception:
                logger.warning("Input engine stop failed", exc_info=True)

    def start(self) -> dict[str, Any]:
        """Start full-duplex audio, routing Jaeger's voice to Mac internal speakers without ducking other audio."""
        if self._running:
            return {"ok": True, "already_running": True, **self.status()}
        self._selected_device_ids.clear()
        self._device_route_modes.clear()
        self._output_device_name = ""
        self._split_audio_routing = False
        self._other_audio_ducking = "off"
        self._aec_error = ""
        try:
            import AVFoundation as av  # type: ignore
        except ImportError as exc:
            self.last_error = str(exc)
            raise RuntimeError("Native full-duplex requires pyobjc-framework-AVFoundation") from exc

        # Resolve target output device: explicit override > built-in Mac internal speakers > system default.
        target_out_id = self.output_device_id
        if target_out_id is None and self.prefer_internal_speakers:
            internal_spk = find_internal_speaker_device()
            if internal_spk is not None and internal_spk.get("id"):
                target_out_id = int(internal_spk["id"])
                self._output_device_name = str(internal_spk.get("name") or "Internal Speakers")

        sys_default_out = _default_coreaudio_device("output")
        # When Jaeger's output device (e.g. Mac Studio Speakers) differs from system default output
        # (e.g. LG UltraFine monitor playing Safari/YouTube), use split dual AVAudioEngines so:
        #   1. Jaeger's voice ALWAYS plays from Mac internal speakers without mutating system default.
        #   2. Mic capture reads cleanly from the real input device (e.g. Insta360 Link 2) with ZERO
        #      macOS VoiceProcessingIO volume ducking on Safari / external monitor audio.
        use_split = bool(target_out_id is not None and sys_default_out is not None and target_out_id != sys_default_out)

        tap_token = self._tap_token

        def _tap_block(buffer: Any, _when: Any) -> None:
            if tap_token is not self._tap_token:
                return
            try:
                self._on_input_buffer(buffer)
            except Exception as exc:  # noqa: BLE001
                print(f"[avaudio-duplex] input tap error: {exc}", file=sys.stderr)

        if use_split and target_out_id is not None:
            eng_in = None
            eng_out = None
            try:
                eng_in = av.AVAudioEngine.alloc().init()
                in_node = eng_in.inputNode()
                if self.input_device_id is not None and _default_coreaudio_device("input") != self.input_device_id:
                    in_node.AUAudioUnit().setDeviceID_error_(self.input_device_id, None)
                    self._selected_device_ids["input"] = self.input_device_id
                    self._device_route_modes["input"] = "explicit_audio_unit"
                else:
                    def_in = _default_coreaudio_device("input")
                    if def_in:
                        self._selected_device_ids["input"] = def_in
                        self._device_route_modes["input"] = "verified_system_default"
                hw_fmt = in_node.inputFormatForBus_(0)
                if hw_fmt is None or float(hw_fmt.sampleRate()) <= 0.0:
                    hw_fmt = in_node.outputFormatForBus_(0)
                if hw_fmt is None or float(hw_fmt.sampleRate()) <= 0.0:
                    raise RuntimeError("AVAudioEngine reports no active input device")
                self._hw_rate = float(hw_fmt.sampleRate())
                self._hw_channels = max(1, int(hw_fmt.channelCount()))
                in_node.installTapOnBus_bufferSize_format_block_(0, self.block_samples, hw_fmt, _tap_block)
                eng_in.prepare()
                ok_in, err_in = eng_in.startAndReturnError_(None)
                if not ok_in:
                    raise RuntimeError(f"Capture engine start failed: {err_in}")

                eng_out = av.AVAudioEngine.alloc().init()
                out_node = eng_out.outputNode()
                pl = av.AVAudioPlayerNode.alloc().init()
                p_fmt = av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
                    av.AVAudioPCMFormatFloat32,
                    float(self.playback_rate),
                    1,
                    False,
                )
                eng_out.attachNode_(pl)
                eng_out.connect_to_format_(pl, eng_out.mainMixerNode(), p_fmt)
                res_dev = out_node.AUAudioUnit().setDeviceID_error_(target_out_id, None)
                ok_dev = res_dev[0] if isinstance(res_dev, tuple) else bool(res_dev)
                if not ok_dev or int(out_node.AUAudioUnit().deviceID()) != target_out_id:
                    raise RuntimeError(f"Could not route output to internal speakers ({target_out_id})")
                eng_out.prepare()
                ok_out, err_out = eng_out.startAndReturnError_(None)
                if not ok_out:
                    raise RuntimeError(f"Internal-speaker playback engine start failed: {err_out}")
                pl.play()

                self._selected_device_ids["output"] = target_out_id
                self._device_route_modes["output"] = "internal_speaker_split"
                self._engine = eng_in
                self._play_engine = eng_out
                self._player = pl
                self._play_fmt = p_fmt
                self._vp_active = False
                self._split_audio_routing = True
                self._other_audio_ducking = "off"
                self._stop_ev.clear()
                self._running = True
                self._vad_state = "listening"
                self.last_error = ""
                if self._play_worker is None or not self._play_worker.is_alive():
                    self._play_worker = threading.Thread(target=self._playback_loop, name="jaeger-duplex-play", daemon=True)
                    self._play_worker.start()
                self._start_watchdog_locked()
                return {"ok": True, **self.status()}
            except Exception as split_exc:  # noqa: BLE001
                self._aec_error = f"split routing fallback: {split_exc}"
                if eng_in is not None:
                    try:
                        eng_in.inputNode().removeTapOnBus_(0)
                        eng_in.stop()
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)
                if eng_out is not None:
                    try:
                        eng_out.stop()
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)

        def _build_engine(*, enable_vp: bool) -> tuple[Any, Any, Any, Any, Any, bool]:
            eng = av.AVAudioEngine.alloc().init()
            in_node = eng.inputNode()
            out_node = eng.outputNode()
            selected = {}
            route_modes = {}
            for label, node, device in (("input", in_node, self.input_device_id),
                                        ("output", out_node, target_out_id)):
                if device is not None:
                    # With separate physical defaults AVAudioEngine may expose a
                    # private aggregate ID, not either underlying physical ID.
                    if _default_coreaudio_device(label) == device:
                        selected[label] = device
                        route_modes[label] = "verified_system_default"
                        continue
                    unit = node.AUAudioUnit()
                    res = unit.setDeviceID_error_(device, None)
                    ok = res[0] if isinstance(res, tuple) else res
                    if not ok or int(unit.deviceID()) != device:
                        raise RuntimeError(f"Could not select physical Core Audio {label} device {device}")
                    selected[label] = device
                    route_modes[label] = "explicit_audio_unit"
            pl = av.AVAudioPlayerNode.alloc().init()
            p_fmt = av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
                av.AVAudioPCMFormatFloat32,
                float(self.playback_rate),
                1,
                False,
            )
            eng.attachNode_(pl)
            eng.connect_to_format_(pl, eng.mainMixerNode(), p_fmt)

            # Attach player BEFORE enabling VoiceProcessingIO on both inputNode and outputNode
            # so macOS VoiceProcessingIO initializes cleanly without CoreAudio -10875.
            vp_ok_local = False
            if enable_vp:
                try:
                    res_in = in_node.setVoiceProcessingEnabled_error_(True, None)
                    ok_in = bool(res_in[0]) if isinstance(res_in, tuple) else bool(res_in)
                    res_out = out_node.setVoiceProcessingEnabled_error_(True, None)
                    ok_out = bool(res_out[0]) if isinstance(res_out, tuple) else bool(res_out)
                    vp_ok_local = bool(ok_in and ok_out)
                    if not vp_ok_local:
                        self._aec_error = str(res_in[1] if isinstance(res_in, tuple) and len(res_in) > 1 else "Voice Processing unavailable")
                    else:
                        self._aec_error = ""
                        # Prevent macOS VoiceProcessingIO from aggressively ducking Safari/media volume
                        try:
                            if hasattr(in_node, "setVoiceProcessingOtherAudioDuckingConfiguration_") and hasattr(av, "AVAudioVoiceProcessingOtherAudioDuckingConfiguration"):
                                min_lvl = getattr(av, "AVAudioVoiceProcessingOtherAudioDuckingLevelMin", 10)
                                cfg = av.AVAudioVoiceProcessingOtherAudioDuckingConfiguration(False, min_lvl)
                                in_node.setVoiceProcessingOtherAudioDuckingConfiguration_(cfg)
                                self._other_audio_ducking = "min"
                        except Exception:  # noqa: BLE001
                            logger.debug("Suppressed exception", exc_info=True)
                except Exception as exc:  # noqa: BLE001
                    self._aec_error = str(exc)
                    print(f"[avaudio-duplex] voice processing unavailable: {exc}", file=sys.stderr)
            # Verify the requested route again before installing a microphone tap.
            for label, node in (("input", in_node), ("output", out_node)):
                if label not in selected:
                    continue
                actual = (_default_coreaudio_device(label) if route_modes[label] == "verified_system_default"
                          else int(node.AUAudioUnit().deviceID()))
                if actual != selected[label]:
                    raise RuntimeError(f"Voice Processing changed the selected Core Audio {label} route")
            self._selected_device_ids = selected
            self._device_route_modes = route_modes
            # Use outputFormatForBus_(0) (the Voice-Processed AEC bus format), never raw multi-channel inputFormatForBus_(0)
            tap_fmt = in_node.outputFormatForBus_(0)
            if tap_fmt is None or float(tap_fmt.sampleRate()) <= 0.0:
                tap_fmt = in_node.inputFormatForBus_(0)
            if tap_fmt is None or float(tap_fmt.sampleRate()) <= 0.0:
                raise RuntimeError("AVAudioEngine reports no active input device")
            return eng, in_node, pl, p_fmt, tap_fmt, vp_ok_local

        engine = input_node = player = play_fmt = hw_fmt = None
        vp_ok = False
        started = False
        last_err = None
        # Try Apple hardware Voice Processing AEC first; if the active default device is a virtual
        # driver (e.g. Jump Desktop Audio) that rejects VoiceProcessingIO (-10875), fall back cleanly.
        modes = [True, False] if self.voice_processing else [False]
        for try_vp in modes:
            for _ in range(2):
                engine = input_node = player = play_fmt = hw_fmt = None
                try:
                    engine, input_node, player, play_fmt, hw_fmt, vp_ok = _build_engine(enable_vp=try_vp)
                    self._hw_rate = float(hw_fmt.sampleRate())
                    self._hw_channels = max(1, int(hw_fmt.channelCount()))
                    input_node.installTapOnBus_bufferSize_format_block_(0, self.block_samples, hw_fmt, _tap_block)
                    engine.prepare()
                    ok, err = engine.startAndReturnError_(None)
                    if ok:
                        started = True
                        break
                    last_err = err
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                if try_vp:
                    self._aec_error = str(last_err or "Voice Processing engine failed to start")
                try:
                    if input_node is not None:
                        input_node.removeTapOnBus_(0)
                    if engine is not None:
                        engine.stop(); engine.reset()
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
                time.sleep(0.25)
            if started: break

        if not started or engine is None or player is None:
            desc = last_err.localizedDescription() if hasattr(last_err, "localizedDescription") else str(last_err or "unknown")
            self.last_error = f"AVAudioEngine start failed: {desc}"
            raise RuntimeError(self.last_error)

        player.play()
        self._engine = engine
        self._player = player
        self._play_fmt = play_fmt
        self._vp_active = vp_ok
        self._stop_ev.clear()
        self._running = True
        self._vad_state = "listening"
        self.last_error = ""
        if self._play_worker is None or not self._play_worker.is_alive():
            self._play_worker = threading.Thread(target=self._playback_loop, name="jaeger-duplex-play", daemon=True)
            self._play_worker.start()
        self._start_watchdog_locked()
        return {"ok": True, **self.status()}

    def stop(self) -> None:
        watchdog_alive = self._watchdog_thread is not None and self._watchdog_thread.is_alive()
        play_alive = self._play_worker is not None and self._play_worker.is_alive()
        if not self._running and not watchdog_alive and not play_alive:
            return
        self._stop_ev.set()
        self._running = False
        self._vad_state = "off"
        try:
            self.interrupt_playback()
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        if self._play_worker is not None and self._play_worker.is_alive():
            self._play_worker.join(timeout=1.5)
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive() and self._watchdog_thread is not threading.current_thread():
            self._watchdog_thread.join(timeout=1.5)
        self._teardown_engines_only()

    def play_pcm16(self, pcm_bytes: bytes, *, sample_rate: int = 24000) -> None:
        """Queue signed 16-bit mono PCM for immediate non-blocking AVAudioPlayerNode playback."""
        if not self._running or not pcm_bytes:
            return
        arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        if sample_rate != self.playback_rate:
            arr = _resample_linear(arr, float(sample_rate), float(self.playback_rate))
        dur_s = float(arr.size) / float(max(1, self.playback_rate))
        now_m = time.monotonic()
        with self._lock:
            if not self._playing and self._queued_buffers == 0:
                self._tts_started_at = now_m
            self._play_deadline_mono = max(now_m, self._play_deadline_mono) + dur_s + self._playback_stuck_grace_s
            self._playing = True
            self._play_q.put_nowait((self._play_epoch, arr))

    def play_wake_chime(self) -> None:
        """Play a warm, organic rising harmonic swell (Her OS1 inspired) via AVAudioPlayerNode."""
        if not self._running:
            return
        sr = self.playback_rate
        dur_s = 0.95
        n = max(1, int(sr * dur_s))
        t = np.arange(n, dtype=np.float32) / float(sr)
        # Gentle logarithmic swell in -> soft open tail out
        attack = max(1, int(sr * 0.42))
        release = max(1, int(sr * 0.38))
        sustain = max(0, n - attack - release)
        env = np.concatenate([
            np.maximum(0.0, np.sin(np.linspace(0.0, math.pi * 0.5, attack, dtype=np.float32))) ** 1.6,
            np.ones(sustain, dtype=np.float32),
            np.maximum(0.0, np.cos(np.linspace(0.0, math.pi * 0.5, release, dtype=np.float32))) ** 1.8,
        ])[:n]
        # Subtle upward pitch bloom into a warm Fmaj9 chord (F3, C4, E4, G4, A4)
        glide = 1.0 - 0.018 * np.exp(-t * 4.5)
        phase_base = np.cumsum(glide, dtype=np.float64) / float(sr)
        wave = (
            0.34 * np.sin(2.0 * math.pi * 174.61 * phase_base)
            + 0.28 * np.sin(2.0 * math.pi * 261.63 * phase_base)
            + 0.22 * np.sin(2.0 * math.pi * 329.63 * phase_base)
            + 0.14 * np.sin(2.0 * math.pi * 392.00 * phase_base)
            + 0.10 * np.sin(2.0 * math.pi * 440.00 * phase_base)
        ).astype(np.float32)
        swell = 0.16 * env * wave
        pcm = (np.clip(swell, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self.play_pcm16(pcm, sample_rate=sr)

    def play_thinking_earcon(self) -> None:
        """Play a subtle 95 ms harmonic confirmation pulse when a live voice turn invokes a tool."""
        if not self._running:
            return
        sr = self.playback_rate
        dur_s = 0.095
        n = max(1, int(sr * dur_s))
        half = n // 2
        env = np.maximum(0.0, np.sin(np.linspace(0.0, math.pi, n, dtype=np.float32))) ** 1.4
        f = np.where(np.arange(n) < half, 523.25, 659.25).astype(np.float32)
        phase = np.cumsum(f, dtype=np.float64) / float(sr)
        wave = (0.7 * np.sin(2.0 * math.pi * phase) + 0.3 * np.sin(4.0 * math.pi * phase)).astype(np.float32)
        tone = 0.065 * env * wave
        pcm = (np.clip(tone, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        self.play_pcm16(pcm, sample_rate=sr)

    def _invalidate_playback_locked(self, t0: float) -> None:
        self._play_epoch += 1
        while not self._play_q.empty():
            try:
                self._play_q.get_nowait()
            except queue.Empty:
                break
        self._queued_buffers = 0
        self._playing = False
        self._playback_ended_at = t0
        self._play_deadline_mono = 0.0

    def interrupt_playback(self) -> float:
        """Invalidate playback and wake its worker. Never stop the node on a Core Audio tap thread."""
        t0 = time.monotonic()
        with self._lock:
            self._invalidate_playback_locked(t0)
            if self._player is not None and self._running:
                self._pending_player_stop = t0
                self._play_q.put_nowait(None)
        return round((time.monotonic() - t0) * 1000.0, 2)

    def _apply_player_stop(self) -> None:
        with self._lock:
            requested, self._pending_player_stop = self._pending_player_stop, None
            player = self._player
        if requested is None or player is None or not self._running:
            return
        try:
            player.stop()
            self.last_interrupt_ms = round((time.monotonic() - requested) * 1000.0, 2)
            player.play()
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"AVAudioPlayerNode stop failed: {exc}"

    def _playback_loop(self) -> None:
        import AVFoundation as av  # type: ignore

        while not self._stop_ev.is_set():
            try:
                item = self._play_q.get(timeout=0.08)
            except queue.Empty:
                continue
            self._apply_player_stop()
            if item is None:
                continue
            epoch, chunk = item
            if chunk.size == 0:
                continue
            with self._lock:
                player = self._player
                fmt = self._play_fmt
            if player is None or fmt is None or not self._running:
                continue
            # Schedule in ~120 ms slices so barge-in stop is crisp even on multi-second replies
            slice_len = max(960, int(self.playback_rate * 0.12))
            for start in range(0, chunk.size, slice_len):
                with self._lock:
                    if epoch != self._play_epoch or self._stop_ev.is_set():
                        break
                piece = chunk[start : start + slice_len]
                n = int(piece.size)
                pcm_buf = av.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(fmt, n)
                if pcm_buf is None:
                    continue
                pcm_buf.setFrameLength_(n)
                floats = pcm_buf.floatChannelData()
                floats[0][0:n] = piece.tolist()
                with self._lock:
                    if epoch != self._play_epoch:
                        break
                    self._queued_buffers += 1
                    self._playing = True

                _done = self._playback_completion(epoch, pcm_buf)
                with self._lock:
                    self._pending_cbs.append(_done)
                try:
                    player.scheduleBuffer_completionCallbackType_completionHandler_(
                        pcm_buf,
                        av.AVAudioPlayerNodeCompletionDataRendered,
                        _done,
                    )
                except Exception:  # noqa: BLE001
                    # A restart can invalidate this buffer while the native call runs.
                    _done(None)

    def _playback_completion(self, expected_epoch: int, pcm_buf: Any) -> Any:
        # Each pending buffer needs its own callback binding and strong buffer reference.
        def _done(_cb_type: Any, _buf: Any = pcm_buf) -> None:
            with self._lock:
                try:
                    self._pending_cbs.remove(_done)
                except ValueError:
                    return
                if expected_epoch == self._play_epoch:
                    self._queued_buffers = max(0, self._queued_buffers - 1)
                    if self._queued_buffers == 0 and self._play_q.empty():
                        self._playing = False
                        self._playback_ended_at = time.monotonic()

        return _done

    def _on_input_buffer(self, buffer: Any) -> None:
        self._last_input_cb_at = time.monotonic()
        self._input_callbacks += 1
        n_frames = int(buffer.frameLength())
        if n_frames <= 0:
            return
        floats = buffer.floatChannelData()
        if floats is None:
            return
        if self._hw_channels == 1 or self._vp_active:
            # VoiceProcessingIO outputs echo-cancelled mono speech on channel 0 (aux/ref on extra channels)
            mono = np.array(floats[0][0:n_frames], dtype=np.float32)
        else:
            acc = np.zeros(n_frames, dtype=np.float32)
            for ch in range(self._hw_channels):
                acc += np.array(floats[ch][0:n_frames], dtype=np.float32)
            mono = acc / float(self._hw_channels)
        resampled = _resample_linear(mono, self._hw_rate, float(self.sample_rate))
        combined = np.concatenate([self._carry, resampled]) if self._carry.size else resampled
        bs = self.block_samples
        offset = 0
        while combined.size - offset >= bs:
            block = combined[offset : offset + bs]
            self.process_mic_block(block)
            offset += bs
        self._carry = combined[offset:].copy()

    def process_mic_block(self, block: np.ndarray, *, now: float | None = None) -> None:
        """Process one 16 kHz mono float32 block (also callable directly in unit tests)."""
        ts = time.monotonic() if now is None else float(now)
        if not self.mode_gate.accepts_capture():
            return
        health = self.surprise_gate.inspect_audio(block)
        if health.state == VETO:
            self.mic_vetoes += 1
            return

        rms = float(np.sqrt(np.mean(block * block)))
        self.last_rms = round(rms, 5)
        speech_classified = self._speech_vad.is_speech(block)
        speaking_now = self.is_playing
        # CRITICAL ANTI-SELF-LOOP GUARD: When live hardware Apple VoiceProcessingIO AEC is NOT active
        # (e.g. split audio routing playing TTS out of Mac Studio Speakers into an open desk mic),
        # suppress mic capture during playback + a 750 ms room-reverb cooldown so Jaeger NEVER hears
        # its own speakers, self-barges, transcribes its own TTS, and messages itself in a loop.
        no_aec_live = (self._running or self._split_audio_routing) and not self._vp_active
        if no_aec_live:
            in_reverb_tail = self._playback_ended_at > 0.0 and (ts - self._playback_ended_at) < self.no_aec_cooldown_s
            if speaking_now or in_reverb_tail:
                self._barge_loud_ms = 0.0
                self._pre_roll.clear()
                if self._in_speech:
                    self._speech_chunks = []
                    self._in_speech = False
                    self._speech_ms = 0.0
                    self._silence_ms = 0.0
                    self._set_vad_state("listening")
                return

        in_start_grace = speaking_now and (ts - self._tts_started_at) < self.tts_start_grace_s
        base_thresh = max(self.vad_threshold, self._noise_floor * 3.0)
        barge_thresh = max(self.vad_threshold * 3.2, self._noise_floor * 4.2)
        thresh = barge_thresh if speaking_now else base_thresh

        if not self._in_speech:
            self._pre_roll.append(block.copy())
            if not speaking_now and rms < base_thresh:
                self._noise_floor = 0.96 * self._noise_floor + 0.04 * max(0.0008, rms)
            if rms >= thresh:
                # Reject steady non-speech room/fan/TV rumble when the local speech classifier says non-speech
                if not speaking_now and not speech_classified and rms < (thresh * 3.0):
                    self.vad_non_speech_drops += 1
                    self._barge_loud_ms = 0.0
                    return
                if speaking_now:
                    if in_start_grace:
                        return
                    self._barge_loud_ms += self.block_ms
                    if self._barge_loud_ms < self.barge_in_ms:
                        return
                    # Sustained voice over playback -> immediate full-duplex barge-in!
                    self._barge_loud_ms = 0.0
                    self.barge_in_count += 1
                    self.interrupt_playback()
                    if self._on_barge_in is not None:
                        try:
                            self._on_barge_in()
                        except Exception:  # noqa: BLE001
                            logger.debug("Suppressed exception", exc_info=True)
                self._in_speech = True
                self._endpoint_revision += 1
                self._endpoint_sent = False
                self._speech_ms = self.block_ms
                self._silence_ms = 0.0
                self._effective_hangover_ms = float(self.silence_hangover_ms)
                self._last_partial_at = ts
                self._speech_chunks = list(self._pre_roll)
                self._speech_chunks.append(block.copy())
                self._set_vad_state("hearing")
            else:
                self._barge_loud_ms = 0.0
            return

        # Currently inside an active user utterance
        self._speech_chunks.append(block.copy())
        self._speech_ms += self.block_ms
        if rms >= base_thresh * 0.8:
            if self._silence_ms:
                self._endpoint_revision += 1
                self._endpoint_sent = False
            self._silence_ms = 0.0
            if self._on_partial is not None and (ts - self._last_partial_at) >= self.partial_interval_s:
                self._last_partial_at = ts
                self._emit_pcm(self._on_partial, self._speech_chunks)
        else:
            self._silence_ms += self.block_ms
            probe = self._on_endpoint_probe
            if probe is not None and self._silence_ms >= self.endpoint_probe_ms and not self._endpoint_sent:
                self._endpoint_sent = True
                revision, silence = self._endpoint_revision, self._silence_ms
                blocks = max(1, math.ceil(8000 / self.block_ms))
                self._emit_pcm(lambda pcm, fn=probe, rev=revision, sil=silence: fn(pcm, rev, sil),
                               self._speech_chunks[-blocks:])

        endpoint_done = self._silence_ms >= self.endpoint_probe_ms and self._endpoint_result == (self._endpoint_revision, True)
        if endpoint_done or self._silence_ms >= self._effective_hangover_ms or self._speech_ms >= self.max_speech_ms:
            chunks = self._speech_chunks
            dur_ms = self._speech_ms
            self._speech_chunks = []
            self._in_speech = False
            self._speech_ms = 0.0
            self._silence_ms = 0.0
            self._effective_hangover_ms = float(self.silence_hangover_ms)
            self._set_vad_state("listening")
            if dur_ms >= self.min_speech_ms and self._on_utterance is not None:
                self.utterances_emitted += 1
                self._emit_pcm(self._on_utterance, chunks)

    def extend_silence_hangover(self, target_ms: int = 1350) -> None:
        """Temporarily extend silence hangover for the active utterance (semantic_vad pause grace)."""
        if self._in_speech:
            self._effective_hangover_ms = max(self._effective_hangover_ms, float(target_ms))

    def report_endpoint(self, revision: int, complete: bool) -> None:
        """Publish a worker decision; only the audio callback mutates the utterance."""
        self._endpoint_result = (revision, complete)

    @staticmethod
    def _emit_pcm(cb: Callable[[bytes], None], chunks: list[np.ndarray]) -> None:
        if not chunks:
            return
        merged = np.concatenate(chunks)
        pcm16 = (np.clip(merged, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        try:
            cb(pcm16)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def _set_vad_state(self, state: str) -> None:
        if state != self._vad_state:
            self._vad_state = state
            if self._on_vad_state is not None:
                try:
                    self._on_vad_state(state)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)

    def status(self) -> dict[str, Any]:
        return {
            "available": avaudio_available(),
            "running": self._running,
            "voice_processing_aec": self._vp_active,
            "split_audio_routing": self._split_audio_routing,
            "output_device_name": self._output_device_name,
            "other_audio_ducking": self._other_audio_ducking,
            "selected_device_ids": dict(self._selected_device_ids),
            "device_route_modes": dict(self._device_route_modes),
            "aec_error": self._aec_error,
            "duplex_mode": self.mode_gate.mode,
            "vad_state": self._vad_state,
            "playing": self.is_playing,
            "hw_sample_rate": self._hw_rate,
            "hw_channels": self._hw_channels,
            "barge_in_count": self.barge_in_count,
            "utterances_emitted": self.utterances_emitted,
            "mic_vetoes": self.mic_vetoes,
            "vad_backend": self._speech_vad.backend,
            "vad_non_speech_drops": self.vad_non_speech_drops,
            "last_rms": self.last_rms,
            "noise_floor": round(self._noise_floor, 5),
            "vad_threshold": round(max(self.vad_threshold, self._noise_floor * 3.0), 5),
            "last_interrupt_ms": self.last_interrupt_ms,
            "mic_health": self.surprise_gate.last_mic.reason,
            "last_error": self.last_error,
            "watchdog_restarts": self.watchdog_restarts,
            "stuck_playback_recoveries": self.stuck_playback_recoveries,
            "input_callbacks": self._input_callbacks,
            "last_input_age_s": round(max(0.0, time.monotonic() - self._last_input_cb_at), 2) if self._last_input_cb_at > 0 else None,
        }


__all__ = [
    "DuplexModeGate",
    "EchoCheckResult",
    "NativeFullDuplexAudio",
    "OwnVoiceGuard",
    "SpeechActivityClassifier",
    "avaudio_available",
    "find_internal_speaker_device",
    "list_coreaudio_devices",
    "set_default_coreaudio_output",
]
