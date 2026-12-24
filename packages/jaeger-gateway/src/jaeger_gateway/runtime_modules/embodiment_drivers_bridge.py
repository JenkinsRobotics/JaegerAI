"""Unified lazy/optional embodiment driver registry driven by ChassisProfile.

Sibling module to ``runtime_embodiment_bootstrap.py`` (keeping bootstrap slim) that
lazily wires optional Droid/Hardware packages without any top-level imports so
``--profile core`` stays 100% portable when optional packages are absent:

- ``jaeger-hardware``: ``SerialTransportPort``, ``AnimatronicBustDriver``,
  ``MobilityController``, ``LEDRingDriver``
- ``jaeger-choreography``: ``TimelineLibrary``, ``TimelinePlayer``, static Rehearsal
- ``jaeger-satellite``: ``SatelliteRegistry`` with closed-loop stall-to-E-Stop feedback

Safety & honesty invariants:
- Strictly ``dry_run=True`` by default; physical ports/motors are NEVER auto-activated.
- E-Stop is fail-closed across every actuator, choreography, serial, LED, and satellite path.
- ``hardware_verified`` is ALWAYS ``False`` unless an explicit HIL bench verification proof
  is supplied and ``dry_run=False``.
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

OPTIONAL_EMBODIMENT_PACKAGES: tuple[str, ...] = (
    "jaeger_hardware",
    "jaeger_choreography",
    "jaeger_satellite",
)


@dataclass(frozen=True)
class DriverSlotStatus:
    """Truthful runtime availability and verification state for one embodiment driver slot."""

    name: str
    package: str
    available: bool
    enabled: bool
    dry_run: bool
    hardware_verified: bool = False
    driver_type: str = "unavailable"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "package": self.package,
            "available": self.available,
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "hardware_verified": self.hardware_verified,
            "driver_type": self.driver_type,
            "reason": self.reason,
        }


def _extract_profile_fields(chassis_profile: Any) -> dict[str, Any]:
    """Normalize a ``ChassisProfile`` instance, Mapping, or None into plain dict fields."""
    if chassis_profile is None:
        raw: dict[str, Any] = {"profile_name": "core-default"}
    elif isinstance(chassis_profile, Mapping):
        raw = dict(chassis_profile)
    elif hasattr(chassis_profile, "to_dict") and callable(chassis_profile.to_dict):
        raw = dict(chassis_profile.to_dict())
    else:
        raw = {
            k: getattr(chassis_profile, k, d)
            for k, d in (
                ("profile_name", "default"), ("node_id", "droid-local"), ("chassis_class", "generic"),
                ("bust_passive_shell", True), ("mobility_enabled", False), ("ptz_enabled", False),
                ("devices", ()), ("safety_config", {}),
            )
        }
    return {
        "profile_name": str(raw.get("profile_name") or "default"),
        "node_id": str(raw.get("node_id") or "droid-local"),
        "chassis_class": str(raw.get("chassis_class") or "generic"),
        "bust_passive_shell": bool(raw.get("bust_passive_shell", True)),
        "mobility_enabled": bool(raw.get("mobility_enabled", False)),
        "ptz_enabled": bool(raw.get("ptz_enabled", False)),
        "devices": tuple(dict(d) for d in (raw.get("devices") or ()) if isinstance(d, Mapping)),
        "safety_config": dict(raw.get("safety_config") or {}) if isinstance(raw.get("safety_config"), Mapping) else {},
    }


def _find_device_spec(devices: Sequence[Mapping[str, Any]], kinds: tuple[str, ...]) -> Mapping[str, Any] | None:
    return next((s for s in devices if str(s.get("kind") or "").strip().lower() in kinds), None)


def _validate_hil_proof(
    hil_proof: Mapping[str, Any] | None, *, profile_name: str, dry_run: bool
) -> tuple[bool, dict[str, Any] | None]:
    """Validate physical Hardware-In-the-Loop bench proof; stays False without real proof."""
    if dry_run or not isinstance(hil_proof, Mapping):
        return False, None
    proof = dict(hil_proof)
    bench_id = str(proof.get("bench_id") or "").strip()
    verified_at = str(proof.get("verified_at") or "").strip()
    target_profile = str(proof.get("profile_name") or "").strip()
    if proof.get("verified") is not True or not bench_id or not verified_at:
        return False, proof
    if target_profile and target_profile != profile_name:
        return False, proof
    return True, proof


class EmbodimentDriverRegistry:
    """Unified lazy registry for bust, mobility, choreography, LED ring, serial, and satellite drivers."""

    def __init__(
        self,
        *,
        chassis_profile: Any = None,
        estop_latch: Any = None,
        safety_supervisor: Any = None,
        device_registry: Any = None,
        dry_run: bool = True,
        hil_proof: Mapping[str, Any] | None = None,
        satellite_tokens: Mapping[str, str] | None = None,
        package_loader: Callable[[str], Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._loader: Callable[[str], Any] = package_loader or importlib.import_module
        self._profile = _extract_profile_fields(chassis_profile)
        self._dry_run = bool(dry_run)
        self._hardware_verified, self._hil_proof = _validate_hil_proof(
            hil_proof, profile_name=self._profile["profile_name"], dry_run=self._dry_run
        )
        self._local_estop_engaged = False
        self._local_estop_reason = ""
        self._estop_latch = estop_latch
        self._safety_supervisor = safety_supervisor
        self._device_registry = device_registry

        self.serial_transport = self.bust = self.mobility_driver = self.mobility = None
        self.led_ring = self.choreography_library = self.choreography_player = self.satellite = None
        self._dry_run_choreography_log: list[dict[str, Any]] = []
        self._slots: dict[str, DriverSlotStatus] = {}
        self._installed_packages: list[str] = []
        self._missing_packages: list[str] = []
        self._wire_all(satellite_tokens=satellite_tokens)

    def _try_import(self, module_name: str) -> Any | None:
        pkg_key = module_name.split(".", 1)[0]
        try:
            mod = self._loader(module_name)
        except ImportError:
            if pkg_key not in self._missing_packages:
                self._missing_packages.append(pkg_key)
            return None
        if pkg_key not in self._installed_packages:
            self._installed_packages.append(pkg_key)
        return mod

    def _slot(
        self, name: str, package: str, *, available: bool, enabled: bool, driver: Any = None, reason: str = ""
    ) -> DriverSlotStatus:
        return DriverSlotStatus(
            name=name,
            package=package,
            available=available,
            enabled=enabled,
            dry_run=self._dry_run,
            hardware_verified=self._hardware_verified if available else False,
            driver_type=type(driver).__name__ if driver is not None else "unavailable",
            reason=reason or (self._active_reason() if available else "package_not_installed"),
        )

    def _active_reason(self) -> str:
        if self._dry_run:
            return "dry_run_default"
        return "hil_bench_verified" if self._hardware_verified else "hardware_unverified"

    def _wire_all(self, *, satellite_tokens: Mapping[str, str] | None) -> None:
        hw_mod = self._try_import("jaeger_hardware")
        if hw_mod is not None:
            if self._estop_latch is None and hasattr(hw_mod, "EStopLatch"):
                self._estop_latch = hw_mod.EStopLatch(auto_arm=False)
            if self._safety_supervisor is None and hasattr(hw_mod, "SafetySupervisorDaemon"):
                self._safety_supervisor = hw_mod.SafetySupervisorDaemon(estop_latch=self._estop_latch)
        self._wire_serial_transport(hw_mod)
        self._wire_bust_driver(hw_mod)
        self._wire_mobility_controller(hw_mod)
        self._wire_led_ring(hw_mod)
        self._wire_choreography()
        self._wire_satellite(satellite_tokens=satellite_tokens)

    def _wire_serial_transport(self, hw_mod: Any | None) -> None:
        if hw_mod is None:
            self._slots["serial_transport"] = self._slot("serial_transport", "jaeger-hardware", available=False, enabled=False)
            return
        spec = _find_device_spec(self._profile["devices"], ("serial", "mcu", "bust"))
        port = str((spec or {}).get("port") or "dry-run://embodiment-serial0")
        baudrate = int((spec or {}).get("baudrate") or 115200)
        if self._dry_run:
            self.serial_transport = hw_mod.DryRunSerialTransport(
                port=port, estop_latch=self._estop_latch, estop_check=self.is_estop_active, auto_open=True
            )
            reason = "dry_run_default"
        else:
            self.serial_transport = hw_mod.PySerialTransport(
                port="" if port.startswith("dry-run://") else port,
                baudrate=baudrate,
                estop_latch=self._estop_latch,
                estop_check=self.is_estop_active,
            )
            reason = "hil_bench_verified" if self._hardware_verified else "unverified_closed_until_opened"
        self._slots["serial_transport"] = self._slot(
            "serial_transport", "jaeger-hardware", available=True, enabled=True, driver=self.serial_transport, reason=reason
        )

    def _wire_bust_driver(self, hw_mod: Any | None) -> None:
        if hw_mod is None:
            self._slots["bust"] = self._slot("bust", "jaeger-hardware", available=False, enabled=False)
            return
        spec = _find_device_spec(self._profile["devices"], ("bust",))
        passive_shell = bool((spec or {}).get("passive", self._profile["bust_passive_shell"]))
        self.bust = hw_mod.AnimatronicBustDriver(
            device_id=str((spec or {}).get("device_id") or "bust_primary"),
            label=str((spec or {}).get("label") or f"{self._profile['profile_name']} Bust"),
            transport=self.serial_transport,
            passive_shell=passive_shell,
            simulated=self._dry_run,
            has_position_feedback=False,
        )
        if self._safety_supervisor is not None and hasattr(self._safety_supervisor, "register_actuator"):
            self._safety_supervisor.register_actuator(self.bust)
        if self._device_registry is not None and hasattr(self._device_registry, "register_actuator"):
            self._device_registry.register_actuator(self.bust)
        self._slots["bust"] = self._slot(
            "bust", "jaeger-hardware", available=True, enabled=not passive_shell, driver=self.bust,
            reason="passive_shell_unverified" if passive_shell else self._active_reason(),
        )

    def _wire_mobility_controller(self, hw_mod: Any | None) -> None:
        if hw_mod is None or self._safety_supervisor is None:
            self._slots["mobility"] = self._slot("mobility", "jaeger-hardware", available=False, enabled=False)
            return
        spec = _find_device_spec(self._profile["devices"], ("mobility",))
        cfg = self._profile["safety_config"]
        reflex_cfg = hw_mod.ReflexSafetyConfig(
            min_obstacle_m=float(cfg.get("min_obstacle_m", 0.45)),
            max_linear_mps=float(cfg.get("max_linear_mps", 0.60)),
            max_angular_rps=float(cfg.get("max_angular_rps", 1.20)),
            max_pose_age_s=float(cfg.get("max_pose_age_s", 0.50)),
            require_localization=bool(cfg.get("require_localization", False)),
        )
        self.mobility_driver = hw_mod.SimulatedDiffDriveDriver(
            device_id=str((spec or {}).get("device_id") or "mobility_primary"),
            label=str((spec or {}).get("label") or f"{self._profile['profile_name']} Mobility"),
            max_linear_mps=reflex_cfg.max_linear_mps,
            max_angular_rps=reflex_cfg.max_angular_rps,
        )
        self.mobility = hw_mod.MobilityController(
            supervisor=self._safety_supervisor, driver=self.mobility_driver, config=reflex_cfg
        )
        if hasattr(self._safety_supervisor, "register_mobility"):
            self._safety_supervisor.register_mobility(self.mobility_driver)
        enabled = bool(self._profile["mobility_enabled"])
        self._slots["mobility"] = self._slot(
            "mobility", "jaeger-hardware", available=True, enabled=enabled, driver=self.mobility,
            reason=self._active_reason() if enabled else "disabled_by_profile",
        )

    def _wire_led_ring(self, hw_mod: Any | None) -> None:
        if hw_mod is None:
            self._slots["led_ring"] = self._slot("led_ring", "jaeger-hardware", available=False, enabled=False)
            return
        spec = _find_device_spec(self._profile["devices"], ("led_ring", "indicator"))
        led_count = int((spec or {}).get("led_count") or hw_mod.DEFAULT_LED_COUNT)
        raw_rings = (spec or {}).get("ring_ids")
        ring_ids = tuple(str(r) for r in raw_rings) if isinstance(raw_rings, (list, tuple)) and raw_rings else hw_mod.DEFAULT_RING_IDS
        led_tx = hw_mod.SerialLEDTransport(self.serial_transport) if self.serial_transport is not None else hw_mod.DryRunLEDTransport()
        self.led_ring = hw_mod.LEDRingDriver(
            led_count=led_count, ring_ids=ring_ids, transport=led_tx, estop_latch=self._estop_latch, estop_check=self.is_estop_active
        )
        self._slots["led_ring"] = self._slot("led_ring", "jaeger-hardware", available=True, enabled=True, driver=self.led_ring)

    def _wire_choreography(self) -> None:
        choreo_mod = self._try_import("jaeger_choreography")
        if choreo_mod is None:
            self._slots["choreography"] = self._slot("choreography", "jaeger-choreography", available=False, enabled=False)
            return
        chassis_cls = self._profile["chassis_class"].lower()
        limits = (
            choreo_mod.BUST_4DOF_LIMITS
            if any(tok in chassis_cls for tok in ("bust", "animatronic", "jp01"))
            else choreo_mod.V1_GIMBAL_LIMITS
        )
        self.choreography_library = choreo_mod.TimelineLibrary(load_builtins=True)
        self.choreography_player = choreo_mod.TimelinePlayer(library=self.choreography_library, limits=limits)
        self._slots["choreography"] = self._slot(
            "choreography", "jaeger-choreography", available=True, enabled=True, driver=self.choreography_player
        )

    def _wire_satellite(self, *, satellite_tokens: Mapping[str, str] | None) -> None:
        sat_mod = self._try_import("jaeger_satellite")
        if sat_mod is None:
            self._slots["satellite"] = self._slot("satellite", "jaeger-satellite", available=False, enabled=False)
            return
        self.satellite = sat_mod.SatelliteRegistry(
            shared_tokens=satellite_tokens, estop_check=self.is_estop_active, on_estop_trip=self._on_satellite_estop_trip
        )
        self._slots["satellite"] = self._slot("satellite", "jaeger-satellite", available=True, enabled=True, driver=self.satellite)

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def hardware_verified(self) -> bool:
        return self._hardware_verified

    def is_estop_active(self) -> bool:
        with self._lock:
            if self._local_estop_engaged:
                return True
        if self._estop_latch is not None and bool(getattr(self._estop_latch, "engaged", False)):
            return True
        return bool(self._safety_supervisor is not None and self._safety_supervisor.status().get("estop_engaged"))

    def _on_satellite_estop_trip(self, reason: str) -> None:
        self.engage_estop(f"satellite_stall:{reason}", source="satellite_guard")

    def engage_estop(self, reason: str, *, source: str = "operator") -> dict[str, Any]:
        clean_reason = str(reason or "estop").strip() or "estop"
        with self._lock:
            self._local_estop_engaged = True
            self._local_estop_reason = clean_reason
        if self._safety_supervisor is not None:
            self._safety_supervisor.engage_estop(clean_reason, source=source)
        elif self._estop_latch is not None:
            self._estop_latch.engage(clean_reason, source=source)
        if self.led_ring is not None:
            self.led_ring.apply_state("estop", tick=0)
        sat_notified = self.satellite.broadcast_estop(reason=clean_reason) if self.satellite is not None else 0
        return {"ok": True, "estop_engaged": True, "reason": clean_reason, "satellites_notified": sat_notified}

    def release_estop(self, *, source: str = "operator") -> dict[str, Any]:
        if source != "operator":
            raise PermissionError("only source='operator' may release embodiment E-Stop")
        with self._lock:
            self._local_estop_engaged = False
            self._local_estop_reason = ""
        if self._safety_supervisor is not None:
            self._safety_supervisor.release_estop(source=source)
        elif self._estop_latch is not None:
            self._estop_latch.release(source=source)
        return {"ok": True, "estop_engaged": self.is_estop_active()}

    def dispatch_bust_pose(
        self, axes: Mapping[str, float], *, actor: str = "embodiment_bridge", reason: str = "pose"
    ) -> dict[str, Any]:
        if self.is_estop_active():
            return {"ok": False, "error": "estop_latched", "driver": "bust"}
        if self.bust is None or self._safety_supervisor is None:
            return {"ok": False, "error": "bust_driver_unavailable", "driver": "bust"}
        from jaeger_contracts import ActuatorCommand

        cmd = ActuatorCommand(
            device_id=self.bust.descriptor.device_id,
            capability="set_pose",
            params=dict(axes),
            actor=actor,
            boot_id=self._safety_supervisor.boot_id,
            arm_epoch=self._safety_supervisor.arm_epoch,
            reason=reason,
        )
        return self._safety_supervisor.dispatch(cmd).to_dict()

    def dispatch_twist(
        self, linear_x_mps: float, angular_z_rps: float, *, actor: str = "embodiment_bridge", reason: str = "twist"
    ) -> dict[str, Any]:
        if self.is_estop_active():
            return {"ok": False, "error": "estop_latched", "driver": "mobility"}
        if self.mobility is None:
            return {"ok": False, "error": "mobility_unavailable", "driver": "mobility"}
        if not self._profile["mobility_enabled"]:
            return {"ok": False, "error": "mobility_disabled_by_profile", "driver": "mobility"}
        return self.mobility.command_twist(linear_x_mps, angular_z_rps, actor=actor, reason=reason).to_dict()

    def apply_led_state(
        self, state: str, *, tick: int = 0, brightness: float | None = None, amplitude: float = 0.5
    ) -> dict[str, Any]:
        if self.led_ring is None:
            return {"ok": False, "error": "led_ring_unavailable", "driver": "led_ring"}
        frames = self.led_ring.apply_state(state, tick=tick, brightness=brightness, amplitude=amplitude)
        return {"ok": True, "estop_active": self.is_estop_active(), "frames": frames}

    def play_choreography_clip(
        self, clip_name: str, *, dispatch: Callable[[dict[str, float], str], Any] | None = None, realtime: bool = False
    ) -> dict[str, Any]:
        if self.is_estop_active():
            return {"ok": False, "error": "estop_latched", "dispatched": 0}
        if self.choreography_player is None or self.choreography_library is None:
            return {"ok": False, "error": "choreography_unavailable", "dispatched": 0}
        clip = self.choreography_library.get(clip_name)
        if clip is None:
            return {"ok": False, "error": f"unknown_clip:{clip_name}", "dispatched": 0}

        def _record_dry_run(targets: dict[str, float], cue: str) -> None:
            with self._lock:
                self._dry_run_choreography_log.append(
                    {"clip": clip.name, "targets": dict(targets), "cue": cue, "ts": time.time()}
                )

        return self.choreography_player.play(
            clip, dispatch or _record_dry_run, estop_check=self.is_estop_active, enforce_rehearsal=True, realtime=realtime
        )

    def dispatch_satellite_command(
        self, node_id: str, kind: str, payload: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        if self.satellite is None:
            return {"ok": False, "error": "satellite_unavailable", "dispatched": False}
        if self.is_estop_active() and kind != "estop":
            return {"ok": False, "error": "estop_latched", "dispatched": False}
        return self.satellite.dispatch_command(node_id, kind, payload)

    def dry_run_choreography_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._dry_run_choreography_log)

    def _live_slot_summary(self, name: str) -> dict[str, Any] | None:
        getters: dict[str, Callable[[], dict[str, Any]]] = {}
        if self.serial_transport is not None:
            getters["serial_transport"] = lambda: dict(self.serial_transport.status())
        if self.bust is not None:
            getters["bust"] = lambda: dict(self.bust.read_state())
        if self.mobility is not None:
            getters["mobility"] = lambda: dict(self.mobility.status())
        if self.led_ring is not None:
            getters["led_ring"] = lambda: dict(self.led_ring.status())
        if self.choreography_library is not None:
            getters["choreography"] = lambda: {"clip_names": self.choreography_library.names()}
        if self.satellite is not None:
            getters["satellite"] = lambda: dict(self.satellite.snapshot())
        fn = getters.get(name)
        return fn() if fn is not None else None

    def status(self) -> dict[str, Any]:
        drivers_out: dict[str, dict[str, Any]] = {}
        for name, slot in self._slots.items():
            entry = slot.to_dict()
            live = self._live_slot_summary(name)
            if live is not None:
                entry["live"] = live
            drivers_out[name] = entry
        return {
            "profile_name": self._profile["profile_name"],
            "node_id": self._profile["node_id"],
            "chassis_class": self._profile["chassis_class"],
            "dry_run": self._dry_run,
            "estop_engaged": self.is_estop_active(),
            "hardware_verified": self._hardware_verified,
            "hil_proof": dict(self._hil_proof) if self._hil_proof is not None else None,
            "degraded": bool(self._missing_packages),
            "installed_packages": sorted(self._installed_packages),
            "missing_packages": sorted(self._missing_packages),
            "drivers": drivers_out,
        }

    def close(self) -> None:
        if self.serial_transport is not None:
            try:
                self.serial_transport.close()
            except Exception:
                logger.debug("serial_transport.close() failed", exc_info=True)


def build_embodiment_driver_registry(**kwargs: Any) -> EmbodimentDriverRegistry:
    """Factory creating a fail-closed, dry-run-by-default ``EmbodimentDriverRegistry``."""
    return EmbodimentDriverRegistry(**kwargs)


__all__ = [
    "OPTIONAL_EMBODIMENT_PACKAGES",
    "DriverSlotStatus",
    "EmbodimentDriverRegistry",
    "build_embodiment_driver_registry",
]
