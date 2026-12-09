"""32 GB Apple Silicon Resource Governor & 3-Tier Owner-First Priority Scheduler.

Enforces two critical invariants for a 24/7 single-machine AI companion & droid:
1. **Single-Heavy-Model-at-a-Time Residency:** Ensures heavy local LLMs / VLMs
   never collide and OOM a 32 GB unified-memory host.
2. **Owner-First Preemption (`OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`):**
   Idle autonomy (e.g. headless Minecraft persistence) ONLY runs when the owner
   is idle past cooldown. The instant Tier 1 Owner Work arrives, all registered
   idle preemption hooks fire immediately to checkpoint state and yield 100% of
   compute to the owner.
"""

from __future__ import annotations

import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Callable


class PriorityTier(IntEnum):
    OWNER_WORK = 1
    AWARENESS_SAFETY = 2
    IDLE_LIFE = 3


_MEM_PROBE_CACHE: tuple[float, float, float] = (0.0, 32.0, 16.0)
_MEM_PROBE_LOCK = threading.Lock()


def _probe_host_memory_gb() -> tuple[float, float]:
    """Return ``(total_gb, available_gb)`` with zero external dependencies (2s TTL cache)."""
    global _MEM_PROBE_CACHE
    now = time.monotonic()
    cached_at, cached_total, cached_avail = _MEM_PROBE_CACHE
    if cached_at > 0.0 and (now - cached_at) < 2.0:
        return cached_total, cached_avail
    with _MEM_PROBE_LOCK:
        cached_at, cached_total, cached_avail = _MEM_PROBE_CACHE
        if cached_at > 0.0 and (now - cached_at) < 2.0:
            return cached_total, cached_avail
        total_gb = 32.0
        avail_gb = 16.0
        try:
            if platform.system() == "Darwin":
                raw = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=1.0).strip()
                total_gb = round(int(raw) / (1024**3), 2)
                vm = subprocess.check_output(["vm_stat"], text=True, timeout=1.0)
                page_size = 16384
                free_pages = 0
                inactive_pages = 0
                speculative_pages = 0
                for ln in vm.splitlines():
                    if "page size of" in ln:
                        parts = ln.split("page size of", 1)[1].strip().split()
                        if parts and parts[0].isdigit():
                            page_size = int(parts[0])
                    elif ln.startswith("Pages free:"):
                        free_pages = int(ln.split(":", 1)[1].strip().rstrip("."))
                    elif ln.startswith("Pages inactive:"):
                        inactive_pages = int(ln.split(":", 1)[1].strip().rstrip("."))
                    elif ln.startswith("Pages speculative:"):
                        speculative_pages = int(ln.split(":", 1)[1].strip().rstrip("."))
                avail_gb = round(((free_pages + inactive_pages + speculative_pages) * page_size) / (1024**3), 2)
            elif os.path.isfile("/proc/meminfo"):
                info: dict[str, int] = {}
                with open("/proc/meminfo", encoding="utf-8") as f:
                    for ln in f:
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            toks = v.strip().split()
                            if toks and toks[0].isdigit():
                                info[k] = int(toks[0])
                if "MemTotal" in info:
                    total_gb = round(info["MemTotal"] / (1024**2), 2)
                if "MemAvailable" in info:
                    avail_gb = round(info["MemAvailable"] / (1024**2), 2)
        except Exception:  # noqa: BLE001
            pass
        _MEM_PROBE_CACHE = (time.monotonic(), total_gb, avail_gb)
        return total_gb, avail_gb


@dataclass
class HeavyModelLease:
    model_id: str
    tier: PriorityTier
    owner_tag: str
    estimated_gb: float
    acquired_at: float = field(default_factory=time.time)


class ResourceGovernor:
    """Coordinates 32 GB model residency and Owner-First preemption across JaegerAI.

    Note: Physical actuator safety supervision runs OUTSIDE this model scheduler so
    safety reflexes never compete with ``OWNER_WORK`` for compute slots.
    """

    AWARENESS_TIER = PriorityTier.AWARENESS_SAFETY

    def __init__(
        self,
        *,
        memory_cap_gb: float = 24.0,
        idle_cooldown_s: float = 60.0,
        idle_life_enabled: bool = True,
        estop_latch: Any = None,
    ) -> None:
        self._lock = threading.RLock()
        self._memory_cap_gb = float(memory_cap_gb)
        self._idle_cooldown_s = float(idle_cooldown_s)
        self._idle_life_enabled = bool(idle_life_enabled)
        self._estop_latch = estop_latch
        self._active_owner_runs = 0
        self._last_owner_activity_at = 0.0
        self._active_lease: HeavyModelLease | None = None
        self._preempt_hooks: list[Callable[[str], None]] = []
        self._unload_hooks: dict[str, Callable[[str, str], None]] = {}
        self._preemption_count = 0
        self._eviction_count = 0
        self._last_evicted_model = ""
        self._estop_active = bool(getattr(estop_latch, "engaged", False))

    def attach_estop_latch(self, latch: Any) -> None:
        with self._lock:
            self._estop_latch = latch
            if getattr(latch, "engaged", False):
                self._estop_active = True
                self._idle_life_enabled = False

    def register_unload_hook(self, backend_name: str, hook: Callable[[str, str], None]) -> None:
        """Register a real provider unload callback ``hook(model_id, reason)`` for residency eviction."""
        with self._lock:
            self._unload_hooks[str(backend_name)] = hook

    def _run_unload_hooks(self, model_id: str, reason: str) -> None:
        with self._lock:
            hooks = list(self._unload_hooks.items())
            self._eviction_count += 1
            self._last_evicted_model = model_id
        for _name, fn in hooks:
            try:
                fn(model_id, reason)
            except Exception:  # noqa: BLE001
                pass

    def evict_active_model(self, reason: str = "evict") -> str | None:
        """Release the active heavy model lease and trigger real backend unload callbacks."""
        with self._lock:
            cur = self._active_lease
            self._active_lease = None
        if cur is not None:
            self._run_unload_hooks(cur.model_id, reason)
            return cur.model_id
        return None

    def register_idle_preempt_hook(self, hook: Callable[[str], None]) -> None:
        """Register a callback invoked immediately when Tier 1 Owner Work preempts Tier 3 Idle Life."""
        with self._lock:
            self._preempt_hooks.append(hook)

    def set_idle_life_enabled(self, enabled: bool) -> None:
        hooks_to_call: list[Callable[[str], None]] = []
        with self._lock:
            self._idle_life_enabled = bool(enabled)
            if not enabled:
                hooks_to_call = list(self._preempt_hooks)
        for fn in hooks_to_call:
            try:
                fn("idle_life_disabled")
            except Exception:  # noqa: BLE001
                pass

    def trigger_estop(self, reason: str = "operator_estop") -> None:
        """Hardware/embodiment emergency stop — immediately halts idle autonomy and latches E-Stop."""
        hooks_to_call: list[Callable[[str], None]] = []
        evict_model: str | None = None
        with self._lock:
            self._estop_active = True
            self._idle_life_enabled = False
            if self._active_lease is not None and self._active_lease.tier >= PriorityTier.AWARENESS_SAFETY:
                evict_model = self._active_lease.model_id
                self._active_lease = None
            hooks_to_call = list(self._preempt_hooks)
            latch = self._estop_latch
        if latch is not None and not getattr(latch, "engaged", False):
            latch.engage(reason, source="operator")
        if evict_model is not None:
            self._run_unload_hooks(evict_model, f"estop:{reason}")
        for fn in hooks_to_call:
            try:
                fn(f"estop:{reason}")
            except Exception:  # noqa: BLE001
                pass

    def release_estop(self, *, source: str = "operator") -> None:
        with self._lock:
            self._estop_active = False
            latch = self._estop_latch
        if latch is not None and getattr(latch, "engaged", False):
            latch.release(source=source)

    def _is_estop_active(self) -> bool:
        if self._estop_latch is not None and getattr(self._estop_latch, "engaged", False):
            return True
        return bool(self._estop_active)

    def begin_owner_work(self, reason: str = "owner_request") -> None:
        """Enter Tier 1 Owner Work, preempting lower-priority background/idle leases immediately."""
        hooks_to_call: list[Callable[[str], None]] = []
        evict_model: str | None = None
        with self._lock:
            self._active_owner_runs += 1
            self._last_owner_activity_at = time.time()
            if self._active_lease is not None and self._active_lease.tier > PriorityTier.OWNER_WORK:
                evict_model = self._active_lease.model_id
                self._active_lease = None
                self._preemption_count += 1
                hooks_to_call = list(self._preempt_hooks)
            elif self._preempt_hooks:
                self._preemption_count += 1
                hooks_to_call = list(self._preempt_hooks)
        if evict_model is not None:
            self._run_unload_hooks(evict_model, f"owner_preempt:{reason}")
        for fn in hooks_to_call:
            try:
                fn(reason)
            except Exception:  # noqa: BLE001
                pass

    def end_owner_work(self) -> None:
        with self._lock:
            self._active_owner_runs = max(0, self._active_owner_runs - 1)
            self._last_owner_activity_at = time.time()

    def can_run_idle_life(self, *, now: float | None = None) -> tuple[bool, str]:
        """Return ``(allowed, reason)`` for Tier 3 Idle Life (e.g. Minecraft)."""
        ts = time.time() if now is None else now
        with self._lock:
            if self._is_estop_active():
                return False, "estop_active"
            if not self._idle_life_enabled:
                return False, "idle_life_disabled"
            if self._active_owner_runs > 0:
                return False, "owner_work_active"
            elapsed = ts - self._last_owner_activity_at
            if self._last_owner_activity_at > 0 and elapsed < self._idle_cooldown_s:
                remaining = round(self._idle_cooldown_s - elapsed, 1)
                return False, f"owner_cooldown_{remaining}s"
            return True, "idle_ready"

    def acquire_heavy_model(
        self,
        model_id: str,
        *,
        tier: PriorityTier,
        owner_tag: str = "runtime",
        estimated_gb: float = 10.0,
    ) -> tuple[bool, str]:
        """Enforce single-heavy-model-at-a-time residency with strict priority preemption and real unload."""
        preempted_model: str | None = None
        with self._lock:
            if tier == PriorityTier.IDLE_LIFE:
                ok, reason = self.can_run_idle_life()
                if not ok:
                    return False, reason
            if tier == PriorityTier.AWARENESS_SAFETY and self._active_owner_runs > 0:
                return False, "owner_work_active"
            if estimated_gb > self._memory_cap_gb:
                return False, f"exceeds_memory_cap_gb({estimated_gb}>{self._memory_cap_gb})"
            cur = self._active_lease
            if cur is not None and cur.model_id != model_id:
                if tier < cur.tier:
                    # Higher-priority work preempts lower-priority model slot and evicts it
                    preempted_model = cur.model_id
                    self._active_lease = HeavyModelLease(
                        model_id=model_id,
                        tier=tier,
                        owner_tag=owner_tag,
                        estimated_gb=estimated_gb,
                    )
                    self._preemption_count += 1
                else:
                    return False, f"busy_with:{cur.model_id}(tier={cur.tier.name})"
            else:
                self._active_lease = HeavyModelLease(
                    model_id=model_id,
                    tier=tier,
                    owner_tag=owner_tag,
                    estimated_gb=estimated_gb,
                )
        if preempted_model is not None:
            self._run_unload_hooks(preempted_model, f"preempted_by:{model_id}")
            return True, f"preempted:{preempted_model}"
        return True, "acquired"

    def release_heavy_model(self, model_id: str | None = None) -> None:
        with self._lock:
            if model_id is None or (self._active_lease and self._active_lease.model_id == model_id):
                self._active_lease = None

    def snapshot(self) -> dict[str, Any]:
        total_gb, avail_gb = _probe_host_memory_gb()
        with self._lock:
            idle_ok, idle_reason = self.can_run_idle_life()
            return {
                "host_total_gb": total_gb,
                "host_available_gb": avail_gb,
                "memory_cap_gb": self._memory_cap_gb,
                "active_owner_runs": self._active_owner_runs,
                "idle_life_enabled": self._idle_life_enabled,
                "idle_life_allowed_now": idle_ok,
                "idle_life_status": idle_reason,
                "estop_active": self._is_estop_active(),
                "preemption_count": self._preemption_count,
                "eviction_count": self._eviction_count,
                "last_evicted_model": self._last_evicted_model,
                "unload_backends": sorted(self._unload_hooks),
                "active_heavy_model": (
                    {
                        "model_id": self._active_lease.model_id,
                        "tier": self._active_lease.tier.name,
                        "owner_tag": self._active_lease.owner_tag,
                        "estimated_gb": self._active_lease.estimated_gb,
                    }
                    if self._active_lease is not None
                    else None
                ),
            }


__all__ = ["HeavyModelLease", "PriorityTier", "ResourceGovernor"]
