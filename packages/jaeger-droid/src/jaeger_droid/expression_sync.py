"""Synchronized speech, gaze, DoA, and layered motion expression engine for Droid OS embodiments.

Architecture informed by open-source embodied AI patterns (Reachy Mini's layered
``MovementManager`` primary/secondary motion composition & Direction-of-Arrival audio
tracking, plus Pipecat-style immediate interruption propagation), adapted cleanly into
JaegerAI's fail-closed ``SafetySupervisorPort`` architecture:

- **Primary Move Queue**: deliberate choreography (affect gestures, micro-nods, explicit
  pose targets) interpolated with smooth minimum-jerk easing ``10t^3 - 15t^4 + 6t^5``.
- **Secondary Layers**: concurrent additive offsets blended on top of primary poses:
  1. ``BreathingLayer``: subtle organic idle oscillation when awake and idle.
  2. ``SpeechWobbleLayer``: RMS-amplitude speech-reactive head micro-sway while speaking.
  3. ``GazeOffsetLayer``: visual face-tracking or audio Direction-of-Arrival (DoA) attention.
- **Anti-Jitter Deadband**: suppresses sub-threshold servo micro-chatter during slow motion.
- **Fail-Closed Interruption**: barge-in cancels queued speech/motion & snaps jaw/pose
  neutral; E-Stop immediately purges all pending keyframes with ZERO actuator dispatch.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ActuatorCommand, ActuatorReceipt, SafetySupervisorPort


def minimum_jerk(u: float) -> float:
    """Smooth C2 minimum-jerk interpolation curve mapping [0, 1] -> [0, 1]."""
    t = max(0.0, min(1.0, float(u)))
    t3 = t * t * t
    return t3 * (10.0 + t * (-15.0 + 6.0 * t))


@dataclass(frozen=True)
class ExpressionKeyframe:
    """Single bounded expression pose target at an offset from speech/turn start."""

    offset_s: float
    capability: str
    params: Mapping[str, float] = field(default_factory=dict)
    reason: str = ""
    generation: int = 0


@dataclass(frozen=True)
class DoAReading:
    """Audio Direction-of-Arrival (DoA) sample from a microphone array or simulator."""

    azimuth_deg: float  # -180..+180 (0 = straight ahead, + = left, - = right in REP-103)
    speech_detected: bool
    confidence: float = 1.0
    source: str = "mic_array"
    ts_mono: float = field(default_factory=time.monotonic)
    ts_wall: float = field(default_factory=time.time)

    def to_dict(self, *, now_mono: float | None = None, ttl_s: float = 3.0) -> dict[str, Any]:
        now = time.monotonic() if now_mono is None else float(now_mono)
        age = max(0.0, now - self.ts_mono)
        return {
            "azimuth_deg": round(self.azimuth_deg, 2),
            "speech_detected": self.speech_detected,
            "confidence": round(self.confidence, 3),
            "source": self.source,
            "age_s": round(age, 3),
            "stale": age > ttl_s,
            "ts_wall": self.ts_wall,
        }


class SoundDoATracker:
    """Smoothed audio Direction-of-Arrival (DoA) tracker mapping speaker angle to gaze targets."""

    def __init__(
        self,
        *,
        max_pan_deg: float = 45.0,
        smoothing_alpha: float = 0.35,
        min_confidence: float = 0.35,
        ttl_s: float = 3.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._max_pan_deg = float(max_pan_deg)
        self._alpha = max(0.05, min(1.0, float(smoothing_alpha)))
        self._min_conf = float(min_confidence)
        self._ttl_s = max(0.2, float(ttl_s))
        self._clock = clock or time.monotonic
        self._latest: DoAReading | None = None
        self._smoothed_deg: float = 0.0
        self._updates = 0

    def update(
        self,
        azimuth_deg: float,
        *,
        speech_detected: bool = True,
        confidence: float = 1.0,
        source: str = "mic_array",
    ) -> dict[str, Any]:
        now_m = self._clock()
        clamped_az = max(-180.0, min(180.0, float(azimuth_deg)))
        conf = max(0.0, min(1.0, float(confidence)))
        reading = DoAReading(
            azimuth_deg=clamped_az,
            speech_detected=bool(speech_detected),
            confidence=conf,
            source=str(source or "mic_array"),
            ts_mono=now_m,
            ts_wall=time.time(),
        )
        with self._lock:
            self._latest = reading
            self._updates += 1
            if reading.speech_detected and conf >= self._min_conf:
                target = max(-self._max_pan_deg, min(self._max_pan_deg, clamped_az))
                if self._updates == 1:
                    self._smoothed_deg = target
                else:
                    self._smoothed_deg = (1.0 - self._alpha) * self._smoothed_deg + self._alpha * target
            return self.status()

    def active_gaze_pan_deg(self) -> float | None:
        now_m = self._clock()
        with self._lock:
            if self._latest is None:
                return None
            if (now_m - self._latest.ts_mono) > self._ttl_s:
                return None
            if not self._latest.speech_detected or self._latest.confidence < self._min_conf:
                return None
            return round(self._smoothed_deg, 2)

    def status(self) -> dict[str, Any]:
        now_m = self._clock()
        with self._lock:
            active_pan = self.active_gaze_pan_deg()
            return {
                "available": self._latest is not None,
                "updates": self._updates,
                "smoothed_pan_deg": round(self._smoothed_deg, 2),
                "active_gaze_pan_deg": active_pan,
                "latest": self._latest.to_dict(now_mono=now_m, ttl_s=self._ttl_s) if self._latest else None,
            }


@dataclass
class PrimaryMove:
    """Smoothly interpolated primary target pose transition."""

    start_pose: dict[str, float]
    target_pose: dict[str, float]
    duration_s: float
    started_at: float
    reason: str = "primary_move"


class LayeredMotionBlender:
    """Reachy-style layered motion composer: Primary Move Queue + Breathing + Speech Wobble + Gaze.

    Evaluates a bounded target pose at any tick (e.g. 50–100 Hz), applies an anti-jitter
    deadband, and dispatches through ``SafetySupervisorPort`` only when motion is armed and
    pose delta exceeds deadband.
    """

    def __init__(
        self,
        *,
        supervisor: SafetySupervisorPort,
        device_id: str = "sim_bust_0",
        max_pan_deg: float = 45.0,
        max_tilt_deg: float = 20.0,
        max_roll_deg: float = 15.0,
        deadband_deg: float = 0.25,
        breathing_enabled: bool = True,
        breathing_hz: float = 0.22,
        breathing_tilt_amp_deg: float = 1.6,
        breathing_roll_amp_deg: float = 1.0,
        wobble_gain_deg: float = 5.5,
        command_ttl_s: float = 0.5,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._supervisor = supervisor
        self._device_id = device_id
        self._max_pan = float(max_pan_deg)
        self._max_tilt = float(max_tilt_deg)
        self._max_roll = float(max_roll_deg)
        self._deadband = max(0.0, float(deadband_deg))
        self._breathing_enabled = bool(breathing_enabled)
        self._breathing_hz = float(breathing_hz)
        self._breathing_tilt_amp = float(breathing_tilt_amp_deg)
        self._breathing_roll_amp = float(breathing_roll_amp_deg)
        self._wobble_gain = float(wobble_gain_deg)
        self._command_ttl_s = max(0.1, float(command_ttl_s))
        self._clock = clock or time.monotonic

        self._base_pose: dict[str, float] = {
            "head_pan": 0.0,
            "head_tilt": 0.0,
            "head_roll": 0.0,
            "jaw": 0.0,
        }
        self._last_dispatched: dict[str, float] | None = None
        self._primary_queue: list[tuple[dict[str, float], float, str]] = []
        self._active_primary: PrimaryMove | None = None
        self._speech_rms: float = 0.0
        self._gaze_offset: dict[str, float] = {"head_pan": 0.0, "head_tilt": 0.0}
        self._ticks = 0
        self._dispatched_ticks = 0
        self._suppressed_deadband = 0
        self._t0 = self._clock()

    def queue_primary_move(
        self,
        target_pose: Mapping[str, float],
        *,
        duration_s: float = 0.35,
        reason: str = "primary_move",
        replace_queue: bool = False,
    ) -> None:
        with self._lock:
            if replace_queue:
                self._primary_queue.clear()
                self._active_primary = None
            self._primary_queue.append(({k: float(v) for k, v in target_pose.items()}, max(0.01, float(duration_s)), reason))

    def set_speech_rms(self, rms: float) -> None:
        """Feed live TTS audio RMS (0..1) into the secondary speech-reactive head wobbler."""
        with self._lock:
            self._speech_rms = max(0.0, min(1.0, float(rms)))

    def set_gaze_offset(self, *, pan_deg: float = 0.0, tilt_deg: float = 0.0) -> None:
        """Feed secondary visual face-tracking or audio DoA gaze offset."""
        with self._lock:
            self._gaze_offset["head_pan"] = max(-self._max_pan, min(self._max_pan, float(pan_deg)))
            self._gaze_offset["head_tilt"] = max(-self._max_tilt, min(self._max_tilt, float(tilt_deg)))

    def set_breathing_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._breathing_enabled = bool(enabled)

    def clear_motion(self, *, snap_neutral: bool = False) -> None:
        """Cancel queued primary moves and zero speech wobble (used on barge-in / E-Stop)."""
        with self._lock:
            self._primary_queue.clear()
            self._active_primary = None
            self._speech_rms = 0.0
            if snap_neutral:
                self._base_pose = {"head_pan": 0.0, "head_tilt": 0.0, "head_roll": 0.0, "jaw": 0.0}
                self._gaze_offset = {"head_pan": 0.0, "head_tilt": 0.0}

    def compose_pose(self, *, now_mono: float | None = None) -> dict[str, float]:
        """Compose primary interpolated pose + breathing + speech wobble + gaze offset."""
        now = self._clock() if now_mono is None else float(now_mono)
        with self._lock:
            # 1. Advance primary move queue with minimum-jerk easing
            if self._active_primary is None and self._primary_queue:
                target, dur, reason = self._primary_queue.pop(0)
                self._active_primary = PrimaryMove(
                    start_pose=dict(self._base_pose),
                    target_pose={**self._base_pose, **target},
                    duration_s=dur,
                    started_at=now,
                    reason=reason,
                )
            if self._active_primary is not None:
                pm = self._active_primary
                frac = (now - pm.started_at) / pm.duration_s
                w = minimum_jerk(frac)
                for axis, tgt in pm.target_pose.items():
                    start_v = pm.start_pose.get(axis, 0.0)
                    self._base_pose[axis] = start_v + (tgt - start_v) * w
                if frac >= 1.0:
                    self._base_pose.update(pm.target_pose)
                    self._active_primary = None

            elapsed = max(0.0, now - self._t0)
            # 2. Secondary breathing micro-motion
            breath_tilt = 0.0
            breath_roll = 0.0
            if self._breathing_enabled:
                phase = 2.0 * math.pi * self._breathing_hz * elapsed
                breath_tilt = self._breathing_tilt_amp * math.sin(phase)
                breath_roll = self._breathing_roll_amp * math.sin(phase * 0.5 + 0.7)

            # 3. Secondary speech-reactive head wobbler
            wobble_pan = 0.0
            wobble_tilt = 0.0
            wobble_roll = 0.0
            if self._speech_rms > 0.02:
                amp = self._speech_rms * self._wobble_gain
                wobble_pan = amp * 0.55 * math.sin(2.0 * math.pi * 1.45 * elapsed)
                wobble_tilt = amp * 0.75 * math.sin(2.0 * math.pi * 2.15 * elapsed + 0.4)
                wobble_roll = amp * 0.65 * math.cos(2.0 * math.pi * 1.15 * elapsed)

            # 4. Blend + clamp to mechanical bounds
            composed = {
                "head_pan": round(
                    max(-self._max_pan, min(self._max_pan, self._base_pose["head_pan"] + self._gaze_offset["head_pan"] + wobble_pan)),
                    3,
                ),
                "head_tilt": round(
                    max(-self._max_tilt, min(self._max_tilt, self._base_pose["head_tilt"] + self._gaze_offset["head_tilt"] + breath_tilt + wobble_tilt)),
                    3,
                ),
                "head_roll": round(
                    max(-self._max_roll, min(self._max_roll, self._base_pose["head_roll"] + breath_roll + wobble_roll)),
                    3,
                ),
                "jaw": round(max(0.0, min(1.0, self._base_pose.get("jaw", 0.0))), 3),
            }
            return composed

    def step(self, *, now_mono: float | None = None, force: bool = False) -> ActuatorReceipt | None:
        """Compose the next layered pose and dispatch via ``SafetySupervisorPort`` if above deadband."""
        pose = self.compose_pose(now_mono=now_mono)
        with self._lock:
            self._ticks += 1
            if not force and self._last_dispatched is not None:
                max_delta = max(abs(pose[k] - self._last_dispatched.get(k, 0.0)) for k in pose)
                if max_delta < self._deadband:
                    self._suppressed_deadband += 1
                    return None
        sup_state = self._supervisor.status()
        if sup_state.get("estop_engaged") or not sup_state.get("armed"):
            return None
        now_wall = time.time()
        cmd = ActuatorCommand(
            device_id=self._device_id,
            capability="set_pose",
            params=pose,
            actor="layered_motion_blender",
            boot_id=self._supervisor.boot_id,
            arm_epoch=self._supervisor.arm_epoch,
            reason="layered_motion_tick",
            issued_at=now_wall,
            expires_at=now_wall + self._command_ttl_s,
        )
        rec = self._supervisor.dispatch(cmd)
        if rec.ok:
            with self._lock:
                self._last_dispatched = dict(pose)
                self._dispatched_ticks += 1
        return rec

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "breathing_enabled": self._breathing_enabled,
                "speech_rms": round(self._speech_rms, 3),
                "gaze_offset": dict(self._gaze_offset),
                "queued_primary_moves": len(self._primary_queue),
                "active_primary_move": self._active_primary.reason if self._active_primary else None,
                "ticks": self._ticks,
                "dispatched_ticks": self._dispatched_ticks,
                "suppressed_deadband": self._suppressed_deadband,
                "last_dispatched": dict(self._last_dispatched) if self._last_dispatched else None,
            }


class ExpressionSynchronizer:
    """Plans and dispatches synchronized head, eye, LED, and jaw expressions through SafetySupervisor."""

    def __init__(
        self,
        *,
        supervisor: SafetySupervisorPort,
        device_id: str = "sim_bust_0",
        max_pan_deg: float = 35.0,
        max_tilt_deg: float = 18.0,
        max_roll_deg: float = 12.0,
        command_ttl_s: float = 1.0,
    ) -> None:
        self._lock = threading.RLock()
        self._supervisor = supervisor
        self._device_id = device_id
        self._max_pan_deg = float(max_pan_deg)
        self._max_tilt_deg = float(max_tilt_deg)
        self._max_roll_deg = float(max_roll_deg)
        self._command_ttl_s = max(0.1, float(command_ttl_s))

        self._generation = 0
        self._pending: list[ExpressionKeyframe] = []
        self._dispatched_count = 0
        self._cancelled_count = 0
        self._last_receipt: dict[str, Any] | None = None
        self.blender = LayeredMotionBlender(
            supervisor=supervisor,
            device_id=device_id,
            max_pan_deg=max_pan_deg,
            max_tilt_deg=max_tilt_deg,
            max_roll_deg=max_roll_deg,
            command_ttl_s=command_ttl_s,
        )
        self.doa = SoundDoATracker(max_pan_deg=max_pan_deg)

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def _make_command(self, capability: str, params: Mapping[str, Any], *, reason: str) -> ActuatorCommand:
        now = time.time()
        return ActuatorCommand(
            device_id=self._device_id,
            capability=capability,
            params=dict(params),
            actor="expression_sync",
            boot_id=self._supervisor.boot_id,
            arm_epoch=self._supervisor.arm_epoch,
            reason=reason,
            issued_at=now,
            expires_at=now + self._command_ttl_s,
        )

    def plan_affect(
        self,
        affect: Any,
        *,
        gaze_dx: float = 0.0,
        gaze_dy: float = 0.0,
    ) -> list[ExpressionKeyframe]:
        """Translate an ``AffectCue`` (or compatible dict) + gaze offset into bounded keyframes."""
        get = (
            (lambda k, d=None: affect.get(k, d))
            if isinstance(affect, Mapping)
            else (lambda k, d=None: getattr(affect, k, d))
        )
        head_tilt = max(-1.0, min(1.0, float(get("head_tilt", 0.0) or 0.0)))
        nod = bool(get("nod", False))
        eyebrow_flash = bool(get("eyebrow_flash", False))
        eye_lock = bool(get("eye_contact_lock", False))
        valence = max(-1.0, min(1.0, float(get("valence", 0.0) or 0.0)))
        arousal = max(0.0, min(1.0, float(get("arousal", 0.3) or 0.3)))

        pan = max(-self._max_pan_deg, min(self._max_pan_deg, float(gaze_dx) * self._max_pan_deg))
        tilt = max(-self._max_tilt_deg, min(self._max_tilt_deg, float(gaze_dy) * self._max_tilt_deg))
        roll = max(-self._max_roll_deg, min(self._max_roll_deg, head_tilt * self._max_roll_deg))
        eye_brightness = round(max(0.25, min(1.0, 0.55 + (0.25 if eye_lock else 0.0) + valence * 0.15)), 3)
        chest_brightness = round(max(0.1, min(1.0, 0.25 + arousal * 0.55)), 3)

        with self._lock:
            gen = self._generation

        keyframes = [
            ExpressionKeyframe(
                offset_s=0.0,
                capability="set_expression",
                params={
                    "head_pan": round(pan, 2),
                    "head_tilt": round(tilt + (4.0 if eyebrow_flash else 0.0), 2),
                    "head_roll": round(roll, 2),
                    "eye_left": min(1.0, eye_brightness + (0.15 if eyebrow_flash else 0.0)),
                    "eye_right": min(1.0, eye_brightness + (0.15 if eyebrow_flash else 0.0)),
                    "chest_led": chest_brightness,
                },
                reason=f"affect:{get('objective', 'express')}",
                generation=gen,
            )
        ]
        if eyebrow_flash:
            keyframes.append(
                ExpressionKeyframe(
                    offset_s=0.18,
                    capability="set_expression",
                    params={
                        "head_tilt": round(tilt, 2),
                        "eye_left": eye_brightness,
                        "eye_right": eye_brightness,
                    },
                    reason="eyebrow_flash_relax",
                    generation=gen,
                )
            )
        if nod:
            keyframes.append(
                ExpressionKeyframe(
                    offset_s=0.22,
                    capability="set_pose",
                    params={"head_tilt": round(max(-self._max_tilt_deg, tilt - 7.0), 2)},
                    reason="micro_nod_down",
                    generation=gen,
                )
            )
            keyframes.append(
                ExpressionKeyframe(
                    offset_s=0.42,
                    capability="set_pose",
                    params={"head_tilt": round(tilt, 2)},
                    reason="micro_nod_recover",
                    generation=gen,
                )
            )
        return keyframes

    def plan_lip_sync(
        self,
        *,
        lip_marks: Sequence[Sequence[Any]] = (),
        rms_envelope: Sequence[tuple[float, float]] = (),
    ) -> list[ExpressionKeyframe]:
        """Translate Kokoro ``lip_marks`` ([start, end, 'p'|'f']) and/or RMS samples into jaw keyframes."""
        with self._lock:
            gen = self._generation
        frames: list[ExpressionKeyframe] = []

        for t_s, rms in rms_envelope:
            aperture = round(max(0.0, min(1.0, float(rms) * 1.8)), 3)
            frames.append(
                ExpressionKeyframe(
                    offset_s=max(0.0, float(t_s)),
                    capability="set_pose",
                    params={"jaw": aperture},
                    reason="lip_sync_rms",
                    generation=gen,
                )
            )

        for mark in lip_marks:
            if len(mark) < 3:
                continue
            start_s, end_s, kind = float(mark[0]), float(mark[1]), str(mark[2]).lower()
            closed_jaw = 0.0 if kind == "p" else 0.12
            frames.append(
                ExpressionKeyframe(
                    offset_s=max(0.0, start_s),
                    capability="set_pose",
                    params={"jaw": closed_jaw},
                    reason=f"lip_mark_{kind}_close",
                    generation=gen,
                )
            )
            frames.append(
                ExpressionKeyframe(
                    offset_s=max(start_s + 0.02, end_s),
                    capability="set_pose",
                    params={"jaw": 0.35},
                    reason=f"lip_mark_{kind}_release",
                    generation=gen,
                )
            )

        frames.sort(key=lambda kf: kf.offset_s)
        return frames

    def enqueue(self, keyframes: Sequence[ExpressionKeyframe]) -> int:
        with self._lock:
            gen = self._generation
            added = 0
            for kf in keyframes:
                if kf.generation in (0, gen):
                    self._pending.append(kf)
                    added += 1
            return added

    def flush_due(self, *, elapsed_s: float) -> list[ActuatorReceipt]:
        """Dispatch all queued keyframes whose ``offset_s <= elapsed_s`` for the active generation."""
        with self._lock:
            gen = self._generation
            due: list[ExpressionKeyframe] = []
            remaining: list[ExpressionKeyframe] = []
            for kf in self._pending:
                if kf.generation not in (0, gen):
                    self._cancelled_count += 1
                    continue
                if kf.offset_s <= elapsed_s:
                    due.append(kf)
                else:
                    remaining.append(kf)
            self._pending = remaining

        receipts: list[ActuatorReceipt] = []
        for kf in due:
            cmd = self._make_command(kf.capability, kf.params, reason=kf.reason)
            rec = self._supervisor.dispatch(cmd)
            with self._lock:
                self._dispatched_count += 1
                self._last_receipt = rec.to_dict()
            receipts.append(rec)
        return receipts

    def apply_affect_now(
        self,
        affect: Any,
        *,
        gaze_dx: float = 0.0,
        gaze_dy: float = 0.0,
    ) -> list[ActuatorReceipt]:
        """Plan affect keyframes, queue delayed beats, and dispatch immediate beat now."""
        frames = self.plan_affect(affect, gaze_dx=gaze_dx, gaze_dy=gaze_dy)
        self.enqueue(frames)
        return self.flush_due(elapsed_s=0.0)

    def on_barge_in(self, *, reason: str = "barge_in") -> ActuatorReceipt | None:
        """Cancel all queued speech/expression keyframes, stop head wobble, and snap jaw/pose neutral if armed."""
        with self._lock:
            self._generation += 1
            self._cancelled_count += len(self._pending)
            self._pending.clear()
        self.blender.clear_motion(snap_neutral=True)
        sup_status = self._supervisor.status()
        if sup_status.get("estop_engaged") or not sup_status.get("armed"):
            return None
        cmd = self._make_command("neutral", {"jaw": 0.0}, reason=reason)
        rec = self._supervisor.dispatch(cmd)
        with self._lock:
            self._last_receipt = rec.to_dict()
        return rec

    def on_estop(self, *, reason: str = "estop") -> dict[str, Any]:
        """Purge all pending keyframes & motion layers with ZERO actuator dispatch when E-Stop engages."""
        with self._lock:
            self._generation += 1
            dropped = len(self._pending)
            self._cancelled_count += dropped
            self._pending.clear()
        self.blender.clear_motion(snap_neutral=False)
        return {"ok": True, "dropped_keyframes": dropped, "reason": reason, "hardware_dispatched": False}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "generation": self._generation,
                "pending_keyframes": len(self._pending),
                "dispatched_count": self._dispatched_count,
                "cancelled_count": self._cancelled_count,
                "last_receipt": dict(self._last_receipt) if self._last_receipt is not None else None,
                "blender": self.blender.status(),
                "doa": self.doa.status(),
            }


__all__ = [
    "DoAReading",
    "ExpressionKeyframe",
    "ExpressionSynchronizer",
    "LayeredMotionBlender",
    "PrimaryMove",
    "SoundDoATracker",
    "minimum_jerk",
]
