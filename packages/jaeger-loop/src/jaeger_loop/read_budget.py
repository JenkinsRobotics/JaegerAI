"""Per-file and per-turn file-read budget enforced at tool execution.

Distinguishes forward progress (paging distinct line ranges of a large file, or
re-reading a file after modifying it) from unproductive repetition (re-reading
the same unchanged slice repeatedly).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

FILE_READ_TOOLS: frozenset[str] = frozenset({
    "read_file",
    "read_text_file",
    "view_file",
    "file_read",
})

FILE_MUTATION_TOOLS: frozenset[str] = frozenset({
    "write_file",
    "edit_file",
    "patch",
    "apply_patch",
    "append_file",
    "notebook_edit",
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
    distinct_slice: bool = False
    repeated_slice: bool = False


class ReadBudget:
    """Tracks per-file and per-turn read counts and refuses calls beyond the cap.

    - Unchanged/whole-file reads are capped at ``max_reads_per_file`` (default 8).
    - Paging distinct line slices of a large file is recognized as forward progress
      and allowed up to ``max_reads_per_file * 2`` (still bounded by ``max_reads_per_turn``).
    - Editing a file via ``record_file_mutation`` clears prior slices for that path
      and grants post-edit verification read headroom.
    """

    def __init__(
        self,
        *,
        max_reads_per_file: int = DEFAULT_MAX_READS_PER_FILE,
        max_reads_per_turn: int = DEFAULT_MAX_READS_PER_TURN,
        workspace: Path | None = None,
        progress_allowance: int = 0,
    ) -> None:
        self._lock = RLock()
        self._allowance = max(0, min(progress_allowance, 16))
        self._confirmed: set[tuple[str, tuple[int | None, int | None]]] = set()
        self.max_reads_per_file = max(1, int(max_reads_per_file))
        self.max_reads_per_turn = max(self.max_reads_per_file, int(max_reads_per_turn))
        self._workspace = workspace.resolve() if workspace is not None else None
        self._per_file: dict[str, int] = {}
        self._seen_slices: dict[str, set[tuple[int | None, int | None]]] = {}
        self._max_paged_end: dict[str, int] = {}
        self._repeated_reads: int = 0
        self._total_reads: int = 0
        self._refusals: int = 0
        self._warned = False

    def reset(self) -> None:
        self._confirmed.clear()
        self._per_file.clear()
        self._seen_slices.clear()
        self._max_paged_end.clear()
        self._repeated_reads = 0
        self._total_reads = 0
        self._refusals = 0
        self._warned = False

    @property
    def refusals(self) -> int:
        return self._refusals

    @property
    def repeated_reads(self) -> int:
        return self._repeated_reads

    def progress_hint(self, call_errors: Mapping[str, str]) -> str:
        """Redirect a stalled investigation once without consuming an extra model call."""
        replay = any("replayed a tool call ID" in error for error in call_errors.values())
        if self._warned or (not replay and self.repeated_reads < 3):
            return ""
        self._warned = True
        issue = "Reused tool IDs were rejected. Use fresh IDs." if replay else "Repeated unchanged file slices."
        return (
            f"{issue} Reuse earlier evidence. Skip broad reinspection and move to the smallest "
            "unfinished authorized action or verification. Report a specific blocker if unable to proceed."
        )

    def count_for_file(self, raw_path: str) -> int:
        return self._per_file.get(self._normalize_path(raw_path), 0)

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

    @staticmethod
    def extract_slice(args: Mapping[str, Any]) -> tuple[int | None, int | None]:
        """Extract an optional (start, end) line/offset slice from read arguments."""
        start: int | None = None
        end: int | None = None
        for key in ("start_line", "StartLine", "offset", "from_line", "line_start"):
            val = args.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                start = val
                break
        for key in ("end_line", "EndLine", "to_line", "line_end"):
            val = args.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                end = val
                break
        # read_file_paged uses a one-based offset and a line count. Convert
        # to inclusive bounds before comparing against previous pages.
        limit = args.get("limit")
        if end is None and type(limit) is int and limit > 0:
            start = max(1, start or 1)
            end = start + min(limit, 2000) - 1
        return (start, end)

    def record_file_mutation(self, tool_name: str, args: Mapping[str, Any]) -> None:
        """Clear prior slice memory and grant verification read headroom after editing a file."""
        clean_name = str(tool_name or "").strip().lower()
        if clean_name not in FILE_MUTATION_TOOLS:
            return
        raw_path = self.extract_path(args)
        if not raw_path:
            # Multi-file apply_patch without a single path clears slice caches safely.
            self._seen_slices.clear()
            self._max_paged_end.clear()
            return
        norm_path = self._normalize_path(raw_path)
        self._seen_slices.pop(norm_path, None)
        self._max_paged_end.pop(norm_path, None)
        cur = self._per_file.get(norm_path, 0)
        headroom_floor = max(0, self.max_reads_per_file - 2)
        if cur > headroom_floor:
            self._per_file[norm_path] = headroom_floor

    def confirm_read(self, name: str, args: Mapping[str, Any]) -> None:
        """Only distinct successful paths or substantial forward pages earn headroom."""
        if name not in FILE_READ_TOOLS or not self._allowance:
            return
        path = self._normalize_path(self.extract_path(args))
        bounds = self.extract_slice(args)
        with self._lock:
            if path not in self._per_file:
                return
            prior = [span for key, span in self._confirmed if key == path]
            if prior:
                start, end = bounds
                if start is None or end is None or end - start < 19:
                    return
                if any(last is None or start <= last for _, last in prior):
                    return
            self._confirmed.add((path, bounds))

    @property
    def ceiling(self) -> int:
        return self.max_reads_per_turn + min(self._allowance, len(self._confirmed) // 2)

    def check_and_record(self, tool_name: str, args: Mapping[str, Any]) -> ReadBudgetVerdict:
        with self._lock:
            return self._reserve(tool_name, args)

    def _reserve(self, tool_name: str, args: Mapping[str, Any]) -> ReadBudgetVerdict:
        """Return whether a tool call is allowed, incrementing counters if allowed."""
        clean_name = str(tool_name or "").strip().lower()
        if clean_name not in FILE_READ_TOOLS:
            return ReadBudgetVerdict(allowed=True, turn_count=self._total_reads)

        norm_path = self._normalize_path(self.extract_path(args))
        slice_key = self.extract_slice(args)
        has_explicit_slice = slice_key != (None, None)
        seen = self._seen_slices.setdefault(norm_path, set())
        start_val, end_val = slice_key
        prev_max_end = self._max_paged_end.get(norm_path, 0)
        is_distinct_paged_slice = (
            has_explicit_slice
            and slice_key not in seen
            and start_val is not None
            and end_val is not None
            and (end_val - start_val + 1) >= 20
            and start_val > prev_max_end
        )
        is_repeated_slice = slice_key in seen

        current_file = self._per_file.get(norm_path, 0)
        effective_file_cap = (
            min(self.max_reads_per_turn, self.max_reads_per_file * 2)
            if is_distinct_paged_slice
            else self.max_reads_per_file
        )
        if current_file >= effective_file_cap:
            self._refusals += 1
            return ReadBudgetVerdict(
                allowed=False,
                path=norm_path,
                file_count=current_file,
                turn_count=self._total_reads,
                distinct_slice=is_distinct_paged_slice,
                repeated_slice=is_repeated_slice,
                reason=(
                    f"Read budget exceeded for {norm_path!r}: "
                    f"{current_file}/{effective_file_cap} reads already used this turn. "
                    "Use the content already read to answer."
                ),
            )
        if self._total_reads >= self.ceiling or (self._total_reads >= self.max_reads_per_turn and seen and not is_distinct_paged_slice):
            self._refusals += 1
            return ReadBudgetVerdict(
                allowed=False,
                path=norm_path,
                file_count=current_file,
                turn_count=self._total_reads,
                distinct_slice=is_distinct_paged_slice,
                repeated_slice=is_repeated_slice,
                reason=(
                    f"Per-turn read budget exceeded: "
                    f"{self._total_reads} file reads used. Extra reads require new files or forward pages. "
                    "Synthesize an answer from the files already read."
                ),
            )

        seen.add(slice_key)
        if is_distinct_paged_slice and end_val is not None:
            self._max_paged_end[norm_path] = end_val
        if is_repeated_slice:
            self._repeated_reads += 1
        self._per_file[norm_path] = current_file + 1
        self._total_reads += 1
        return ReadBudgetVerdict(
            allowed=True,
            path=norm_path,
            file_count=self._per_file[norm_path],
            turn_count=self._total_reads,
            distinct_slice=is_distinct_paged_slice,
            repeated_slice=is_repeated_slice,
        )


def synthesize_on_read_budget(loop: Any, ctx: Any, state: Any, prompt: str, step: int) -> dict[str, Any]:
    """Force a tools-disabled synthesis step when the read budget is exhausted."""
    refusal_reason = str(getattr(loop, "_read_budget_refusal_reason", "") or "read budget reached").strip()
    loop._read_budget_refused_in_batch = False
    loop._emit("turn.read_budget_synthesis", {"step": step, "reason": refusal_reason})
    synth = (
        f"Read budget reached ({refusal_reason}). Stop calling read_file and answer the user's "
        "request now from the evidence already gathered in this turn. Explicitly note any file "
        "or line range you could not read if anything remains."
    )
    content = state.summarize(synth)
    if content == "":
        content = state.recover_empty(prompt)
    paused = not content
    if paused:
        from .turn_harness import format_budget_exhausted_fallback

        loop._emit("turn.budget_exhausted", {"steps": step, "tool_calls": len(ctx.tool_history), "reason": "read_limit"})
        content = format_budget_exhausted_fallback(ctx, state.receipt, limit_label="file read limit")
    ctx.messages.append({"role": "assistant", "content": content})
    return state.finish(content, step, budget=paused, checkpoint=True)


__all__ = [
    "DEFAULT_MAX_READS_PER_FILE",
    "DEFAULT_MAX_READS_PER_TURN",
    "FILE_MUTATION_TOOLS",
    "FILE_READ_TOOLS",
    "ReadBudget",
    "ReadBudgetVerdict",
    "synthesize_on_read_budget",
]
