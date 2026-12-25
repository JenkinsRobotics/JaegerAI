"""Serial bus-servo driver abstraction & interactive 'Find by Moving' / 'Calibrate by Eye' wizard.

Clean-room synthesis of:
- lerobot / LeKiwi (Apache-2.0): Feetech STS3215 / Dynamixel serial bus servo framing & simulator parity.
- protoR2 (MIT): 'Find by Moving' output discovery & 'Calibrate by Eye' MIN/CENTER/MAX workflow.
- K-2SO-Animatronic v1.2.4+ stability lessons (clean-room): reject min >= max limits and require
  CRC32 checksum verification on configuration restore before energizing any servo.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import math
import threading
import time
from typing import Any, Protocol
import zlib


def encode_feetech_packet(servo_id: int, instruction: int, params: bytes = b"") -> bytes:
    """Encode a standard Feetech STS/SCS half-duplex serial bus packet (0xFF 0xFF header + checksum)."""
    sid = int(servo_id) & 0xFF
    inst = int(instruction) & 0xFF
    length = len(params) + 2
    checksum = (~(sid + length + inst + sum(params))) & 0xFF
    return bytes([0xFF, 0xFF, sid, length, inst]) + bytes(params) + bytes([checksum])


def decode_feetech_packet(raw: bytes) -> tuple[int, int, bytes]:
    """Validate header + checksum and return ``(servo_id, instruction_or_error, params)``."""
    if len(raw) < 6 or raw[0] != 0xFF or raw[1] != 0xFF:
        raise ValueError("Invalid Feetech packet header")
    sid, length, inst = raw[2], raw[3], raw[4]
    expected_len = length + 4
    if len(raw) != expected_len:
        raise ValueError(f"Feetech packet length mismatch ({len(raw)} != {expected_len})")
    params = raw[5:-1]
    checksum = raw[-1]
    calc = (~(sid + length + inst + sum(params))) & 0xFF
    if checksum != calc:
        raise ValueError(f"Feetech checksum mismatch ({checksum:#x} != {calc:#x})")
    return sid, inst, params


class ServoBusDriverPort(Protocol):
    def ping_ids(self, candidate_ids: list[int]) -> list[int]: ...
    def set_torque_enabled(self, servo_id: int, enabled: bool) -> bool: ...
    def set_goal_deg(self, servo_id: int, deg: float) -> bool: ...
    def read_position_deg(self, servo_id: int) -> float: ...
    def read_current_ma(self, servo_id: int) -> float: ...


class SimulatedServoBus:
    """Hardware-free simulated serial bus servo controller (4096-tick / 360-deg STS3215 model)."""

    def __init__(self, servo_ids: list[int] | None = None) -> None:
        self._lock = threading.Lock()
        ids = list(servo_ids or [1, 2, 3, 4])
        self._positions: dict[int, float] = {int(i): 0.0 for i in ids}
        self._torque: dict[int, bool] = {int(i): False for i in ids}
        self._currents_ma: dict[int, float] = {int(i): 45.0 for i in ids}
        self.commands: list[tuple[int, float]] = []

    def ping_ids(self, candidate_ids: list[int]) -> list[int]:
        with self._lock:
            return [int(i) for i in candidate_ids if int(i) in self._positions]

    def set_torque_enabled(self, servo_id: int, enabled: bool) -> bool:
        with self._lock:
            if servo_id not in self._positions:
                return False
            self._torque[servo_id] = bool(enabled)
            return True

    def set_goal_deg(self, servo_id: int, deg: float) -> bool:
        with self._lock:
            if servo_id not in self._positions:
                return False
            self._positions[servo_id] = round(float(deg), 2)
            self.commands.append((int(servo_id), round(float(deg), 2)))
            return True

    def read_position_deg(self, servo_id: int) -> float:
        with self._lock:
            if servo_id not in self._positions:
                raise KeyError(f"Unknown servo_id: {servo_id}")
            return self._positions[servo_id]

    def read_current_ma(self, servo_id: int) -> float:
        with self._lock:
            return self._currents_ma.get(servo_id, 0.0)


@dataclass
class ServoCalibration:
    servo_id: int
    joint_name: str
    min_deg: float = -45.0
    center_deg: float = 0.0
    max_deg: float = 45.0
    max_current_ma: float = 900.0
    inverted: bool = False

    def validate(self) -> None:
        if self.min_deg >= self.max_deg:
            raise ValueError(f"Servo {self.servo_id}: min_deg ({self.min_deg}) must be < max_deg ({self.max_deg})")
        if not (self.min_deg <= self.center_deg <= self.max_deg):
            raise ValueError(
                f"Servo {self.servo_id}: center_deg ({self.center_deg}) outside [{self.min_deg}, {self.max_deg}]"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "servo_id": self.servo_id,
            "joint_name": self.joint_name,
            "min_deg": self.min_deg,
            "center_deg": self.center_deg,
            "max_deg": self.max_deg,
            "max_current_ma": self.max_current_ma,
            "inverted": self.inverted,
        }


class ServoCalibrationWizard:
    """Fail-closed 'Find by Moving' & 'Calibrate by Eye' servo setup with CRC32 config backup."""

    def __init__(
        self,
        bus: ServoBusDriverPort,
        *,
        estop_check: Callable[[], bool] | None = None,
        armed_check: Callable[[], bool] | None = None,
    ) -> None:
        self._bus = bus
        self._estop_check = estop_check
        self._armed_check = armed_check
        self._lock = threading.Lock()
        self._calibrations: dict[int, ServoCalibration] = {}

    def _guard_motion(self) -> str | None:
        if self._estop_check is not None and self._estop_check():
            return "estop_latched"
        if self._armed_check is not None and not self._armed_check():
            return "motion_disarmed"
        return None

    def find_by_moving(
        self,
        servo_id: int,
        *,
        twitch_deg: float = 6.0,
        dwell_s: float = 0.0,
    ) -> dict[str, Any]:
        """Safely twitch one candidate servo by a small bounded angle to visually identify its joint."""
        err = self._guard_motion()
        if err:
            return {"ok": False, "error": err, "moved": False}
        if not math.isfinite(float(twitch_deg)):
            return {"ok": False, "error": "non_finite_twitch_deg", "moved": False}
        delta = max(2.0, min(12.0, abs(float(twitch_deg))))
        origin = self._bus.read_position_deg(servo_id)
        self._bus.set_torque_enabled(servo_id, True)
        self._bus.set_goal_deg(servo_id, origin + delta)
        if dwell_s > 0.0:
            time.sleep(min(0.5, float(dwell_s)))
        self._bus.set_goal_deg(servo_id, origin)
        return {"ok": True, "servo_id": servo_id, "origin_deg": origin, "twitch_deg": delta, "moved": True}

    def set_calibration(
        self,
        *,
        servo_id: int,
        joint_name: str,
        min_deg: float,
        center_deg: float,
        max_deg: float,
        max_current_ma: float = 900.0,
        inverted: bool = False,
    ) -> ServoCalibration:
        cal = ServoCalibration(
            servo_id=int(servo_id),
            joint_name=str(joint_name).strip(),
            min_deg=float(min_deg),
            center_deg=float(center_deg),
            max_deg=float(max_deg),
            max_current_ma=float(max_current_ma),
            inverted=bool(inverted),
        )
        cal.validate()
        with self._lock:
            self._calibrations[cal.servo_id] = cal
        return cal

    def command_joint(self, servo_id: int, target_deg: float) -> dict[str, Any]:
        err = self._guard_motion()
        if err:
            return {"ok": False, "error": err, "dispatched": False}
        with self._lock:
            cal = self._calibrations.get(int(servo_id))
        if cal is None:
            return {"ok": False, "error": f"uncalibrated_servo:{servo_id}", "dispatched": False}
        target_f = float(target_deg)
        if not math.isfinite(target_f):
            return {"ok": False, "error": "non_finite_target_deg", "dispatched": False}
        clamped = max(cal.min_deg, min(cal.max_deg, target_f))
        current_ma = self._bus.read_current_ma(servo_id)
        if current_ma > cal.max_current_ma:
            self._bus.set_torque_enabled(servo_id, False)
            return {"ok": False, "error": f"over_current:{current_ma:.0f}mA", "dispatched": False}
        self._bus.set_goal_deg(servo_id, clamped)
        return {"ok": True, "servo_id": servo_id, "target_deg": clamped, "dispatched": True}

    def export_verified_config(self) -> str:
        with self._lock:
            body = {
                "version": 1,
                "servos": [cal.to_dict() for _, cal in sorted(self._calibrations.items())],
            }
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
        crc = zlib.crc32(canonical.encode("utf-8")) & 0xFFFFFFFF
        return json.dumps({"crc32": f"{crc:08x}", "config": body}, indent=2)

    def import_verified_config(self, raw_json: str) -> dict[int, ServoCalibration]:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict) or "crc32" not in parsed or "config" not in parsed:
            raise ValueError("Missing checksummed servo config envelope")
        canonical = json.dumps(parsed["config"], sort_keys=True, separators=(",", ":"))
        actual = f"{zlib.crc32(canonical.encode('utf-8')) & 0xFFFFFFFF:08x}"
        if actual != str(parsed["crc32"]).lower():
            raise ValueError(f"Servo config checksum mismatch ({actual} != {parsed['crc32']})")
        loaded: dict[int, ServoCalibration] = {}
        for row in parsed["config"].get("servos") or []:
            cal = ServoCalibration(
                servo_id=int(row["servo_id"]),
                joint_name=str(row["joint_name"]),
                min_deg=float(row["min_deg"]),
                center_deg=float(row["center_deg"]),
                max_deg=float(row["max_deg"]),
                max_current_ma=float(row.get("max_current_ma", 900.0)),
                inverted=bool(row.get("inverted", False)),
            )
            cal.validate()
            loaded[cal.servo_id] = cal
        with self._lock:
            self._calibrations = loaded
        return dict(loaded)


__all__ = [
    "ServoBusDriverPort",
    "ServoCalibration",
    "ServoCalibrationWizard",
    "SimulatedServoBus",
    "decode_feetech_packet",
    "encode_feetech_packet",
]
