"""Secret masking for knowledge intake — one choke point before anything is stored.

Thin wrapper over :mod:`jaeger_authority.redact` (the platform-wide credential
scrubber) with a minimal built-in fallback if ``jaeger_authority`` is unavailable,
plus post-masking hashing and triage scrubbing helpers.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Mapping, Sequence

try:  # pragma: no cover - exercised through the normal install layout
    from jaeger_authority.redact import redact_object as _authority_redact_object
    from jaeger_authority.redact import redact_text as _authority_redact_text
except Exception:  # pragma: no cover - authority not installed in a minimal env  # health: allow JH003 -- boundary handler returns structured error without crashing caller
    _authority_redact_object = None
    _authority_redact_text = None

#: Placeholder the authority scrubber uses for short secrets.
MASK = "***REDACTED***"

#: Item fields that carry free text and therefore always pass through masking.
TEXT_FIELDS = ("title", "text", "link", "source_id", "kind", "thread_id")

#: Item fields that are lists of mappings (people, attachments) and are walked.
LIST_FIELDS = ("people", "attachments")

MAX_STORED_CHARS = 60_000
MAX_TRIAGE_CHARS = 6_000

_FALLBACK_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"sk-[A-Za-z0-9_-]{8,}",
        r"gh[pousr]_[A-Za-z0-9]{8,}",
        r"AKIA[A-Z0-9]{12,}",
        r"xox[baprs]-[A-Za-z0-9-]{8,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    )
)


def _fallback_redact(text: str) -> str:
    for pattern in _FALLBACK_PATTERNS:
        text = pattern.sub(lambda m: m.group(0)[:3] + "..." + m.group(0)[-2:], text)
    return text


def _fallback_redact_object(value: Any) -> Any:
    if isinstance(value, str):
        return _fallback_redact(value.replace("\x00", ""))
    if isinstance(value, Mapping):
        return {k: _fallback_redact_object(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_fallback_redact_object(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_fallback_redact_object(v) for v in value)
    return value


def redact_text(text: Any) -> str:
    """Mask credentials in free text and drop NUL bytes. Never raises or returns ``None``."""
    if text is None or text == "":
        return ""
    if not isinstance(text, str):
        text = str(text)
    cleaned = text.replace("\x00", "")
    if _authority_redact_text is not None:
        return _authority_redact_text(cleaned)
    return _fallback_redact(cleaned)


#: Alias used by KI-4 callers.
redact = redact_text


def redact_payload(value: Any) -> Any:
    """Mask every string inside a nested structure (dicts, lists, tuples)."""
    if _authority_redact_object is not None:
        return _authority_redact_object(value)
    return _fallback_redact_object(value)


def normalize_text(value: Any) -> str:
    """Masked, whitespace-collapsed text: the canonical form hashed for dedupe."""
    return " ".join(redact_text(value or "").split())


def content_hash(value: str | Mapping[str, Any]) -> str:
    """SHA-256 of masked, whitespace-normalized text (accepts an item mapping or plain string)."""
    if isinstance(value, Mapping):
        text = normalize_text(value.get("text"))
        payload: dict[str, str] = {"text": text} if text else {
            "source_id": normalize_text(value.get("source_id")),
            "title": normalize_text(value.get("title")),
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return hashlib.sha256(normalize_text(value).encode("utf-8")).hexdigest()


def sanitize_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """Return a masked copy of a raw item: no unmasked text field escapes to the ledger."""
    out: dict[str, Any] = dict(item)
    for field in TEXT_FIELDS:
        if field in out and out[field] is not None:
            out[field] = redact_text(out[field])
    for field in LIST_FIELDS:
        if field in out:
            out[field] = redact_payload(list(out[field] or []))
    if isinstance(out.get("payload"), Mapping):
        out["payload"] = redact_payload(dict(out["payload"]))
    out["content_hash"] = content_hash(out)
    return out


def scrub_item_text(text: str, *, limit: int = MAX_STORED_CHARS) -> str:
    """Redact secrets, drop control characters, collapse whitespace, then bound size."""
    if not text:
        return ""
    out = redact_text(str(text))
    out = "".join(ch for ch in out if ch in "\n\t\r " or ch.isprintable())
    out = " ".join(out.replace("\r", " ").replace("\n", " ").replace("\t", " ").split())
    if len(out) > limit:
        out = out[: limit - 1].rstrip() + "…"
    return out


def scrub_for_triage(item: Mapping[str, Any], *, limit: int = MAX_TRIAGE_CHARS) -> dict[str, Any]:
    """Redacted, truncated view of an item for the local model (no raw text)."""
    people = item.get("people") or []
    people_view = [
        {
            "role": str(p.get("role") or ""),
            "display": scrub_item_text(str(p.get("display") or ""), limit=120),
        }
        for p in people
        if isinstance(p, Mapping)
    ]
    return {
        "source": str(item.get("source") or ""),
        "title": scrub_item_text(str(item.get("title") or ""), limit=200),
        "text": scrub_item_text(str(item.get("text") or ""), limit=limit),
        "people": people_view,
        "age_days": _age_days(item.get("ts")),
        "lane": str(item.get("lane") or "live"),
    }


def scrub_people(people: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Redact handle/display strings without destroying the routing handle itself."""
    out: list[dict[str, str]] = []
    for person in people:
        if not isinstance(person, Mapping):
            continue
        out.append(
            {
                "role": str(person.get("role") or "")[:24],
                "handle": redact_text(str(person.get("handle") or ""))[:200],
                "display": redact_text(str(person.get("display") or ""))[:120],
            }
        )
    return out


def _age_days(ts: Any) -> float:
    try:
        return max(0.0, (time.time() - float(ts)) / 86_400.0)
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return 0.0


__all__ = [
    "LIST_FIELDS",
    "MASK",
    "MAX_STORED_CHARS",
    "MAX_TRIAGE_CHARS",
    "TEXT_FIELDS",
    "content_hash",
    "normalize_text",
    "redact",
    "redact_payload",
    "redact_text",
    "sanitize_item",
    "scrub_for_triage",
    "scrub_item_text",
    "scrub_people",
]
