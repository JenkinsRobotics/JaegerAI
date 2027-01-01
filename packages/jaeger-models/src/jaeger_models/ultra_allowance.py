"""Differentiate a spent Ultra monthly allowance from a brief request throttle."""

from __future__ import annotations

import logging
import re
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

from .google_ai_ultra import GoogleSubscriptionAuthError
from .ultra_oauth import balance, fetch_balance, reset_timestamp, save_balance


class UltraAllowanceExhausted(GoogleSubscriptionAuthError):
    retryable = False
    status_code = 429

    def __init__(self, reset_at: float | None):
        self.reset_at = reset_at
        super().__init__("The Google AI Ultra monthly allowance is exhausted.")


def _monthly(error: dict, details: list[dict]) -> bool:
    message = str(error.get("message", "")).lower()
    if re.search(r"monthly.{0,80}(?:allowance|limit|quota)|(?:allowance|quota|tokens|requests) per month", message):
        return True
    for item in [error, *details]:
        if item.get("reason") in ("MONTHLY_ALLOWANCE_EXHAUSTED", "MONTHLY_QUOTA_EXCEEDED"):
            return True
        violations = item.get("violations")
        if isinstance(violations, list):
            for violation in violations:
                if isinstance(violation, dict) and re.search(
                    r"month|per30days", str(violation.get("quotaId", "")), re.IGNORECASE
                ):
                    return True
    return False


def _retry_hint(details: list[dict], retry_after: str) -> float | None:
    """Short backoffs can be generic RPM hints, even on monthly failures."""
    now = time.time()
    hints = [retry_after, *(str(item.get("retryDelay", "")).removesuffix("s") for item in details)]
    for hint in hints:
        if not hint:
            continue
        try:
            if re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", hint):
                seconds = float(hint)
            else:
                stamp = parsedate_to_datetime(hint)
                if stamp.tzinfo is None:
                    continue
                seconds = stamp.timestamp() - now
            if 300 <= seconds <= 32 * 86400:
                return now + seconds
        except (ValueError, TypeError, OverflowError, OSError):
            logging.getLogger(__name__).debug("Ignoring invalid Ultra retry interval")
    return None


def handle_throttle(root: Path, token: str, error: dict, retry_after: str) -> None:
    """Only an explicit monthly signal or a verified empty balance stops recovery."""
    raw = error.get("details")
    details = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    monthly = _monthly(error, details)
    message = str(error.get("message", ""))
    if not monthly and re.search(r"per (?:minute|second)|requests? too fast", message, re.IGNORECASE):
        return
    reset = None
    for item in [error, *details]:
        metadata = item.get("metadata")
        reset = reset_timestamp(item.get("resetTime"))
        if reset is None and isinstance(metadata, dict):
            reset = reset_timestamp(metadata.get("resetTime"))
        if reset is not None:
            break
    # A model error may omit the reset or give a generic Retry-After. Verify
    # ambiguous cases with a single read-only check, never another inference.
    usage = {}
    if not monthly or reset is None:
        _, usage = fetch_balance(token)
    if not monthly and usage.get("remaining_percent") != 0:
        return
    reset = usage.get("resets_at_epoch") or reset or balance(root, token=token).get("resets_at_epoch")
    if reset is None and monthly:
        reset = _retry_hint(details, retry_after)
    empty = {"remaining_percent": 0, "checked_at": time.time()}
    if reset is not None:
        empty["resets_at_epoch"] = reset
    try:
        save_balance(root, token, empty)
    except (OSError, GoogleSubscriptionAuthError):
        # The turn still must not retry if local persistence is unavailable.
        raise UltraAllowanceExhausted(reset) from None
    raise UltraAllowanceExhausted(reset)
