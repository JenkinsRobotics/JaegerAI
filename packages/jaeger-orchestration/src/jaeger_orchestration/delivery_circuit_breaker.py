"""Dead-target circuit breaker, idempotent delivery ledger, and bot loop guard.

Ported from Hermes Agent's dead_targets.py, delivery_ledger.py, and bot_loop_guard.py
to prevent provider 404 storms and infinite agent bounce loops.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class TargetCircuit:
    target_id: str
    consecutive_failures: int = 0
    quarantined_until: float = 0.0
    last_error: str = ""
    last_failure_at: float = 0.0

    def is_open(self, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        return t < self.quarantined_until


class DeliveryCircuitBreaker:
    """Quarantines failing provider/channel targets with capped exponential backoff."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        base_cooldown_s: float = 30.0,
        max_cooldown_s: float = 900.0,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.base_cooldown_s = max(1.0, float(base_cooldown_s))
        self.max_cooldown_s = max(self.base_cooldown_s, float(max_cooldown_s))
        self._targets: dict[str, TargetCircuit] = {}
        self._delivered_keys: dict[str, float] = {}
        self._bot_hops: dict[str, list[str]] = {}

    def record_failure(self, target_id: str, error: str, *, now: float | None = None) -> TargetCircuit:
        t = time.monotonic() if now is None else now
        c = self._targets.setdefault(target_id, TargetCircuit(target_id=target_id))
        c.consecutive_failures += 1
        c.last_error = str(error)[:300]
        c.last_failure_at = t
        if c.consecutive_failures >= self.failure_threshold:
            exponent = c.consecutive_failures - self.failure_threshold
            cooldown = min(self.max_cooldown_s, self.base_cooldown_s * (2 ** exponent))
            c.quarantined_until = t + cooldown
        return c

    def record_success(self, target_id: str) -> None:
        if target_id in self._targets:
            c = self._targets[target_id]
            c.consecutive_failures = 0
            c.quarantined_until = 0.0
            c.last_error = ""

    def allow(self, target_id: str, *, now: float | None = None) -> tuple[bool, str]:
        c = self._targets.get(target_id)
        if c is None:
            return True, ""
        t = time.monotonic() if now is None else now
        if c.is_open(t):
            rem = int(max(1.0, c.quarantined_until - t))
            return False, f"Target '{target_id}' quarantined for {rem}s after {c.consecutive_failures} failures: {c.last_error}"
        return True, ""

    def claim_delivery_key(self, key: str, *, ttl_s: float = 3600.0, now: float | None = None) -> bool:
        """Idempotent delivery ledger: returns True only on first unseen key within ttl_s."""
        t = time.monotonic() if now is None else now
        expired = [k for k, exp in self._delivered_keys.items() if exp <= t]
        for k in expired:
            del self._delivered_keys[k]
        if key in self._delivered_keys:
            return False
        self._delivered_keys[key] = t + max(1.0, float(ttl_s))
        return True

    def check_bot_hop(self, chain_id: str, bot_id: str, *, max_hops: int = 6) -> tuple[bool, str]:
        """Bot loop guard: blocks runaway A -> B -> A ping-pong chains."""
        hops = self._bot_hops.setdefault(chain_id, [])
        if len(hops) >= max_hops:
            return False, f"Bot chain '{chain_id}' hit max_hops={max_hops}"
        if len(hops) >= 2 and hops[-2] == bot_id and hops[-1] != bot_id:
            # Allow one round-trip, block repeated ping-pong
            if hops.count(bot_id) >= 2:
                return False, f"Bot loop detected in chain '{chain_id}' involving '{bot_id}'"
        hops.append(bot_id)
        return True, ""

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "targets": [
                {
                    **asdict(c),
                    "quarantined": c.is_open(now),
                    "cooldown_remaining_s": round(max(0.0, c.quarantined_until - now), 1),
                }
                for c in self._targets.values()
            ],
            "active_delivery_keys": len(self._delivered_keys),
            "tracked_chains": len(self._bot_hops),
        }
