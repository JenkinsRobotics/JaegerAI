"""Out-of-band Safety Supervisor Daemon with 250 ms dead-man heartbeat watchdog.

Executes physical actuator gating, boot/arm-epoch fencing, forbidden-command checks,
and independent dead-man watchdog stopping cleanly separated from LLM cognition and
the Gateway event loop. Can run either in-process (for embedded tests and single-node
startups) or as a dedicated standalone OS process via ``python -m jaeger_hardware.safety_supervisor``
serving JSON-line commands over a Unix domain socket.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from jaeger_contracts import (
    ActuatorCommand,
    ActuatorCommandState,
    ActuatorDriverPort,
    ActuatorReceipt,
    MobilityDriverPort,
)

from .safety import EStopLatch

import logging
logger = logging.getLogger(__name__)

FORBIDDEN_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "pwm",
        "raw_pwm",
        "duty_cycle",
        "register_write",
        "direct_motor_voltage",
        "bypass_safety",
        "raw_serial",
    }
)


class SafetySupervisorDaemon:
    """Independent safety supervisor owning hardware E-Stop, dead-man watchdog, and actuator dispatch."""

    def __init__(
        self,
        *,
        estop_latch: EStopLatch | None = None,
        state_path: Path | str | None = None,
        receipt_log_path: Path | str | None = None,
        watchdog_timeout_s: float = 0.25,
        latch_estop_on_watchdog: bool = False,
        on_watchdog_trip: Callable[[str], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._clock = clock or time.monotonic
        self._estop = estop_latch or EStopLatch(
            state_path=state_path,
            receipt_log_path=receipt_log_path,
            auto_arm=False,
        )
        self._watchdog_timeout_s = max(0.05, float(watchdog_timeout_s))
        self._latch_estop_on_watchdog = bool(latch_estop_on_watchdog)
        self._on_watchdog_trip = on_watchdog_trip

        self._actuators: dict[str, ActuatorDriverPort] = {}
        self._mobility: dict[str, MobilityDriverPort] = {}
        self._dispatch_lock = threading.RLock()

        self._watchdog_running = False
        self._watchdog_thread: threading.Thread | None = None
        self._watchdog_stop = threading.Event()
        self._last_heartbeat_mono: float | None = None
        self._last_heartbeat_source: str = ""
        self._watchdog_tripped = False
        self._watchdog_trip_count = 0
        self._last_trip_reason = ""
        self._last_trip_ts_wall: float | None = None
        self._halt_count = 0

        # Register L1 emergency halt hook on the shared E-Stop latch
        self._estop.register_stop("safety_supervisor_all_actuators", self._estop_halt_callback)

    @property
    def estop_latch(self) -> EStopLatch:
        return self._estop

    @property
    def boot_id(self) -> str:
        return self._estop.boot_id

    @property
    def arm_epoch(self) -> int:
        return self._estop.arm_epoch

    @property
    def armed(self) -> bool:
        return self._estop.armed and not self._watchdog_tripped

    @property
    def watchdog_tripped(self) -> bool:
        with self._lock:
            return self._watchdog_tripped

    def register_actuator(self, driver: ActuatorDriverPort) -> None:
        dev_id = driver.descriptor.device_id
        with self._lock:
            self._actuators[dev_id] = driver

    def register_mobility(self, driver: MobilityDriverPort) -> None:
        dev_id = driver.descriptor.device_id
        with self._lock:
            self._mobility[dev_id] = driver

    def unregister_device(self, device_id: str) -> None:
        with self._lock:
            self._actuators.pop(device_id, None)
            self._mobility.pop(device_id, None)

    def start_watchdog(self) -> dict[str, Any]:
        """Start the independent dead-man heartbeat monitor thread."""
        with self._lock:
            if self._watchdog_running:
                return {"ok": True, "already_running": True, "timeout_s": self._watchdog_timeout_s}
            self._watchdog_stop.clear()
            self._last_heartbeat_mono = self._clock()
            self._watchdog_running = True
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop,
                name="jaeger-safety-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()
            return {"ok": True, "running": True, "timeout_s": self._watchdog_timeout_s}

    def stop_watchdog(self) -> dict[str, Any]:
        with self._lock:
            if not self._watchdog_running:
                return {"ok": True, "running": False}
            self._watchdog_running = False
            self._watchdog_stop.set()
            th = self._watchdog_thread
            self._watchdog_thread = None
        if th is not None:
            th.join(timeout=1.0)
        return {"ok": True, "running": False}

    def _watchdog_loop(self) -> None:
        poll_s = max(0.01, min(0.04, self._watchdog_timeout_s / 5.0))
        while not self._watchdog_stop.is_set():
            self.check_watchdog()
            self._watchdog_stop.wait(poll_s)

    def check_watchdog(self, *, now_mono: float | None = None) -> bool:
        """Evaluate dead-man heartbeat freshness. Returns True if a trip occurred."""
        now = self._clock() if now_mono is None else float(now_mono)
        should_trip = False
        elapsed = 0.0
        with self._lock:
            if not self._estop.armed:
                return False
            if self._last_heartbeat_mono is None:
                return False
            elapsed = now - self._last_heartbeat_mono
            if elapsed > self._watchdog_timeout_s and not self._watchdog_tripped:
                self._watchdog_tripped = True
                self._watchdog_trip_count += 1
                self._last_trip_reason = f"watchdog_timeout:{elapsed*1000.0:.1f}ms"
                self._last_trip_ts_wall = time.time()
                should_trip = True
        if not should_trip:
            return False

        reason = self._last_trip_reason
        self.halt_all(reason=reason)
        if self._latch_estop_on_watchdog:
            self._estop.engage(reason, source="safety_watchdog")
        else:
            self._estop.disarm(reason=reason)
        if self._on_watchdog_trip is not None:
            try:
                self._on_watchdog_trip(reason)
            except Exception as exc:  # noqa: BLE001
                logger.debug("check_watchdog: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                print(f"[safety-supervisor] watchdog callback raised: {exc}", file=sys.stderr, flush=True)
        return True

    def heartbeat(self, source: str = "gateway") -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            self._last_heartbeat_mono = now
            self._last_heartbeat_source = str(source or "gateway")
            return {
                "ok": True,
                "source": self._last_heartbeat_source,
                "ts_mono": now,
                "boot_id": self._estop.boot_id,
                "arm_epoch": self._estop.arm_epoch,
                "armed": self.armed,
                "estop_engaged": self._estop.engaged,
                "watchdog_tripped": self._watchdog_tripped,
            }

    def engage_estop(self, reason: str, *, source: str = "operator") -> dict[str, Any]:
        self._estop.engage(reason, source=source)
        # _estop_halt_callback fires automatically on new latch; ensure drivers are halted even on re-latch.
        self.halt_all(reason=f"estop:{reason}")
        return self.status()

    def release_estop(self, *, source: str = "operator") -> dict[str, Any]:
        self._estop.release(source=source)
        return self.status()

    def arm(self, *, source: str = "operator") -> dict[str, Any]:
        with self._lock:
            self._watchdog_tripped = False
            self._last_heartbeat_mono = self._clock()
            self._last_heartbeat_source = str(source or "operator")
            res = self._estop.arm(source=source)
        return {**self.status(), "latch": res}

    def disarm(self, *, reason: str = "operator") -> dict[str, Any]:
        self.halt_all(reason=f"disarm:{reason}")
        res = self._estop.disarm(reason=reason)
        return {**self.status(), "latch": res}

    def _estop_halt_callback(self) -> None:
        self.halt_all(reason="estop_latch")

    def halt_all(self, *, reason: str = "safe_stop") -> list[ActuatorReceipt]:
        """Independently stop every registered actuator and mobility driver."""
        with self._dispatch_lock:
            with self._lock:
                actuators = list(self._actuators.items())
                mobility = list(self._mobility.items())
                self._halt_count += 1
            receipts: list[ActuatorReceipt] = []
            for dev_id, drv in actuators:
                try:
                    rec = drv.safe_stop(reason=reason)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("halt_all: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    rec = ActuatorReceipt(
                        command_id=f"halt_{dev_id}",
                        device_id=dev_id,
                        capability="halt",
                        state=ActuatorCommandState.FAULT,
                        boot_id=self._estop.boot_id,
                        arm_epoch=self._estop.arm_epoch,
                        reason=f"safe_stop_error:{exc}",
                    )
                self._estop.record_receipt(rec)
                receipts.append(rec)
            for dev_id, drv in mobility:
                try:
                    rec = drv.emergency_halt(reason=reason)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("halt_all: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    rec = ActuatorReceipt(
                        command_id=f"halt_{dev_id}",
                        device_id=dev_id,
                        capability="emergency_halt",
                        state=ActuatorCommandState.FAULT,
                        boot_id=self._estop.boot_id,
                        arm_epoch=self._estop.arm_epoch,
                        reason=f"emergency_halt_error:{exc}",
                    )
                self._estop.record_receipt(rec)
                receipts.append(rec)
            return receipts

    def dispatch(self, command: ActuatorCommand) -> ActuatorReceipt:
        """Validate safety invariants and dispatch a bounded command to a registered actuator."""
        # 1. Check forbidden raw/unsafe fields first (fail-closed regardless of arm state)
        bad_keys = sorted(k for k in command.params.keys() if str(k).lower() in FORBIDDEN_PARAM_KEYS)
        if bad_keys:
            rec = ActuatorReceipt(
                command_id=command.command_id,
                device_id=command.device_id,
                capability=command.capability,
                state=ActuatorCommandState.REJECTED,
                boot_id=self._estop.boot_id,
                arm_epoch=self._estop.arm_epoch,
                reason=f"forbidden_raw_params:{','.join(bad_keys)}",
                requested_pose=dict(command.params),
            )
            self._estop.record_receipt(rec)
            return rec

        # 2. Enforce dead-man watchdog freshness before actuation
        if self.check_watchdog() or self._watchdog_tripped:
            rec = ActuatorReceipt(
                command_id=command.command_id,
                device_id=command.device_id,
                capability=command.capability,
                state=ActuatorCommandState.REJECTED,
                boot_id=self._estop.boot_id,
                arm_epoch=self._estop.arm_epoch,
                reason=self._last_trip_reason or "watchdog_tripped",
                requested_pose=dict(command.params),
            )
            self._estop.record_receipt(rec)
            return rec

        # 3. Validate E-Stop, armed state, boot_id, arm_epoch, and expiry
        rejected = self._estop.validate_command(
            command,
            require_armed=True,
            require_boot_match=True,
            require_epoch_match=True,
        )
        if rejected is not None:
            return rejected

        # 4. Require explicit boot_id & arm_epoch on supervisor-gated commands
        if not command.boot_id or command.arm_epoch <= 0:
            rec = ActuatorReceipt(
                command_id=command.command_id,
                device_id=command.device_id,
                capability=command.capability,
                state=ActuatorCommandState.REJECTED,
                boot_id=self._estop.boot_id,
                arm_epoch=self._estop.arm_epoch,
                reason="missing_boot_or_arm_fence",
                requested_pose=dict(command.params),
            )
            self._estop.record_receipt(rec)
            return rec

        # 5. Serialize final safety re-check + driver dispatch against halt_all() / E-Stop
        with self._dispatch_lock:
            if self._watchdog_tripped:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._estop.boot_id,
                    arm_epoch=self._estop.arm_epoch,
                    reason=self._last_trip_reason or "watchdog_tripped",
                    requested_pose=dict(command.params),
                )
                self._estop.record_receipt(rec)
                return rec
            rejected = self._estop.validate_command(
                command,
                require_armed=True,
                require_boot_match=True,
                require_epoch_match=True,
            )
            if rejected is not None:
                return rejected
            with self._lock:
                act_drv = self._actuators.get(command.device_id)
                mob_drv = self._mobility.get(command.device_id)

            if act_drv is None and mob_drv is None:
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=self._estop.boot_id,
                    arm_epoch=self._estop.arm_epoch,
                    reason=f"unknown_device:{command.device_id}",
                    requested_pose=dict(command.params),
                )
                self._estop.record_receipt(rec)
                return rec

            # 6. Dispatch synchronously to driver and record immutable receipt
            try:
                if act_drv is not None:
                    rec = act_drv.execute(command)
                else:
                    assert mob_drv is not None
                    linear_x = float(command.params.get("linear_x_mps", 0.0))
                    angular_z = float(command.params.get("angular_z_rps", 0.0))
                    rec = mob_drv.set_velocity(linear_x, angular_z, command=command)
            except Exception as exc:  # noqa: BLE001
                logger.debug("dispatch: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                rec = ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=command.device_id,
                capability=command.capability,
                state=ActuatorCommandState.FAULT,
                boot_id=self._estop.boot_id,
                arm_epoch=self._estop.arm_epoch,
                reason=f"driver_exception:{exc}",
                requested_pose=dict(command.params),
            )
        self._estop.record_receipt(rec)
        return rec

    def status(self) -> dict[str, Any]:
        with self._lock:
            hb_age_ms: float | None = None
            if self._last_heartbeat_mono is not None:
                hb_age_ms = round(max(0.0, (self._clock() - self._last_heartbeat_mono) * 1000.0), 1)
            latch = self._estop.status()
            return {
                "boot_id": self._estop.boot_id,
                "arm_epoch": self._estop.arm_epoch,
                "estop_engaged": latch["engaged"],
                "estop_reason": latch["reason"],
                "estop_source": latch["source"],
                "armed": latch["armed"] and not self._watchdog_tripped,
                "persisted": latch["persisted"],
                "watchdog": {
                    "running": self._watchdog_running,
                    "timeout_s": self._watchdog_timeout_s,
                    "tripped": self._watchdog_tripped,
                    "trip_count": self._watchdog_trip_count,
                    "last_trip_reason": self._last_trip_reason,
                    "last_trip_ts_wall": self._last_trip_ts_wall,
                    "last_heartbeat_source": self._last_heartbeat_source,
                    "heartbeat_age_ms": hb_age_ms,
                },
                "registered_actuators": sorted(self._actuators.keys()),
                "registered_mobility": sorted(self._mobility.keys()),
                "halt_count": self._halt_count,
                "recent_receipts": self._estop.recent_receipts(limit=10),
            }

    def handle_rpc(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Handle a single JSON-line IPC request for out-of-process daemon mode."""
        op = str(payload.get("op") or "").strip().lower()
        if op == "status":
            return {"ok": True, **self.status()}
        if op == "heartbeat":
            return self.heartbeat(source=str(payload.get("source") or "gateway"))
        if op == "engage_estop":
            return {
                "ok": True,
                **self.engage_estop(
                    str(payload.get("reason") or "rpc_estop"),
                    source=str(payload.get("source") or "operator"),
                ),
            }
        if op == "release_estop":
            try:
                return {"ok": True, **self.release_estop(source=str(payload.get("source") or ""))}
            except PermissionError as exc:
                return {"ok": False, "error": str(exc)}
        if op == "arm":
            try:
                return {"ok": True, **self.arm(source=str(payload.get("source") or ""))}
            except (PermissionError, RuntimeError) as exc:
                return {"ok": False, "error": str(exc)}
        if op == "disarm":
            return {"ok": True, **self.disarm(reason=str(payload.get("reason") or "operator"))}
        if op == "dispatch":
            raw_cmd = payload.get("command")
            if not isinstance(raw_cmd, Mapping):
                return {"ok": False, "error": "missing command"}
            cmd = ActuatorCommand(
                command_id=str(raw_cmd.get("command_id") or f"cmd_{int(time.time()*1000)}"),
                device_id=str(raw_cmd.get("device_id") or ""),
                capability=str(raw_cmd.get("capability") or ""),
                params=dict(raw_cmd.get("params") or {}),
                actor=str(raw_cmd.get("actor") or "agent"),
                boot_id=str(raw_cmd.get("boot_id") or ""),
                arm_epoch=int(raw_cmd.get("arm_epoch") or 0),
                reason=str(raw_cmd.get("reason") or ""),
                priority=int(raw_cmd.get("priority") or 1),
                issued_at=float(raw_cmd.get("issued_at") or time.time()),
                expires_at=float(raw_cmd.get("expires_at") or (time.time() + 1.0)),
            )
            return self.dispatch(cmd).to_dict()
        return {"ok": False, "error": f"unknown op: {op}"}


class SafetySupervisorSocketServer:
    """Out-of-process Unix-domain JSON-line server wrapping ``SafetySupervisorDaemon``."""

    def __init__(self, daemon: SafetySupervisorDaemon, socket_path: Path | str) -> None:
        self._daemon = daemon
        self._socket_path = Path(socket_path).expanduser()
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> Path:
        self._socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self._socket_path.exists():
            self._socket_path.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self._socket_path))
        os.chmod(self._socket_path, 0o600)
        srv.listen(8)
        srv.settimeout(0.2)
        self._sock = srv
        self._daemon.start_watchdog()
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_loop, name="jaeger-safety-ipc", daemon=True)
        self._thread.start()
        return self._socket_path

    def _serve_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout as exc:
                logger.debug("_serve_loop: suppressed %s: %s", type(exc).__name__, exc)
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(1.0)
                    data = b""
                    while b"\n" not in data and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    try:
                        req = json.loads(data.decode("utf-8").strip())
                        resp = self._daemon.handle_rpc(req if isinstance(req, Mapping) else {})
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("_serve_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                        resp = {"ok": False, "error": str(exc)}
                    conn.sendall((json.dumps(resp, separators=(",", ":")) + "\n").encode("utf-8"))
                except OSError as exc:
                    print(f"[safety-supervisor] ipc connection error: {exc}", file=sys.stderr, flush=True)
                    continue

    def stop(self) -> None:
        self._stop.set()
        self._daemon.stop_watchdog()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError as exc:
                logger.debug("stop: suppressed %s: %s", type(exc).__name__, exc)
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._socket_path.exists():
            try:
                self._socket_path.unlink()
            except OSError as exc:
                logger.debug("stop: suppressed %s: %s", type(exc).__name__, exc)


def send_supervisor_rpc(socket_path: Path | str, payload: Mapping[str, Any], *, timeout_s: float = 1.0) -> dict[str, Any]:
    """Send a single JSON-line IPC request to an out-of-process ``SafetySupervisorSocketServer``."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout_s)
        sock.connect(str(Path(socket_path).expanduser()))
        sock.sendall((json.dumps(dict(payload), separators=(",", ":")) + "\n").encode("utf-8"))
        data = b""
        while b"\n" not in data and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode("utf-8").strip()) if data else {"ok": False, "error": "empty_response"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jaeger Droid OS out-of-band Safety Supervisor Daemon")
    parser.add_argument("--state-dir", required=True, help="Directory for durable estop.lock & receipts")
    parser.add_argument("--socket", required=True, help="Unix domain socket path for IPC")
    parser.add_argument("--watchdog-ms", type=int, default=250, help="Dead-man watchdog timeout in ms")
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir).expanduser()
    daemon = SafetySupervisorDaemon(
        state_path=state_dir / "estop.lock",
        receipt_log_path=state_dir / "actuator_receipts.jsonl",
        watchdog_timeout_s=max(0.05, args.watchdog_ms / 1000.0),
    )
    server = SafetySupervisorSocketServer(daemon, args.socket)
    server.start()
    print(f"[safety-supervisor] listening on {args.socket} (boot_id={daemon.boot_id})", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt as exc:
        logger.debug("main: suppressed %s: %s", type(exc).__name__, exc)
    finally:
        server.stop()
    return 0


__all__ = [
    "FORBIDDEN_PARAM_KEYS",
    "SafetySupervisorDaemon",
    "SafetySupervisorSocketServer",
    "send_supervisor_rpc",
]

if __name__ == "__main__":
    raise SystemExit(main())
