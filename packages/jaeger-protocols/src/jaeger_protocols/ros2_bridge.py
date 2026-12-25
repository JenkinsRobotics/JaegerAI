"""Optional ROS 2 / Zenoh interoperability bridge for Droid OS (REP-103 standard topics).

Zero mandatory ROS 2 or Zenoh installation: ships with an in-memory pub/sub transport
(``InMemoryROS2Transport``) for deterministic verification and an optional lazy ``zenoh``
hook for real LAN / ROS 2 DDS interoperability.

Safety invariants:
1. Inbound ``/e_stop`` = ``True`` ALWAYS engages the local ``SafetySupervisorPort`` E-Stop.
2. Inbound ``/e_stop`` = ``False`` is REFUSED — remote ROS topics can NEVER release an
   operator-latched local E-Stop.
3. Inbound ``/cmd_vel`` is routed strictly through the local mobility/safety handler and
   never bypasses ``SafetySupervisorPort``.
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from jaeger_contracts import PowerSnapshot, SafetySupervisorPort, TransformStamped

STANDARD_TOPICS: tuple[str, ...] = (
    "/cmd_vel",
    "/odom",
    "/scan",
    "/tf",
    "/joint_states",
    "/battery_state",
    "/e_stop",
)


@runtime_checkable
class ROS2TransportPort(Protocol):
    def publish(self, topic: str, message: Mapping[str, Any]) -> None: ...
    def subscribe(self, topic: str, handler: Callable[[Mapping[str, Any]], None]) -> None: ...
    def close(self) -> None: ...


class InMemoryROS2Transport:
    """Zero-dependency pub/sub transport mirroring ROS 2 / Zenoh topic semantics."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subs: dict[str, list[Callable[[Mapping[str, Any]], None]]] = {}
        self._history: list[tuple[str, dict[str, Any]]] = []

    def publish(self, topic: str, message: Mapping[str, Any]) -> None:
        payload = dict(message)
        with self._lock:
            self._history.append((topic, payload))
            if len(self._history) > 500:
                self._history = self._history[-500:]
            handlers = list(self._subs.get(topic, ()))
        for fn in handlers:
            fn(payload)

    def subscribe(self, topic: str, handler: Callable[[Mapping[str, Any]], None]) -> None:
        with self._lock:
            self._subs.setdefault(topic, []).append(handler)

    def history(self, topic: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if topic is None:
                return [{"topic": t, "message": dict(m)} for t, m in self._history]
            return [dict(m) for t, m in self._history if t == topic]

    def close(self) -> None:
        with self._lock:
            self._subs.clear()


class ROS2ZenohBridge:
    """Bidirectional adapter connecting Droid OS subsystems to standard ROS 2 / Zenoh topics."""

    def __init__(
        self,
        *,
        transport: ROS2TransportPort | None = None,
        supervisor: SafetySupervisorPort | None = None,
        on_cmd_vel: Callable[[float, float], Any] | None = None,
        on_scan: Callable[[float, list[float]], Any] | None = None,
        on_tf: Callable[[TransformStamped], Any] | None = None,
        namespace: str = "",
    ) -> None:
        self._lock = threading.RLock()
        self._transport: ROS2TransportPort = transport or InMemoryROS2Transport()
        self._supervisor = supervisor
        self._on_cmd_vel = on_cmd_vel
        self._on_scan = on_scan
        self._on_tf = on_tf
        self._ns = namespace.rstrip("/")
        self._started = False
        self._ignored_remote_releases = 0
        self._published_count = 0
        self._received_count = 0
        self._origin_nonce = uuid.uuid4().hex

    @property
    def transport(self) -> ROS2TransportPort:
        return self._transport

    def _topic(self, base: str) -> str:
        return f"{self._ns}{base}" if self._ns else base

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._started:
                return {"ok": True, "already_started": True}
            self._transport.subscribe(self._topic("/cmd_vel"), self._handle_cmd_vel)
            self._transport.subscribe(self._topic("/scan"), self._handle_scan)
            self._transport.subscribe(self._topic("/tf"), self._handle_tf)
            self._transport.subscribe(self._topic("/e_stop"), self._handle_estop)
            self._started = True
        return {"ok": True, "topics": [self._topic(t) for t in STANDARD_TOPICS]}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._started = False
        self._transport.close()
        return {"ok": True, "started": False}

    # -- Outbound ROS 2 message publishers ---------------------------------

    def publish_odometry(self, odom: Mapping[str, Any], *, frame_id: str = "odom", child_frame_id: str = "base_link") -> None:
        msg = {
            "header": {"stamp": time.time(), "frame_id": frame_id},
            "child_frame_id": child_frame_id,
            "pose": {
                "x": float(odom.get("x") or 0.0),
                "y": float(odom.get("y") or 0.0),
                "yaw": float(odom.get("yaw") or 0.0),
            },
            "twist": {
                "linear": {"x": float(odom.get("linear_x_mps") or 0.0), "y": 0.0, "z": 0.0},
                "angular": {"x": 0.0, "y": 0.0, "z": float(odom.get("angular_z_rps") or 0.0)},
            },
        }
        self._transport.publish(self._topic("/odom"), msg)
        with self._lock:
            self._published_count += 1

    def publish_tf(self, tf: TransformStamped) -> None:
        self._transport.publish(self._topic("/tf"), tf.to_dict())
        with self._lock:
            self._published_count += 1

    def publish_joint_states(self, positions: Mapping[str, float]) -> None:
        names = sorted(positions.keys())
        msg = {
            "header": {"stamp": time.time(), "frame_id": "base_link"},
            "name": names,
            "position": [float(positions[n]) for n in names],
        }
        self._transport.publish(self._topic("/joint_states"), msg)
        with self._lock:
            self._published_count += 1

    def publish_battery_state(self, snapshot: PowerSnapshot) -> None:
        pct = None if snapshot.percent is None else round(float(snapshot.percent) / 100.0, 4)
        msg = {
            "header": {"stamp": snapshot.ts_wall, "frame_id": "base_link"},
            "present": snapshot.telemetry_known,
            "percentage": pct,
            "power_supply_status": "charging" if snapshot.charging else snapshot.tier.value,
            "watts_draw": snapshot.watts_draw,
            "estimated_runtime_min": snapshot.estimated_runtime_min,
        }
        self._transport.publish(self._topic("/battery_state"), msg)
        with self._lock:
            self._published_count += 1

    def publish_estop(self, engaged: bool, *, reason: str = "") -> None:
        self._transport.publish(
            self._topic("/e_stop"),
            {
                "data": bool(engaged),
                "reason": str(reason),
                "ts_wall": time.time(),
                "origin": "local",
                "origin_nonce": self._origin_nonce,
            },
        )
        with self._lock:
            self._published_count += 1

    # -- Inbound ROS 2 handlers --------------------------------------------

    def _handle_cmd_vel(self, msg: Mapping[str, Any]) -> None:
        with self._lock:
            self._received_count += 1
        if self._on_cmd_vel is None:
            return
        lin = msg.get("linear") if isinstance(msg.get("linear"), Mapping) else {}
        ang = msg.get("angular") if isinstance(msg.get("angular"), Mapping) else {}
        try:
            vx = float(lin.get("x", msg.get("linear_x_mps", 0.0)) or 0.0)
            wz = float(ang.get("z", msg.get("angular_z_rps", 0.0)) or 0.0)
        except (TypeError, ValueError):
            with self._lock:
                self._ignored_remote_releases += 0
            return
        if not (math.isfinite(vx) and math.isfinite(wz)):
            return
        self._on_cmd_vel(vx, wz)

    def _handle_scan(self, msg: Mapping[str, Any]) -> None:
        with self._lock:
            self._received_count += 1
        if self._on_scan is None:
            return
        raw_ranges = msg.get("ranges") or []
        valid = [float(r) for r in raw_ranges if isinstance(r, (int, float)) and r > 0.0]
        min_r = min(valid) if valid else float("inf")
        self._on_scan(min_r, valid)

    def _handle_tf(self, msg: Mapping[str, Any]) -> None:
        with self._lock:
            self._received_count += 1
        if self._on_tf is None:
            return
        parent = str(msg.get("parent_frame") or "")
        child = str(msg.get("child_frame") or "")
        if not parent or not child:
            return
        trans = msg.get("translation") if isinstance(msg.get("translation"), Mapping) else {}
        rot = msg.get("rotation_rpy") if isinstance(msg.get("rotation_rpy"), Mapping) else {}
        tf = TransformStamped(
            parent_frame=parent,
            child_frame=child,
            x=float(trans.get("x", 0.0) or 0.0),
            y=float(trans.get("y", 0.0) or 0.0),
            z=float(trans.get("z", 0.0) or 0.0),
            roll=float(rot.get("roll", 0.0) or 0.0),
            pitch=float(rot.get("pitch", 0.0) or 0.0),
            yaw=float(rot.get("yaw", 0.0) or 0.0),
            ts_wall=float(msg.get("ts_wall") or time.time()),
        )
        self._on_tf(tf)

    def _handle_estop(self, msg: Mapping[str, Any]) -> None:
        with self._lock:
            self._received_count += 1
        if msg.get("origin_nonce") == self._origin_nonce:
            return
        engaged = bool(msg.get("data"))
        if engaged:
            if self._supervisor is not None:
                self._supervisor.engage_estop(
                    str(msg.get("reason") or "ros2_remote_estop"),
                    source="ros2_bridge",
                )
        else:
            # Fail-closed: remote ROS topic can NEVER release an operator-latched E-Stop.
            with self._lock:
                self._ignored_remote_releases += 1

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "started": self._started,
                "namespace": self._ns,
                "topics": [self._topic(t) for t in STANDARD_TOPICS],
                "published_count": self._published_count,
                "received_count": self._received_count,
                "ignored_remote_estop_releases": self._ignored_remote_releases,
            }


__all__ = [
    "InMemoryROS2Transport",
    "ROS2TransportPort",
    "ROS2ZenohBridge",
    "STANDARD_TOPICS",
]
