"""Information-flow taint tracking and credential stripping.

Adapted from OpenJarvis Contributors (Stanford Hazy Research / Scaling
Intelligence Lab, Apache License, Version 2.0) and tailored for JaegerAI's
fail-closed sink boundaries (cloud prompts, external channels, analytics,
and public artifacts).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Generic, Iterable, Mapping, TypeVar

T = TypeVar("T")
U = TypeVar("U")


class TaintLabel(str, Enum):
    """Information-flow taint classifications."""

    PII = "pii"
    SECRET = "secret"
    USER_PRIVATE = "user_private"
    HEALTH = "health"
    EXTERNAL = "external"


@dataclass(frozen=True)
class TaintSet:
    """Immutable set of taint labels attached to a value."""

    labels: frozenset[TaintLabel] = field(default_factory=frozenset)

    def union(self, other: TaintSet) -> TaintSet:
        """Return a new TaintSet containing the union of labels."""
        return TaintSet(labels=self.labels | other.labels)

    def with_labels(self, *labels: TaintLabel) -> TaintSet:
        """Return a new TaintSet with additional labels added."""
        return TaintSet(labels=self.labels | frozenset(labels))

    def without(self, *labels: TaintLabel) -> TaintSet:
        """Return a new TaintSet with the specified labels removed."""
        return TaintSet(labels=self.labels - frozenset(labels))

    def has(self, label: TaintLabel) -> bool:
        """Return True if *label* is present in this set."""
        return label in self.labels

    def to_list(self) -> list[str]:
        """Return sorted string label values for JSON serialization."""
        return sorted(label.value for label in self.labels)

    def __bool__(self) -> bool:
        return bool(self.labels)

    @classmethod
    def from_labels(cls, *labels: TaintLabel) -> TaintSet:
        """Construct a TaintSet from zero or more TaintLabel values."""
        return cls(labels=frozenset(labels))


@dataclass(frozen=True)
class TaintedValue(Generic[T]):
    """Immutable wrapper pairing a value with its information-flow taint."""

    value: T
    taint: TaintSet = field(default_factory=TaintSet)
    source: str = ""

    def merge_taint(self, extra: TaintSet) -> TaintedValue[T]:
        """Return a copy with *extra* taint labels merged in."""
        return TaintedValue(
            value=self.value,
            taint=self.taint.union(extra),
            source=self.source,
        )

    def map(self, fn: Callable[[T], U]) -> TaintedValue[U]:
        """Transform the wrapped value while propagating taint.

        If the transformed result is a string, auto-detected taint from the
        output text is also unioned into the resulting taint set.
        """
        result = fn(self.value)
        next_taint = self.taint
        if isinstance(result, str):
            next_taint = next_taint.union(auto_detect_taint(result))
        return TaintedValue(value=result, taint=next_taint, source=self.source)


class TaintViolationError(PermissionError):
    """Raised when tainted data attempts to cross a forbidden sink boundary."""

    def __init__(
        self,
        sink: str,
        violating_labels: Iterable[TaintLabel],
        message: str | None = None,
    ) -> None:
        self.sink = sink
        self.violating_labels = frozenset(violating_labels)
        labels_str = ", ".join(
            label.value for label in sorted(self.violating_labels, key=lambda item: item.value)
        )
        detail = message or f"Data with taint labels [{labels_str}] cannot flow to sink '{sink}'."
        super().__init__(detail)


DEFAULT_SINK_POLICY: dict[str, frozenset[TaintLabel]] = {
    "cloud_prompt": frozenset({TaintLabel.SECRET, TaintLabel.HEALTH}),
    "external_channel": frozenset({TaintLabel.SECRET, TaintLabel.HEALTH}),
    "analytics": frozenset({
        TaintLabel.SECRET,
        TaintLabel.HEALTH,
        TaintLabel.PII,
        TaintLabel.USER_PRIVATE,
    }),
    "public_artifact": frozenset({
        TaintLabel.SECRET,
        TaintLabel.HEALTH,
        TaintLabel.PII,
        TaintLabel.USER_PRIVATE,
    }),
    "web_search": frozenset({TaintLabel.SECRET, TaintLabel.HEALTH, TaintLabel.PII}),
    "http_request": frozenset({TaintLabel.SECRET, TaintLabel.HEALTH, TaintLabel.PII}),
    "file_write": frozenset({TaintLabel.SECRET}),
    "code_interpreter": frozenset({TaintLabel.SECRET}),
}

# Labels that cannot be overridden via per-call authorization at sink checks.
_UNCONDITIONALLY_BLOCKED: frozenset[TaintLabel] = frozenset({TaintLabel.SECRET})


class TaintPolicy:
    """Fail-closed sink boundary policy for information-flow taint control.

    Invariants:
    - ``TaintLabel.SECRET`` is blocked at EVERY sink (including custom/unknown sinks).
    - ``TaintLabel.HEALTH`` is blocked from ``cloud_prompt``, ``external_channel``,
      ``analytics``, and ``public_artifact``.
    - ``TaintLabel.PII`` and ``TaintLabel.USER_PRIVATE`` are blocked from
      ``public_artifact`` and ``analytics`` unless explicitly authorized or
      sanitized/declassified beforehand.
    """

    _UNKNOWN_SINK_FORBIDDEN: frozenset[TaintLabel] = frozenset(
        {TaintLabel.SECRET, TaintLabel.HEALTH, TaintLabel.PII, TaintLabel.USER_PRIVATE}
    )

    def __init__(
        self,
        sink_rules: Mapping[str, Iterable[TaintLabel]] | None = None,
    ) -> None:
        merged: dict[str, frozenset[TaintLabel]] = {k.strip().lower(): v for k, v in DEFAULT_SINK_POLICY.items()}
        if sink_rules:
            for sink_name, labels in sink_rules.items():
                merged[sink_name.strip().lower()] = frozenset(labels) | _UNCONDITIONALLY_BLOCKED
        self._sink_rules = merged

    def forbidden_for(self, sink: str) -> frozenset[TaintLabel]:
        """Return the forbidden taint labels for *sink* (fail-closed for unknown sinks)."""
        return self._sink_rules.get(str(sink or "").strip().lower(), self._UNKNOWN_SINK_FORBIDDEN)

    def check(
        self,
        sink: str,
        taint: TaintSet | TaintedValue[Any],
        *,
        authorized_labels: Iterable[TaintLabel] = (),
    ) -> str | None:
        """Check whether *taint* violates *sink* policy.

        Returns a violation message string if blocked, or ``None`` if allowed.
        ``SECRET`` can never be bypassed via *authorized_labels*.
        """
        taint_set = taint.taint if isinstance(taint, TaintedValue) else taint
        forbidden = self.forbidden_for(sink)
        allowed_override = frozenset(authorized_labels) - _UNCONDITIONALLY_BLOCKED
        effective_forbidden = (forbidden - allowed_override) | _UNCONDITIONALLY_BLOCKED
        violations = taint_set.labels & effective_forbidden
        if not violations:
            return None
        labels_str = ", ".join(
            label.value for label in sorted(violations, key=lambda item: item.value)
        )
        return f"Data with taint labels [{labels_str}] cannot flow to sink '{sink}'."

    def enforce(
        self,
        sink: str,
        value: TaintSet | TaintedValue[Any],
        *,
        authorized_labels: Iterable[TaintLabel] = (),
    ) -> None:
        """Raise ``TaintViolationError`` if *value* violates *sink* policy."""
        taint_set = value.taint if isinstance(value, TaintedValue) else value
        forbidden = self.forbidden_for(sink)
        allowed_override = frozenset(authorized_labels) - _UNCONDITIONALLY_BLOCKED
        effective_forbidden = (forbidden - allowed_override) | _UNCONDITIONALLY_BLOCKED
        violations = taint_set.labels & effective_forbidden
        if violations:
            raise TaintViolationError(sink, violations)

    def guard(
        self,
        sink: str,
        value: TaintedValue[T],
        *,
        authorized_labels: Iterable[TaintLabel] = (),
    ) -> T:
        """Enforce sink policy and unwrap *value* if permitted."""
        self.enforce(sink, value, authorized_labels=authorized_labels)
        return value.value


_PII_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b"),
    re.compile(r"\b\+?1?\s*\(?[2-9]\d{2}\)?\s*[-.\s]\d{3}[-.\s]\d{4}\b"),
)

# Ordered specifically so more specific prefixes match before generic ones.
_CREDENTIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
    ),
    ("anthropic_key", re.compile(r"(?<![A-Za-z0-9_])sk-ant-[A-Za-z0-9_-]{20,}")),
    (
        "openai_key",
        re.compile(r"(?<![A-Za-z0-9_])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}"),
    ),
    ("xai_key", re.compile(r"(?<![A-Za-z0-9_])xai-[A-Za-z0-9_-]{20,}")),
    (
        "github_token",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{20,})"
        ),
    ),
    ("aws_key", re.compile(r"(?<![A-Za-z0-9_])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9_])")),
    (
        "jwt",
        re.compile(
            r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
        ),
    ),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-.+/=]{20,}")),
    ("slack_token", re.compile(r"(?<![A-Za-z0-9_])xox[baprs]-[0-9A-Za-z\-]{10,}")),
)


def strip_credentials(text: str) -> tuple[str, list[str]]:
    """Redact credential patterns from *text* and return ``(redacted_text, matched_kinds)``.

    Covers private keys, Anthropic/OpenAI/xAI API keys, GitHub tokens, AWS keys,
    JWTs, Bearer tokens, and Slack tokens.
    """
    if not text:
        return text, []

    redacted = text
    matched: list[str] = []
    for kind, pattern in _CREDENTIAL_PATTERNS:
        redacted, count = pattern.subn(f"[REDACTED:{kind}]", redacted)
        if count > 0 and kind not in matched:
            matched.append(kind)
    return redacted, matched


def auto_detect_taint(text: str) -> TaintSet:
    """Auto-detect PII and SECRET taint labels in *text*."""
    if not text:
        return TaintSet()

    labels: set[TaintLabel] = set()
    for pattern in _PII_PATTERNS:
        if pattern.search(text):
            labels.add(TaintLabel.PII)
            break

    _, matched_credentials = strip_credentials(text)
    if matched_credentials:
        labels.add(TaintLabel.SECRET)

    return TaintSet(labels=frozenset(labels))


def propagate_taint(input_taint: TaintSet, output_text: str) -> TaintSet:
    """Propagate taint by unioning *input_taint* with auto-detected output taint."""
    return input_taint.union(auto_detect_taint(output_text))


def declassify(taint: TaintSet, remove: TaintLabel, *, reason: str) -> TaintSet:
    """Explicitly remove a taint label with a mandatory non-empty audit reason."""
    if not reason or not reason.strip():
        raise ValueError("Declassification requires a non-empty audit reason.")
    if remove == TaintLabel.SECRET:
        raise ValueError("SECRET taint label cannot be declassified.")
    logging.getLogger(__name__).info("Declassified taint label %s: %s", remove.value, reason.strip())
    return taint.without(remove)


__all__ = [
    "DEFAULT_SINK_POLICY",
    "TaintLabel",
    "TaintPolicy",
    "TaintSet",
    "TaintViolationError",
    "TaintedValue",
    "auto_detect_taint",
    "declassify",
    "propagate_taint",
    "strip_credentials",
]
