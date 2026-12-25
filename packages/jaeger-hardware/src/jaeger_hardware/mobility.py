"""Chassis-independent Mobility HAL with sub-20 ms reflexive obstacle, cliff, and pose-loss veto.

All velocity commands flow strictly through ``SafetySupervisorPort`` with ``boot_id`` and
``arm_epoch`` fencing. Reflexive safety vetoes (obstacle closer than minimum clearance,
cliff/bumper contact, or stale localization pose) immediately clamp velocity to zero
without waiting on any LLM or planning cycle.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from jaeger_contracts import (
    ActuatorCommand,
    ActuatorCommandState,
    ActuatorReceipt,
    DeviceDescriptor,
    DeviceHealthState,
    MobilityDriverPort,
    SafetySupervisorPort,
)


@dataclass(frozen=True)
class ReflexSafetyConfig:
    min_obstacle_m: float = 0.45
    max_linear_mps: float = 0.60
    max_angular_rps: float = 1.20
    max_pose_age_s: float = 0.50
    require_localization: bool = False
    command_ttl_s: float = 0.50


class SimulatedDiffDriveDriver:
    """Deterministic differential-drive chassis simulator implementing ``MobilityDriverPort``."""

    def __init__(
        self,
        *,
        device_id: str = "sim_mobility_0",
        label: str = "Simulated Differential Drive Base",
        max_linear_mps: float = 0.60,
        max_angular_rps: float = 1.20,
        max_decel_mps2: float = 2.0,
    ) -> None:
        self._lock = threading.RLock()
        self._device_id = device_id
        self._label = label
        self._max_linear_mps = float(max_linear_mps)
        self._max_angular_rps = float(max_angular_rps)
        self._max_decel_mps2 = max(0.5, float(max_decel_mps2))

        self._x = 0.0
        self._y = 0.0
        self._yaw = 0.0
        self._linear_x_mps = 0.0
        self._angular_z_rps = 0.0
        self._halted = False
        self._halt_reason = ""
        self._halt_count = 0
        self._last_stopping_distance_m = 0.0

    @property
    def descriptor(self) -> DeviceDescriptor:
        return DeviceDescriptor(
            device_id=self._device_id,
            kind="mobility",
            driver="simulated_diff_drive",
            label=self._label,
            capabilities=("cmd_vel", "emergency_halt", "odometry"),
            status=DeviceHealthState.READY,
            simulated=True,
            requires_arm=True,
            limits={
                "max_linear_mps": self._max_linear_mps,
                "max_angular_rps": self._max_angular_rps,
            },
        )

    def set_velocity(
        self,
        linear_x_mps: float,
        angular_z_rps: float,
        *,
        command: ActuatorCommand,
    ) -> ActuatorReceipt:
        lin_f = float(linear_x_mps)
        ang_f = float(angular_z_rps)
        if not (math.isfinite(lin_f) and math.isfinite(ang_f)):
            self.emergency_halt(reason="non_finite_velocity")
            return ActuatorReceipt(
                command_id=command.command_id,
                device_id=self._device_id,
                capability=command.capability,
                state=ActuatorCommandState.REJECTED,
                boot_id=command.boot_id,
                arm_epoch=command.arm_epoch,
                reason="non_finite_velocity",
                requested_pose={"linear_x_mps": lin_f, "angular_z_rps": ang_f},
            )
        clamped_lin = max(-self._max_linear_mps, min(self._max_linear_mps, lin_f))
        clamped_ang = max(-self._max_angular_rps, min(self._max_angular_rps, ang_f))
        with self._lock:
            self._linear_x_mps = clamped_lin
            self._angular_z_rps = clamped_ang
            self._halted = False
            self._halt_reason = ""
            pose = {
                "linear_x_mps": round(clamped_lin, 4),
                "angular_z_rps": round(clamped_ang, 4),
                "x": round(self._x, 4),
                "y": round(self._y, 4),
                "yaw": round(self._yaw, 4),
            }
        return ActuatorReceipt(
            command_id=command.command_id,
            device_id=self._device_id,
            capability=command.capability,
            state=ActuatorCommandState.CONFIRMED,
            boot_id=command.boot_id,
            arm_epoch=command.arm_epoch,
            reason="ok",
            requested_pose={"linear_x_mps": float(linear_x_mps), "angular_z_rps": float(angular_z_rps)},
            dispatched_pose={"linear_x_mps": clamped_lin, "angular_z_rps": clamped_ang},
            confirmed_pose=pose,
        )

    def emergency_halt(self, reason: str = "estop") -> ActuatorReceipt:
        with self._lock:
            prev_v = abs(self._linear_x_mps)
            # Kinematic stopping distance s = v^2 / (2 * a_decel)
            stop_dist = (prev_v * prev_v) / (2.0 * self._max_decel_mps2)
            self._last_stopping_distance_m = round(stop_dist, 4)
            self._linear_x_mps = 0.0
            self._angular_z_rps = 0.0
            self._halted = True
            self._halt_reason = str(reason)
            self._halt_count += 1
            odom = self.odometry()
        return ActuatorReceipt(
            command_id=f"halt_{self._device_id}_{self._halt_count}",
            device_id=self._device_id,
            capability="emergency_halt",
            state=ActuatorCommandState.CONFIRMED,
            reason=str(reason),
            dispatched_pose={"linear_x_mps": 0.0, "angular_z_rps": 0.0},
            confirmed_pose=odom,
        )

    def step(self, dt_s: float) -> dict[str, Any]:
        """Advance simulated kinematic pose by ``dt_s`` seconds."""
        dt = max(0.0, float(dt_s))
        with self._lock:
            self._x += self._linear_x_mps * math.cos(self._yaw) * dt
            self._y += self._linear_x_mps * math.sin(self._yaw) * dt
            self._yaw = math.atan2(
                math.sin(self._yaw + self._angular_z_rps * dt),
                math.cos(self._yaw + self._angular_z_rps * dt),
            )
            return self.odometry()

    def odometry(self) -> dict[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "x": round(self._x, 4),
                "y": round(self._y, 4),
                "yaw": round(self._yaw, 4),
                "linear_x_mps": round(self._linear_x_mps, 4),
                "angular_z_rps": round(self._angular_z_rps, 4),
                "halted": self._halted,
                "halt_reason": self._halt_reason,
                "halt_count": self._halt_count,
                "last_stopping_distance_m": self._last_stopping_distance_m,
            }


class MobilityController:
    """High-level mobility coordinator enforcing reflexive sub-20 ms obstacle/cliff/pose-loss vetoes."""

    def __init__(
        self,
        *,
        supervisor: SafetySupervisorPort,
        driver: MobilityDriverPort,
        config: ReflexSafetyConfig | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._supervisor = supervisor
        self._driver = driver
        self._config = config or ReflexSafetyConfig()
        self._clock = clock or time.monotonic

        self._min_obstacle_m: float = float("inf")
        self._cliff_detected = False
        self._bumper_triggered = False
        self._last_pose_mono: float | None = None
        self._last_veto_reason = ""
        self._last_veto_latency_ms = 0.0
        self._veto_count = 0

    @property
    def device_id(self) -> str:
        return self._driver.descriptor.device_id

    def update_localization(self, *, ts_mono: float | None = None) -> None:
        with self._lock:
            self._last_pose_mono = self._clock() if ts_mono is None else float(ts_mono)

    def _check_reflex_veto_locked(self, *, linear_x_mps: float, now_mono: float) -> str | None:
        if self._cliff_detected:
            return "reflex_cliff_detected"
        if self._bumper_triggered:
            return "reflex_bumper_triggered"
        if linear_x_mps > 0.0 and self._min_obstacle_m < self._config.min_obstacle_m:
            return f"reflex_obstacle_too_close:{self._min_obstacle_m:.3f}m<{self._config.min_obstacle_m:.3f}m"
        if self._config.require_localization:
            if self._last_pose_mono is None:
                return "reflex_localization_missing"
            pose_age = now_mono - self._last_pose_mono
            if pose_age > self._config.max_pose_age_s:
                return f"reflex_localization_stale:{pose_age:.3f}s>{self._config.max_pose_age_s:.3f}s"
        return None

    def update_proximity(
        self,
        *,
        min_distance_m: float,
        cliff_detected: bool = False,
        bumper_triggered: bool = False,
    ) -> dict[str, Any]:
        """Ingest proximity/cliff/bumper telemetry and trigger immediate reflexive halt if unsafe."""
        t0 = time.perf_counter()
        veto_reason: str | None = None
        with self._lock:
            self._min_obstacle_m = max(0.0, float(min_distance_m))
            self._cliff_detected = bool(cliff_detected)
            self._bumper_triggered = bool(bumper_triggered)
            odom = self._driver.odometry()
            curr_lin = float(odom.get("linear_x_mps") or 0.0)
            veto_reason = self._check_reflex_veto_locked(linear_x_mps=curr_lin, now_mono=self._clock())

        if veto_reason is not None and (
            abs(float(self._driver.odometry().get("linear_x_mps") or 0.0)) > 0.0
            or abs(float(self._driver.odometry().get("angular_z_rps") or 0.0)) > 0.0
            or cliff_detected
            or bumper_triggered
        ):
            rec = self._driver.emergency_halt(reason=veto_reason)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            with self._lock:
                self._veto_count += 1
                self._last_veto_reason = veto_reason
                self._last_veto_latency_ms = elapsed_ms
            return {
                "vetoed": True,
                "reason": veto_reason,
                "latency_ms": elapsed_ms,
                "receipt": rec.to_dict(),
                "odometry": dict(self._driver.odometry()),
            }
        return {
            "vetoed": False,
            "min_obstacle_m": self._min_obstacle_m,
            "odometry": dict(self._driver.odometry()),
        }

    def command_twist(
        self,
        linear_x_mps: float,
        angular_z_rps: float,
        *,
        actor: str = "mobility_controller",
        reason: str = "twist",
    ) -> ActuatorReceipt:
        """Issue a safety-gated velocity command subject to reflexive safety vetoes."""
        t0 = time.perf_counter()
        lin_f = float(linear_x_mps)
        ang_f = float(angular_z_rps)
        if not (math.isfinite(lin_f) and math.isfinite(ang_f)):
            self._driver.emergency_halt(reason="non_finite_velocity")
            return ActuatorReceipt(
                command_id=f"veto_{int(time.time()*1000)}",
                device_id=self.device_id,
                capability="cmd_vel",
                state=ActuatorCommandState.REJECTED,
                boot_id=self._supervisor.boot_id,
                arm_epoch=self._supervisor.arm_epoch,
                reason="non_finite_velocity",
                requested_pose={"linear_x_mps": lin_f, "angular_z_rps": ang_f},
            )
        clamped_lin = max(-self._config.max_linear_mps, min(self._config.max_linear_mps, lin_f))
        clamped_ang = max(-self._config.max_angular_rps, min(self._config.max_angular_rps, ang_f))
        now_mono = self._clock()
        with self._lock:
            veto_reason = self._check_reflex_veto_locked(linear_x_mps=clamped_lin, now_mono=now_mono)

        if veto_reason is not None:
            self._driver.emergency_halt(reason=veto_reason)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            with self._lock:
                self._veto_count += 1
                self._last_veto_reason = veto_reason
                self._last_veto_latency_ms = elapsed_ms
            return ActuatorReceipt(
                command_id=f"veto_{int(time.time()*1000)}",
                device_id=self.device_id,
                capability="cmd_vel",
                state=ActuatorCommandState.REJECTED,
                boot_id=self._supervisor.boot_id,
                arm_epoch=self._supervisor.arm_epoch,
                reason=veto_reason,
                requested_pose={"linear_x_mps": float(linear_x_mps), "angular_z_rps": float(angular_z_rps)},
                dispatched_pose={"linear_x_mps": 0.0, "angular_z_rps": 0.0},
            )

        now_wall = time.time()
        cmd = ActuatorCommand(
            device_id=self.device_id,
            capability="cmd_vel",
            params={"linear_x_mps": clamped_lin, "angular_z_rps": clamped_ang},
            actor=actor,
            boot_id=self._supervisor.boot_id,
            arm_epoch=self._supervisor.arm_epoch,
            reason=reason,
            issued_at=now_wall,
            expires_at=now_wall + self._config.command_ttl_s,
        )
        return self._supervisor.dispatch(cmd)

    def status(self) -> dict[str, Any]:
        with self._lock:
            pose_age_s: float | None = None
            if self._last_pose_mono is not None:
                pose_age_s = round(max(0.0, self._clock() - self._last_pose_mono), 3)
            return {
                "device_id": self.device_id,
                "min_obstacle_m": None if math.isinf(self._min_obstacle_m) else round(self._min_obstacle_m, 3),
                "cliff_detected": self._cliff_detected,
                "bumper_triggered": self._bumper_triggered,
                "pose_age_s": pose_age_s,
                "veto_count": self._veto_count,
                "last_veto_reason": self._last_veto_reason,
                "last_veto_latency_ms": self._last_veto_latency_ms,
                "odometry": dict(self._driver.odometry()),
            }


__all__ = [
    "MobilityController",
    "ReflexSafetyConfig",
    "SimulatedDiffDriveDriver",
]
