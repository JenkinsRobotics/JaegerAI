"""Chassis-independent Device Registry, Profile Loader, and Simulated Hardware Drivers.

Replaces hardcoded vendor/rig assumptions with declarative profiles loaded from
``<state_dir>/droid/chassis.yaml`` (or JSON), stable device IDs across reboots and
attachment orders, truthful health states (never reporting missing/unsupported devices
as ``ready``), and deterministic simulated drivers for headless CI and staging.
"""

from __future__ import annotations

import math
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_contracts import (
    ActuatorCommand,
    ActuatorCommandState,
    ActuatorReceipt,
    CapabilityManifest,
    DeviceDescriptor,
    DeviceHealthState,
    SensorPacket,
)

import logging
logger = logging.getLogger(__name__)

try:
    import yaml  # type: ignore[import-untyped]
except Exception as exc:  # noqa: BLE001
    logger.debug("module: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
    yaml = None


def _parse_profile_text(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if not text:
        return {}
    if text.startswith("{"):
        parsed = json.loads(text)
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    if yaml is not None:
        parsed = yaml.safe_load(text)
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    # Minimal stdlib fallback for simple key: value YAML when PyYAML isn't installed
    result: dict[str, Any] = {}
    for line in text.splitlines():
        clean = line.split("#", 1)[0].strip()
        if ":" in clean:
            k, v = clean.split(":", 1)
            result[k.strip()] = v.strip().strip('"').strip("'")
    return result


@dataclass(frozen=True)
class ChassisProfile:
    """Declarative Droid OS hardware profile decoupled from platform code."""

    profile_name: str = "default"
    node_id: str = "droid-local"
    chassis_class: str = "generic"
    capture_default_enabled: bool = False
    motion_default_armed: bool = False
    ptz_enabled: bool = False
    auto_tracking_disabled: bool = True
    bust_passive_shell: bool = True
    mobility_enabled: bool = False
    devices: tuple[dict[str, Any], ...] = ()
    power_config: Mapping[str, Any] = field(default_factory=dict)
    safety_config: Mapping[str, Any] = field(default_factory=dict)
    source_path: str = ""

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, source_path: str = "") -> "ChassisProfile":
        raw_devices = data.get("devices") or []
        devices = tuple(dict(d) for d in raw_devices if isinstance(d, Mapping))
        capture = data.get("capture") if isinstance(data.get("capture"), Mapping) else {}
        safety = data.get("safety") if isinstance(data.get("safety"), Mapping) else {}
        power = data.get("power") if isinstance(data.get("power"), Mapping) else {}
        return cls(
            profile_name=str(data.get("profile_name") or data.get("name") or "default"),
            node_id=str(data.get("node_id") or "droid-local"),
            chassis_class=str(data.get("chassis_class") or "generic"),
            capture_default_enabled=bool(capture.get("default_enabled", False)),
            motion_default_armed=False,  # Safety invariant: cold boot NEVER auto-arms motion
            ptz_enabled=bool(data.get("ptz_enabled", False)),
            auto_tracking_disabled=bool(capture.get("disable_firmware_auto_tracking", True)),
            bust_passive_shell=bool(data.get("bust_passive_shell", True)),
            mobility_enabled=bool(data.get("mobility_enabled", False)),
            devices=devices,
            power_config=dict(power),
            safety_config=dict(safety),
            source_path=source_path,
        )

    @classmethod
    def load(cls, path: Path | str) -> "ChassisProfile":
        p = Path(path).expanduser()
        if not p.is_file():
            return cls(source_path=str(p))
        data = _parse_profile_text(p.read_text(encoding="utf-8"))
        return cls.from_mapping(data, source_path=str(p))

    from_file = load

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "node_id": self.node_id,
            "chassis_class": self.chassis_class,
            "capture_default_enabled": self.capture_default_enabled,
            "motion_default_armed": self.motion_default_armed,
            "ptz_enabled": self.ptz_enabled,
            "auto_tracking_disabled": self.auto_tracking_disabled,
            "bust_passive_shell": self.bust_passive_shell,
            "mobility_enabled": self.mobility_enabled,
            "devices": list(self.devices),
            "power_config": dict(self.power_config),
            "safety_config": dict(self.safety_config),
            "source_path": self.source_path,
        }


class SimulatedSensorDriver:
    """Deterministic simulated SensorDriverPort for headless CI and staging verification."""

    def __init__(
        self,
        device_id: str,
        *,
        modality: str = "vision",
        kind: str = "camera",
        label: str = "",
        capabilities: Sequence[str] = ("capture", "stream"),
        node_id: str = "droid-sim",
        boot_id: str = "",
        payload_factory: Any = None,
    ) -> None:
        self._lock = threading.RLock()
        self._device_id = device_id
        self._modality = modality
        self._kind = kind
        self._label = label or f"Simulated {modality}"
        self._capabilities = tuple(capabilities)
        self._node_id = node_id
        self._boot_id = boot_id
        self._payload_factory = payload_factory
        self._running = False
        self._attached = True
        self._read_count = 0
        self._last_read_at = 0.0
        self._stopped_at = 0.0
        self._synthetic_payload: dict[str, Any] = {"scene": "simulated_bench_idle"}

    @property
    def descriptor(self) -> DeviceDescriptor:
        with self._lock:
            status = (
                DeviceHealthState.OFFLINE
                if not self._attached
                else (DeviceHealthState.READY if self._running else DeviceHealthState.DISARMED)
            )
            return DeviceDescriptor(
                device_id=self._device_id,
                kind=self._kind,
                driver="simulated_sensor",
                label=self._label,
                capabilities=self._capabilities,
                status=status,
                simulated=True,
                requires_arm=False,
                metadata={"modality": self._modality, "attached": self._attached},
            )

    def set_attached(self, attached: bool) -> None:
        with self._lock:
            self._attached = bool(attached)
            if not self._attached:
                self._running = False
                self._stopped_at = time.monotonic()

    def inject_payload(self, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._synthetic_payload = dict(payload)

    def start(self) -> dict[str, Any]:
        with self._lock:
            if not self._attached:
                return {"ok": False, "error": f"device_offline:{self._device_id}"}
            self._running = True
            return {"ok": True, "device_id": self._device_id, "running": True}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._running = False
            self._stopped_at = time.monotonic()
            return {"ok": True, "device_id": self._device_id, "running": False, "released_at": self._stopped_at}

    def read(self) -> SensorPacket | None:
        with self._lock:
            if not self._attached or not self._running:
                return None
            self._read_count += 1
            self._last_read_at = time.time()
            payload = (
                dict(self._payload_factory(self._read_count))
                if callable(self._payload_factory)
                else dict(self._synthetic_payload)
            )
            payload.setdefault("seq", self._read_count)
            return SensorPacket(
                device_id=self._device_id,
                modality=self._modality,
                payload=payload,
                node_id=self._node_id,
                boot_id=self._boot_id,
                ttl_s=5.0,
                confidence=0.95,
                privacy_class="derived",
            )

    def health(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "status": self.descriptor.status.value,
                "attached": self._attached,
                "running": self._running,
                "read_count": self._read_count,
                "last_read_at": self._last_read_at,
                "simulated": True,
            }


class SimulatedActuatorDriver:
    """Deterministic simulated ActuatorDriverPort with limit clamping and confirmed pose."""

    def __init__(
        self,
        device_id: str,
        *,
        kind: str = "ptz",
        label: str = "",
        capabilities: Sequence[str] = ("look_at", "center"),
        limits: Mapping[str, tuple[float, float]] | None = None,
        passive: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self._device_id = device_id
        self._kind = kind
        self._label = label or f"Simulated {kind}"
        self._capabilities = tuple(capabilities)
        self._limits = dict(limits or {"pan_deg": (-145.0, 145.0), "tilt_deg": (-90.0, 90.0)})
        self._passive = bool(passive)
        self._attached = True
        self._pose: dict[str, float] = {axis: 0.0 for axis in self._limits}
        self._stop_count = 0
        self._history: list[dict[str, Any]] = []

    @property
    def descriptor(self) -> DeviceDescriptor:
        with self._lock:
            if not self._attached:
                status = DeviceHealthState.OFFLINE
            elif self._passive:
                status = DeviceHealthState.PASSIVE
            else:
                status = DeviceHealthState.READY
            return DeviceDescriptor(
                device_id=self._device_id,
                kind=self._kind,
                driver="simulated_actuator",
                label=self._label,
                capabilities=() if self._passive else self._capabilities,
                status=status,
                simulated=True,
                requires_arm=not self._passive,
                limits={k: list(v) for k, v in self._limits.items()},
                metadata={"passive": self._passive, "attached": self._attached},
            )

    def set_attached(self, attached: bool) -> None:
        with self._lock:
            self._attached = bool(attached)

    def execute(self, command: ActuatorCommand) -> ActuatorReceipt:
        with self._lock:
            if not self._attached:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.FAULT,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason="device_offline",
                    requested_pose=dict(command.params),
                )
            if self._passive:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason="passive_shell_no_live_actuation",
                    requested_pose=dict(command.params),
                )
            if command.capability not in self._capabilities:
                return ActuatorReceipt(
                    command_id=command.command_id,
                    device_id=self._device_id,
                    capability=command.capability,
                    state=ActuatorCommandState.REJECTED,
                    boot_id=command.boot_id,
                    arm_epoch=command.arm_epoch,
                    reason=f"unsupported_capability:{command.capability}",
                    requested_pose=dict(command.params),
                )
            clamped: dict[str, float] = dict(self._pose)
            for axis, (lo, hi) in self._limits.items():
                if axis in command.params:
                    val = float(command.params[axis])
                    if not math.isfinite(val) or val < lo or val > hi:
                        return ActuatorReceipt(
                            command_id=command.command_id,
                            device_id=self._device_id,
                            capability=command.capability,
                            state=ActuatorCommandState.REJECTED,
                            boot_id=command.boot_id,
                            arm_epoch=command.arm_epoch,
                            reason=f"out_of_range:{axis}={val}_limits=[{lo},{hi}]",
                            requested_pose=dict(command.params),
                        )
                    clamped[axis] = val
            self._pose = clamped
            self._history.append({"command_id": command.command_id, "capability": command.capability, "pose": dict(clamped)})
            return ActuatorReceipt(
                command_id=command.command_id,
                device_id=self._device_id,
                capability=command.capability,
                state=ActuatorCommandState.CONFIRMED,
                boot_id=command.boot_id,
                arm_epoch=command.arm_epoch,
                reason="simulated_pose_confirmed",
                requested_pose=dict(command.params),
                dispatched_pose=dict(clamped),
                confirmed_pose=dict(clamped),
            )

    def safe_stop(self, reason: str = "estop") -> ActuatorReceipt:
        with self._lock:
            self._stop_count += 1
            return ActuatorReceipt(
                command_id=f"stop_{self._stop_count}",
                device_id=self._device_id,
                capability="safe_stop",
                state=ActuatorCommandState.CONFIRMED,
                reason=reason,
                confirmed_pose=dict(self._pose),
            )

    def read_state(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "device_id": self._device_id,
                "status": self.descriptor.status.value,
                "pose": dict(self._pose),
                "stop_count": self._stop_count,
                "history_len": len(self._history),
                "passive": self._passive,
                "simulated": True,
            }


class DeviceRegistry:
    """Stable device ID registry, hot-plug tracker, and capability manifest publisher.

    Resolves devices by configured stable ``device_id`` (matching serial / unique_id /
    vendor_id / product_id / name pattern) rather than volatile OS enumeration order.
    Missing or unsupported capabilities ALWAYS report ``offline`` / ``degraded`` /
    ``unsupported`` / ``passive`` — never ``ready``.
    """

    def __init__(
        self,
        *,
        profile: ChassisProfile | None = None,
        boot_id: str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._profile = profile or ChassisProfile()
        self._boot_id = (boot_id or f"boot_{uuid.uuid4().hex[:12]}").strip()
        self._descriptors: dict[str, DeviceDescriptor] = {}
        self._sensors: dict[str, Any] = {}
        self._actuators: dict[str, Any] = {}
        self._probe_snapshot: dict[str, list[dict[str, Any]]] = {}
        self._load_profile_declarations()

    @property
    def profile(self) -> ChassisProfile:
        return self._profile

    @property
    def boot_id(self) -> str:
        return self._boot_id

    def _load_profile_declarations(self) -> None:
        for spec in self._profile.devices:
            dev_id = str(spec.get("device_id") or spec.get("id") or "").strip()
            if not dev_id:
                continue
            kind = str(spec.get("kind") or "generic").strip().lower()
            driver = str(spec.get("driver") or "unconfigured").strip().lower()
            label = str(spec.get("label") or dev_id)
            caps = tuple(str(c) for c in (spec.get("capabilities") or ()))
            passive = bool(spec.get("passive", False))
            simulated = bool(spec.get("simulated", driver.startswith("simulated")))
            requires_arm = bool(spec.get("requires_arm", kind in ("ptz", "bust", "mobility")))
            limits = dict(spec.get("limits") or {}) if isinstance(spec.get("limits"), Mapping) else {}
            match_meta = dict(spec.get("match") or {}) if isinstance(spec.get("match"), Mapping) else {}

            if simulated and kind in ("camera", "audio", "lidar", "imu", "proximity"):
                drv = SimulatedSensorDriver(
                    dev_id,
                    modality="vision" if kind == "camera" else kind,
                    kind=kind,
                    label=label,
                    capabilities=caps or ("read",),
                    node_id=self._profile.node_id,
                    boot_id=self._boot_id,
                )
                self.register_sensor(drv)
            elif simulated and kind in ("ptz", "bust", "indicator", "actuator"):
                parsed_limits: dict[str, tuple[float, float]] = {}
                for ax, bounds in limits.items():
                    if isinstance(bounds, (list, tuple)) and len(bounds) >= 2:
                        parsed_limits[str(ax)] = (float(bounds[0]), float(bounds[1]))
                drv_act = SimulatedActuatorDriver(
                    dev_id,
                    kind=kind,
                    label=label,
                    capabilities=caps or ("act",),
                    limits=parsed_limits or None,
                    passive=passive,
                )
                self.register_actuator(drv_act)
            else:
                initial_status = (
                    DeviceHealthState.PASSIVE
                    if passive
                    else (
                        DeviceHealthState.UNSUPPORTED
                        if driver in ("unverified", "unsupported", "none")
                        else DeviceHealthState.OFFLINE
                    )
                )
                self._descriptors[dev_id] = DeviceDescriptor(
                    device_id=dev_id,
                    kind=kind,
                    driver=driver,
                    label=label,
                    capabilities=() if passive or initial_status == DeviceHealthState.UNSUPPORTED else caps,
                    status=initial_status,
                    simulated=simulated,
                    requires_arm=requires_arm,
                    limits=limits,
                    metadata={"match": match_meta, "passive": passive},
                )

    def register_sensor(self, driver: Any) -> DeviceDescriptor:
        desc = driver.descriptor
        with self._lock:
            self._sensors[desc.device_id] = driver
            self._descriptors[desc.device_id] = desc
            return desc

    def register_actuator(self, driver: Any) -> DeviceDescriptor:
        desc = driver.descriptor
        with self._lock:
            self._actuators[desc.device_id] = driver
            self._descriptors[desc.device_id] = desc
            return desc

    def register_descriptor(self, descriptor: DeviceDescriptor) -> DeviceDescriptor:
        with self._lock:
            self._descriptors[descriptor.device_id] = descriptor
            return descriptor

    def get_sensor(self, device_id: str) -> Any | None:
        with self._lock:
            return self._sensors.get(device_id)

    def get_actuator(self, device_id: str) -> Any | None:
        with self._lock:
            return self._actuators.get(device_id)

    def reconcile_host_probe(self, enumerated: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[DeviceDescriptor]:
        """Bind enumerated OS hardware to stable configured device_ids regardless of attach order.

        Devices configured in the profile that disappear from ``enumerated`` transition
        immediately to ``DeviceHealthState.OFFLINE`` (never staying optimistically ready).
        """
        with self._lock:
            self._probe_snapshot = {
                k: [dict(item) for item in v if isinstance(item, Mapping)]
                for k, v in enumerated.items()
            }
            updated: list[DeviceDescriptor] = []
            for dev_id, desc in list(self._descriptors.items()):
                if desc.simulated or desc.status in (DeviceHealthState.PASSIVE, DeviceHealthState.UNSUPPORTED):
                    updated.append(desc)
                    continue
                bucket = (
                    "cameras"
                    if desc.kind in ("camera", "ptz")
                    else ("audio_inputs" if desc.kind == "mic" else ("audio_outputs" if desc.kind == "speaker" else desc.kind + "s"))
                )
                candidates = self._probe_snapshot.get(bucket) or self._probe_snapshot.get(desc.kind) or []
                match_cfg = desc.metadata.get("match") if isinstance(desc.metadata.get("match"), Mapping) else {}
                matched = self._match_candidate(candidates, match_cfg)
                if matched is not None:
                    new_meta = dict(desc.metadata)
                    new_meta["resolved_hw"] = dict(matched)
                    new_desc = DeviceDescriptor(
                        device_id=desc.device_id,
                        kind=desc.kind,
                        driver=desc.driver,
                        label=desc.label,
                        capabilities=desc.capabilities,
                        status=DeviceHealthState.DISARMED if desc.requires_arm else DeviceHealthState.READY,
                        simulated=False,
                        requires_arm=desc.requires_arm,
                        limits=desc.limits,
                        metadata=new_meta,
                    )
                else:
                    new_meta = dict(desc.metadata)
                    new_meta.pop("resolved_hw", None)
                    new_desc = DeviceDescriptor(
                        device_id=desc.device_id,
                        kind=desc.kind,
                        driver=desc.driver,
                        label=desc.label,
                        capabilities=desc.capabilities,
                        status=DeviceHealthState.OFFLINE,
                        simulated=False,
                        requires_arm=desc.requires_arm,
                        limits=desc.limits,
                        metadata=new_meta,
                    )
                self._descriptors[dev_id] = new_desc
                updated.append(new_desc)
            return updated

    @staticmethod
    def _match_candidate(
        candidates: Sequence[Mapping[str, Any]],
        match_cfg: Mapping[str, Any],
    ) -> Mapping[str, Any] | None:
        if not candidates:
            return None
        unique_id = str(match_cfg.get("unique_id") or "").strip().lower()
        serial = str(match_cfg.get("serial") or "").strip().lower()
        model_contains = str(match_cfg.get("model_contains") or "").strip().lower()
        name_contains = str(match_cfg.get("name_contains") or "").strip().lower()
        # Deterministic matching priority: unique_id -> serial -> model_contains -> name_contains
        if unique_id:
            for c in candidates:
                if str(c.get("unique_id") or "").strip().lower() == unique_id:
                    return c
            return None
        if serial:
            for c in candidates:
                if str(c.get("serial") or "").strip().lower() == serial:
                    return c
            return None
        if model_contains:
            for c in candidates:
                if model_contains in str(c.get("model_id") or c.get("model") or "").lower():
                    return c
            return None
        if name_contains:
            for c in candidates:
                if name_contains in str(c.get("name") or "").lower():
                    return c
            return None
        # Stable alphabetical fallback by unique_id/name (never random attach index)
        ordered = sorted(
            candidates,
            key=lambda c: (str(c.get("unique_id") or ""), str(c.get("name") or "")),
        )
        return ordered[0]

    def list_devices(self) -> list[DeviceDescriptor]:
        with self._lock:
            out: list[DeviceDescriptor] = []
            for dev_id in sorted(self._descriptors):
                if dev_id in self._sensors:
                    out.append(self._sensors[dev_id].descriptor)
                elif dev_id in self._actuators:
                    out.append(self._actuators[dev_id].descriptor)
                else:
                    out.append(self._descriptors[dev_id])
            return out

    def get_device(self, device_id: str) -> DeviceDescriptor | None:
        with self._lock:
            if device_id in self._sensors:
                return self._sensors[device_id].descriptor
            if device_id in self._actuators:
                return self._actuators[device_id].descriptor
            return self._descriptors.get(device_id)

    def manifest(self, *, compute: Mapping[str, Any] | None = None) -> CapabilityManifest:
        devices = tuple(self.list_devices())
        features: list[str] = []
        for d in devices:
            if d.status in (DeviceHealthState.READY, DeviceHealthState.DISARMED):
                for cap in d.capabilities:
                    if cap not in features:
                        features.append(cap)
        return CapabilityManifest(
            node_id=self._profile.node_id,
            chassis_class=self._profile.chassis_class,
            profile_name=self._profile.profile_name,
            boot_id=self._boot_id,
            devices=devices,
            features=tuple(sorted(features)),
            compute=dict(compute or {}),
        )

    def snapshot(self, *, compute: Mapping[str, Any] | None = None) -> dict[str, Any]:
        mf = self.manifest(compute=compute)
        return {
            "manifest": mf.to_dict(),
            "profile": self._profile.to_dict(),
            "device_count": len(mf.devices),
            "ready_count": sum(1 for d in mf.devices if d.status == DeviceHealthState.READY),
            "degraded_or_offline": [
                d.device_id
                for d in mf.devices
                if d.status in (DeviceHealthState.DEGRADED, DeviceHealthState.OFFLINE, DeviceHealthState.UNSUPPORTED)
            ],
        }


__all__ = [
    "ChassisProfile",
    "DeviceRegistry",
    "SimulatedActuatorDriver",
    "SimulatedSensorDriver",
]
