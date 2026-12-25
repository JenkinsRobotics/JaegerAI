"""Typed swappable extension slot registry with fail-safe core fallback.

Allows workspace extensions and plugins to register drop-in implementations for
well-defined platform slots via ``ctx.register_slot(...)``, hot-swap the active
implementation per slot type with persistence, automatically revert to built-in
core defaults when a plugin is disabled or unloaded, and isolate runtime faults
with automatic fallback to core defaults.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

logger = logging.getLogger(__name__)

SLOT_TYPES: frozenset[str] = frozenset(
    {
        "guardrail",
        "router",
        "orchestrator",
        "engine",
        "sandbox",
        "connector",
        "channel",
        "skill_importer",
        "optimizer",
        "browser_grounding",
        "speech",
        "native_accel",
    }
)

_RESERVED_DEFAULT_NAMES = frozenset({"", "default"})


@dataclass
class SlotRegistration:
    """Registered provider for a typed extension slot."""

    slot_type: str
    name: str
    plugin_id: str
    impl: Any
    priority: int = 100
    description: str = ""
    capabilities: tuple[str, ...] = ()
    is_default: bool = False
    healthy: bool = True
    last_error: str = ""
    fault_count: int = 0

    def to_dict(self, *, active: bool = False) -> dict[str, Any]:
        return {
            "slot_type": self.slot_type,
            "name": self.name,
            "plugin_id": self.plugin_id,
            "priority": self.priority,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "is_default": self.is_default,
            "healthy": self.healthy,
            "last_error": self.last_error,
            "fault_count": self.fault_count,
            "active": active,
        }


def _validate_slot_type(slot_type: str) -> str:
    clean = str(slot_type or "").strip()
    if clean not in SLOT_TYPES:
        allowed = ", ".join(sorted(SLOT_TYPES))
        raise ValueError(f"Unsupported slot_type {slot_type!r}. Must be one of: {allowed}")
    return clean


def _validate_name(name: str, *, allow_reserved: bool = False) -> str:
    clean = str(name or "").strip()
    if not clean or len(clean) > 128:
        raise ValueError("Slot provider name must be 1-128 characters.")
    if not allow_reserved and clean.lower() == "default":
        raise ValueError("Slot provider name 'default' is reserved for built-in core fallback.")
    return clean


class ExtensionSlotRegistry:
    """Thread-safe registry for typed, hot-swappable extension slots."""

    def __init__(self, *, state_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._state_file: Path | None = (
            Path(state_dir) / "extension_slots.json" if state_dir is not None else None
        )
        self._defaults: dict[str, SlotRegistration] = {}
        self._providers: dict[str, dict[str, SlotRegistration]] = {st: {} for st in SLOT_TYPES}
        self._active_slots: dict[str, str] = {}
        self._load_state()

    @property
    def state_file(self) -> Path | None:
        return self._state_file

    def _load_state(self) -> None:
        if self._state_file is None or not self._state_file.is_file():
            return
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("Failed to read extension slot state from %s; using defaults", self._state_file, exc_info=True)
            return
        active_raw = raw.get("active_slots") if isinstance(raw, dict) else None
        if not isinstance(active_raw, dict):
            return
        loaded: dict[str, str] = {}
        for st, provider_name in active_raw.items():
            if isinstance(st, str) and st in SLOT_TYPES and isinstance(provider_name, str):
                clean_name = provider_name.strip()
                if clean_name and clean_name.lower() != "default":
                    loaded[st] = clean_name
        self._active_slots = loaded

    def _save_state(self) -> None:
        if self._state_file is None:
            return
        payload = {"active_slots": dict(sorted(self._active_slots.items()))}
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._state_file.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self._state_file)

    def register_default(
        self,
        slot_type: str,
        name: str,
        impl: Any,
        *,
        description: str = "",
        capabilities: Sequence[str] = (),
    ) -> SlotRegistration:
        """Register the built-in core fallback for ``slot_type``."""
        st = _validate_slot_type(slot_type)
        clean_name = _validate_name(name, allow_reserved=True)
        if impl is None:
            raise ValueError("Slot implementation must not be None.")
        reg = SlotRegistration(
            slot_type=st,
            name=clean_name,
            plugin_id="core",
            impl=impl,
            priority=0,
            description=str(description or "").strip(),
            capabilities=tuple(str(c).strip() for c in capabilities if str(c).strip()),
            is_default=True,
        )
        with self._lock:
            self._defaults[st] = reg
        return reg

    def register_slot(
        self,
        slot_type: str,
        name: str,
        impl: Any,
        *,
        plugin_id: str,
        priority: int = 100,
        description: str = "",
        capabilities: Sequence[str] = (),
    ) -> SlotRegistration:
        """Register an addon provider for ``slot_type`` owned by ``plugin_id``."""
        st = _validate_slot_type(slot_type)
        clean_name = _validate_name(name, allow_reserved=False)
        clean_pid = str(plugin_id or "").strip()
        if not clean_pid:
            raise ValueError("plugin_id must be a non-empty string.")
        if impl is None:
            raise ValueError("Slot implementation must not be None.")
        reg = SlotRegistration(
            slot_type=st,
            name=clean_name,
            plugin_id=clean_pid,
            impl=impl,
            priority=int(priority),
            description=str(description or "").strip(),
            capabilities=tuple(str(c).strip() for c in capabilities if str(c).strip()),
            is_default=False,
        )
        with self._lock:
            self._providers[st][clean_name] = reg
        return reg

    def unregister_plugin(self, plugin_id: str) -> int:
        """Remove all slots owned by ``plugin_id`` and revert affected active slots to default."""
        clean_pid = str(plugin_id or "").strip()
        if not clean_pid:
            return 0
        removed = 0
        state_changed = False
        with self._lock:
            for st, providers in self._providers.items():
                to_remove = [name for name, reg in providers.items() if reg.plugin_id == clean_pid]
                for name in to_remove:
                    del providers[name]
                    removed += 1
                    if self._active_slots.get(st) == name:
                        del self._active_slots[st]
                        state_changed = True
            if state_changed:
                self._save_state()
        return removed

    def select_active(self, slot_type: str, name: str) -> SlotRegistration | None:
        """Hot-swap the active provider for ``slot_type`` and persist the selection.

        Passing ``"default"`` or ``""`` (or the registered core default's name)
        clears any addon override and reverts to the built-in core default.
        """
        st = _validate_slot_type(slot_type)
        clean = str(name or "").strip()
        with self._lock:
            default_reg = self._defaults.get(st)
            if clean.lower() in _RESERVED_DEFAULT_NAMES or (default_reg is not None and clean == default_reg.name):
                if st in self._active_slots:
                    del self._active_slots[st]
                    self._save_state()
                return default_reg
            provider = self._providers[st].get(clean)
            if provider is None:
                raise KeyError(f"Provider {clean!r} is not registered for slot {st!r}.")
            self._active_slots[st] = clean
            self._save_state()
            return self.resolve(st)

    def resolve(self, slot_type: str) -> SlotRegistration | None:
        """Return the active healthy registration, falling back to core default."""
        st = _validate_slot_type(slot_type)
        with self._lock:
            active_name = self._active_slots.get(st)
            if active_name:
                candidate = self._providers[st].get(active_name)
                if candidate is not None and candidate.healthy:
                    return candidate
            return self._defaults.get(st)

    def invoke_safe(self, slot_type: str, method_name: str, *args: Any, **kwargs: Any) -> Any:
        """Invoke a method on the active slot with automatic fallback to core default on fault."""
        st = _validate_slot_type(slot_type)
        active = self.resolve(st)
        if active is None:
            raise LookupError(f"No active or default implementation registered for slot {st!r}.")

        def _call(reg: SlotRegistration) -> Any:
            if method_name == "__call__":
                return reg.impl(*args, **kwargs)
            fn = getattr(reg.impl, method_name)
            return fn(*args, **kwargs)

        if active.is_default:
            return _call(active)

        try:
            return _call(active)
        except Exception as exc:
            logger.warning(
                "Extension slot %r provider %r (plugin=%r) raised during %s; falling back to core default",
                st,
                active.name,
                active.plugin_id,
                method_name,
                exc_info=True,
            )
            with self._lock:
                active.healthy = False
                active.fault_count += 1
                active.last_error = str(exc)
                fallback = self._defaults.get(st)
            if fallback is not None:
                return _call(fallback)
            raise

    def list_slots(self, slot_type: str | None = None) -> dict[str, Any]:
        """Return a JSON-serializable summary of slot types, active selections, and providers."""
        if slot_type is not None:
            target_types = [_validate_slot_type(slot_type)]
        else:
            target_types = sorted(SLOT_TYPES)

        with self._lock:
            slots: dict[str, dict[str, Any]] = {}
            for st in target_types:
                default_reg = self._defaults.get(st)
                effective = self.resolve(st)
                configured = self._active_slots.get(st) or "default"
                providers: list[dict[str, Any]] = []
                if default_reg is not None:
                    providers.append(
                        default_reg.to_dict(active=(effective is default_reg))
                    )
                for reg in sorted(
                    self._providers[st].values(),
                    key=lambda item: (-item.priority, item.name),
                ):
                    providers.append(reg.to_dict(active=(effective is reg)))
                slots[st] = {
                    "slot_type": st,
                    "active": effective.name if effective is not None else None,
                    "active_plugin_id": effective.plugin_id if effective is not None else None,
                    "active_is_default": effective.is_default if effective is not None else True,
                    "configured": configured,
                    "default": default_reg.name if default_reg is not None else None,
                    "providers": providers,
                }
        return {"slot_types": target_types, "slots": slots}


__all__ = [
    "ExtensionSlotRegistry",
    "SLOT_TYPES",
    "SlotRegistration",
]
