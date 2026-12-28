"""16-Domain JMA Module Manager and Swappable Capability Registry for JaegerAI.

Maps all 40 `jaeger-*` packages onto the 16 Jaeger Modular Architecture (JMA)
domains, discovers installed modules at runtime without hard-importing optional
add-ons, and provides a thread-safe `CapabilityRegistry` so module providers
(e.g. compatibility adapters, memory backends, channel hubs, voice/vision
pipelines, extensions) can be discovered, inspected, and hot-swapped cleanly.

Persists capability provider overrides into the existing `<state_dir>/modules.json`
format (`providers` key) while keeping 100% backward compatibility with the
existing `preset` and `modules` toggle structure.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .modules import ModuleToggleRegistry

if TYPE_CHECKING:
    from jaeger_contracts.status import ModuleStatusPort

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class DomainSpec:
    """Authoritative Jaeger Modular Architecture (JMA) domain specification."""

    id: str
    label: str
    description: str
    packages: tuple[str, ...]
    classification: str = "core"  # "core" | "hybrid" | "optional"


JMA_DOMAINS: tuple[DomainSpec, ...] = (
    DomainSpec(
        id="intelligence",
        label="Intelligence",
        description="Cognitive identity, agent turn loop, and multi-provider model inference",
        packages=("jaeger-cognition", "jaeger-loop", "jaeger-models"),
        classification="core",
    ),
    DomainSpec(
        id="perception",
        label="Perception",
        description="Browser automation, live vision, wake-word detection, and Whisper STT",
        packages=("jaeger-browser", "jaeger-vision", "jaeger-wake", "jaeger-whisper-stt"),
        classification="hybrid",
    ),
    DomainSpec(
        id="memory",
        label="Memory",
        description="Durable factual/procedural memory and workspace checkpoints",
        packages=("jaeger-checkpoints", "jaeger-memory"),
        classification="core",
    ),
    DomainSpec(
        id="learning",
        label="Learning",
        description="Benchmarks, transfer learning evaluations, and quality scoring",
        packages=("jaeger-evals",),
        classification="optional",
    ),
    DomainSpec(
        id="communication",
        label="Communication",
        description="External messaging channels and agent communication protocols",
        packages=("jaeger-channels", "jaeger-protocols"),
        classification="core",
    ),
    DomainSpec(
        id="personality",
        label="Personality",
        description="Virtual performer avatar controls and neural text-to-speech",
        packages=("jaeger-avatar", "jaeger-kokoro-tts"),
        classification="hybrid",
    ),
    DomainSpec(
        id="decision_making",
        label="Decision-making",
        description="Resource governor, autonomous assignments, routines, and work boards",
        packages=("jaeger-orchestration",),
        classification="core",
    ),
    DomainSpec(
        id="skills_tools",
        label="Skills & Tools",
        description="MCP bridge, skill registry, and guarded workspace execution tools",
        packages=("jaeger-mcp", "jaeger-skills", "jaeger-tools"),
        classification="core",
    ),
    DomainSpec(
        id="automation",
        label="Automation",
        description="Retries, supervision, fault recovery, soak reliability, and personal operations (finance, shopping, travel)",
        packages=("jaeger-finance", "jaeger-reliability", "jaeger-shopping", "jaeger-travel"),
        classification="core",
    ),
    DomainSpec(
        id="motor_control",
        label="Motor control",
        description="Physical droid motion choreography and embodied Minecraft control",
        packages=("jaeger-choreography", "jaeger-droid", "jaeger-embodiment-minecraft"),
        classification="optional",
    ),
    DomainSpec(
        id="hardware",
        label="Hardware",
        description="Hardware E-Stop latch, device drivers, and macOS host adapters",
        packages=("jaeger-hardware", "jaeger-macos"),
        classification="hybrid",
    ),
    DomainSpec(
        id="interfaces",
        label="Interfaces",
        description="Gateway API, ACP bridge, LSP diagnostics, design tokens, and Worldview",
        packages=("jaeger-acp", "jaeger-design-tokens", "jaeger-gateway", "jaeger-lsp", "jaeger-worldview"),
        classification="core",
    ),
    DomainSpec(
        id="connectivity",
        label="Connectivity",
        description="Realtime audio/media relays, satellite bridges, and YouTube pipelines",
        packages=("jaeger-realtime", "jaeger-satellite", "jaeger-youtube"),
        classification="hybrid",
    ),
    DomainSpec(
        id="storage",
        label="Storage",
        description="Shared data contracts, WAL schemas, and portable ports",
        packages=("jaeger-contracts",),
        classification="core",
    ),
    DomainSpec(
        id="security",
        label="Security",
        description="Fail-closed authority engine, macOS seatbelt sandbox, and redaction",
        packages=("jaeger-authority",),
        classification="core",
    ),
    DomainSpec(
        id="observability",
        label="Observability",
        description="Structured event bus, module status ledger, telemetry ledgers, and business analytics",
        packages=("jaeger-business", "jaeger-events", "jaeger-status"),
        classification="hybrid",
    ),
)

JMA_DOMAIN_MAP: dict[str, DomainSpec] = {d.id: d for d in JMA_DOMAINS}
_NON_PYTHON_PACKAGES: frozenset[str] = frozenset({"jaeger-browser", "jaeger-design-tokens"})


@dataclass(frozen=True)
class CapabilityProvider:
    """One discoverable and optionally swappable implementation of a Jaeger capability."""

    capability: str
    provider_id: str
    domain: str
    package: str
    label: str
    version: str = "0.0.9"
    swappable: bool = True
    default_active: bool = False
    factory: Callable[[], Any] | None = None
    health_check: Callable[[], bool] | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(
        self,
        *,
        active: bool,
        installed: bool,
        healthy: bool,
        health_state: str = "unknown",
    ) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "provider_id": self.provider_id,
            "domain": self.domain,
            "package": self.package,
            "label": self.label,
            "version": self.version,
            "swappable": self.swappable,
            "active": active,
            "installed": installed,
            "healthy": healthy,
            "health_state": health_state,
            "metadata": dict(self.metadata),
        }


def is_package_installed(package_name: str, *, repo_root: Path | None = None) -> bool:
    """Discover whether a `jaeger-*` package is installed or present without importing it."""
    if package_name in _NON_PYTHON_PACKAGES:
        if repo_root is not None and (repo_root / "packages" / package_name).is_dir():
            return True
        return True
    mod_name = package_name.replace("-", "_")
    try:
        return importlib.util.find_spec(mod_name) is not None
    except (ImportError, ValueError, OSError) as exc:
        _LOG.debug("Package spec lookup failed for %s: %s", package_name, exc)
        return False


class CapabilityRegistry:
    """Thread-safe registry for discovering, resolving, and hot-swapping capability providers."""

    def __init__(
        self,
        *,
        on_swap: Callable[[str, str], None] | None = None,
        status_port: ModuleStatusPort | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._providers: dict[str, dict[str, CapabilityProvider]] = {}
        self._active: dict[str, str] = {}
        self._instances: dict[tuple[str, str], Any] = {}
        self._on_swap = on_swap
        self._status_port = status_port

    def register(self, provider: CapabilityProvider, *, activate: bool = False) -> None:
        if provider.domain not in JMA_DOMAIN_MAP:
            raise ValueError(f"Unknown JMA domain {provider.domain!r} for provider {provider.provider_id!r}")
        with self._lock:
            bucket = self._providers.setdefault(provider.capability, {})
            bucket[provider.provider_id] = provider
            if activate or provider.default_active or provider.capability not in self._active:
                self._active[provider.capability] = provider.provider_id

    def unregister(self, capability: str, provider_id: str) -> bool:
        with self._lock:
            bucket = self._providers.get(capability)
            if not bucket or provider_id not in bucket:
                return False
            bucket.pop(provider_id, None)
            self._instances.pop((capability, provider_id), None)
            if self._active.get(capability) == provider_id:
                self._active[capability] = next(iter(bucket), "")
                if not self._active[capability]:
                    self._active.pop(capability, None)
            return True

    def providers_for(self, capability: str) -> list[CapabilityProvider]:
        with self._lock:
            return list((self._providers.get(capability) or {}).values())

    def active_provider(self, capability: str) -> CapabilityProvider | None:
        with self._lock:
            pid = self._active.get(capability)
            if not pid:
                return None
            return (self._providers.get(capability) or {}).get(pid)

    def resolve(self, capability: str) -> Any:
        """Return (and lazily instantiate if factory set) the active provider instance."""
        with self._lock:
            prov = self.active_provider(capability)
            if prov is None:
                raise KeyError(f"No provider registered for capability {capability!r}")
            key = (capability, prov.provider_id)
            if key in self._instances:
                return self._instances[key]
            if prov.factory is None:
                return prov
            inst = prov.factory()
            self._instances[key] = inst
            return inst

    def swap(
        self,
        capability: str,
        provider_id: str,
        *,
        on_activate: Callable[[CapabilityProvider], None] | None = None,
    ) -> dict[str, Any]:
        """Atomically swap the active provider for a capability, rolling back on activation error."""
        with self._lock:
            bucket = self._providers.get(capability)
            if not bucket:
                raise KeyError(f"Unknown capability: {capability!r}")
            target = bucket.get(provider_id)
            if target is None:
                raise KeyError(f"Unknown provider {provider_id!r} for capability {capability!r}")
            current_id = self._active.get(capability)
            current = bucket.get(current_id) if current_id else None
            if current is not None and not current.swappable and current.provider_id != provider_id:
                raise ValueError(f"Capability {capability!r} provider {current.provider_id!r} is locked")
            prev_id = current_id
            self._active[capability] = provider_id
            self._instances.pop((capability, provider_id), None)
            try:
                if on_activate is not None:
                    on_activate(target)
                if self._on_swap is not None:
                    self._on_swap(capability, provider_id)
            except Exception:
                if prev_id is not None:
                    self._active[capability] = prev_id
                else:
                    self._active.pop(capability, None)
                raise
            return {
                "ok": True,
                "capability": capability,
                "previous_provider": prev_id,
                "active_provider": provider_id,
                "domain": target.domain,
            }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            caps: dict[str, Any] = {}
            for cap_name in sorted(self._providers):
                active_id = self._active.get(cap_name)
                provs_out: list[dict[str, Any]] = []
                for p in self._providers[cap_name].values():
                    installed = is_package_installed(p.package)
                    if not installed:
                        healthy = False
                        health_state = "not_installed"
                    elif p.health_check is not None:
                        try:
                            ok = bool(p.health_check())
                        except Exception as exc:
                            _LOG.debug("Health check failed for %s/%s: %s", cap_name, p.provider_id, exc, exc_info=True)
                            ok = False
                        healthy = ok
                        health_state = "healthy" if ok else "failing"
                    elif self._status_port is not None:
                        try:
                            answers = self._status_port.status_answer(p.package)
                            if answers:
                                health_state = answers[0].health.value
                                healthy = health_state == "healthy"
                            else:
                                healthy = False
                                health_state = "unknown"
                        except Exception as exc:
                            _LOG.debug("Status port lookup failed for %s/%s: %s", cap_name, p.provider_id, exc, exc_info=True)
                            healthy = False
                            health_state = "unknown"
                    else:
                        healthy = False
                        health_state = "unknown"
                    provs_out.append(
                        p.to_dict(
                            active=(p.provider_id == active_id),
                            installed=installed,
                            healthy=healthy,
                            health_state=health_state,
                        )
                    )
                caps[cap_name] = {
                    "capability": cap_name,
                    "active_provider": active_id,
                    "providers": provs_out,
                    "count": len(provs_out),
                }
            return {"ok": True, "capabilities": caps, "count": len(caps)}


def _default_capability_providers() -> tuple[CapabilityProvider, ...]:
    return (
        CapabilityProvider("intelligence.models", "jaeger-models", "intelligence", "jaeger-models", "Jaeger Multi-Provider Model Router", default_active=True),
        CapabilityProvider("intelligence.loop", "jaeger-loop", "intelligence", "jaeger-loop", "Jaeger Agent Turn Loop", default_active=True),
        CapabilityProvider("memory.store", "jaeger-memory", "memory", "jaeger-memory", "Jaeger SQLite WAL Hybrid Memory", default_active=True),
        CapabilityProvider("communication.channels", "jaeger-channels", "communication", "jaeger-channels", "Jaeger Multi-Channel Hub", default_active=True),
        CapabilityProvider("interfaces.compat.hermes", "hermes-compat-v2", "interfaces", "jaeger-gateway", "Hermes iOS & Web Compatibility Adapter", default_active=True),
        CapabilityProvider("interfaces.worldview", "jaeger-worldview", "interfaces", "jaeger-worldview", "Worldview Geospatial Extension", default_active=True),
        CapabilityProvider("skills_tools.mcp", "jaeger-mcp", "skills_tools", "jaeger-mcp", "Jaeger MCP Client Registry", default_active=True),
        CapabilityProvider("security.authority", "jaeger-authority", "security", "jaeger-authority", "Jaeger Fail-Closed Authority & Seatbelt Sandbox", swappable=False, default_active=True),
        CapabilityProvider("decision_making.governor", "jaeger-orchestration", "decision_making", "jaeger-orchestration", "32 GB ResourceGovernor & Autonomous Orchestrator", default_active=True),
        CapabilityProvider("perception.voice_duplex", "jaeger-whisper-stt", "perception", "jaeger-whisper-stt", "Full-Duplex Apple AEC + Whisper STT", default_active=True),
        CapabilityProvider("perception.live_vision", "jaeger-vision", "perception", "jaeger-vision", "Live Scene & Object Vision", default_active=True),
        CapabilityProvider("personality.tts", "jaeger-kokoro-tts", "personality", "jaeger-kokoro-tts", "Local Kokoro Neural TTS", default_active=True),
        CapabilityProvider("personality.avatar", "jaeger-avatar", "personality", "jaeger-avatar", "Virtual Performer Avatar Bridge", default_active=True),
        CapabilityProvider("motor_control.droid", "jaeger-droid", "motor_control", "jaeger-droid", "Physical Droid Embodiment", default_active=True),
        CapabilityProvider("motor_control.minecraft", "jaeger-embodiment-minecraft", "motor_control", "jaeger-embodiment-minecraft", "Minecraft Mineflayer Embodiment", default_active=True),
        CapabilityProvider("connectivity.youtube", "jaeger-youtube", "connectivity", "jaeger-youtube", "YouTube Media & Knowledge Pipeline", default_active=True),
        CapabilityProvider("observability.events", "jaeger-events", "observability", "jaeger-events", "Structured Event Bus", default_active=True),
        CapabilityProvider("observability.status", "jaeger-status", "observability", "jaeger-status", "Authoritative Module Status & Evidence Ledger", default_active=True),
    )


class ModuleManager:
    """Unified 16-domain module discovery, toggle, and swappable capability manager."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        toggles: ModuleToggleRegistry | None = None,
        status_port: ModuleStatusPort | None = None,
    ) -> None:
        self._state_dir = Path(state_dir).expanduser()
        self._toggles = toggles if toggles is not None else ModuleToggleRegistry(self._state_dir)
        self._lock = threading.RLock()
        self.capabilities = CapabilityRegistry(
            on_swap=self._persist_provider_choice,
            status_port=status_port,
        )
        for prov in _default_capability_providers():
            self.capabilities.register(prov)
        self._load_saved_providers()

    @property
    def toggles(self) -> ModuleToggleRegistry:
        return self._toggles

    def _load_saved_providers(self) -> None:
        path = self._toggles.path
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _LOG.debug("Could not read saved capability providers from %s: %s", path, exc)
            return
        saved = raw.get("providers") if isinstance(raw, dict) else None
        if not isinstance(saved, dict):
            return
        for cap, pid in saved.items():
            try:
                if any(p.provider_id == str(pid) for p in self.capabilities.providers_for(str(cap))):
                    self.capabilities.swap(str(cap), str(pid))
            except (KeyError, ValueError) as exc:
                _LOG.debug("Ignoring stale provider selection %s=%s: %s", cap, pid, exc)

    def _persist_provider_choice(self, capability: str, provider_id: str) -> None:
        path = self._toggles.path
        with self._lock:
            existing: dict[str, Any] = {}
            if path.is_file():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing = loaded
                except (OSError, ValueError) as exc:
                    _LOG.debug("Resetting unreadable modules.json before saving provider override: %s", exc)
            providers = dict(existing.get("providers") or {})
            providers[capability] = provider_id
            existing.setdefault("version", 2)
            existing["providers"] = providers
            existing["updated_at"] = time.time()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, path)

    def domains_snapshot(self) -> dict[str, Any]:
        """Return all 16 JMA domains with live package installation discovery."""
        cap_snap = self.capabilities.snapshot()["capabilities"]
        domains_out: list[dict[str, Any]] = []
        installed_total = 0
        package_total = 0
        for dom in JMA_DOMAINS:
            pkgs: list[dict[str, Any]] = []
            for pkg in dom.packages:
                inst = is_package_installed(pkg)
                package_total += 1
                if inst:
                    installed_total += 1
                pkgs.append({"name": pkg, "installed": inst})
            dom_caps = [
                cname
                for cname, cinfo in cap_snap.items()
                if any(p["domain"] == dom.id for p in cinfo["providers"])
            ]
            domains_out.append({
                "id": dom.id,
                "label": dom.label,
                "description": dom.description,
                "classification": dom.classification,
                "packages": pkgs,
                "installed_count": sum(1 for p in pkgs if p["installed"]),
                "package_count": len(pkgs),
                "capabilities": dom_caps,
            })
        return {
            "ok": True,
            "domain_count": len(domains_out),
            "package_count": package_total,
            "installed_package_count": installed_total,
            "domains": domains_out,
        }


__all__ = [
    "CapabilityProvider",
    "CapabilityRegistry",
    "DomainSpec",
    "JMA_DOMAINS",
    "JMA_DOMAIN_MAP",
    "ModuleManager",
    "is_package_installed",
]
