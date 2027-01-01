"""Persisted hot-toggle registry for JaegerAI inputs (senses) and interfaces (surfaces).

Keeps the core SI/agent platform decoupled from optional physical hardware and
interfaces so users can switch between Assistant Mode, Voice Companion, Full
Droid / SI Mode, and Privacy Mode (or toggle individual inputs/interfaces) at
runtime without restarting or crashing the Gateway.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    kind: str  # "input" | "interface"
    label: str
    description: str
    default_enabled: bool = False
    requires_hardware: bool = False
    tier: int = 3


MODULE_CATALOG: tuple[ModuleSpec, ...] = (
    # Toggleable Inputs (Senses) — default OFF for lean, hardware-free Assistant Mode
    ModuleSpec(
        id="voice_duplex",
        kind="input",
        label="Full-Duplex Voice",
        description="Native Apple AVAudioEngine AEC microphone, Whisper STT, and clause-streaming TTS",
        default_enabled=False,
        requires_hardware=True,
    ),
    ModuleSpec(
        id="camera_gimbal",
        kind="input",
        label="Gimbal Camera & Tracking",
        description="Host PTZ gimbal camera feed, person tracking, and privacy park control",
        default_enabled=False,
        requires_hardware=True,
    ),
    ModuleSpec(
        id="live_vision",
        kind="input",
        label="Live Vision",
        description="Continuous open-vocabulary scene and object perception loop",
        default_enabled=False,
        requires_hardware=True,
    ),
    ModuleSpec(
        id="people_recognition",
        kind="input",
        label="People Recognition",
        description="Face detection, known-person matching, and room presence awareness",
        default_enabled=False,
        requires_hardware=True,
    ),
    ModuleSpec(
        id="watch_with_me",
        kind="input",
        label="Watch With Me Audio",
        description="Process-scoped macOS playback audio tap with room-bleed suppression",
        default_enabled=False,
        requires_hardware=False,
    ),
    # Toggleable Interfaces (Surfaces)
    ModuleSpec(
        id="stream_deck",
        kind="interface",
        label="Stream Deck Controller",
        description="Elgato Stream Deck live OLED tiles and tactile physical controls",
        default_enabled=True,
        requires_hardware=False,
    ),
    ModuleSpec(
        id="menubar_app",
        kind="interface",
        label="macOS Menu Bar Shell",
        description="Native macOS menu bar icon, Control Center popover, and desktop window",
        default_enabled=True,
        requires_hardware=False,
    ),
    ModuleSpec(
        id="webui_surface",
        kind="interface",
        label="Nexus & Studio WebUI",
        description="Local browser and desktop interface for chat, office, and Droid controls",
        default_enabled=True,
        requires_hardware=False,
    ),
    ModuleSpec(
        id="minecraft",
        kind="interface",
        label="Minecraft Embodiment",
        description="Optional Mineflayer embodied world agent",
        default_enabled=False,
        requires_hardware=False,
    ),
    ModuleSpec(
        id="headlights",
        kind="interface",
        label="Droid Headlights (Desk Lamp)",
        description="Droid light follows live, unmuted Jaeger voice input",
        default_enabled=False,
        requires_hardware=True,
    ),
    # Toggleable Platform Capabilities (always visible in Jaeger Market whether ON or OFF)
    ModuleSpec(
        id="autodream",
        kind="capability",
        label="AutoDream Consolidation",
        description="Overnight memory curation, knowledge-graph seeding, and HEARTBEAT.md maintenance proposals",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="jev_auto_review",
        kind="capability",
        label="JEV Local Safety Reviewer",
        description="In-process Metal jevos-v5 risk classifier for fast local approval gating",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="youtube_studio",
        kind="capability",
        label="YouTube Knowledge & Studio",
        description="Managed by YouTube Director in Settings → Plugins.",
        default_enabled=False,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="worldview",
        kind="capability",
        label="Worldview 3D Globe",
        description="Live geospatial events, seismic feeds, and 3D globe focus tools",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="finance_life",
        kind="capability",
        label="Finance & Life OS",
        description="Personal finance overview, shopping watchlist, travel itinerary, and workout tracking",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="remote_hosts",
        kind="capability",
        label="Remote SSH & Tailscale Fleet",
        description="Tailscale peer discovery, SSH host management, and remote command execution",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
    ModuleSpec(
        id="browser_devtools",
        kind="capability",
        label="Chrome DevTools & Browser",
        description="Live browser automation, DOM snapshots, console/network diagnostics, and local UI verification",
        default_enabled=True,
        requires_hardware=False,
        tier=2,
    ),
)

MODULE_SPECS: dict[str, ModuleSpec] = {spec.id: spec for spec in MODULE_CATALOG}

PRESET_ORDER: tuple[str, ...] = ("assistant", "voice", "droid", "privacy")

MODULE_PRESETS: dict[str, dict[str, Any]] = {
    "assistant": {
        "id": "assistant",
        "label": "Assistant",
        "description": "Pure coding & research agent — all Droid hardware inputs off",
        "overrides": {
            "voice_duplex": False,
            "camera_gimbal": False,
            "live_vision": False,
            "people_recognition": False,
            "watch_with_me": False,
        },
    },
    "voice": {
        "id": "voice",
        "label": "Voice Companion",
        "description": "Hands-free Apple AEC full-duplex voice with camera parked",
        "overrides": {
            "voice_duplex": True,
            "camera_gimbal": False,
            "live_vision": False,
            "people_recognition": False,
            "watch_with_me": False,
        },
    },
    "droid": {
        "id": "droid",
        "label": "Droid / SI Mode",
        "description": "Full embodied SI — full-duplex voice, gimbal camera, live vision, people & Stream Deck",
        "overrides": {
            "voice_duplex": True,
            "camera_gimbal": True,
            "live_vision": True,
            "people_recognition": True,
            "stream_deck": True,
            "webui_surface": True,
        },
    },
    "privacy": {
        "id": "privacy",
        "label": "Privacy / Sleep",
        "description": "All audio and visual senses off; camera parked",
        "overrides": {
            "voice_duplex": False,
            "camera_gimbal": False,
            "live_vision": False,
            "people_recognition": False,
            "watch_with_me": False,
        },
    },
}



def default_voice_duplex_enabled(state_dir: Path | str | None = None) -> bool:
    """Return True when real-only full-duplex voice is certified for state_dir."""
    try:
        from jaeger_realtime import resolve_duplex_mode

        receipt_path = (Path(state_dir).expanduser() / "voice_duplex_hardware_cert.json") if state_dir is not None else None
        return resolve_duplex_mode(receipt_path=receipt_path).mode == "full_duplex"
    except Exception:
        logger.debug("Failed to resolve default voice_duplex mode", exc_info=True)
        return False


class ModuleToggleRegistry:
    """Thread-safe persisted toggle state stored at ``<state_dir>/modules.json``."""

    def __init__(self, state_dir: Path | str) -> None:
        self._path = Path(state_dir).expanduser() / "modules.json"
        self._lock = threading.Lock()
        self._preset: str = "assistant"
        self._enabled: dict[str, bool] = {spec.id: spec.default_enabled for spec in MODULE_CATALOG}
        if default_voice_duplex_enabled(state_dir):
            self._enabled["voice_duplex"] = True
        self._updated_at: float = 0.0
        self._listeners: list[Any] = []
        self._plugin_states: dict[str, Callable[[], bool]] = {}
        self._load()

    def add_change_listener(self, listener: Any) -> None:
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def _notify_listeners(self, changed: dict[str, bool]) -> None:
        if not changed:
            return
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(dict(changed))
            except Exception:
                logger.debug("Module change listener failed", exc_info=True)

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
            return
        if not isinstance(raw, dict):
            return
        saved_modules = raw.get("modules")
        if isinstance(saved_modules, dict):
            for mod_id, val in saved_modules.items():
                if mod_id in MODULE_SPECS:
                    if isinstance(val, dict) and "enabled" in val:
                        self._enabled[mod_id] = bool(val["enabled"])
                    elif isinstance(val, bool):
                        self._enabled[mod_id] = val
        saved_preset = str(raw.get("preset") or "").strip().lower()
        if saved_preset in MODULE_PRESETS or saved_preset == "custom":
            self._preset = saved_preset
        else:
            self._preset = self._infer_preset()
        try:
            self._updated_at = float(raw.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            self._updated_at = 0.0

    def _infer_preset(self) -> str:
        for pid in ("droid", "voice", "assistant"):
            ov = MODULE_PRESETS[pid]["overrides"]
            if all(self._enabled.get(k) == v for k, v in ov.items()):
                return pid
        return "custom"

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        existing_providers: dict[str, Any] = {}
        if self._path.is_file():
            try:
                loaded = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("providers"), dict):
                    existing_providers = dict(loaded["providers"])
            except (OSError, ValueError):
                existing_providers = {}
        payload: dict[str, Any] = {
            "version": 2 if existing_providers else 1,
            "preset": self._preset,
            "updated_at": self._updated_at,
            "modules": {mod_id: bool(self._enabled[mod_id]) for mod_id in MODULE_SPECS if mod_id not in self._plugin_states},
        }
        if existing_providers:
            payload["providers"] = existing_providers
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def bind_plugin(self, module_id: str, active: Callable[[], bool]) -> None:
        """Retain the status ID but retire its separate writable system switch."""
        with self._lock:
            self._plugin_states[module_id] = active

    def is_enabled(self, module_id: str) -> bool:
        with self._lock:
            if module_id not in MODULE_SPECS:
                raise KeyError(f"Unknown module: {module_id}")
            if module_id in self._plugin_states:
                return self._plugin_states[module_id]()
            return bool(self._enabled[module_id])

    def snapshot(self, runtime_overlay: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
        with self._lock:
            overlay = runtime_overlay or {}
            modules_out: dict[str, dict[str, Any]] = {}
            for spec in MODULE_CATALOG:
                if spec.id in self._plugin_states:
                    continue
                ov = overlay.get(spec.id) or {}
                item: dict[str, Any] = {
                    "id": spec.id,
                    "kind": spec.kind,
                    "label": spec.label,
                    "description": spec.description,
                    "enabled": bool(self._enabled[spec.id]),
                    "requires_hardware": spec.requires_hardware,
                    "tier": spec.tier,
                }
                if "available" in ov:
                    item["available"] = bool(ov["available"])
                if "running" in ov:
                    item["running"] = bool(ov["running"])
                if ov.get("reason"):
                    item["reason"] = str(ov["reason"])
                modules_out[spec.id] = item
            return {
                "ok": True,
                "preset": self._preset,
                "updated_at": self._updated_at,
                "presets": [
                    {
                        "id": p["id"],
                        "label": p["label"],
                        "description": p["description"],
                    }
                    for p in (MODULE_PRESETS[k] for k in PRESET_ORDER)
                ],
                "modules": modules_out,
            }

    def _sync_capability_sidecar(self, changed: Mapping[str, bool]) -> None:
        if "jev_auto_review" not in changed:
            return
        em_path = self._path.parent / "execution_mode.json"
        if not em_path.is_file():
            return
        try:
            data = json.loads(em_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                ar = data.setdefault("auto_review", {})
                if isinstance(ar, dict):
                    ar["enabled"] = bool(changed["jev_auto_review"])
                    if ar["enabled"] and not str(ar.get("decider_id") or "").strip():
                        ar["decider_id"] = "builtin:jevos"
                    data["updated_at"] = time.time()
                    tmp = em_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                    os.replace(tmp, em_path)
        except (OSError, ValueError):
            logger.debug("Could not sync jev_auto_review to execution_mode.json", exc_info=True)

    def set_module(self, module_id: str, enabled: bool | None = None) -> tuple[dict[str, Any], dict[str, bool]]:
        key = str(module_id or "").strip().lower()
        if key in self._plugin_states:
            raise ValueError("Use Settings → Plugins to manage this capability.")
        if key not in MODULE_SPECS:
            raise ValueError(f"Unknown module: {module_id!r}")
        with self._lock:
            new_val = (not self._enabled[key]) if enabled is None else bool(enabled)
            changed = {key: new_val} if self._enabled[key] != new_val else {}
            self._enabled[key] = new_val
            self._preset = self._infer_preset()
            self._updated_at = time.time()
            self._save_locked()
            self._sync_capability_sidecar({key: new_val})
        self._notify_listeners(changed)
        return self.snapshot(), changed

    def update_many(self, changes: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, bool]]:
        cleaned: dict[str, bool] = {}
        for k, v in changes.items():
            key = str(k or "").strip().lower()
            if key not in MODULE_SPECS:
                raise ValueError(f"Unknown module: {k!r}")
            if key in self._plugin_states:
                raise ValueError("Use Settings → Plugins to manage this capability.")
            cleaned[key] = bool(v)
        with self._lock:
            changed: dict[str, bool] = {}
            for k, v in cleaned.items():
                if self._enabled[k] != v:
                    changed[k] = v
                self._enabled[k] = v
            self._preset = self._infer_preset()
            self._updated_at = time.time()
            self._save_locked()
            self._sync_capability_sidecar(cleaned)
        self._notify_listeners(changed)
        return self.snapshot(), changed

    def apply_preset(self, preset_id: str) -> tuple[dict[str, Any], dict[str, bool]]:
        pid = str(preset_id or "").strip().lower()
        if pid not in MODULE_PRESETS:
            raise ValueError(f"Unknown preset: {preset_id!r}. Valid presets: {', '.join(PRESET_ORDER)}")
        overrides = MODULE_PRESETS[pid]["overrides"]
        with self._lock:
            changed: dict[str, bool] = {}
            overrides = {k: v for k, v in overrides.items() if k not in self._plugin_states}
            for k, v in overrides.items():
                if self._enabled[k] != v:
                    changed[k] = v
                self._enabled[k] = v
            self._preset = pid
            self._updated_at = time.time()
            self._save_locked()
            self._sync_capability_sidecar(overrides)
        self._notify_listeners(changed)
        return self.snapshot(), changed

    def cycle_preset(self) -> tuple[dict[str, Any], dict[str, bool]]:
        with self._lock:
            cur = self._preset
        try:
            idx = PRESET_ORDER.index(cur)
            nxt = PRESET_ORDER[(idx + 1) % len(PRESET_ORDER)]
        except ValueError:
            nxt = PRESET_ORDER[0]
        return self.apply_preset(nxt)
