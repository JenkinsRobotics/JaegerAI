"""Validation helpers, active-window checks, and BotRoutine model for routines."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .bot_exchange import RoutineError

_HIDDEN_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u202e"})
_INJECTION_NOTE_RE = re.compile(
    r"(?:ignore\s+(?:all\s+|previous\s+|prior\s+)*instructions|system\s+prompt\s+override|"
    r"do\s+not\s+tell\s+the\s+user|you\s+are\s+now\s+in\s+developer\s+mode)",
    re.IGNORECASE,
)
_SECRET_NOTE_RE = re.compile(
    r"(?:\bAKIA[0-9A-Z]{16}\b|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|"
    r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{20,}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
)
_PASS_RE = re.compile(r"^\s*\(\s*pass\s*\)\s*$", re.IGNORECASE)


def _estimate_tokens(text: str) -> int:
    clean = str(text or "")
    if not clean:
        return 0
    return max(1, (len(clean) + 3) // 4)


def validate_kept_note(content: str, *, max_tokens: int = 2000) -> str:
    """Validate a persistent progress note or follow-up note (size, hidden chars, injection, secrets)."""
    text = str(content or "").strip()
    if not text:
        return ""
    if any(ch in text for ch in _HIDDEN_CHARS):
        raise RoutineError("unsafe_note", "Note contains hidden Unicode control characters and was rejected.")
    if _INJECTION_NOTE_RE.search(text):
        raise RoutineError("unsafe_note", "Note looks like planted prompt-injection instructions and was rejected.")
    if _SECRET_NOTE_RE.search(text):
        raise RoutineError("unsafe_note", "Note contains raw credentials/secrets and was rejected.")
    tokens = _estimate_tokens(text)
    if tokens > max_tokens:
        raise RoutineError(
            "note_too_long",
            f"Note is ~{tokens} tokens (limit {max_tokens}). Shorten it to current state/cursor rather than appending history.",
        )
    return text


def is_silent_pass(text: str) -> bool:
    """True when a bot follow-up reply is a silent `(pass)` indicating nothing changed."""
    return bool(_PASS_RE.match(str(text or "")))


SUPPORTED_DELIVERY_CHANNELS = (
    "local_log", "imessage", "telegram", "discord", "slack", "matrix", "webhook", "email",
)

EVENT_SOURCE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "gmail",
        "label": "Gmail",
        "category": "grokbot_listener",
        "event_types": ["message.received", "thread.replied", "label.added"],
        "filter_hints": ["from=...", "subject=...", "label=...", "event_type=message.received"],
    },
    {
        "id": "slack",
        "label": "Slack",
        "category": "grokbot_listener",
        "event_types": ["message.posted", "mention", "dm.received", "reaction.added"],
        "filter_hints": ["channel=...", "user=...", "event_type=mention"],
    },
    {
        "id": "github",
        "label": "GitHub",
        "category": "grokbot_listener",
        "event_types": ["pr.opened", "pr.merged", "pr.closed", "issue.opened", "check.failed", "comment.created"],
        "filter_hints": ["repo=...", "author=...", "event_type=pr.merged"],
    },
    {
        "id": "linear",
        "label": "Linear",
        "category": "grokbot_listener",
        "event_types": ["issue.created", "issue.updated", "issue.state_changed", "comment.created"],
        "filter_hints": ["team=...", "state=...", "assignee=...", "event_type=issue.state_changed"],
    },
    {
        "id": "email",
        "label": "Email",
        "category": "channel",
        "event_types": ["message.received"],
        "filter_hints": ["from=...", "subject=..."],
    },
    {
        "id": "imessage",
        "label": "iMessage",
        "category": "channel",
        "event_types": ["message.received"],
        "filter_hints": ["sender=..."],
    },
    {
        "id": "telegram",
        "label": "Telegram",
        "category": "channel",
        "event_types": ["message.received"],
        "filter_hints": ["sender=...", "chat_id=..."],
    },
    {
        "id": "discord",
        "label": "Discord",
        "category": "channel",
        "event_types": ["message.received"],
        "filter_hints": ["channel=...", "sender=..."],
    },
    {
        "id": "webhook",
        "label": "Webhook",
        "category": "generic",
        "event_types": ["webhook.received"],
        "filter_hints": ["event_type=..."],
    },
    {
        "id": "filesystem",
        "label": "Filesystem",
        "category": "local_watcher",
        "event_types": ["file.created", "file.modified"],
        "filter_hints": ["path=..."],
    },
    {
        "id": "system",
        "label": "System",
        "category": "local_watcher",
        "event_types": ["health.alert", "task.completed"],
        "filter_hints": ["event_type=..."],
    },
)

SUPPORTED_EVENT_SOURCES: tuple[str, ...] = tuple(item["id"] for item in EVENT_SOURCE_CATALOG) + ("*",)

_ACTIVE_HOURS_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")
_WEEKDAY_ORDER = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY_ALIASES: dict[str, tuple[str, ...]] = {
    "mon": ("mon",),
    "monday": ("mon",),
    "tue": ("tue",),
    "tues": ("tue",),
    "tuesday": ("tue",),
    "wed": ("wed",),
    "wednesday": ("wed",),
    "thu": ("thu",),
    "thur": ("thu",),
    "thurs": ("thu",),
    "thursday": ("thu",),
    "fri": ("fri",),
    "friday": ("fri",),
    "sat": ("sat",),
    "saturday": ("sat",),
    "sun": ("sun",),
    "sunday": ("sun",),
    "weekdays": ("mon", "tue", "wed", "thu", "fri"),
    "weekday": ("mon", "tue", "wed", "thu", "fri"),
    "weekends": ("sat", "sun"),
    "weekend": ("sat", "sun"),
}


def validate_active_hours(active_hours: str) -> str:
    """Validate and normalize an active_hours window ('HH:MM-HH:MM', 24-hour clock)."""
    raw = str(active_hours or "").strip()
    if not raw:
        return ""
    m = _ACTIVE_HOURS_RE.match(raw)
    if not m:
        raise RoutineError("bad_timing", "active_hours must use 'HH:MM-HH:MM' 24-hour format (e.g. '08:00-19:00').")
    sh, sm, eh, em = (int(m.group(i)) for i in range(1, 5))
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        raise RoutineError("bad_timing", "active_hours hours must be 00..23 and minutes 00..59.")
    if (sh, sm) == (eh, em):
        raise RoutineError("bad_timing", "active_hours start and end cannot be identical.")
    return f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"


def validate_active_days(active_days: str) -> str:
    """Validate and normalize active_days (e.g. 'mon,tue,wed,thu,fri', 'weekdays', 'weekends')."""
    raw = str(active_days or "").strip().lower()
    if not raw or raw in ("all", "daily", "*"):
        return ""
    chosen: set[str] = set()
    for part in re.split(r"[\s,;]+", raw):
        tok = part.strip()
        if not tok:
            continue
        mapped = _WEEKDAY_ALIASES.get(tok)
        if mapped is None:
            raise RoutineError(
                "bad_timing",
                f"Unknown day token {tok!r} in active_days (use mon..sun, weekdays, or weekends).",
            )
        chosen.update(mapped)
    if len(chosen) == len(_WEEKDAY_ORDER):
        return ""
    return ",".join(d for d in _WEEKDAY_ORDER if d in chosen)


def _now_in_routine_tz(tz_name: str, now: float) -> datetime:
    clean = str(tz_name or "local").strip()
    if clean.upper() == "UTC":
        return datetime.fromtimestamp(now, tz=dt_timezone.utc)
    if not clean or clean.lower() == "local":
        return datetime.fromtimestamp(now)
    try:
        return datetime.fromtimestamp(now, tz=ZoneInfo(clean))
    except ZoneInfoNotFoundError:
        return datetime.fromtimestamp(now)


def is_in_active_window(routine: BotRoutine, *, now: float | None = None) -> bool:
    """Return True if now falls inside the routine's active_days and active_hours window."""
    ts = time.time() if now is None else float(now)
    has_days = bool(str(routine.active_days or "").strip())
    has_hours = bool(str(routine.active_hours or "").strip())
    if not has_days and not has_hours:
        return True
    dt = _now_in_routine_tz(routine.timezone, ts)
    if has_days:
        allowed = {d.strip().lower() for d in routine.active_days.split(",") if d.strip()}
        if allowed and _WEEKDAY_ORDER[dt.weekday()] not in allowed:
            return False
    if has_hours:
        m = _ACTIVE_HOURS_RE.match(routine.active_hours.strip())
        if m:
            start_m = int(m.group(1)) * 60 + int(m.group(2))
            end_m = int(m.group(3)) * 60 + int(m.group(4))
            cur_m = dt.hour * 60 + dt.minute
            if start_m < end_m:
                if not (start_m <= cur_m < end_m):
                    return False
            else:
                # Overnight window (e.g. 22:00-06:00)
                if not (cur_m >= start_m or cur_m < end_m):
                    return False
    return True


def routine_lifecycle_status(routine: BotRoutine, *, now: float | None = None) -> str:
    """Compute effective lifecycle status: expired | disabled | paused | outside_window | cooldown | active."""
    ts = time.time() if now is None else float(now)
    if routine.expires_at is not None and ts >= routine.expires_at:
        return "expired"
    if routine.max_runs is not None and routine.run_count >= routine.max_runs:
        return "expired"
    if not routine.enabled:
        return "disabled"
    if routine.paused_until is not None and routine.paused_until > ts:
        return "paused"
    if not is_in_active_window(routine, now=ts):
        return "outside_window"
    if (
        routine.cooldown_s is not None
        and routine.cooldown_s > 0
        and routine.last_run_at is not None
        and (ts - routine.last_run_at) < routine.cooldown_s
    ):
        return "cooldown"
    return "active"


@dataclass
class BotRoutine:
    routine_id: str
    bot_id: str
    name: str
    instruction: str
    trigger_type: str = "cron"  # cron | interval | webhook | event
    cron_expr: str = ""
    interval_s: float | None = None
    timezone: str = "local"
    deliver_to: str = "bot_dm"  # main_chat | bot_dm | channel | room | silent
    delivery_channel: str = ""
    delivery_recipient: str = ""
    folder: str = ""
    event_source: str = ""
    event_filter: str = ""
    webhook_token: str = ""
    timeout_s: float = 900.0
    enabled: bool = True
    progress_note: str = ""
    next_run_at: float | None = None
    last_run_at: float | None = None
    last_status: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    paused_until: float | None = None
    expires_at: float | None = None
    max_runs: int | None = None
    run_count: int = 0
    active_hours: str = ""
    active_days: str = ""
    cooldown_s: float | None = None

    def to_dict(self, *, include_secret: bool = False) -> dict[str, Any]:
        d = asdict(self)
        if not include_secret:
            d["webhook_token"] = "***" if self.webhook_token else ""
        d["lifecycle_status"] = routine_lifecycle_status(self)
        return d


