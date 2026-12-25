"""Chassis-agnostic keyframe timeline engine & static Rehearsal validator.

Clean-room synthesis of:
- protoR2 (MIT): multi-lane timelines, BPM beat pacing, nested clips, and pre-flight Rehearsal checks.
- Reachy Mini Dances / Conversation App (Apache-2.0): minimum-jerk easing & calm stillness discipline.

Works identically across v1 2-axis PTZ gimbals, v2 animatronic busts, Studio VRM avatars, and simulators.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import threading
import time
from typing import Any


@dataclass(frozen=True)
class AxisLimit:
    name: str
    min_val: float
    max_val: float
    max_slew_per_s: float = 90.0


V1_GIMBAL_LIMITS: dict[str, AxisLimit] = {
    "pan_deg": AxisLimit("pan_deg", -45.0, 45.0, max_slew_per_s=95.0),
    "tilt_deg": AxisLimit("tilt_deg", -15.0, 20.0, max_slew_per_s=75.0),
    "zoom": AxisLimit("zoom", 1.0, 2.5, max_slew_per_s=2.0),
}

BUST_4DOF_LIMITS: dict[str, AxisLimit] = {
    "head_pan_deg": AxisLimit("head_pan_deg", -50.0, 50.0, max_slew_per_s=90.0),
    "head_tilt_deg": AxisLimit("head_tilt_deg", -25.0, 25.0, max_slew_per_s=75.0),
    "eye_pan_deg": AxisLimit("eye_pan_deg", -30.0, 30.0, max_slew_per_s=140.0),
    "eye_tilt_deg": AxisLimit("eye_tilt_deg", -20.0, 20.0, max_slew_per_s=140.0),
    "led_brightness": AxisLimit("led_brightness", 0.0, 1.0, max_slew_per_s=4.0),
}


def ease_value(u: float, mode: str = "min_jerk") -> float:
    x = max(0.0, min(1.0, float(u)))
    if mode == "linear":
        return x
    if mode == "ease_out":
        return 1.0 - (1.0 - x) ** 3
    if mode == "step":
        return 1.0 if x >= 1.0 else 0.0
    # Minimum-jerk polynomial: 10u^3 - 15u^4 + 6u^5 (zero velocity & accel at endpoints)
    return x * x * x * (10.0 + x * (-15.0 + 6.0 * x))


@dataclass(frozen=True)
class TimelineKeyframe:
    t_s: float | None = None
    beat: float | None = None
    targets: dict[str, float] = field(default_factory=dict)
    easing: str = "min_jerk"
    cue: str = ""
    nested_clip: str = ""

    def resolved_time(self, *, bpm: float | None = None) -> float:
        if self.t_s is not None:
            return max(0.0, float(self.t_s))
        if self.beat is not None and bpm and bpm > 0.0:
            return max(0.0, float(self.beat) * (60.0 / float(bpm)))
        return 0.0

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"targets": dict(self.targets), "easing": self.easing}
        if self.t_s is not None:
            out["t_s"] = self.t_s
        if self.beat is not None:
            out["beat"] = self.beat
        if self.cue:
            out["cue"] = self.cue
        if self.nested_clip:
            out["nested_clip"] = self.nested_clip
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TimelineKeyframe:
        targets = {str(k): float(v) for k, v in (raw.get("targets") or {}).items()}
        return cls(
            t_s=float(raw["t_s"]) if raw.get("t_s") is not None else None,
            beat=float(raw["beat"]) if raw.get("beat") is not None else None,
            targets=targets,
            easing=str(raw.get("easing") or "min_jerk"),
            cue=str(raw.get("cue") or ""),
            nested_clip=str(raw.get("nested_clip") or ""),
        )


@dataclass(frozen=True)
class TimelineClip:
    name: str
    keyframes: tuple[TimelineKeyframe, ...]
    bpm: float | None = None
    description: str = ""
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "bpm": self.bpm,
            "description": self.description,
            "tags": list(self.tags),
            "keyframes": [kf.to_dict() for kf in self.keyframes],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TimelineClip:
        kfs = tuple(TimelineKeyframe.from_dict(k) for k in (raw.get("keyframes") or ()))
        return cls(
            name=str(raw.get("name") or "unnamed"),
            keyframes=kfs,
            bpm=float(raw["bpm"]) if raw.get("bpm") is not None else None,
            description=str(raw.get("description") or ""),
            tags=tuple(str(t) for t in (raw.get("tags") or ())),
        )

    @classmethod
    def load_json(cls, path: str | Path) -> TimelineClip:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)


@dataclass(frozen=True)
class RehearsalIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    axis: str = ""
    t_s: float = 0.0


@dataclass(frozen=True)
class RehearsalReport:
    ok: bool
    clip_name: str
    duration_s: float
    step_count: int
    issues: tuple[RehearsalIssue, ...] = ()

    @property
    def errors(self) -> list[RehearsalIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[RehearsalIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "clip_name": self.clip_name,
            "duration_s": round(self.duration_s, 3),
            "step_count": self.step_count,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "issues": [
                {
                    "severity": i.severity,
                    "code": i.code,
                    "message": i.message,
                    "axis": i.axis,
                    "t_s": round(i.t_s, 3),
                }
                for i in self.issues
            ],
        }


class TimelineLibrary:
    """Registry of reusable choreography clips with cycle-safe nested clip resolution."""

    def __init__(self, *, load_builtins: bool = True) -> None:
        self._clips: dict[str, TimelineClip] = {}
        if load_builtins:
            for clip in builtin_v1_gimbal_clips():
                self.register(clip)

    def register(self, clip: TimelineClip) -> None:
        key = clip.name.strip().lower()
        if not key or "/" in key or "\\" in key or ".." in key:
            raise ValueError(f"Invalid clip name: {clip.name!r}")
        self._clips[key] = clip

    def get(self, name: str) -> TimelineClip | None:
        return self._clips.get(str(name or "").strip().lower())

    def names(self) -> list[str]:
        return sorted(self._clips.keys())

    def flatten(
        self,
        clip: TimelineClip,
        *,
        offset_s: float = 0.0,
        _stack: frozenset[str] = frozenset(),
    ) -> list[tuple[float, TimelineKeyframe]]:
        key = clip.name.strip().lower()
        if key in _stack:
            raise ValueError(f"Cyclic nested clip detected: {clip.name}")
        next_stack = _stack | {key}
        events: list[tuple[float, TimelineKeyframe]] = []
        for kf in clip.keyframes:
            t = offset_s + kf.resolved_time(bpm=clip.bpm)
            if kf.nested_clip:
                sub = self.get(kf.nested_clip)
                if sub is None:
                    raise KeyError(f"Missing nested clip: {kf.nested_clip}")
                events.extend(self.flatten(sub, offset_s=t, _stack=next_stack))
            if kf.targets or kf.cue:
                events.append((t, kf))
        events.sort(key=lambda item: item[0])
        return events


def builtin_v1_gimbal_clips() -> list[TimelineClip]:
    """Bounded, calm v1 Gimbal-Only clips respecting Reachy stillness & PTZ gear limits."""
    return [
        TimelineClip(
            name="listen",
            description="Gentle attentive tilt toward speaker",
            tags=("v1", "gimbal"),
            keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": 0.0, "tilt_deg": 3.0}),),
        ),
        TimelineClip(
            name="nod",
            description="Crisp 2-step acknowledgment nod",
            tags=("v1", "gimbal"),
            keyframes=(
                TimelineKeyframe(t_s=0.0, targets={"tilt_deg": -6.0}),
                TimelineKeyframe(t_s=0.35, targets={"tilt_deg": 0.0}),
            ),
        ),
        TimelineClip(
            name="curious_up",
            description="Subtle upward analytical glance",
            tags=("v1", "gimbal"),
            keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": 6.0, "tilt_deg": 7.0}),),
        ),
        TimelineClip(
            name="look_over_left",
            description="Bounded pan left",
            tags=("v1", "gimbal"),
            keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": 28.0, "tilt_deg": 2.0}),),
        ),
        TimelineClip(
            name="look_over_right",
            description="Bounded pan right",
            tags=("v1", "gimbal"),
            keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": -28.0, "tilt_deg": 2.0}),),
        ),
        TimelineClip(
            name="center",
            description="Neutral center pose",
            tags=("v1", "gimbal"),
            keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": 0.0, "tilt_deg": 0.0, "zoom": 1.0}),),
        ),
    ]


def rehearse_clip(
    clip: TimelineClip,
    limits: Mapping[str, AxisLimit] = V1_GIMBAL_LIMITS,
    *,
    library: TimelineLibrary | None = None,
    min_interval_s: float = 0.25,
    strict_unknown_axis: bool = False,
) -> RehearsalReport:
    """Static pre-flight 'Rehearsal' validator (protoR2 pattern): catches faults before moving hardware."""
    lib = library or TimelineLibrary(load_builtins=True)
    issues: list[RehearsalIssue] = []
    try:
        steps = lib.flatten(clip)
    except ValueError as exc:
        return RehearsalReport(
            ok=False,
            clip_name=clip.name,
            duration_s=0.0,
            step_count=0,
            issues=(RehearsalIssue("error", "cyclic_nested_clip", str(exc)),),
        )
    except KeyError as exc:
        return RehearsalReport(
            ok=False,
            clip_name=clip.name,
            duration_s=0.0,
            step_count=0,
            issues=(RehearsalIssue("error", "missing_nested_clip", str(exc)),),
        )

    last_val: dict[str, tuple[float, float]] = {}
    prev_t: float | None = None
    for t_s, kf in steps:
        if prev_t is not None and (t_s - prev_t) < min_interval_s and (t_s - prev_t) > 0.0:
            issues.append(
                RehearsalIssue(
                    "warning",
                    "rate_too_fast",
                    f"Keyframe interval {t_s - prev_t:.2f}s is below {min_interval_s:.2f}s PTZ cadence",
                    t_s=t_s,
                )
            )
        prev_t = t_s
        for axis, val in kf.targets.items():
            lim = limits.get(axis)
            if lim is None:
                issues.append(
                    RehearsalIssue(
                        "error" if strict_unknown_axis else "warning",
                        "unknown_axis",
                        f"Axis '{axis}' is not present on active chassis profile",
                        axis=axis,
                        t_s=t_s,
                    )
                )
                continue
            if not math.isfinite(val) or val < lim.min_val or val > lim.max_val:
                issues.append(
                    RehearsalIssue(
                        "error",
                        "axis_out_of_bounds",
                        f"Axis '{axis}' target {val} outside [{lim.min_val}, {lim.max_val}]",
                        axis=axis,
                        t_s=t_s,
                    )
                )
            if axis in last_val:
                prev_axis_t, prev_axis_v = last_val[axis]
                dt = t_s - prev_axis_t
                if dt > 0.0:
                    slew = abs(val - prev_axis_v) / dt
                    if slew > lim.max_slew_per_s:
                        issues.append(
                            RehearsalIssue(
                                "warning",
                                "slew_rate_exceeded",
                                f"Axis '{axis}' slew {slew:.1f}/s exceeds {lim.max_slew_per_s:.1f}/s",
                                axis=axis,
                                t_s=t_s,
                            )
                        )
            last_val[axis] = (t_s, val)

    duration_s = steps[-1][0] if steps else 0.0
    ok = not any(i.severity == "error" for i in issues)
    return RehearsalReport(
        ok=ok,
        clip_name=clip.name,
        duration_s=duration_s,
        step_count=len(steps),
        issues=tuple(issues),
    )


class TimelinePlayer:
    """Safe, interruptible keyframe clip executor with automatic Rehearsal gating."""

    def __init__(
        self,
        *,
        library: TimelineLibrary | None = None,
        limits: Mapping[str, AxisLimit] = V1_GIMBAL_LIMITS,
    ) -> None:
        self.library = library or TimelineLibrary(load_builtins=True)
        self.limits = dict(limits)

    def evaluate_at(self, clip: TimelineClip, t_s: float) -> dict[str, float]:
        """Interpolate axis targets at exact timestamp ``t_s`` using keyframe easing."""
        steps = self.library.flatten(clip)
        if not steps:
            return {}
        axis_tracks: dict[str, list[tuple[float, float, str]]] = {}
        for ts, kf in steps:
            for axis, val in kf.targets.items():
                axis_tracks.setdefault(axis, []).append((ts, val, kf.easing))
        out: dict[str, float] = {}
        for axis, pts in axis_tracks.items():
            if t_s <= pts[0][0]:
                out[axis] = pts[0][1]
                continue
            if t_s >= pts[-1][0]:
                out[axis] = pts[-1][1]
                continue
            for idx in range(len(pts) - 1):
                t0, v0, _ = pts[idx]
                t1, v1, ease = pts[idx + 1]
                if t0 <= t_s <= t1:
                    u = (t_s - t0) / max(1e-6, t1 - t0)
                    out[axis] = round(v0 + (v1 - v0) * ease_value(u, ease), 3)
                    break
        return out

    def play(
        self,
        clip: TimelineClip,
        dispatch: Callable[[dict[str, float], str], Any],
        *,
        estop_check: Callable[[], bool] | None = None,
        stop_event: threading.Event | None = None,
        enforce_rehearsal: bool = True,
        realtime: bool = False,
        deadband: float = 0.0,
    ) -> dict[str, Any]:
        """Execute a clip step-by-step; aborts fail-closed on Rehearsal error, E-Stop, or barge-in."""
        if estop_check is not None and estop_check():
            return {"ok": False, "error": "estop_latched", "dispatched": 0}
        report = rehearse_clip(clip, self.limits, library=self.library)
        if enforce_rehearsal and not report.ok:
            return {
                "ok": False,
                "error": "rehearsal_failed",
                "rehearsal": report.to_dict(),
                "dispatched": 0,
            }
        steps = self.library.flatten(clip)
        dispatched = 0
        last_sent: dict[str, float] = {}
        prev_t = 0.0
        for t_s, kf in steps:
            if stop_event is not None and stop_event.is_set():
                return {"ok": True, "cancelled": True, "dispatched": dispatched, "rehearsal": report.to_dict()}
            if estop_check is not None and estop_check():
                return {"ok": False, "error": "estop_latched", "dispatched": dispatched}
            wait_s = max(0.0, t_s - prev_t)
            if realtime and wait_s > 0.0:
                if stop_event is not None:
                    if stop_event.wait(wait_s):
                        return {"ok": True, "cancelled": True, "dispatched": dispatched, "rehearsal": report.to_dict()}
                else:
                    time.sleep(wait_s)
            prev_t = t_s
            filtered = {
                k: v
                for k, v in kf.targets.items()
                if k in self.limits and (deadband <= 0.0 or k not in last_sent or abs(v - last_sent[k]) >= deadband)
            }
            if filtered or kf.cue:
                if estop_check is not None and estop_check():
                    return {"ok": False, "error": "estop_latched", "dispatched": dispatched}
                dispatch(filtered, kf.cue)
                last_sent.update(filtered)
                dispatched += 1
        return {"ok": True, "cancelled": False, "dispatched": dispatched, "rehearsal": report.to_dict()}


__all__ = [
    "BUST_4DOF_LIMITS",
    "V1_GIMBAL_LIMITS",
    "AxisLimit",
    "RehearsalIssue",
    "RehearsalReport",
    "TimelineClip",
    "TimelineKeyframe",
    "TimelineLibrary",
    "TimelinePlayer",
    "builtin_v1_gimbal_clips",
    "ease_value",
    "rehearse_clip",
]
