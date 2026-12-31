"""Per-turn context receipt contract (rc010 shared contract).

Zero-dependency wire contract recording the named prompt sections, estimated
token counts, total tokens, and active turn policy for every model turn.
"""

from __future__ import annotations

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


__all__ = [
    "ContextReceipt",
    "ContextSectionReceipt",
    "estimate_section_tokens",
]
