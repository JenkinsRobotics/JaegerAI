"""JP01 physical droid embodiment implementing jaeger_contracts.EmbodimentPort.

Records requested vs. dispatched vs. confirmed poses via immutable ActuatorReceipts
and respects the durable EStopLatch + boot_id/arm_epoch command fence.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Mapping

from jaeger_contracts import ActuatorCommand, ActuatorCommandState, ActuatorReceipt

from .protocol import AsciiBracketProtocol
from .safety import EStopLatch


class JP01Embodiment:
    """Safe, clamped JP01 droid embodiment sharing EmbodimentPort with Minecraft."""

    name = "jp01_droid"

    def __init__(
        self,
        *,
        estop_latch: EStopLatch | None = None,
        dry_run: bool = True,
        require_armed: bool = False,
    ) -> None:
        self.latch = estop_latch or EStopLatch()
        self.protocol = AsciiBracketProtocol()
        self.dry_run = bool(dry_run)
        self.require_armed = bool(require_armed)
        self._pose = {"pan_deg": 90, "tilt_deg": 90, "speed": 40}
        self._requested_pose: dict[str, Any] = dict(self._pose)
        self._dispatched_pose: dict[str, Any] | None = None
        self._confirmed_pose: dict[str, Any] | None = None
        self._face_mood = "calm"
        self._tx_log: deque[str] = deque(maxlen=500)
        self.latch.register_stop("jp01_motion", lambda: self._tx_log.append("STOP\n"))

    def observe(self) -> Mapping[str, Any]:
        return {
            "embodiment": self.name,
            "dry_run": self.dry_run,
            "pose": dict(self._pose),
            "requested_pose": dict(self._requested_pose),
            "dispatched_pose": dict(self._dispatched_pose) if self._dispatched_pose is not None else None,
            "confirmed_pose": dict(self._confirmed_pose) if self._confirmed_pose is not None else None,
            "face_mood": self._face_mood,
            "estop": self.latch.status(),
            "tx_count": len(self._tx_log),
            "receipts_count": len(self.latch.recent_receipts(limit=200)),
        }

    def act(self, action: str, params: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        p = dict(params or {})
        if self.latch.engaged:
            rec = ActuatorReceipt(
                command_id=str(p.get("command_id") or f"jp01_{action}"),
                device_id=self.name,
                capability=action,
                state=ActuatorCommandState.REJECTED,
                boot_id=self.latch.boot_id,
                arm_epoch=self.latch.arm_epoch,
                reason=self.latch.refusal(),
                requested_pose=p,
            )
            self.latch.record_receipt(rec)
            return {"ok": False, "error": self.latch.refusal(), "receipt": rec.to_dict()}

        cmd = ActuatorCommand(
            device_id=self.name,
            capability=action,
            params=p,
            actor=str(p.get("actor") or "operator"),
            boot_id=str(p.get("boot_id") or self.latch.boot_id),
            arm_epoch=int(p.get("arm_epoch") or self.latch.arm_epoch),
            reason=str(p.get("reason") or action),
        )
        blocked = self.latch.validate_command(
            cmd,
            require_armed=self.require_armed,
            require_boot_match=bool(p.get("boot_id")),
            require_epoch_match=bool(p.get("arm_epoch")),
        )
        if blocked is not None:
            return {"ok": False, "error": blocked.reason, "receipt": blocked.to_dict()}

        if action == "head_move":
            pan = max(30, min(150, int(p.get("pan_deg", self._pose["pan_deg"]))))
            tilt = max(45, min(135, int(p.get("tilt_deg", self._pose["tilt_deg"]))))
            speed = max(5, min(100, int(p.get("speed", self._pose["speed"]))))
            target = {"pan_deg": pan, "tilt_deg": tilt, "speed": speed}
            self._requested_pose = dict(target)
            frame = self.protocol.encode({"header": "MJ", "args": [pan, tilt, speed]}).decode("utf-8")
            self._pose = dict(target)
            self._dispatched_pose = dict(target)
            # In dry_run mode, pose is never confirmed physically
            self._confirmed_pose = None
            self._tx_log.append(frame)
            rec = ActuatorReceipt(
                command_id=cmd.command_id,
                device_id=self.name,
                capability=action,
                state=ActuatorCommandState.DISPATCHED,
                boot_id=self.latch.boot_id,
                arm_epoch=self.latch.arm_epoch,
                reason="dry_run_frame_logged" if self.dry_run else "frame_dispatched",
                requested_pose=target,
                dispatched_pose=target,
                confirmed_pose=None,
            )
            self.latch.record_receipt(rec)
            return {
                "ok": True,
                "frame": frame.strip(),
                "pose": dict(self._pose),
                "dry_run": self.dry_run,
                "receipt": rec.to_dict(),
            }
        if action == "face_expression":
            mood = str(p.get("mood") or "calm")
            frame = self.protocol.encode({"header": "FN", "payload": mood}).decode("utf-8")
            self._face_mood = mood
            self._tx_log.append(frame)
            rec = ActuatorReceipt(
                command_id=cmd.command_id,
                device_id=self.name,
                capability=action,
                state=ActuatorCommandState.DISPATCHED,
                boot_id=self.latch.boot_id,
                arm_epoch=self.latch.arm_epoch,
                reason="dry_run_frame_logged" if self.dry_run else "frame_dispatched",
                requested_pose={"face_mood": mood},
                dispatched_pose={"face_mood": mood},
                confirmed_pose=None,
            )
            self.latch.record_receipt(rec)
            return {
                "ok": True,
                "frame": frame.strip(),
                "face_mood": mood,
                "dry_run": self.dry_run,
                "receipt": rec.to_dict(),
            }
        return {"ok": False, "error": f"unsupported_jp01_action:{action}"}

    def checkpoint(self) -> Mapping[str, Any]:
        return {"ok": True, "pose": dict(self._pose), "face_mood": self._face_mood}

    def pause(self, reason: str = "preempted") -> Mapping[str, Any]:
        return {"ok": True, "reason": reason, "pose": dict(self._pose)}

    def estop(self, reason: str = "operator") -> Mapping[str, Any]:
        self.latch.engage(reason, source="operator")
        return {"ok": True, "estop": self.latch.status()}


__all__ = ["JP01Embodiment"]
