"""Prompt-cache collapse detection across multi-turn agent conversations.

Adapted from Pydantic AI (MIT License) ``_cache_health.py`` (Claude Code thresholds).
Tracks established cached prefix size per ``(conversation_id, provider, model)`` and
classifies sudden drops as ``unexpected``, ``ttl_expired``, or ``compacted``.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MIN_CACHEABLE_TOKENS = 4096
MIN_MISSED_TOKENS = 2000
MIN_MISSED_RATIO = 0.05
DEFAULT_CACHE_TTL_S = 300.0


@dataclass(frozen=True)
class CacheCollapseEvent:
    conversation_id: str
    provider: str
    model: str
    previous_cached_tokens: int
    current_cached_tokens: int
    missed_tokens: int
    reason: str  # "unexpected" | "ttl_expired" | "compacted"


@dataclass
class _CacheMark:
    cached_tokens: int
    timestamp: float


class ConversationCacheMarkStore:
    """Thread-safe in-memory store detecting silent prompt-cache collapse."""

    def __init__(self, *, ttl_s: float = DEFAULT_CACHE_TTL_S, max_entries: int = 512) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._marks: dict[tuple[str, str, str], _CacheMark] = {}
        self._lock = threading.Lock()

    def record(
        self,
        *,
        conversation_id: str,
        provider: str,
        model: str,
        cache_read_tokens: int,
        compacted: bool = False,
        now: float | None = None,
    ) -> CacheCollapseEvent | None:
        ts = time.monotonic() if now is None else now
        key = (conversation_id, provider, model)
        with self._lock:
            prev = self._marks.get(key)
            event: CacheCollapseEvent | None = None
            if prev is not None and prev.cached_tokens >= MIN_CACHEABLE_TOKENS:
                missed = prev.cached_tokens - cache_read_tokens
                if missed >= MIN_MISSED_TOKENS and (missed / prev.cached_tokens) >= MIN_MISSED_RATIO:
                    if compacted:
                        reason = "compacted"
                    elif (ts - prev.timestamp) > self._ttl_s:
                        reason = "ttl_expired"
                    else:
                        reason = "unexpected"
                    event = CacheCollapseEvent(
                        conversation_id=conversation_id,
                        provider=provider,
                        model=model,
                        previous_cached_tokens=prev.cached_tokens,
                        current_cached_tokens=cache_read_tokens,
                        missed_tokens=missed,
                        reason=reason,
                    )
            if len(self._marks) >= self._max_entries and key not in self._marks:
                oldest = min(self._marks.items(), key=lambda kv: kv[1].timestamp)[0]
                del self._marks[oldest]
            self._marks[key] = _CacheMark(cached_tokens=cache_read_tokens, timestamp=ts)
            return event


def _sha256_short(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8", errors="replace")).hexdigest()[:24]


@dataclass(frozen=True)
class PrefixFingerprint:
    """Privacy-safe structural fingerprint of one inference request (hashes only, zero text/secrets)."""

    provider: str
    model: str
    session_id: str
    prompt_cache_key: str
    instructions_sha256: str
    tools_sha256: str
    tool_count: int
    input_item_count: int
    input_item_hashes: tuple[str, ...]
    timestamp: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "session_id": self.session_id,
            "prompt_cache_key": self.prompt_cache_key,
            "instructions_sha256": self.instructions_sha256,
            "tools_sha256": self.tools_sha256,
            "tool_count": self.tool_count,
            "input_item_count": self.input_item_count,
        }


@dataclass(frozen=True)
class PrefixDivergenceEvent:
    """Diagnostic describing exactly where two consecutive requests diverged (zero prompt text)."""

    session_id: str
    provider: str
    model: str
    step_index: int
    reasons: tuple[str, ...]
    matched_prefix_items: int
    previous_item_count: int
    current_item_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "provider": self.provider,
            "model": self.model,
            "step_index": self.step_index,
            "reasons": list(self.reasons),
            "matched_prefix_items": self.matched_prefix_items,
            "previous_item_count": self.previous_item_count,
            "current_item_count": self.current_item_count,
        }


def compute_prefix_fingerprint(
    *,
    provider: str,
    model: str,
    session_id: str,
    prompt_cache_key: str,
    instructions: str,
    tools: Sequence[Mapping[str, Any]] | None,
    input_items: Sequence[Mapping[str, Any]],
    now: float | None = None,
) -> PrefixFingerprint:
    """Compute a deterministic, privacy-safe hash fingerprint without retaining any prompt content."""
    tools_json = json.dumps(list(tools or ()), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    item_hashes = tuple(
        _sha256_short(json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str))
        for item in input_items
    )
    return PrefixFingerprint(
        provider=str(provider or ""),
        model=str(model or ""),
        session_id=str(session_id or ""),
        prompt_cache_key=str(prompt_cache_key or ""),
        instructions_sha256=_sha256_short(instructions or ""),
        tools_sha256=_sha256_short(tools_json),
        tool_count=len(tools or ()),
        input_item_count=len(input_items),
        input_item_hashes=item_hashes,
        timestamp=time.monotonic() if now is None else float(now),
    )


class PrefixDivergenceTracker:
    """Thread-safe tracker diagnosing prefix divergence across consecutive inference requests."""

    def __init__(self, *, max_sessions: int = 256, max_events: int = 256) -> None:
        self._max_sessions = max_sessions
        self._max_events = max_events
        self._last: dict[str, tuple[int, PrefixFingerprint]] = {}
        self._events: list[PrefixDivergenceEvent] = []
        self._lock = threading.Lock()

    def record(self, fp: PrefixFingerprint) -> PrefixDivergenceEvent | None:
        scope = fp.session_id or fp.prompt_cache_key or f"{fp.provider}:{fp.model}"
        with self._lock:
            prev_pair = self._last.get(scope)
            if prev_pair is None:
                if len(self._last) >= self._max_sessions:
                    oldest = min(self._last.items(), key=lambda kv: kv[1][1].timestamp)[0]
                    del self._last[oldest]
                self._last[scope] = (1, fp)
                return None

            step_idx, prev = prev_pair[0] + 1, prev_pair[1]
            reasons: list[str] = []
            if fp.model != prev.model:
                reasons.append("model_changed")
            if fp.prompt_cache_key != prev.prompt_cache_key:
                reasons.append("cache_key_changed")
            if fp.instructions_sha256 != prev.instructions_sha256:
                reasons.append("instructions_changed")
            if fp.tools_sha256 != prev.tools_sha256:
                reasons.append("tools_changed")

            common_len = min(len(prev.input_item_hashes), len(fp.input_item_hashes))
            matched = 0
            for idx in range(common_len):
                if prev.input_item_hashes[idx] == fp.input_item_hashes[idx]:
                    matched += 1
                else:
                    break
            if len(fp.input_item_hashes) < len(prev.input_item_hashes):
                reasons.append("history_shrunk")
            if matched < len(prev.input_item_hashes):
                reasons.append(f"input_prefix_mutated_at_{matched}")

            self._last[scope] = (step_idx, fp)
            if not reasons:
                return None

            ev = PrefixDivergenceEvent(
                session_id=scope,
                provider=fp.provider,
                model=fp.model,
                step_index=step_idx,
                reasons=tuple(reasons),
                matched_prefix_items=matched,
                previous_item_count=prev.input_item_count,
                current_item_count=fp.input_item_count,
            )
            self._events.append(ev)
            if len(self._events) > self._max_events:
                del self._events[: len(self._events) - self._max_events]
            return ev

    def recent_events(self, *, session_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._events if session_id is None else [e for e in self._events if e.session_id == session_id]
            return [e.to_dict() for e in rows[-max(1, limit) :]]

    def reset(self) -> None:
        with self._lock:
            self._last.clear()
            self._events.clear()


_SHARED_PREFIX_TRACKER = PrefixDivergenceTracker()


def get_prefix_divergence_tracker() -> PrefixDivergenceTracker:
    return _SHARED_PREFIX_TRACKER


__all__ = [
    "CacheCollapseEvent",
    "ConversationCacheMarkStore",
    "DEFAULT_CACHE_TTL_S",
    "MIN_CACHEABLE_TOKENS",
    "MIN_MISSED_RATIO",
    "MIN_MISSED_TOKENS",
    "PrefixDivergenceEvent",
    "PrefixDivergenceTracker",
    "PrefixFingerprint",
    "compute_prefix_fingerprint",
    "get_prefix_divergence_tracker",
]
