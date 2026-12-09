"""Chassis-independent Droid OS & Hive Mind wire dataclasses and Protocol ports.

Zero runtime dependencies (stdlib only). Defines the strict contracts shared across
``jaeger-hardware``, ``jaeger-droid``, ``jaeger-vision``, ``jaeger-cognition``,
``jaeger-protocols``, and ``jaeger-gateway`` without ever referencing any specific
physical chassis, animatronic model, or host vendor.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable


class DroidPowerTier(str, Enum):
    NORMAL = "normal"
    ECO = "eco"
    LOW_POWER = "low_power"
    CRITICAL_SHUTDOWN = "critical_shutdown"
    UNKNOWN = "unknown"


class ActuatorCommandState(str, Enum):
    """Distinct lifecycle states for physical actuator commands.

    A dispatched wire command is NEVER equated with a physically confirmed pose.
    """

    REQUESTED = "requested"
    ACCEPTED = "accepted"
    DISPATCHED = "dispatched"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    FAULT = "fault"
    EXPIRED = "expired"


class DeviceHealthState(str, Enum):
    READY = "ready"
    DEGRADED = "degraded"
    OFFLINE = "offline"
    UNSUPPORTED = "unsupported"
    DISARMED = "disarmed"
    PASSIVE = "passive"


@dataclass(frozen=True)
class SensorPacket:
    """Normalized multimodal observation envelope with provenance, freshness, and privacy class."""

    device_id: str
    modality: str  # "vision" | "audio" | "lidar" | "imu" | "proximity" | "power" | "tactile"
    payload: Mapping[str, Any] = field(default_factory=dict)
    node_id: str = "local"
    boot_id: str = ""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    ts_mono: float = field(default_factory=time.monotonic)
    ts_wall: float = field(default_factory=time.time)
    ttl_s: float = 10.0
    confidence: float = 1.0
    privacy_class: str = "derived"  # "derived" | "raw_ephemeral" | "restricted"

    def is_stale(self, *, now_mono: float | None = None) -> bool:
        now = time.monotonic() if now_mono is None else now_mono
        return (now - self.ts_mono) > max(0.0, float(self.ttl_s))

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "node_id": self.node_id,
            "boot_id": self.boot_id,
            "device_id": self.device_id,
            "modality": self.modality,
            "ts_mono": self.ts_mono,
            "ts_wall": self.ts_wall,
            "ttl_s": self.ttl_s,
            "confidence": self.confidence,
            "privacy_class": self.privacy_class,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class ActuatorCommand:
    """Typed, epoch-fenced, bounded actuation request (never raw PWM or replayable queue)."""

    device_id: str
    capability: str
    params: Mapping[str, Any] = field(default_factory=dict)
    actor: str = "agent"
    boot_id: str = ""
    arm_epoch: int = 0
    reason: str = ""
    priority: int = 1
    command_id: str = field(default_factory=lambda: f"cmd_{uuid.uuid4().hex[:12]}")
    issued_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 2.0)

    def is_expired(self, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        return ts > self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "device_id": self.device_id,
            "capability": self.capability,
            "actor": self.actor,
            "boot_id": self.boot_id,
            "arm_epoch": self.arm_epoch,
            "params": dict(self.params),
            "reason": self.reason,
            "priority": self.priority,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class ActuatorReceipt:
    """Immutable audit receipt recording requested, dispatched, and confirmed pose independently."""

    command_id: str
    device_id: str
    capability: str
    state: ActuatorCommandState
    boot_id: str = ""
    arm_epoch: int = 0
    reason: str = ""
    requested_pose: Mapping[str, Any] | None = None
    dispatched_pose: Mapping[str, Any] | None = None
    confirmed_pose: Mapping[str, Any] | None = None
    ts_mono: float = field(default_factory=time.monotonic)
    ts_wall: float = field(default_factory=time.time)

    @property
    def ok(self) -> bool:
        return self.state in (
            ActuatorCommandState.ACCEPTED,
            ActuatorCommandState.DISPATCHED,
            ActuatorCommandState.CONFIRMED,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "command_id": self.command_id,
            "device_id": self.device_id,
            "capability": self.capability,
            "state": self.state.value,
            "boot_id": self.boot_id,
            "arm_epoch": self.arm_epoch,
            "reason": self.reason,
            "requested_pose": dict(self.requested_pose) if self.requested_pose is not None else None,
            "dispatched_pose": dict(self.dispatched_pose) if self.dispatched_pose is not None else None,
            "confirmed_pose": dict(self.confirmed_pose) if self.confirmed_pose is not None else None,
            "ts_mono": self.ts_mono,
            "ts_wall": self.ts_wall,
        }


@dataclass(frozen=True)
class DeviceDescriptor:
    """Chassis-agnostic device declaration and live health descriptor."""

    device_id: str
    kind: str  # "camera" | "ptz" | "audio" | "bust" | "mobility" | "power" | "indicator" | "hid" | "lidar"
    driver: str
    label: str = ""
    capabilities: tuple[str, ...] = ()
    status: DeviceHealthState = DeviceHealthState.OFFLINE
    simulated: bool = False
    requires_arm: bool = False
    limits: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "kind": self.kind,
            "driver": self.driver,
            "label": self.label or self.device_id,
            "capabilities": list(self.capabilities),
            "status": self.status.value,
            "simulated": self.simulated,
            "requires_arm": self.requires_arm,
            "limits": dict(self.limits),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class CapabilityManifest:
    """Published capabilities for a single Droid OS node."""

    node_id: str
    chassis_class: str = "generic"
    profile_name: str = "default"
    boot_id: str = ""
    devices: tuple[DeviceDescriptor, ...] = ()
    features: tuple[str, ...] = ()
    compute: Mapping[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "chassis_class": self.chassis_class,
            "profile_name": self.profile_name,
            "boot_id": self.boot_id,
            "devices": [d.to_dict() for d in self.devices],
            "features": list(self.features),
            "compute": dict(self.compute),
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class PowerSnapshot:
    """Power and battery telemetry. Unknown readings NEVER present as healthy battery."""

    tier: DroidPowerTier = DroidPowerTier.UNKNOWN
    source: str = "unknown"  # "ac" | "battery" | "ups" | "station" | "unknown"
    telemetry_known: bool = False
    percent: float | None = None
    watts_draw: float | None = None
    usable_wh: float | None = None
    estimated_runtime_min: float | None = None
    charging: bool | None = None
    stale: bool = False
    driver: str = "none"
    ts_wall: float = field(default_factory=time.time)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier.value,
            "source": self.source,
            "telemetry_known": self.telemetry_known,
            "percent": self.percent,
            "watts_draw": self.watts_draw,
            "usable_wh": self.usable_wh,
            "estimated_runtime_min": self.estimated_runtime_min,
            "charging": self.charging,
            "stale": self.stale,
            "driver": self.driver,
            "ts_wall": self.ts_wall,
            "note": self.note,
        }


@dataclass(frozen=True)
class TransformStamped:
    """REP-103 3D rigid transform (x, y, z in meters; roll, pitch, yaw in radians)."""

    parent_frame: str
    child_frame: str
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    roll: float = 0.0
    pitch: float = 0.0
    yaw: float = 0.0
    ts_wall: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent_frame": self.parent_frame,
            "child_frame": self.child_frame,
            "translation": {"x": self.x, "y": self.y, "z": self.z},
            "rotation_rpy": {"roll": self.roll, "pitch": self.pitch, "yaw": self.yaw},
            "ts_wall": self.ts_wall,
        }


@dataclass(frozen=True)
class SpatialObject:
    """Tracked object, person, or landmark in a named coordinate frame with TTL decay."""

    object_id: str
    label: str
    frame_id: str = "base_link"
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    confidence: float = 0.8
    node_id: str = "local"
    source: str = "vision"
    ttl_s: float = 30.0
    observed_at: float = field(default_factory=time.time)
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def is_stale(self, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else now
        return (ts - self.observed_at) > max(0.0, float(self.ttl_s))

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else now
        age = max(0.0, ts - self.observed_at)
        return {
            "object_id": self.object_id,
            "label": self.label,
            "frame_id": self.frame_id,
            "position": {"x": self.x, "y": self.y, "z": self.z},
            "confidence": self.confidence,
            "node_id": self.node_id,
            "source": self.source,
            "ttl_s": self.ttl_s,
            "age_s": round(age, 3),
            "stale": age > max(0.0, float(self.ttl_s)),
            "observed_at": self.observed_at,
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True)
class NodeIdentity:
    """Persistent device identity decoupled from shared owner identity."""

    node_id: str
    owner_id: str
    display_name: str
    public_key: str
    chassis_class: str = "generic"
    boot_id: str = ""
    capabilities: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ("observe", "sync", "delegate")
    endpoint: str = ""
    revoked: bool = False
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "owner_id": self.owner_id,
            "display_name": self.display_name,
            "public_key": self.public_key,
            "chassis_class": self.chassis_class,
            "boot_id": self.boot_id,
            "capabilities": list(self.capabilities),
            "scopes": list(self.scopes),
            "endpoint": self.endpoint,
            "revoked": self.revoked,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class HiveEnvelope:
    """Authenticated, replay-deduplicated message envelope between Hive nodes."""

    event_id: str
    sender_node_id: str
    owner_id: str
    kind: str  # "observation" | "memory_delta" | "task_delegate" | "lease" | "estop_alert" | "heartbeat"
    payload: Mapping[str, Any] = field(default_factory=dict)
    lamport_ts: int = 0
    sent_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 60.0)
    signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "sender_node_id": self.sender_node_id,
            "owner_id": self.owner_id,
            "kind": self.kind,
            "payload": dict(self.payload),
            "lamport_ts": self.lamport_ts,
            "sent_at": self.sent_at,
            "expires_at": self.expires_at,
            "signature": self.signature,
        }


@runtime_checkable
class SensorDriverPort(Protocol):
    @property
    def descriptor(self) -> DeviceDescriptor: ...
    def start(self) -> dict[str, Any]: ...
    def stop(self) -> dict[str, Any]: ...
    def read(self) -> SensorPacket | None: ...
    def health(self) -> Mapping[str, Any]: ...


@runtime_checkable
class ActuatorDriverPort(Protocol):
    @property
    def descriptor(self) -> DeviceDescriptor: ...
    def execute(self, command: ActuatorCommand) -> ActuatorReceipt: ...
    def safe_stop(self, reason: str = "estop") -> ActuatorReceipt: ...
    def read_state(self) -> Mapping[str, Any]: ...


@runtime_checkable
class PowerManagerPort(Protocol):
    def sample(self) -> PowerSnapshot: ...
    def status(self) -> Mapping[str, Any]: ...


@runtime_checkable
class MobilityDriverPort(Protocol):
    @property
    def descriptor(self) -> DeviceDescriptor: ...
    def set_velocity(self, linear_x_mps: float, angular_z_rps: float, *, command: ActuatorCommand) -> ActuatorReceipt: ...
    def emergency_halt(self, reason: str = "estop") -> ActuatorReceipt: ...
    def odometry(self) -> Mapping[str, Any]: ...


@runtime_checkable
class AudioDuplexPort(Protocol):
    @property
    def running(self) -> bool: ...
    @property
    def muted(self) -> bool: ...
    def start(self) -> dict[str, Any]: ...
    def stop(self) -> dict[str, Any]: ...
    def set_muted(self, muted: bool) -> None: ...
    def cancel_playback(self, reason: str = "barge_in") -> dict[str, Any]: ...
    def status(self) -> Mapping[str, Any]: ...


@runtime_checkable
class SafetySupervisorPort(Protocol):
    @property
    def boot_id(self) -> str: ...
    @property
    def arm_epoch(self) -> int: ...
    def heartbeat(self, source: str = "gateway") -> dict[str, Any]: ...
    def engage_estop(self, reason: str, *, source: str = "operator") -> dict[str, Any]: ...
    def release_estop(self, *, source: str = "operator") -> dict[str, Any]: ...
    def arm(self, *, source: str = "operator") -> dict[str, Any]: ...
    def disarm(self, *, reason: str = "operator") -> dict[str, Any]: ...
    def dispatch(self, command: ActuatorCommand) -> ActuatorReceipt: ...
    def status(self) -> Mapping[str, Any]: ...


@runtime_checkable
class HiveMeshPort(Protocol):
    @property
    def local_identity(self) -> NodeIdentity: ...
    def peers(self) -> Sequence[NodeIdentity]: ...
    def publish_observation(self, packet: SensorPacket) -> HiveEnvelope: ...
    def receive(self, envelope: HiveEnvelope) -> Mapping[str, Any]: ...
    def claim_lease(self, resource_id: str, *, ttl_s: float, priority: int = 1) -> Mapping[str, Any]: ...


__all__ = [
    "ActuatorCommand",
    "ActuatorCommandState",
    "ActuatorDriverPort",
    "ActuatorReceipt",
    "AudioDuplexPort",
    "CapabilityManifest",
    "DeviceDescriptor",
    "DeviceHealthState",
    "DroidPowerTier",
    "HiveEnvelope",
    "HiveMeshPort",
    "MobilityDriverPort",
    "NodeIdentity",
    "PowerManagerPort",
    "PowerSnapshot",
    "SafetySupervisorPort",
    "SensorDriverPort",
    "SensorPacket",
    "SpatialObject",
    "TransformStamped",
]
