"""Desk Companion Expressive Choreography extension (Fail-Closed).

Inspired by Pollen Robotics reachy_mini_conversation_app (Apache-2.0) head,
antenna, nod, and sinusoidal breathing choreography. Pure Python standard
library; never touches serial, USB, audio, or camera hardware.

Hardware safety contract:
- Defaults to ``motion_enabled=False`` and ``estop_latched=True``.
- Every computed pose is clamped to conservative angular/translation bounds.
- Returns ``{"actuate": False, "blocked_reason": ..., "preview_pose": ...}``
  whenever E-Stop is latched or motion is disabled.
- Only returns ``{"actuate": True, "pose": ...}`` when the caller explicitly
  supplies ``motion_enabled=True`` AND ``estop_latched=False``.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
import math
import threading
from typing import Any

logger = logging.getLogger(__name__)

# Conservative symbolic actuator limits (degrees & millimeters)
POSE_BOUNDS: dict[str, tuple[float, float]] = {
    "yaw_deg": (-35.0, 35.0),
    "pitch_deg": (-20.0, 20.0),
    "roll_deg": (-18.0, 18.0),
    "z_mm": (-8.0, 8.0),
    "antenna_left_deg": (-30.0, 30.0),
    "antenna_right_deg": (-30.0, 30.0),
    "body_yaw_deg": (-25.0, 25.0),
}

SUPPORTED_EXPRESSIONS: tuple[str, ...] = (
    "listening_tilt",
    "thinking_gaze",
    "acknowledgment_nod",
    "idle_breathe",
    "neutral_park",
)

_REST_ANTENNA_DEG = 10.0  # ~10 deg symmetric offset to reduce motor chatter


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def minimum_jerk(progress: float) -> float:
    """Minimum-jerk easing curve mapped over [0.0, 1.0]."""
    p = _clamp(progress, 0.0, 1.0)
    return (p**3) * (10.0 - 15.0 * p + 6.0 * (p**2))


def clamp_pose(raw_pose: Mapping[str, float]) -> dict[str, float]:
    """Clamp all symbolic pose axes to ``POSE_BOUNDS``."""
    clamped: dict[str, float] = {}
    for axis, (lo, hi) in POSE_BOUNDS.items():
        val = float(raw_pose.get(axis, 0.0))
        clamped[axis] = round(_clamp(val, lo, hi), 3)
    return clamped


class DeskCompanionChoreographer:
    """Fail-closed symbolic posture/expression keyframe planner."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # Fail-closed defaults — never changed silently
        self._default_motion_enabled: bool = False
        self._default_estop_latched: bool = True
        self._compute_count: int = 0
        self._blocked_count: int = 0
        self._actuated_count: int = 0
        self._last_expression: str = "neutral_park"

    @staticmethod
    def _synthesize_expression(expression: str, elapsed_s: float, intensity: float) -> dict[str, float]:
        scale = _clamp(intensity, 0.0, 1.0)
        t = max(0.0, float(elapsed_s))
        if expression == "neutral_park":
            return {
                "yaw_deg": 0.0,
                "pitch_deg": 0.0,
                "roll_deg": 0.0,
                "z_mm": 0.0,
                "antenna_left_deg": -_REST_ANTENNA_DEG,
                "antenna_right_deg": _REST_ANTENNA_DEG,
                "body_yaw_deg": 0.0,
            }
        if expression == "listening_tilt":
            # Attentive head tilt with frozen/quiet antennas near microphones
            ease = minimum_jerk(min(1.0, t / 0.6)) if t > 0.0 else 1.0
            return {
                "yaw_deg": 4.0 * scale * ease,
                "pitch_deg": -3.5 * scale * ease,
                "roll_deg": 8.0 * scale * ease,
                "z_mm": 0.0,
                "antenna_left_deg": -_REST_ANTENNA_DEG,
                "antenna_right_deg": _REST_ANTENNA_DEG,
                "body_yaw_deg": 0.0,
            }
        if expression == "thinking_gaze":
            sway = math.sin(2.0 * math.pi * 0.2 * t)
            return {
                "yaw_deg": (12.0 + 3.0 * sway) * scale,
                "pitch_deg": 9.0 * scale,
                "roll_deg": -4.5 * scale,
                "z_mm": 1.5 * scale,
                "antenna_left_deg": (-14.0 + 4.0 * sway) * scale,
                "antenna_right_deg": (18.0 - 2.0 * sway) * scale,
                "body_yaw_deg": 5.0 * scale,
            }
        if expression == "acknowledgment_nod":
            # Smooth bounded double-nod cycle (0.8s period)
            nod_wave = math.sin(2.0 * math.pi * 1.25 * t)
            return {
                "yaw_deg": 0.0,
                "pitch_deg": -10.0 * scale * nod_wave,
                "roll_deg": 0.0,
                "z_mm": -1.5 * scale * abs(nod_wave),
                "antenna_left_deg": (-_REST_ANTENNA_DEG - 4.0 * scale * nod_wave),
                "antenna_right_deg": (_REST_ANTENNA_DEG + 4.0 * scale * nod_wave),
                "body_yaw_deg": 0.0,
            }
        if expression == "idle_breathe":
            # Gentle 0.1 Hz vertical breathing + 0.5 Hz counter-phase antenna sway
            z_mm = 5.0 * scale * math.sin(2.0 * math.pi * 0.1 * t)
            pitch_deg = 1.8 * scale * math.sin(2.0 * math.pi * 0.1 * t)
            ant_sway = 15.0 * scale * math.sin(2.0 * math.pi * 0.5 * t)
            return {
                "yaw_deg": 0.0,
                "pitch_deg": pitch_deg,
                "roll_deg": 0.0,
                "z_mm": z_mm,
                "antenna_left_deg": ant_sway,
                "antenna_right_deg": -ant_sway,
                "body_yaw_deg": 0.0,
            }
        allowed = ", ".join(SUPPORTED_EXPRESSIONS)
        raise ValueError(f"Unsupported expression {expression!r}. Must be one of: {allowed}")

    def compute_pose(
        self,
        expression: str = "neutral_park",
        *,
        elapsed_s: float = 0.0,
        intensity: float = 1.0,
        overrides: Mapping[str, float] | None = None,
        motion_enabled: bool | None = None,
        estop_latched: bool | None = None,
    ) -> dict[str, Any]:
        """Compute a bounded symbolic keyframe and enforce fail-closed safety gating."""
        expr = str(expression or "neutral_park").strip().lower()
        raw = self._synthesize_expression(expr, elapsed_s=elapsed_s, intensity=intensity)
        if isinstance(overrides, Mapping):
            for axis, val in overrides.items():
                if axis in POSE_BOUNDS:
                    raw[axis] = float(val)
        safe_pose = clamp_pose(raw)

        eff_motion = self._default_motion_enabled if motion_enabled is None else bool(motion_enabled)
        eff_estop = self._default_estop_latched if estop_latched is None else bool(estop_latched)

        with self._lock:
            self._compute_count += 1
            self._last_expression = expr
            if eff_estop:
                self._blocked_count += 1
                return {
                    "actuate": False,
                    "blocked_reason": "estop_latched",
                    "expression": expr,
                    "preview_pose": safe_pose,
                    "safety": {
                        "motion_enabled": eff_motion,
                        "estop_latched": True,
                        "hardware_active": False,
                    },
                }
            if not eff_motion:
                self._blocked_count += 1
                return {
                    "actuate": False,
                    "blocked_reason": "motion_disabled",
                    "expression": expr,
                    "preview_pose": safe_pose,
                    "safety": {
                        "motion_enabled": False,
                        "estop_latched": False,
                        "hardware_active": False,
                    },
                }
            self._actuated_count += 1
            return {
                "actuate": True,
                "blocked_reason": None,
                "expression": expr,
                "pose": safe_pose,
                "safety": {
                    "motion_enabled": True,
                    "estop_latched": False,
                    "hardware_active": False,
                },
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "default_motion_enabled": self._default_motion_enabled,
                "default_estop_latched": self._default_estop_latched,
                "hardware_active": False,
                "supported_expressions": list(SUPPORTED_EXPRESSIONS),
                "pose_bounds": {k: [lo, hi] for k, (lo, hi) in POSE_BOUNDS.items()},
                "compute_count": self._compute_count,
                "blocked_count": self._blocked_count,
                "actuated_count": self._actuated_count,
                "last_expression": self._last_expression,
            }


_CHOREOGRAPHER = DeskCompanionChoreographer()


def _handle_compute_pose(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    return _CHOREOGRAPHER.compute_pose(
        expression=str(args.get("expression") or "neutral_park"),
        elapsed_s=float(args.get("elapsed_s", 0.0)),
        intensity=float(args.get("intensity", 1.0)),
        overrides=args.get("overrides") if isinstance(args.get("overrides"), Mapping) else None,
        motion_enabled=args.get("motion_enabled") if "motion_enabled" in args else None,
        estop_latched=args.get("estop_latched") if "estop_latched" in args else None,
    )


def _handle_status(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    _ = arguments
    return _CHOREOGRAPHER.status()


def register(ctx: Any) -> None:
    """Register fail-closed desk-companion choreography tools and `slot:orchestrator`."""
    global _CHOREOGRAPHER
    _CHOREOGRAPHER = DeskCompanionChoreographer()

    ctx.register_tool(
        "companion_compute_pose",
        _handle_compute_pose,
        description="Compute a bounded symbolic desk-companion pose keyframe with fail-closed E-Stop and motion gating.",
        parameters={
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "enum": list(SUPPORTED_EXPRESSIONS),
                    "description": "Symbolic companion expression keyframe.",
                },
                "elapsed_s": {"type": "number", "description": "Elapsed animation time in seconds."},
                "intensity": {"type": "number", "description": "Expression scale factor [0.0..1.0]."},
                "overrides": {"type": "object", "description": "Optional symbolic axis overrides (clamped to safe bounds)."},
                "motion_enabled": {"type": "boolean", "description": "Explicit opt-in motion flag (defaults to False)."},
                "estop_latched": {"type": "boolean", "description": "Explicit E-Stop latch state (defaults to True)."},
            },
        },
        read_only=True,
    )
    ctx.register_tool(
        "companion_choreography_status",
        _handle_status,
        description="Return desk-companion choreography fail-closed safety defaults, bounds, and telemetry counters.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "orchestrator",
            "voice-desk-choreography",
            _CHOREOGRAPHER,
            priority=40,
            description="Fail-closed symbolic desk-robot head/antenna/nod/breathing choreography planner.",
            capabilities=("symbolic_keyframes", "angular_clamping", "fail_closed_estop"),
        )


def teardown() -> None:
    """Reset choreography planner to fail-closed defaults on plugin unload."""
    global _CHOREOGRAPHER
    _CHOREOGRAPHER = DeskCompanionChoreographer()
    logger.debug("desk-companion-choreography torn down")
