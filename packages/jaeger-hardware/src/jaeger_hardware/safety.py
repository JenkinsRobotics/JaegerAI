"""Durable L2 system E-Stop latch, boot/arm-epoch fencing, and immutable receipt ledger.

Key Droid OS safety invariants:
1. Engaging E-Stop persists atomically (tmp + fsync + replace) when ``state_path`` is set,
   so process crashes or restarts NEVER silently clear a latched E-Stop.
2. Engaging E-Stop immediately fires all registered L1 node stop callbacks and invalidates
   the current ``arm_epoch``, blocking every pending or racing actuator command.
3. Releasing E-Stop requires explicit ``source="operator"`` (and optional confirmation token)
   and ALWAYS leaves physical actuators DISARMED until a separate explicit ``arm()`` call.
4. Actuator commands are NEVER persisted as a replayable queue — only immutable audit
   receipts are recorded so rebooting or reconnecting can never trigger stale movement.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from jaeger_contracts import ActuatorCommand, ActuatorCommandState, ActuatorReceipt
import logging

logger = logging.getLogger(__name__)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
    raw = json.dumps(dict(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    with open(tmp, "wb") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class EStopLatch:
    """Durable, process-restart-safe L2 E-Stop latch with boot_id and arm_epoch fencing."""

    def __init__(
        self,
        *,
        state_path: Path | str | None = None,
        receipt_log_path: Path | str | None = None,
        boot_id: str | None = None,
        auto_arm: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._state_path = Path(state_path).expanduser() if state_path is not None else None
        self._receipt_log_path = Path(receipt_log_path).expanduser() if receipt_log_path is not None else None
        self._boot_id = (boot_id or f"boot_{uuid.uuid4().hex[:12]}").strip()
        self._engaged = False
        self._reason = ""
        self._source = ""
        self._since: float | None = None
        self._engaged_at_wall: float | None = None
        self._armed = bool(auto_arm)
        self._arm_epoch = 1 if auto_arm else 0
        self._stops: list[tuple[str, Callable[[], None]]] = []
        self._receipts: list[dict[str, Any]] = []
        self._load_persisted_state()

    def _load_persisted_state(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            # Corrupt lock file fails CLOSED (stay latched and disarmed)
            logger.debug("_load_persisted_state: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            self._engaged = True
            self._reason = "corrupt_estop_lock_fail_closed"
            self._source = "safety_boot"
            self._since = time.monotonic()
            self._engaged_at_wall = time.time()
            self._armed = False
            return
        if isinstance(data, Mapping):
            self._arm_epoch = max(self._arm_epoch, int(data.get("arm_epoch") or 0))
            if bool(data.get("engaged")):
                self._engaged = True
                self._reason = str(data.get("reason") or "persisted_estop")
                self._source = str(data.get("source") or "persisted")
                self._since = time.monotonic()
                self._engaged_at_wall = float(data.get("engaged_at_wall") or time.time())
                self._armed = False
            else:
                # Cold boot NEVER auto-arms physical actuators from persisted state
                self._engaged = False
                self._armed = False

    def _persist_locked(self) -> None:
        if self._state_path is None:
            return
        payload = {
            "engaged": self._engaged,
            "reason": self._reason,
            "source": self._source,
            "engaged_at_wall": self._engaged_at_wall,
            "boot_id": self._boot_id,
            "arm_epoch": self._arm_epoch,
            "armed": self._armed,
            "updated_at": time.time(),
        }
        try:
            _atomic_write_json(self._state_path, payload)
        except Exception as exc:  # noqa: BLE001
            logger.debug("_persist_locked: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            print(f"[estop] failed to persist latch state: {exc}", file=sys.stderr, flush=True)

    @property
    def boot_id(self) -> str:
        return self._boot_id

    @property
    def arm_epoch(self) -> int:
        with self._lock:
            return self._arm_epoch

    @property
    def armed(self) -> bool:
        with self._lock:
            return self._armed and not self._engaged

    @property
    def engaged(self) -> bool:
        with self._lock:
            return self._engaged

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "engaged": self._engaged,
                "armed": self._armed and not self._engaged,
                "boot_id": self._boot_id,
                "arm_epoch": self._arm_epoch,
                "reason": self._reason,
                "source": self._source,
                "persisted": self._state_path is not None,
                "state_path": str(self._state_path) if self._state_path is not None else "",
                "engaged_at_wall": self._engaged_at_wall,
                "since_s": (
                    round(time.monotonic() - self._since, 1)
                    if self._engaged and self._since is not None
                    else 0.0
                ),
            }

    def refusal(self) -> str:
        s = self.status()
        return (
            f"e-stop latched ({s['reason'] or 'no reason recorded'}, "
            f"source={s['source'] or 'unknown'}) — motion refused; "
            "release requires an explicit operator action"
        )

    def register_stop(self, name: str, stop_fn: Callable[[], None]) -> None:
        with self._lock:
            self._stops.append((name, stop_fn))

    def engage(self, reason: str, *, source: str = "operator") -> None:
        with self._lock:
            already = self._engaged
            self._engaged = True
            self._armed = False
            self._arm_epoch += 1
            if not already:
                self._reason = str(reason or "operator_estop")
                self._source = str(source or "operator")
                self._since = time.monotonic()
                self._engaged_at_wall = time.time()
            self._persist_locked()
            stops = list(self._stops)
        if already:
            return
        for name, stop_fn in stops:
            try:
                stop_fn()
            except Exception as exc:  # noqa: BLE001
                logger.debug("engage: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                print(f"[estop] L1 stop for {name} raised: {exc}", file=sys.stderr, flush=True)

    def release(self, *, source: str = "operator") -> dict[str, Any]:
        if source != "operator":
            raise PermissionError(
                f"e-stop release denied for source={source!r} — only the operator releases the latch"
            )
        with self._lock:
            self._engaged = False
            self._reason = ""
            self._source = ""
            self._since = None
            self._engaged_at_wall = None
            # Releasing E-Stop NEVER automatically re-arms physical actuators.
            self._armed = False
            self._arm_epoch += 1
            self._persist_locked()
            return self.status()

    def arm(self, *, source: str = "operator") -> dict[str, Any]:
        """Explicitly arm physical actuation after verifying E-Stop is clear."""
        if source != "operator":
            raise PermissionError(
                f"motion arming denied for source={source!r} — only the operator can arm actuators"
            )
        with self._lock:
            if self._engaged:
                raise RuntimeError(self.refusal())
            self._armed = True
            self._arm_epoch += 1
            self._persist_locked()
            return self.status()

    def disarm(self, *, reason: str = "operator") -> dict[str, Any]:
        """Disarm motion without engaging emergency stop (e.g. standby / maintenance)."""
        with self._lock:
            self._armed = False
            self._arm_epoch += 1
            self._persist_locked()
            snap = self.status()
            snap["disarm_reason"] = reason
            return snap

    def validate_command(
        self,
        command: ActuatorCommand,
        *,
        require_armed: bool = True,
        require_boot_match: bool = True,
        require_epoch_match: bool = True,
        now: float | None = None,
    ) -> ActuatorReceipt | None:
        """Check E-Stop, arm state, boot_id, arm_epoch, and expiry right before dispatch.

        Returns a rejected/expired ``ActuatorReceipt`` if blocked, or ``None`` if cleared.
        """
        with self._lock:
            if self._engaged:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._boot_id,
                    arm_epoch=self._arm_epoch,
                    reason=f"estop_latched:{self._reason}",
                    requested_pose=dict(command.params),
                )
                self.record_receipt(rec)
                return rec
            if require_armed and not self._armed:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._boot_id,
                    arm_epoch=self._arm_epoch,
                    reason="motion_disarmed",
                    requested_pose=dict(command.params),
                )
                self.record_receipt(rec)
                return rec
            if require_boot_match and command.boot_id != self._boot_id:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._boot_id,
                    arm_epoch=self._arm_epoch,
                    reason=f"boot_id_mismatch:{command.boot_id}!={self._boot_id}",
                    requested_pose=dict(command.params),
                )
                self.record_receipt(rec)
                return rec
            if require_epoch_match and command.arm_epoch != self._arm_epoch:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._boot_id,
                    arm_epoch=self._arm_epoch,
                    reason=f"arm_epoch_mismatch:{command.arm_epoch}!={self._arm_epoch}",
                    requested_pose=dict(command.params),
                )
                self.record_receipt(rec)
                return rec
            if command.is_expired(now=now):
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.EXPIRED,
                    boot_id=self._boot_id,
                    arm_epoch=self._arm_epoch,
                    reason="command_expired",
                    requested_pose=dict(command.params),
                )
                self.record_receipt(rec)
                return rec
        return None

    def record_receipt(self, receipt: ActuatorReceipt) -> dict[str, Any]:
        """Append an immutable command receipt (never a replayable command queue)."""
        item = receipt.to_dict()
        with self._lock:
            self._receipts.append(item)
            if len(self._receipts) > 200:
                self._receipts = self._receipts[-200:]
            if self._receipt_log_path is not None:
                try:
                    self._receipt_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(self._receipt_log_path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(item, separators=(",", ":")) + "\n")
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        return item

    def recent_receipts(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._receipts[-max(1, int(limit)) :])


__all__ = ["EStopLatch"]
