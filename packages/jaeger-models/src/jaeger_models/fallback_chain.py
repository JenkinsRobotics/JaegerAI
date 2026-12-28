"""Computer-wide Provider/Login Rests, Error Classification, and Work-Carrying Fallback Chains.

Clean-room Python implementation inspired by Codync `docs/features/agent-fallback.md` (Apache-2.0):
- Distinguishes usage-limit vs out-of-credits vs transient 429/overload vs signed-out vs offline.
- Shares provider cooldowns computer-wide so parallel bots never slam a resting provider.
- Carries work completed so far to the next fallback model/agent instead of restarting blind.
- Bounds every chain (each provider/model tried at most once per turn, max 4 steps).
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from email.utils import parsedate_to_datetime
import re
import socket
import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "FallbackChainExecutor",
    "FallbackReason",
    "FallbackStep",
    "SharedProviderRestRegistry",
    "build_carryover_prompt",
    "cloud_first_fallback_ids",
    "classify_provider_error",
    "extract_error_rest_info",
    "is_network_reachable",
]


class FallbackReason(str, Enum):
    USAGE_LIMIT = "usage_limit"
    OUT_OF_CREDITS = "out_of_credits"
    RATE_LIMITED = "rate_limited"
    OVERLOADED = "overloaded"
    SIGNED_OUT = "signed_out"
    NOT_STARTING = "not_starting"
    MODEL_MISSING = "model_missing"
    OFFLINE = "offline"
    NO_FALLBACK = "no_fallback"


_USAGE_LIMIT_RE = re.compile(
    r"(?:usage\s*limit|hit\s+your\s+.*limit|quota\s*exceeded|allowance\s+exhausted|budget\s+exhausted|usageLimitExceeded)",
    re.IGNORECASE,
)
_CREDITS_RE = re.compile(
    r"(?:out\s+of\s+credits|add\s+usage\s+credits|payment\s+required|credit\s+balance|insufficient[_\s]+quota|billing[_\s]+error|account[_\s]+on[_\s]+hold|\b402\b)",
    re.IGNORECASE,
)
_RATE_RE = re.compile(r"(?:rate[_\s]*limit|too\s+many\s+requests|\b429\b)", re.IGNORECASE)
_OVERLOAD_RE = re.compile(r"(?:overloaded|server[_\s]*error|service\s+unavailable|\b50[234]\b|\b529\b)", re.IGNORECASE)
_AUTH_RE = re.compile(r"(?:authentication[_\s]*failed|unauthorized|signed\s*out|invalid\s+api\s+key|\b401\b|-32000)", re.IGNORECASE)
_MISSING_MODEL_RE = re.compile(
    r"(?:model[_\s]*not[_\s]*found|model[_\s]*not[_\s]*supported|model.{0,60}not\s+supported|unknown\s+model|invalid[_\s]*model"
    # A bare "does not exist" also describes missing files, sessions, and tools; require "model" nearby.
    r"|\bmodels?\b[^\n]{0,80}?\bdoes\s+not\s+exist\b|\bdoes\s+not\s+exist\b[^\n]{0,40}?\bmodels?\b)",
    re.IGNORECASE,
)
_NOT_STARTING_RE = re.compile(r"(?:not\s+installed|command\s+not\s+found|exited\s+before|failed\s+to\s+start|timed?\s*out)", re.IGNORECASE)
_CONTEXT_FULL_RE = re.compile(r"(?:context\s+length\s+exceeded|maximum\s+context|prompt\s+is\s+too\s+long)", re.IGNORECASE)

_ESCALATING_RATE_RESTS_S = (60.0, 300.0, 1500.0, 3600.0)


def classify_provider_error(error_text: str, *, status_code: int | None = None) -> FallbackReason:
    """Classify an error into a deterministic fallback/rest action (usage-limit checked before 429)."""
    text = str(error_text or "")
    if _CONTEXT_FULL_RE.search(text):
        return FallbackReason.NO_FALLBACK
    if status_code == 402 or _CREDITS_RE.search(text):
        return FallbackReason.OUT_OF_CREDITS
    if _USAGE_LIMIT_RE.search(text):
        return FallbackReason.USAGE_LIMIT
    if status_code == 401 or _AUTH_RE.search(text):
        return FallbackReason.SIGNED_OUT
    if _MISSING_MODEL_RE.search(text):
        return FallbackReason.MODEL_MISSING
    if status_code == 429 or _RATE_RE.search(text):
        return FallbackReason.RATE_LIMITED
    if (status_code is not None and 500 <= status_code < 600) or _OVERLOAD_RE.search(text):
        return FallbackReason.OVERLOADED
    if _NOT_STARTING_RE.search(text):
        return FallbackReason.NOT_STARTING
    return FallbackReason.NO_FALLBACK



def _parse_retry_after_ts(headers: Any, *, now: float) -> float | None:
    if headers is None:
        return None
    raw = None
    if hasattr(headers, "get"):
        raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return None
    try:
        secs = float(val)
        if secs > 0:
            return now + min(secs, 7 * 86400.0)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(val)
        ts = dt.timestamp()
        if ts > now:
            return min(ts, now + 7 * 86400.0)
    except (TypeError, ValueError, OverflowError):
        logger.debug("handled exception in fallback_chain", exc_info=True)
        pass
    return None


def extract_error_rest_info(
    exc: BaseException,
    *,
    now: float | None = None,
) -> tuple[FallbackReason, float | None]:
    """Classify a raised provider exception and extract any Retry-After reset timestamp."""
    ts = time.time() if now is None else float(now)
    code = getattr(exc, "code", None)
    status_code = code if isinstance(code, int) else None
    reason = classify_provider_error(str(exc), status_code=status_code)
    reset_at = _parse_retry_after_ts(getattr(exc, "headers", None), now=ts)
    return reason, reset_at

def is_network_reachable(
    *,
    hosts: Sequence[tuple[str, int]] = (("1.1.1.1", 443), ("api.anthropic.com", 443)),
    timeout_s: float = 1.5,
) -> bool:
    """Fast TCP reachability probe so offline states never waste fallback chains."""
    for host, port in hosts:
        try:
            with socket.create_connection((host, port), timeout=timeout_s):
                return True
        except OSError:
            logger.debug("handled exception in fallback_chain", exc_info=True)
            continue
    return False


@dataclass(frozen=True)
class FallbackStep:
    provider_key: str
    model_id: str
    label: str = ""

    def step_key(self) -> str:
        return f"{self.provider_key.strip().lower()}::{self.model_id.strip().lower()}"


class SharedProviderRestRegistry:
    """Computer-wide shared provider/login cooldown registry across all bots and threads."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rests: dict[str, dict[str, Any]] = {}

    def mark_resting(
        self,
        provider_key: str,
        reason: FallbackReason,
        *,
        reset_at: float | None = None,
        now: float | None = None,
    ) -> float:
        key = str(provider_key or "").strip().lower()
        if not key or reason in (FallbackReason.MODEL_MISSING, FallbackReason.NO_FALLBACK, FallbackReason.OFFLINE):
            return 0.0
        ts = time.time() if now is None else float(now)
        with self._lock:
            prev = self._rests.get(key) or {}
            streak = int(prev.get("streak") or 0) + 1
            if reset_at is not None and reset_at > ts:
                until = float(reset_at)
            elif reason == FallbackReason.OUT_OF_CREDITS:
                until = ts + 6 * 3600.0
            elif reason in (FallbackReason.USAGE_LIMIT, FallbackReason.SIGNED_OUT):
                until = ts + 3600.0
            elif reason == FallbackReason.NOT_STARTING:
                until = ts + 300.0
            else:
                dur = _ESCALATING_RATE_RESTS_S[min(streak - 1, len(_ESCALATING_RATE_RESTS_S) - 1)]
                until = ts + dur
            self._rests[key] = {
                "provider_key": key,
                "reason": reason.value,
                "streak": streak,
                "until": until,
                "updated_at": ts,
            }
            return until

    def is_resting(self, provider_key: str, *, now: float | None = None) -> dict[str, Any] | None:
        key = str(provider_key or "").strip().lower()
        ts = time.time() if now is None else float(now)
        with self._lock:
            entry = self._rests.get(key)
            if entry is None:
                return None
            if float(entry["until"]) <= ts:
                self._rests.pop(key, None)
                return None
            return dict(entry)

    def clear_rest(self, provider_key: str) -> None:
        with self._lock:
            self._rests.pop(str(provider_key or "").strip().lower(), None)

    def snapshot(self, *, now: float | None = None) -> list[dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            expired = [k for k, v in self._rests.items() if float(v["until"]) <= ts]
            for k in expired:
                self._rests.pop(k, None)
            return [dict(v) for v in self._rests.values()]


def build_carryover_prompt(
    *,
    original_prompt: str,
    prior_work_summary: str,
    from_model: str,
    to_model: str,
) -> str:
    """Carry work already done in a failed/rate-limited attempt to the fallback model/agent."""
    prior = str(prior_work_summary or "").strip()
    if not prior:
        return original_prompt
    return (
        f"[Fallback handoff from {from_model} -> {to_model}]\n"
        "Continue this turn without redoing completed work. Summary of work already performed:\n"
        f"{prior[:1800]}\n\n"
        f"Original request:\n{original_prompt}"
    )


class FallbackChainExecutor:
    """Executes a bounded ordered fallback chain (max 4 steps, each tried at most once per turn)."""

    def __init__(
        self,
        rests: SharedProviderRestRegistry,
        *,
        network_probe: Callable[[], bool] | None = None,
        max_steps: int = 4,
    ) -> None:
        self._rests = rests
        self._probe = network_probe or is_network_reachable
        self._max_steps = max(1, min(int(max_steps), 4))

    def run(
        self,
        *,
        steps: Sequence[FallbackStep],
        prompt: str,
        invoke: Callable[[FallbackStep, str], Mapping[str, Any]],
        prior_work_getter: Callable[[], str] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        seen: set[str] = set()
        ordered: list[FallbackStep] = []
        for s in steps:
            sk = s.step_key()
            if sk not in seen:
                seen.add(sk)
                ordered.append(s)
            if len(ordered) >= self._max_steps:
                break

        attempts: list[dict[str, Any]] = []
        first_step = ordered[0] if ordered else None
        for idx, step in enumerate(ordered):
            resting = self._rests.is_resting(step.provider_key, now=ts)
            if resting is not None:
                attempts.append({"step": asdict(step), "skipped": True, "reason": resting["reason"]})
                continue
            cur_prompt = prompt
            if idx > 0 and first_step is not None and prior_work_getter is not None:
                cur_prompt = build_carryover_prompt(
                    original_prompt=prompt,
                    prior_work_summary=prior_work_getter(),
                    from_model=first_step.model_id,
                    to_model=step.model_id,
                )
            try:
                res = dict(invoke(step, cur_prompt))
                if res.get("ok", True) and not res.get("error"):
                    self._rests.clear_rest(step.provider_key)
                    switched = idx > 0 and first_step is not None
                    notice = (
                        f"Switched from {first_step.model_id} to {step.model_id} for this turn."
                        if switched
                        else ""
                    )
                    return {
                        "ok": True,
                        "step": asdict(step),
                        "switched": switched,
                        "notice": notice,
                        "attempts": attempts,
                        "result": res,
                    }
                err_txt = str(res.get("error") or "provider error")
                status_code = int(res["status_code"]) if res.get("status_code") is not None else None
            except Exception as exc:  # noqa: BLE001
                err_txt = f"{type(exc).__name__}: {exc}"
                status_code = getattr(exc, "status_code", None)

            reason = classify_provider_error(err_txt, status_code=status_code)
            if reason in (FallbackReason.OVERLOADED, FallbackReason.NOT_STARTING, FallbackReason.SIGNED_OUT):
                if not self._probe():
                    attempts.append({"step": asdict(step), "error": err_txt, "reason": FallbackReason.OFFLINE.value})
                    return {"ok": False, "offline": True, "reason": FallbackReason.OFFLINE.value, "attempts": attempts}
            self._rests.mark_resting(step.provider_key, reason, now=ts)
            attempts.append({"step": asdict(step), "error": err_txt, "reason": reason.value})
            if reason == FallbackReason.NO_FALLBACK:
                return {"ok": False, "reason": reason.value, "error": err_txt, "attempts": attempts}

        return {"ok": False, "reason": "all_fallbacks_exhausted", "attempts": attempts}


def cloud_first_fallback_ids(
    primary_id: str,
    *,
    configured_ids: Sequence[str] = (),
    bucket_ids: Sequence[str] = (),
    local_ids: Sequence[str] = (),
    is_cloud: Callable[[str], bool],
    allow_external_acp: bool | None = None,
) -> list[str]:
    """Order failover legs for a cloud model: other cloud routes first, local legs last.

    Cloud candidates come from the routing config (``configured_ids``, in the order given)
    and then from available subscription buckets (``bucket_ids``). Nothing is hardcoded:
    the caller passes whatever the current config and discovery report. The primary, blanks,
    duplicates, and metered-only routes the caller excluded are dropped. ``agy-acp:`` routes
    are skipped unless the primary itself is an ``agy-acp:`` route (external ACP bridge).
    """
    primary = str(primary_id or "").strip()
    if allow_external_acp is None:
        allow_external_acp = primary.lower().startswith("agy-acp:")
    ordered: list[str] = []
    seen = {primary.lower()} if primary else set()

    def _add(candidate: str, *, want_cloud: bool) -> None:
        cid = str(candidate or "").strip()
        if not cid or cid.lower() in seen:
            return
        if bool(is_cloud(cid)) != want_cloud:
            return
        if want_cloud and cid.lower().startswith("agy-acp:") and not allow_external_acp:
            return
        seen.add(cid.lower())
        ordered.append(cid)

    for cid in (*configured_ids, *bucket_ids):
        _add(cid, want_cloud=True)
    for lid in local_ids:
        _add(lid, want_cloud=False)
    return ordered
