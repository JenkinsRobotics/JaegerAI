"""Per-turn context receipt contract (rc010 shared contract).

Zero-dependency wire contract recording the named prompt sections, estimated
token counts, total tokens, and active turn policy for every model turn.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


def estimate_section_tokens(text: str) -> int:
    """Fast, deterministic token estimate (~4 chars/token) for prompt sections."""
    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + 3) // 4)


@dataclass(frozen=True)
class ContextSectionReceipt:
    """Token accounting entry for one compiled prompt section."""

    name: str
    tokens: int

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "tokens": int(self.tokens)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextSectionReceipt:
        return cls(
            name=str(data.get("name") or ""),
            tokens=max(0, int(data.get("tokens") or 0)),
        )


@dataclass(frozen=True)
class ContextReceipt:
    """Shared per-turn context receipt attached to assistant turn metadata/events.

    Wire shape: {"sections": [{"name": str, "tokens": int}], "total_tokens": int, "policy": str}.
    """

    sections: tuple[ContextSectionReceipt, ...]
    total_tokens: int
    policy: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sections": [s.to_dict() for s in self.sections],
            "total_tokens": int(self.total_tokens),
            "policy": str(self.policy),
        }

    @classmethod
    def from_sections(
        cls,
        sections: Sequence[tuple[str, str] | ContextSectionReceipt],
        *,
        policy: str = "standard",
    ) -> ContextReceipt:
        entries: list[ContextSectionReceipt] = []
        total = 0
        for item in sections:
            if isinstance(item, ContextSectionReceipt):
                entry = item
            else:
                name, text = item
                entry = ContextSectionReceipt(
                    name=str(name),
                    tokens=estimate_section_tokens(str(text)),
                )
            if entry.tokens > 0 or entry.name:
                entries.append(entry)
                total += max(0, int(entry.tokens))
        return cls(
            sections=tuple(entries),
            total_tokens=total,
            policy=str(policy or "standard"),
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextReceipt:
        raw_sections = data.get("sections") or ()
        parsed = tuple(
            ContextSectionReceipt.from_dict(item)
            for item in raw_sections
            if isinstance(item, Mapping)
        )
        total = int(data.get("total_tokens") or sum(s.tokens for s in parsed))
        return cls(
            sections=parsed,
            total_tokens=max(0, total),
            policy=str(data.get("policy") or "standard"),
        )


__all__ = [
    "ContextReceipt",
    "ContextSectionReceipt",
    "estimate_section_tokens",
]
