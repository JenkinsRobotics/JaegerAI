"""32 GB Apple Silicon Resource Governor & 3-Tier Owner-First Priority Scheduler.

Enforces two critical invariants for a 24/7 single-machine AI companion & droid:
1. **Single-Heavy-Model-at-a-Time Residency (Cross-Engine Verified):** Ensures heavy local
   LLMs / VLMs across Ollama, oMLX, and in-process MLX/GGUF NEVER remain resident together
   and OOM a 32 GB unified-memory host. Before granting any heavy-model lease, every
   registered residency backend is probed, conflicting resident models are actively unloaded,
   and post-unload residency is verified (fail-closed if eviction cannot be confirmed).
2. **Owner-First Preemption (`OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`):**
   Idle autonomy (e.g. headless Minecraft persistence) ONLY runs when the owner
   is idle past cooldown. The instant Tier 1 Owner Work arrives, all registered
   idle preemption hooks fire immediately to checkpoint state and yield 100% of
   compute to the owner.
"""

from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Callable, Mapping, Sequence

logger = logging.getLogger(__name__)


class PriorityTier(IntEnum):
    OWNER_WORK = 1
    AWARENESS_SAFETY = 2
    IDLE_LIFE = 3


_MEM_PROBE_CACHE: tuple[float, float, float] = (0.0, 32.0, 16.0)
_MEM_PROBE_LOCK = threading.Lock()


def _infer_backend_name(model_id: str) -> str:
    low = str(model_id or "").strip().lower()
    if low.startswith("omlx:"):
        return "omlx"
    if low.startswith(("mlx:", "gguf:", "local/")):
        return "local_engine"
    return "ollama"


def _strip_backend_prefix(model_id: str) -> str:
    raw = str(model_id or "").strip()
    low = raw.lower()
    for prefix in ("omlx:", "ollama:", "mlx:", "gguf:"):
        if low.startswith(prefix):
            return raw[len(prefix) :].strip()
    return raw


def _resident_matches(entry: Mapping[str, Any], keep_model_id: str) -> bool:
    if not keep_model_id:
        return False
    keep_bare = _strip_backend_prefix(keep_model_id).lower()
    cand_raw = str(entry.get("bare_id") or entry.get("id") or entry.get("model_id") or "").strip()
    cand_bare = _strip_backend_prefix(cand_raw).lower()
    if not keep_bare or not cand_bare:
        return False
    if cand_bare == keep_bare:
        return True
    return cand_bare.rsplit("/", 1)[-1] == keep_bare.rsplit("/", 1)[-1]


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
        except Exception as exc:  # noqa: BLE001
            logger.debug("Host memory probe fallback used: %s", exc, exc_info=True)
        _MEM_PROBE_CACHE = (time.monotonic(), total_gb, avail_gb)
        return total_gb, avail_gb


def _same_lease_target(cur: HeavyModelLease, model_id: str, backend: str) -> bool:
    if cur.backend != backend:
        return False
    cur_bare = _strip_backend_prefix(cur.model_id).lower()
    req_bare = _strip_backend_prefix(model_id).lower()
    if not cur_bare or not req_bare:
        return cur.model_id == model_id
    return cur_bare == req_bare or cur_bare.rsplit("/", 1)[-1] == req_bare.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class ResidencyBackend:
    """Verifiable residency adapter for one local heavy-model engine (Ollama, oMLX, local MLX/GGUF)."""

    name: str
    list_resident: Callable[[], Sequence[Mapping[str, Any]]]
    unload_all: Callable[[str, str], Any]  # (keep_model_id, reason) -> unloaded models


@dataclass
class HeavyModelLease:
    model_id: str
    tier: PriorityTier
    owner_tag: str
    estimated_gb: float
    backend: str = "ollama"
    acquired_at: float = field(default_factory=time.time)


class ResourceGovernor:
    """Coordinates 32 GB cross-engine model residency and Owner-First preemption across JaegerAI.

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
        self._eviction_lock = threading.Lock()
        self._memory_cap_gb = float(memory_cap_gb)
        self._idle_cooldown_s = float(idle_cooldown_s)
        self._idle_life_enabled = bool(idle_life_enabled)
        self._estop_latch = estop_latch
        self._active_owner_runs = 0
        self._last_owner_activity_at = 0.0
        self._active_lease: HeavyModelLease | None = None
        self._active_lease_refs: int = 0
        self._preempt_hooks: list[Callable[[str], None]] = []
        self._unload_hooks: dict[str, Callable[[str, str], None]] = {}
        self._residency_backends: dict[str, ResidencyBackend] = {}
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
        """Register a provider unload callback ``hook(model_id, reason)`` for residency eviction."""
        with self._lock:
            self._unload_hooks[str(backend_name)] = hook

    def register_residency_backend(
        self,
        backend_name: str,
        *,
        list_resident: Callable[[], Sequence[Mapping[str, Any]]],
        unload_all: Callable[[str, str], Any],
    ) -> None:
        """Register a verifiable residency backend with probe + unload callbacks."""
        clean = str(backend_name or "").strip().lower()
        if not clean:
            raise ValueError("backend_name is required")
        with self._lock:
            self._residency_backends[clean] = ResidencyBackend(
                name=clean,
                list_resident=list_resident,
                unload_all=unload_all,
            )

    def _run_unload_hooks(self, model_id: str, reason: str, *, skip_backends: set[str] | None = None) -> None:
        skip = skip_backends or set()
        with self._lock:
            hooks = [(name, fn) for name, fn in self._unload_hooks.items() if name not in skip]
            self._eviction_count += 1
            self._last_evicted_model = model_id
        for name, fn in hooks:
            try:
                fn(model_id, reason)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Governor unload hook '%s' failed during %s: %s", name, reason, exc, exc_info=True)

    def _evict_conflicting_backends(
        self,
        *,
        target_model_id: str,
        target_backend: str,
        reason: str,
    ) -> tuple[bool, list[str], str]:
        """Probe every registered ResidencyBackend, evict conflicting models, and verify zero remain.

        Fails closed (returns ``(False, evicted, error_reason)``) if any running backend refuses
        probing or still reports a conflicting resident model after eviction.
        """
        with self._lock:
            backends = list(self._residency_backends.values())
        evicted: list[str] = []
        for rb in backends:
            keep_id = target_model_id if rb.name == target_backend else ""
            try:
                resident = list(rb.list_resident() or ())
            except Exception as exc:  # noqa: BLE001
                logger.warning("Residency probe failed on backend '%s': %s", rb.name, exc, exc_info=True)
                return False, evicted, f"residency_probe_failed:{rb.name}:{exc}"

            def _is_conflicting(row: Any, _keep_id: str = keep_id, _rb: Any = rb) -> bool:
                if not isinstance(row, Mapping) or _resident_matches(row, _keep_id):
                    return False
                if _rb.name == "omlx" and _keep_id and row.get("pinned"):
                    try:
                        from jaeger_models.omlx import _can_coreside_pinned_omlx
                        if _can_coreside_pinned_omlx(row, keep_model_id=_keep_id):
                            return False
                    except Exception:  # noqa: BLE001
                        logger.debug("Could not check pinned oMLX coresidency", exc_info=True)
                return True

            conflicting = [r for r in resident if _is_conflicting(r)]
            if not conflicting:
                continue

            try:
                rb.unload_all(keep_id, reason)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Residency eviction failed on backend '%s': %s", rb.name, exc, exc_info=True)
                return False, evicted, f"eviction_failed:{rb.name}:{exc}"

            try:
                after = list(rb.list_resident() or ())
            except Exception as exc:  # noqa: BLE001
                logger.warning("Post-eviction residency probe failed on backend '%s': %s", rb.name, exc, exc_info=True)
                return False, evicted, f"residency_verify_failed:{rb.name}:{exc}"

            still_conflicting = [r for r in after if _is_conflicting(r)]
            if still_conflicting:
                names = ",".join(
                    str(r.get("id") or r.get("bare_id") or r.get("model_id") or "unknown")
                    for r in still_conflicting
                )
                return False, evicted, f"eviction_failed:{rb.name}:still_resident:{names}"

            for row in conflicting:
                evicted_id = str(row.get("id") or row.get("bare_id") or row.get("model_id") or rb.name)
                evicted.append(evicted_id)
                with self._lock:
                    self._eviction_count += 1
                    self._last_evicted_model = evicted_id
        return True, evicted, ""

    def list_resident_models(self) -> dict[str, list[dict[str, Any]]]:
        """Return live resident heavy models across all registered ResidencyBackends."""
        with self._lock:
            backends = list(self._residency_backends.values())
        out: dict[str, list[dict[str, Any]]] = {}
        for rb in backends:
            try:
                out[rb.name] = [dict(r) for r in (rb.list_resident() or ()) if isinstance(r, Mapping)]
            except Exception as exc:  # noqa: BLE001
                logger.debug("Governor list_resident_models failed for %s: %s", rb.name, exc, exc_info=True)
                out[rb.name] = [{"error": str(exc), "backend": rb.name}]
        return out

    def evict_all_resident(self, reason: str = "evict_all") -> tuple[bool, list[str], str]:
        """Release any active lease and actively evict + verify all registered residency backends."""
        with self._eviction_lock:
            with self._lock:
                cur = self._active_lease
                self._active_lease = None
                self._active_lease_refs = 0
                covered = set(self._residency_backends)
            ok, evicted, err = self._evict_conflicting_backends(
                target_model_id="",
                target_backend="",
                reason=reason,
            )
            if cur is not None:
                self._run_unload_hooks(cur.model_id, reason, skip_backends=covered)
            return ok, evicted, err

    def evict_active_model(self, reason: str = "evict") -> str | None:
        """Release the active heavy model lease and trigger real backend unload callbacks."""
        with self._eviction_lock:
            with self._lock:
                cur = self._active_lease
                self._active_lease = None
                self._active_lease_refs = 0
                covered = set(self._residency_backends)
            if covered:
                self._evict_conflicting_backends(target_model_id="", target_backend="", reason=reason)
            if cur is not None:
                self._run_unload_hooks(cur.model_id, reason, skip_backends=covered)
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
            except Exception as exc:  # noqa: BLE001
                logger.debug("Idle preempt hook error on disable: %s", exc, exc_info=True)

    def trigger_estop(self, reason: str = "operator_estop") -> None:
        """Hardware/embodiment emergency stop — immediately halts idle autonomy and latches E-Stop."""
        hooks_to_call: list[Callable[[str], None]] = []
        evict_model: str | None = None
        with self._eviction_lock:
            with self._lock:
                self._estop_active = True
                self._idle_life_enabled = False
                if self._active_lease is not None and self._active_lease.tier >= PriorityTier.AWARENESS_SAFETY:
                    evict_model = self._active_lease.model_id
                    self._active_lease = None
                    self._active_lease_refs = 0
                hooks_to_call = list(self._preempt_hooks)
                latch = self._estop_latch
                covered = set(self._residency_backends)
            if latch is not None and not getattr(latch, "engaged", False):
                latch.engage(reason, source="operator")
            if evict_model is not None:
                if covered:
                    self._evict_conflicting_backends(target_model_id="", target_backend="", reason=f"estop:{reason}")
                self._run_unload_hooks(evict_model, f"estop:{reason}", skip_backends=covered)
        for fn in hooks_to_call:
            try:
                fn(f"estop:{reason}")
            except Exception as exc:  # noqa: BLE001
                logger.debug("Idle preempt hook error on estop: %s", exc, exc_info=True)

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
        with self._eviction_lock:
            with self._lock:
                self._active_owner_runs += 1
                self._last_owner_activity_at = time.time()
                if self._active_lease is not None and self._active_lease.tier > PriorityTier.OWNER_WORK:
                    evict_model = self._active_lease.model_id
                    self._active_lease = None
                    self._active_lease_refs = 0
                    self._preemption_count += 1
                    hooks_to_call = list(self._preempt_hooks)
                elif self._preempt_hooks:
                    self._preemption_count += 1
                    hooks_to_call = list(self._preempt_hooks)
                covered = set(self._residency_backends)
            if evict_model is not None:
                if covered:
                    self._evict_conflicting_backends(
                        target_model_id="",
                        target_backend="",
                        reason=f"owner_preempt:{reason}",
                    )
                self._run_unload_hooks(evict_model, f"owner_preempt:{reason}", skip_backends=covered)
        for fn in hooks_to_call:
            try:
                fn(reason)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Idle preempt hook error on owner work: %s", exc, exc_info=True)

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
        backend: str | None = None,
    ) -> tuple[bool, str]:
        """Enforce cross-engine single-heavy-model-at-a-time residency with verified fail-closed eviction."""
        target_backend = (backend or _infer_backend_name(model_id)).strip().lower()
        with self._eviction_lock:
            preempted_model: str | None = None
            with self._lock:
                if tier == PriorityTier.IDLE_LIFE:
                    ok, reason = self.can_run_idle_life()
                    if not ok:
                        return False, reason
                if tier == PriorityTier.AWARENESS_SAFETY and self._is_estop_active():
                    return False, "estop_active"
                if tier == PriorityTier.AWARENESS_SAFETY and self._active_owner_runs > 0:
                    return False, "owner_work_active"
                if estimated_gb > self._memory_cap_gb:
                    return False, f"exceeds_memory_cap_gb({estimated_gb}>{self._memory_cap_gb})"
                cur = self._active_lease
                same_active = cur is not None and _same_lease_target(cur, model_id, target_backend)
                if cur is not None and not same_active:
                    if tier < cur.tier:
                        preempted_model = cur.model_id
                    else:
                        return False, f"busy_with:{cur.model_id}(tier={cur.tier.name})"
                covered = set(self._residency_backends)

            # Actively probe & evict any conflicting resident models across ALL local engines
            # BEFORE committing the lease (fail closed if eviction cannot be verified).
            evict_ok, evicted_models, evict_err = self._evict_conflicting_backends(
                target_model_id=model_id,
                target_backend=target_backend,
                reason=f"acquire:{model_id}",
            )
            if not evict_ok:
                return False, evict_err

            if preempted_model is not None:
                self._run_unload_hooks(
                    preempted_model,
                    f"preempted_by:{model_id}",
                    skip_backends=covered,
                )

            with self._lock:
                # Re-check policy invariants under _lock in case owner work or estop arrived during eviction.
                if tier == PriorityTier.IDLE_LIFE:
                    ok, reason = self.can_run_idle_life()
                    if not ok:
                        return False, reason
                if tier == PriorityTier.AWARENESS_SAFETY and self._is_estop_active():
                    return False, "estop_active"
                if tier == PriorityTier.AWARENESS_SAFETY and self._active_owner_runs > 0:
                    return False, "owner_work_active"
                if preempted_model is not None:
                    self._preemption_count += 1
                    self._active_lease_refs = 1
                    self._active_lease = HeavyModelLease(
                        model_id=model_id,
                        tier=tier,
                        owner_tag=owner_tag,
                        estimated_gb=estimated_gb,
                        backend=target_backend,
                    )
                elif self._active_lease is not None and _same_lease_target(self._active_lease, model_id, target_backend):
                    self._active_lease_refs = max(1, self._active_lease_refs) + 1
                    if tier < self._active_lease.tier:
                        self._active_lease.tier = tier
                else:
                    self._active_lease_refs = 1
                    self._active_lease = HeavyModelLease(
                        model_id=model_id,
                        tier=tier,
                        owner_tag=owner_tag,
                        estimated_gb=estimated_gb,
                        backend=target_backend,
                    )

            if preempted_model is not None:
                return True, f"preempted:{preempted_model}"
            if evicted_models:
                return True, f"evicted:{','.join(evicted_models)}"
            return True, "acquired"

    def release_heavy_model(self, model_id: str | None = None) -> None:
        with self._lock:
            if model_id is None:
                self._active_lease = None
                self._active_lease_refs = 0
                return
            if self._active_lease is not None and (
                self._active_lease.model_id == model_id
                or _same_lease_target(self._active_lease, model_id, _infer_backend_name(model_id))
            ):
                self._active_lease_refs = max(0, self._active_lease_refs - 1)
                if self._active_lease_refs == 0:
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
                "unload_backends": sorted(set(self._unload_hooks) | set(self._residency_backends)),
                "residency_backends": sorted(self._residency_backends),
                "active_heavy_model": (
                    {
                        "model_id": self._active_lease.model_id,
                        "backend": self._active_lease.backend,
                        "tier": self._active_lease.tier.name,
                        "owner_tag": self._active_lease.owner_tag,
                        "estimated_gb": self._active_lease.estimated_gb,
                        "lease_refs": self._active_lease_refs,
                    }
                    if self._active_lease is not None
                    else None
                ),
            }


__all__ = ["HeavyModelLease", "PriorityTier", "ResidencyBackend", "ResourceGovernor"]
