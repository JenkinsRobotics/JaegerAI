"""Deterministic extraction, normalization, and deduplication of session invariants."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_INVARIANT_HEADER_RE = re.compile(r"\b(X-[A-Za-z0-9-]+:\s*[^\s,;`'\"`]+)")
_INVARIANT_CODE_RE = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]{2,}){1,4})\b")
_INVARIANT_ROUTE_RE = re.compile(r"\b((?:GET|POST|PUT|PATCH|DELETE|HEAD)\s+/[A-Za-z0-9_./{}-]+)")
_INVARIANT_BULLET_PREFIX_RE = re.compile(r"^(?:[-*•–—]\s+|\d+[.)]\s+)+")
_INVARIANT_WRAPPER_PREFIXES = (
    "[session context compressed]",
    "## preserved exact invariants",
    "preserved session invariants from earlier compacted turns",
)


def normalize_invariant(raw: str) -> str:
    """Strip nested bullet prefixes, collapse whitespace, and ignore compaction wrapper lines."""
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return ""
    while True:
        stripped = _INVARIANT_BULLET_PREFIX_RE.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    text = text.rstrip(".,;").strip()
    if not text:
        return ""
    lowered = text.lower()
    if any(lowered.startswith(prefix) for prefix in _INVARIANT_WRAPPER_PREFIXES):
        return ""
    return text


def dedupe_invariants(items: Iterable[Any] | None, *, cap: int = 20) -> list[str]:
    """Normalize and case-insensitively deduplicate preserved invariants."""
    out: list[str] = []
    seen: set[str] = set()
    for item in (items or ()):
        norm = normalize_invariant(str(item))
        if not norm:
            continue
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)
        if len(out) >= cap:
            break
    return out


def extract_exact_invariants(messages: list[Mapping[str, Any]], *, max_items: int = 16) -> list[str]:
    """Deterministically extract exact headers, magic codes, API routes, and MUST/FORBIDDEN rules."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = normalize_invariant(item)
        if not cleaned or len(found) >= max_items:
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            found.append(cleaned)

    for m in messages:
        text = str(m.get("content") or "")
        if not text:
            continue
        for match in _INVARIANT_HEADER_RE.findall(text):
            _add(f"Header: {match}")
        for match in _INVARIANT_CODE_RE.findall(text):
            if any(ch.isdigit() for ch in match) or match.count("-") >= 2:
                _add(f"Token/Code: {match}")
        for match in _INVARIANT_ROUTE_RE.findall(text):
            _add(f"Endpoint: {match}")
        for line in text.splitlines():
            s = normalize_invariant(line)
            if 12 <= len(s) <= 220 and any(
                kw in s for kw in ("MUST", "FORBIDDEN", "INVARIANT", "NEVER", "STRICT", "soft-archive")
            ):
                _add(s)
    return found


__all__ = ["dedupe_invariants", "extract_exact_invariants", "normalize_invariant"]
