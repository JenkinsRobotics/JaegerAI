"""Chassis-independent Animatronic Bust HAL and serial/MCU transport abstraction.

Never hardcodes any specific toy, franchise, or animatronic hardware model. Defaults to
``passive_shell=True`` (refusing actuation until bench verification clears the wiring,
limits, and feedback channel). Truthfully separates requested, dispatched, and confirmed
poses and trips a protective fault when stall-current limits are exceeded.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

from jaeger_contracts import (
    ActuatorCommand,
    ActuatorCommandState,
    ActuatorReceipt,
    DeviceDescriptor,
    DeviceHealthState,
)
import logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AxisLimit:
    """Mechanical angle, slew-rate, and stall-current bounds for a single bust DOF."""

    name: str
    min_value: float
    max_value: float
    max_speed_per_s: float = 120.0
    neutral: float = 0.0
    max_current_ma: float = 800.0

    def clamp(self, value: float) -> float:
        fval = float(value)
        if not math.isfinite(fval):
            raise ValueError(f"Non-finite axis target for {self.name}: {value!r}")
        return max(self.min_value, min(self.max_value, fval))


DEFAULT_BUST_AXES: tuple[AxisLimit, ...] = (
    AxisLimit("head_pan", -45.0, 45.0, max_speed_per_s=90.0, neutral=0.0, max_current_ma=750.0),
    AxisLimit("head_tilt", -20.0, 25.0, max_speed_per_s=75.0, neutral=0.0, max_current_ma=750.0),
    AxisLimit("head_roll", -15.0, 15.0, max_speed_per_s=60.0, neutral=0.0, max_current_ma=600.0),
    AxisLimit("jaw", 0.0, 1.0, max_speed_per_s=8.0, neutral=0.0, max_current_ma=500.0),
    AxisLimit("eye_left", 0.0, 1.0, max_speed_per_s=10.0, neutral=0.6, max_current_ma=250.0),
    AxisLimit("eye_right", 0.0, 1.0, max_speed_per_s=10.0, neutral=0.6, max_current_ma=250.0),
    AxisLimit("chest_led", 0.0, 1.0, max_speed_per_s=10.0, neutral=0.2, max_current_ma=250.0),
)


@runtime_checkable
class SerialTransportPort(Protocol):
    """Pluggable transport layer (loopback simulator, UART/pyserial, or USB-HID bridge)."""

    @property
    def is_open(self) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]: ...
    def read_telemetry(self) -> Mapping[str, Any]: ...


class LoopbackSerialTransport:
    """Deterministic in-memory transport for CI, bench simulation, and fault injection."""

    def __init__(self, *, has_feedback: bool = True) -> None:
        self._lock = threading.RLock()
        self._open = True
        self._has_feedback = bool(has_feedback)
        self._frames: list[dict[str, Any]] = []
        self._pose: dict[str, float] = {}
        self._currents_ma: dict[str, float] = {}
        self._fault_code: str = ""

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def inject_stall_current(self, axis: str, current_ma: float) -> None:
        with self._lock:
            self._currents_ma[axis] = float(current_ma)

    def clear_faults(self) -> None:
        with self._lock:
            self._currents_ma.clear()
            self._fault_code = ""

    def sent_frames(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._frames)

    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self._open:
            raise RuntimeError("transport_closed")
        payload = dict(frame)
        with self._lock:
            self._frames.append(payload)
            if payload.get("op") == "pose" and isinstance(payload.get("axes"), Mapping):
                for k, v in payload["axes"].items():
                    self._pose[str(k)] = float(v)
            return {
                "ok": True,
                "confirmed": self._has_feedback,
                "pose": dict(self._pose) if self._has_feedback else None,
                "currents_ma": dict(self._currents_ma),
            }

    def read_telemetry(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "connected": self._open,
                "has_feedback": self._has_feedback,
                "pose": dict(self._pose) if self._has_feedback else None,
                "currents_ma": dict(self._currents_ma),
                "fault_code": self._fault_code,
            }


class PySerialTransport:
    """Optional real serial UART/USB-MCU transport (lazy imports ``serial`` only if used)."""

    def __init__(self, port: str, *, baudrate: int = 115200, timeout_s: float = 0.2) -> None:
        self._port = port
        self._baudrate = int(baudrate)
        self._timeout_s = float(timeout_s)
        self._ser: Any = None

    @property
    def is_open(self) -> bool:
        return self._ser is not None and bool(getattr(self._ser, "is_open", False))

    def open(self) -> None:
        import serial  # type: ignore[import-not-found]

        self._ser = serial.Serial(self._port, baudrate=self._baudrate, timeout=self._timeout_s)

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            finally:
                self._ser = None

    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]:
        import json

        if not self.is_open:
            raise RuntimeError("serial_transport_not_open")
        line = (json.dumps(dict(frame), separators=(",", ":")) + "\n").encode("utf-8")
        self._ser.write(line)
        self._ser.flush()
        raw = self._ser.readline().decode("utf-8", errors="replace").strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, Mapping):
                    return parsed
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return {"ok": True, "confirmed": False, "pose": None, "currents_ma": {}}

    def read_telemetry(self) -> Mapping[str, Any]:
        return {"connected": self.is_open, "has_feedback": False, "pose": None, "currents_ma": {}}


class AnimatronicBustDriver:
    """Chassis-independent multi-axis bust actuator driver implementing ``ActuatorDriverPort``."""

    def __init__(
        self,
        *,
        device_id: str = "bust_primary",
        label: str = "Animatronic Bust",
        transport: SerialTransportPort | None = None,
        axes: tuple[AxisLimit, ...] = DEFAULT_BUST_AXES,
        passive_shell: bool = True,
        simulated: bool = False,
        has_position_feedback: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._device_id = device_id
        self._label = label
        self._transport = transport
        self._axes: dict[str, AxisLimit] = {a.name: a for a in axes}
        self._passive_shell = bool(passive_shell)
        self._simulated = bool(simulated)
        self._has_position_feedback = bool(has_position_feedback)

        self._requested_pose: dict[str, float] = {a.name: a.neutral for a in axes}
        self._dispatched_pose: dict[str, float] = {a.name: a.neutral for a in axes}
        self._confirmed_pose: dict[str, float] | None = (
            {a.name: a.neutral for a in axes} if self._has_position_feedback else None
        )
        self._faulted = False
        self._fault_reason = ""
        self._safe_stop_count = 0
        self._last_cmd_mono = time.monotonic()

    @property
    def descriptor(self) -> DeviceDescriptor:
        if self._passive_shell:
            status = DeviceHealthState.PASSIVE
        elif self._faulted:
            status = DeviceHealthState.DEGRADED
        elif self._transport is None or not self._transport.is_open:
            status = DeviceHealthState.OFFLINE
        else:
            status = DeviceHealthState.READY
        return DeviceDescriptor(
            device_id=self._device_id,
            kind="bust",
            driver="simulated_bust" if self._simulated else "animatronic_bust_serial",
            label=self._label,
            capabilities=("set_pose", "set_expression", "set_led", "neutral", "halt"),
            status=status,
            simulated=self._simulated,
            requires_arm=True,
            limits={
                name: {
                    "min": lim.min_value,
                    "max": lim.max_value,
                    "max_speed_per_s": lim.max_speed_per_s,
                    "max_current_ma": lim.max_current_ma,
                }
                for name, lim in self._axes.items()
            },
            metadata={
                "passive_shell": self._passive_shell,
                "has_position_feedback": self._has_position_feedback,
            },
        )

    def clear_fault(self) -> None:
        with self._lock:
            self._faulted = False
            self._fault_reason = ""
            if isinstance(self._transport, LoopbackSerialTransport):
                self._transport.clear_faults()

    def _check_stall_currents_locked(self, telemetry: Mapping[str, Any]) -> str | None:
        currents = telemetry.get("currents_ma")
        if not isinstance(currents, Mapping):
            return None
        for axis, ma_raw in currents.items():
            lim = self._axes.get(str(axis))
            if lim is None:
                continue
            try:
                ma = float(ma_raw)
            except (TypeError, ValueError) as exc:
                logger.debug("_check_stall_currents_locked: suppressed %s: %s", type(exc).__name__, exc)
                continue
            if ma > lim.max_current_ma:
                return f"stall_current_exceeded:{axis}={ma:.1f}mA>{lim.max_current_ma:.1f}mA"
        return None

    def execute(self, command: ActuatorCommand) -> ActuatorReceipt:
        with self._lock:
            if self._passive_shell:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason="passive_shell_unverified",
                    requested_pose=dict(command.params),
                )
            if self._faulted:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.FAULT,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason=f"driver_faulted:{self._fault_reason}",
                    requested_pose=dict(command.params),
                )
            if self._transport is None or not self._transport.is_open:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.FAULT,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason="transport_offline",
                    requested_pose=dict(command.params),
                )

            if command.capability == "halt":
                return self.safe_stop(reason=command.reason or "command_halt")

            # Compute clamped target axes
            targets: dict[str, float] = {}
            if command.capability == "neutral":
                targets = {name: lim.neutral for name, lim in self._axes.items()}
            else:
                for key, raw_val in command.params.items():
                    if key in self._axes:
                        try:
                            targets[key] = self._axes[key].clamp(float(raw_val))
                        except (TypeError, ValueError) as exc:
                            logger.debug("execute: suppressed %s: %s", type(exc).__name__, exc)
                            continue
            if not targets:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason="no_valid_axes_in_command",
                    requested_pose=dict(command.params),
                )

            # Check telemetry for stall-current before dispatching
            pre_tel = self._transport.read_telemetry()
            stall_err = self._check_stall_currents_locked(pre_tel)
            if stall_err:
                self._faulted = True
                self._fault_reason = stall_err
                self._transport.send_frame({"op": "halt", "reason": stall_err})
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.FAULT,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason=stall_err,
                    requested_pose=dict(targets),
                )

            self._requested_pose.update(targets)
            resp = self._transport.send_frame(
                {
                    "op": "pose",
                    "command_id": command.command_id,
                    "capability": command.capability,
                    "axes": dict(targets),
                }
            )
            self._last_cmd_mono = time.monotonic()
            self._dispatched_pose.update(targets)

            post_stall = self._check_stall_currents_locked(resp)
            if post_stall:
                self._faulted = True
                self._fault_reason = post_stall
                self._transport.send_frame({"op": "halt", "reason": post_stall})
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.FAULT,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason=post_stall,
                    requested_pose=dict(targets),
                    dispatched_pose=dict(self._dispatched_pose),
                )

            confirmed_pose: dict[str, float] | None = None
            state = ActuatorCommandState.DISPATCHED
            if self._has_position_feedback and bool(resp.get("confirmed")) and isinstance(resp.get("pose"), Mapping):
                confirmed_pose = {str(k): float(v) for k, v in resp["pose"].items()}
                self._confirmed_pose = dict(confirmed_pose)
                state = ActuatorCommandState.CONFIRMED

            return ActuatorReceipt(
                command_id=command.command_id,
                device_id=self._device_id,
                capability=command.capability,
                state=state,
                boot_id=command.boot_id,
                arm_epoch=command.arm_epoch,
                reason="ok",
                requested_pose=dict(targets),
                dispatched_pose=dict(self._dispatched_pose),
                confirmed_pose=confirmed_pose,
            )

    def safe_stop(self, reason: str = "estop") -> ActuatorReceipt:
        with self._lock:
            self._safe_stop_count += 1
            halt_state = (
                ActuatorCommandState.CONFIRMED if self._has_position_feedback else ActuatorCommandState.DISPATCHED
            )
            halt_reason = reason
            if not self._passive_shell:
                if self._transport is None or not self._transport.is_open:
                    halt_state = ActuatorCommandState.FAULT
                    halt_reason = f"{reason}:transport_closed"
                else:
                    try:
                        self._transport.send_frame({"op": "halt", "reason": reason})
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)
                        halt_state = ActuatorCommandState.FAULT
                        halt_reason = f"{reason}:transport_error:{exc}"
            return ActuatorReceipt(
                command_id=f"halt_{self._device_id}_{self._safe_stop_count}",
                device_id=self._device_id,
                capability="halt",
                state=halt_state,
                reason=halt_reason,
                dispatched_pose=dict(self._dispatched_pose),
                confirmed_pose=dict(self._confirmed_pose) if self._confirmed_pose is not None else None,
            )

    def read_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "passive_shell": self._passive_shell,
                "simulated": self._simulated,
                "faulted": self._faulted,
                "fault_reason": self._fault_reason,
                "safe_stop_count": self._safe_stop_count,
                "requested_pose": dict(self._requested_pose),
                "dispatched_pose": dict(self._dispatched_pose),
                "confirmed_pose": dict(self._confirmed_pose) if self._confirmed_pose is not None else None,
            }


class SimulatedAnimatronicBustDriver(AnimatronicBustDriver):
    """Deterministic simulated bust driver for CI & hardware-free verification."""

    def __init__(
        self,
        *,
        device_id: str = "sim_bust_0",
        label: str = "Simulated Animatronic Bust",
        axes: tuple[AxisLimit, ...] = DEFAULT_BUST_AXES,
        passive_shell: bool = False,
        has_position_feedback: bool = True,
    ) -> None:
        transport = LoopbackSerialTransport(has_feedback=has_position_feedback)
        super().__init__(
            device_id=device_id,
            label=label,
            transport=transport,
            axes=axes,
            passive_shell=passive_shell,
            simulated=True,
            has_position_feedback=has_position_feedback,
        )
        self.transport: LoopbackSerialTransport = transport

    def inject_stall_current(self, axis: str, current_ma: float) -> None:
        self.transport.inject_stall_current(axis, current_ma)


__all__ = [
    "AnimatronicBustDriver",
    "AxisLimit",
    "DEFAULT_BUST_AXES",
    "LoopbackSerialTransport",
    "PySerialTransport",
    "SerialTransportPort",
    "SimulatedAnimatronicBustDriver",
]
