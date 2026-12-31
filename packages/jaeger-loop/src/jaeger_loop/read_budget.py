"""Per-file and per-turn file-read budget enforced at tool execution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FILE_READ_TOOLS: frozenset[str] = frozenset({
    "read_file",
    "read_text_file",
    "view_file",
    "file_read",
})

DEFAULT_MAX_READS_PER_FILE = 8
DEFAULT_MAX_READS_PER_TURN = 32


@dataclass(frozen=True)
class ReadBudgetVerdict:
    """Outcome of checking a file-read tool call against the turn's ReadBudget."""

    allowed: bool
    path: str = ""
    file_count: int = 0
    turn_count: int = 0
    reason: str | None = None


class ReadBudget:
    """Tracks per-file and per-turn read counts and refuses calls beyond the cap.

    A budget of 8 allows exactly 8 reads of the same file and refuses the 9th.
    """

    def __init__(
        self,
        *,
        max_reads_per_file: int = DEFAULT_MAX_READS_PER_FILE,
        max_reads_per_turn: int = DEFAULT_MAX_READS_PER_TURN,
        workspace: Path | None = None,
    ) -> None:
        self.max_reads_per_file = max(1, int(max_reads_per_file))
        self.max_reads_per_turn = max(self.max_reads_per_file, int(max_reads_per_turn))
        self._workspace = workspace.resolve() if workspace is not None else None
        self._per_file: dict[str, int] = {}
        self._total_reads: int = 0
        self._refusals: int = 0

    def reset(self) -> None:
        self._per_file.clear()
        self._total_reads = 0
        self._refusals = 0

    @property
    def total_reads(self) -> int:
        return self._total_reads

    @property
    def refusals(self) -> int:
        return self._refusals

    def count_for_file(self, raw_path: str) -> int:
        return self._per_file.get(self._normalize_path(raw_path), 0)

    def snapshot(self) -> dict[str, Any]:
        return {
            "max_reads_per_file": self.max_reads_per_file,
            "max_reads_per_turn": self.max_reads_per_turn,
            "total_reads": self._total_reads,
            "refusals": self._refusals,
            "per_file": dict(self._per_file),
        }

    def _normalize_path(self, raw_path: str) -> str:
        text = str(raw_path or "").strip()
        if not text:
            return "<unknown>"
        try:
            p = Path(text)
            if self._workspace is not None:
                resolved = (self._workspace / p).resolve() if not p.is_absolute() else p.resolve()
                try:
                    return resolved.relative_to(self._workspace).as_posix()
                except ValueError:
                    return resolved.as_posix()
            return p.as_posix().lstrip("./") or p.as_posix()
        except (OSError, ValueError):
            return text

    @staticmethod
    def extract_path(args: Mapping[str, Any]) -> str:
        for key in ("path", "file_path", "filepath", "target", "file"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return ""

    def check_and_record(self, tool_name: str, args: Mapping[str, Any]) -> ReadBudgetVerdict:
        """Return whether a tool call is allowed, incrementing counters if allowed."""
        clean_name = str(tool_name or "").strip().lower()
        if clean_name not in FILE_READ_TOOLS:
            return ReadBudgetVerdict(allowed=True, turn_count=self._total_reads)

        norm_path = self._normalize_path(self.extract_path(args))
        current_file = self._per_file.get(norm_path, 0)
        if current_file >= self.max_reads_per_file:
            self._refusals += 1
            return ReadBudgetVerdict(
                allowed=False,
                path=norm_path,
                file_count=current_file,
                turn_count=self._total_reads,
                reason=(
                    f"Read budget exceeded for {norm_path!r}: "
                    f"{current_file}/{self.max_reads_per_file} reads already used this turn. "
                    "Use the content already read to answer."
                ),
            )
        if self._total_reads >= self.max_reads_per_turn:
            self._refusals += 1
            return ReadBudgetVerdict(
                allowed=False,
                path=norm_path,
                file_count=current_file,
                turn_count=self._total_reads,
                reason=(
                    f"Per-turn read budget exceeded: "
                    f"{self._total_reads}/{self.max_reads_per_turn} file reads already used this turn. "
                    "Synthesize an answer from the files already read."
                ),
            )

        self._per_file[norm_path] = current_file + 1
        self._total_reads += 1
        return ReadBudgetVerdict(
            allowed=True,
            path=norm_path,
            file_count=self._per_file[norm_path],
            turn_count=self._total_reads,
        )


__all__ = [
    "DEFAULT_MAX_READS_PER_FILE",
    "DEFAULT_MAX_READS_PER_TURN",
    "FILE_READ_TOOLS",
    "ReadBudget",
    "ReadBudgetVerdict",
]
