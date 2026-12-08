"""Real-time NumPy sensory integrity & wake-on-change gates for jaeger-droid.

Ported cleanly into standalone ``jaeger-droid`` (zero ``jaeger_os`` / ``jaeger_ai`` imports).
Every check runs in `< 0.25 ms` CPU with zero GPU contention:
  1. ``CrossSensorSurpriseGate`` — detects occluded/black/whiteout camera frames and
     clipped/DC-stuck/broadband-static microphone audio.
  2. ``WakeOnChangeGate`` — skips redundant GPU vision encoding on static camera frames,
     waking on genuine scene change, forced queries, or heartbeat.
  3. ``ElapsedTimePresenceTracker`` — ``dt``-aware leaky presence & gaze capacitor.
  4. ``EpistemicTurnRouter`` — trinary (``+1 / 0 / -1``) veto/abstain/act turn arbitration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
import time
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover — optional on headless / Portable Core installs
    np = None  # type: ignore[assignment]

ACT_LOCAL = 1
ABSTAIN_OR_ESCALATE = 0
VETO = -1


@dataclass(frozen=True)
class SenseHealth:
    modality: str          # "mic" | "camera"
    state: int             # +1 healthy | 0 degraded | -1 broken/veto
    trust: float           # [0.0, 1.0]
    surprise: float        # >= 0.0
    reason: str
    metrics: dict[str, float] = field(default_factory=dict)


class CrossSensorSurpriseGate:
    """Streaming sensor-integrity monitor for microphone PCM and camera RGB frames."""

    def __init__(
        self,
        *,
        clip_frac_veto: float = 0.08,
        clip_frac_warn: float = 0.02,
        dc_offset_veto: float = 0.35,
        dark_luma_veto: float = 10.0,
        bright_luma_veto: float = 248.0,
        low_std_veto: float = 4.5,
    ) -> None:
        self.clip_frac_veto = float(clip_frac_veto)
        self.clip_frac_warn = float(clip_frac_warn)
        self.dc_offset_veto = float(dc_offset_veto)
        self.dark_luma_veto = float(dark_luma_veto)
        self.bright_luma_veto = float(bright_luma_veto)
        self.low_std_veto = float(low_std_veto)
        self.last_mic: SenseHealth = SenseHealth("mic", ACT_LOCAL, 1.0, 0.0, "init")
        self.last_camera: SenseHealth = SenseHealth("camera", ACT_LOCAL, 1.0, 0.0, "init")
        self._mic_noise_ema: float = 0.005
        self._cam_std_ema: float = 32.0

    def inspect_audio(self, pcm: np.ndarray) -> SenseHealth:
        """Inspect mono float32 audio chunk in < 0.1 ms CPU."""
        arr = np.asarray(pcm, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            res = SenseHealth("mic", VETO, 0.0, 1.0, "empty")
            self.last_mic = res
            return res
        if not np.all(np.isfinite(arr)):
            res = SenseHealth("mic", VETO, 0.0, 1.0, "nan_or_inf")
            self.last_mic = res
            return res

        rms = float(np.sqrt(np.mean(arr * arr)))
        dc = float(abs(np.mean(arr)))
        clip_frac = float(np.mean(np.abs(arr) >= 0.985))
        centered = arr - float(np.mean(arr))
        var = float(np.mean(centered * centered))
        if arr.size > 2 and var > 1e-8:
            zcr = float(np.mean((centered[1:] * centered[:-1]) < 0.0))
            ac1 = float(np.mean(centered[1:] * centered[:-1]) / var)
        else:
            zcr = 0.0
            ac1 = 1.0

        metrics = {
            "rms": round(rms, 5),
            "dc": round(dc, 4),
            "clip_frac": round(clip_frac, 4),
            "zcr": round(zcr, 4),
            "ac1": round(ac1, 4),
        }

        if dc >= self.dc_offset_veto:
            res = SenseHealth("mic", VETO, 0.05, min(1.0, dc), "dc_stuck", metrics)
        elif clip_frac >= self.clip_frac_veto:
            res = SenseHealth("mic", VETO, 0.10, min(1.0, clip_frac * 5.0), "clipped", metrics)
        elif rms > 0.08 and zcr > 0.42 and abs(ac1) < 0.12:
            res = SenseHealth("mic", VETO, 0.08, 0.95, "broadband_static", metrics)
        elif clip_frac >= self.clip_frac_warn or (rms > 0.05 and zcr > 0.34 and ac1 < 0.25):
            res = SenseHealth("mic", ABSTAIN_OR_ESCALATE, 0.55, 0.45, "degraded_noisy", metrics)
        else:
            if rms < 0.03:
                self._mic_noise_ema = 0.95 * self._mic_noise_ema + 0.05 * rms
            res = SenseHealth("mic", ACT_LOCAL, 1.0, 0.0, "ok", metrics)

        self.last_mic = res
        return res

    def inspect_frame(self, frame_rgb: np.ndarray) -> SenseHealth:
        """Inspect an RGB/grayscale camera frame in < 0.25 ms CPU."""
        arr = np.asarray(frame_rgb)
        if arr.size == 0 or arr.ndim < 2:
            res = SenseHealth("camera", VETO, 0.0, 1.0, "empty")
            self.last_camera = res
            return res
        if not np.all(np.isfinite(arr)):
            res = SenseHealth("camera", VETO, 0.0, 1.0, "nan_or_inf")
            self.last_camera = res
            return res

        step_y = max(1, arr.shape[0] // 48)
        step_x = max(1, arr.shape[1] // 48)
        sub = arr[::step_y, ::step_x].astype(np.float32)
        if float(sub.max()) <= 1.05:
            sub = sub * 255.0
        gray = sub.mean(axis=-1) if sub.ndim == 3 else sub

        mean_luma = float(np.mean(gray))
        std_luma = float(np.std(gray))
        if gray.shape[0] >= 4 and gray.shape[1] >= 4 and std_luma > 1e-3:
            g0 = gray[:, :-1] - mean_luma
            g1 = gray[:, 1:] - mean_luma
            spatial_corr = float(np.mean(g0 * g1) / (std_luma * std_luma + 1e-6))
        else:
            spatial_corr = 1.0

        metrics = {
            "mean_luma": round(mean_luma, 2),
            "std_luma": round(std_luma, 2),
            "spatial_corr": round(spatial_corr, 4),
        }

        if mean_luma <= self.dark_luma_veto or std_luma <= self.low_std_veto:
            reason = "black_or_occluded" if mean_luma <= self.dark_luma_veto else "flat_occluded"
            res = SenseHealth("camera", VETO, 0.05, 0.95, reason, metrics)
        elif mean_luma >= self.bright_luma_veto:
            res = SenseHealth("camera", VETO, 0.08, 0.92, "saturated_whiteout", metrics)
        elif std_luma > 35.0 and spatial_corr < 0.12:
            res = SenseHealth("camera", VETO, 0.08, 0.95, "sensor_static", metrics)
        elif mean_luma < 26.0 or std_luma < 12.0:
            res = SenseHealth("camera", ABSTAIN_OR_ESCALATE, 0.55, 0.45, "dim_or_low_contrast", metrics)
        else:
            self._cam_std_ema = 0.95 * self._cam_std_ema + 0.05 * std_luma
            res = SenseHealth("camera", ACT_LOCAL, 1.0, 0.0, "ok", metrics)

        self.last_camera = res
        return res


@dataclass(frozen=True)
class WakeDecision:
    wake: bool
    reason: str
    delta: float
    health: SenseHealth


class WakeOnChangeGate:
    """Skips redundant GPU vision encoding on static camera frames."""

    def __init__(
        self,
        *,
        change_threshold: float = 0.075,
        min_wake_interval_s: float = 0.25,
        heartbeat_s: float | None = 15.0,
        surprise_gate: CrossSensorSurpriseGate | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.change_threshold = float(change_threshold)
        self.min_wake_interval_s = float(min_wake_interval_s)
        self.heartbeat_s = heartbeat_s
        self.surprise_gate = surprise_gate or CrossSensorSurpriseGate()
        self._clock = clock
        self._last_thumb: np.ndarray | None = None
        self._last_wake_t: float = -1e9
        self.total_frames = 0
        self.woken_frames = 0
        self.skipped_frames = 0
        self.vetoed_frames = 0

    @staticmethod
    def _thumbnail(frame_rgb: np.ndarray) -> np.ndarray:
        arr = np.asarray(frame_rgb)
        sy = max(1, arr.shape[0] // 24)
        sx = max(1, arr.shape[1] // 24)
        sub = arr[::sy, ::sx].astype(np.float32)
        if float(sub.max()) > 1.05:
            sub = sub / 255.0
        gray = sub.mean(axis=-1) if sub.ndim == 3 else sub
        h, w = gray.shape
        out = np.zeros((24, 24), dtype=np.float32)
        mh, mw = min(24, h), min(24, w)
        out[:mh, :mw] = gray[:mh, :mw]
        return out

    def evaluate(self, frame_rgb: np.ndarray, *, force: bool = False, now: float | None = None) -> WakeDecision:
        self.total_frames += 1
        t = self._clock() if now is None else float(now)
        health = self.surprise_gate.inspect_frame(frame_rgb)
        if health.state == VETO:
            self.vetoed_frames += 1
            return WakeDecision(False, f"veto:{health.reason}", 0.0, health)

        thumb = self._thumbnail(frame_rgb)
        if self._last_thumb is None:
            self._last_thumb = thumb
            self._last_wake_t = t
            self.woken_frames += 1
            return WakeDecision(True, "first_frame", 1.0, health)

        delta = float(np.mean(np.abs(thumb - self._last_thumb)))
        dt = max(0.0, t - self._last_wake_t)

        if force:
            self._last_thumb = thumb
            self._last_wake_t = t
            self.woken_frames += 1
            return WakeDecision(True, "forced_query", round(delta, 4), health)

        if delta >= self.change_threshold and dt >= self.min_wake_interval_s:
            self._last_thumb = thumb
            self._last_wake_t = t
            self.woken_frames += 1
            return WakeDecision(True, "scene_change", round(delta, 4), health)

        if self.heartbeat_s is not None and dt >= self.heartbeat_s:
            self._last_thumb = thumb
            self._last_wake_t = t
            self.woken_frames += 1
            return WakeDecision(True, "heartbeat", round(delta, 4), health)

        self.skipped_frames += 1
        return WakeDecision(False, "sleep_static", round(delta, 4), health)

    @property
    def sleep_ratio(self) -> float:
        if self.total_frames == 0:
            return 0.0
        return float(self.skipped_frames + self.vetoed_frames) / float(self.total_frames)

    def reset(self) -> None:
        self._last_thumb = None
        self._last_wake_t = -1e9


@dataclass
class _PresenceState:
    level: float = 0.0
    last_t: float = 0.0
    gaze_x: float = 0.0
    gaze_y: float = 0.0
    last_modality: str = ""


class ElapsedTimePresenceTracker:
    """dt-aware leaky presence capacitor (`exp(-dt / tau)`)."""

    def __init__(self, *, tau_s: float = 4.0, active_threshold: float = 0.35, clock: Callable[[], float] = time.monotonic) -> None:
        self.tau_s = max(0.1, float(tau_s))
        self.active_threshold = float(active_threshold)
        self._clock = clock
        self._states: dict[str, _PresenceState] = {}

    def _decay(self, state: _PresenceState, now: float) -> None:
        dt = max(0.0, now - state.last_t)
        if dt > 0.0:
            state.level *= math.exp(-dt / self.tau_s)
            state.last_t = now

    def observe(
        self,
        person: str,
        *,
        confidence: float = 1.0,
        modality: str = "voice",
        gaze: tuple[float, float] | None = None,
        now: float | None = None,
    ) -> float:
        t = self._clock() if now is None else float(now)
        name = " ".join(str(person).split()).strip()
        if not name or name.lower() in ("unknown", "self"):
            return 0.0
        st = self._states.get(name)
        if st is None:
            st = _PresenceState(level=0.0, last_t=t)
            self._states[name] = st
        else:
            self._decay(st, t)
        charge = max(0.0, min(1.0, float(confidence)))
        st.level = max(0.0, min(1.0, float(st.level + (1.0 - st.level) * charge * 0.75)))
        st.last_modality = modality
        if gaze is not None:
            st.gaze_x = 0.6 * st.gaze_x + 0.4 * max(-1.0, min(1.0, float(gaze[0])))
            st.gaze_y = 0.6 * st.gaze_y + 0.4 * max(-1.0, min(1.0, float(gaze[1])))
        return round(st.level, 4)

    def active_people(self, now: float | None = None) -> list[dict[str, Any]]:
        t = self._clock() if now is None else float(now)
        active: list[dict[str, Any]] = []
        for name, st in list(self._states.items()):
            self._decay(st, t)
            if st.level >= self.active_threshold:
                active.append({
                    "name": name,
                    "presence": round(st.level, 4),
                    "modality": st.last_modality,
                    "gaze": (round(st.gaze_x, 3), round(st.gaze_y, 3)),
                })
        active.sort(key=lambda r: r["presence"], reverse=True)
        return active


_HEAVY_CLOUD_RE = re.compile(
    r"\b(?:refactor|architect|architecture|debug\s+this\s+repo|multi[- ]file|"
    r"prove\s+mathematically|formal\s+proof|deep\s+analysis|comprehensive\s+audit|"
    r"security\s+audit|compare\s+all\s+implementations)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EpistemicRoute:
    decision: int
    action: str
    reason: str
    confidence: float


class EpistemicTurnRouter:
    """Hard trinary (+1 / 0 / -1) arbitration for turn-taking and broken senses."""

    def route(
        self,
        *,
        text: str = "",
        is_own_voice: bool = False,
        safety_blocked: bool = False,
        mic_health: SenseHealth | None = None,
        cam_health: SenseHealth | None = None,
        has_image: bool = False,
        has_cloud_escalator: bool = False,
    ) -> EpistemicRoute:
        if safety_blocked:
            return EpistemicRoute(VETO, "veto_safety", "deterministic_safety_gate", 1.0)
        if is_own_voice:
            return EpistemicRoute(VETO, "veto_echo", "own_voice_echo_rejected", 1.0)
        if mic_health is not None and mic_health.state == VETO and not text.strip():
            return EpistemicRoute(VETO, "veto_sensor", f"mic_{mic_health.reason}", 0.95)
        if has_image and cam_health is not None and cam_health.state == VETO and not text.strip():
            return EpistemicRoute(VETO, "veto_sensor", f"camera_{cam_health.reason}", 0.95)
        cleaned = " ".join(str(text or "").split()).strip()
        if has_cloud_escalator and cleaned and (len(cleaned) >= 420 or _HEAVY_CLOUD_RE.search(cleaned)):
            return EpistemicRoute(ABSTAIN_OR_ESCALATE, "escalate_cloud", "heavy_reasoning_or_code", 0.85)
        if mic_health is not None and mic_health.state == ABSTAIN_OR_ESCALATE and len(cleaned) < 4:
            return EpistemicRoute(ABSTAIN_OR_ESCALATE, "clarify", f"degraded_mic_{mic_health.reason}", 0.6)
        return EpistemicRoute(ACT_LOCAL, "local_reply", "healthy_local_turn", 0.95)


__all__ = [
    "ABSTAIN_OR_ESCALATE",
    "ACT_LOCAL",
    "CrossSensorSurpriseGate",
    "ElapsedTimePresenceTracker",
    "EpistemicRoute",
    "EpistemicTurnRouter",
    "SenseHealth",
    "VETO",
    "WakeDecision",
    "WakeOnChangeGate",
]
