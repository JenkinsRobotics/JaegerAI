"""Loop Guard & RLM Chunk Planner extension for JaegerAI.

Adapted from OpenJarvis (Apache-2.0) by OpenJarvis Contributors
(Stanford Hazy Research / Scaling Intelligence Lab).
Pure Python standard library implementation.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json
from typing import Any, Mapping, Sequence


class LoopGuardConfig:
    """Configurable loop-detection thresholds."""

    __slots__ = ("max_identical_calls", "oscillation_window", "max_no_progress_streak")

    def __init__(
        self,
        *,
        max_identical_calls: int = 3,
        oscillation_window: int = 6,
        max_no_progress_streak: int = 4,
    ) -> None:
        self.max_identical_calls = max_identical_calls
        self.oscillation_window = oscillation_window
        self.max_no_progress_streak = max_no_progress_streak


class LoopGuard:
    """Detects identical loops, A<->B oscillation, and no-progress streaks."""

    def __init__(self, config: LoopGuardConfig | None = None) -> None:
        self._cfg = config or LoopGuardConfig()
        self._call_counts: dict[str, int] = {}
        self._tool_seq: deque[str] = deque(maxlen=max(4, self._cfg.oscillation_window * 2))
        self._no_progress_streak: int = 0
        self._last_result_hash: str | None = None

    def reset(self) -> None:
        self._call_counts.clear()
        self._tool_seq.clear()
        self._no_progress_streak = 0
        self._last_result_hash = None

    @staticmethod
    def _canonical_args(arguments: Any) -> str:
        if isinstance(arguments, str):
            return arguments
        return json.dumps(arguments, sort_keys=True, default=str)

    def check_call(
        self,
        tool_name: str,
        arguments: Any = "",
        *,
        progress: bool | None = None,
        result_hash: str | None = None,
    ) -> dict[str, Any]:
        """Record one tool call and evaluate whether thrashing is occurring."""
        name = str(tool_name or "").strip() or "unknown"
        canon_args = self._canonical_args(arguments)
        call_sig = hashlib.sha256(f"{name}:{canon_args}".encode("utf-8")).hexdigest()[:16]
        self._call_counts[call_sig] = self._call_counts.get(call_sig, 0) + 1
        self._tool_seq.append(name)

        made_progress = True
        if progress is False:
            made_progress = False
        elif result_hash is not None and result_hash == self._last_result_hash:
            made_progress = False
        if result_hash is not None:
            self._last_result_hash = result_hash

        if made_progress:
            self._no_progress_streak = 0
        else:
            self._no_progress_streak += 1

        if self._call_counts[call_sig] >= self._cfg.max_identical_calls:
            return {
                "thrashing": True,
                "loop_type": "identical_loop",
                "tool": name,
                "repeat_count": self._call_counts[call_sig],
                "reason": (
                    f"Identical call to '{name}' repeated {self._call_counts[call_sig]} times "
                    f"(threshold {self._cfg.max_identical_calls})."
                ),
                "recovery_hints": [
                    f"Stop calling '{name}' with identical arguments.",
                    "Inspect the last tool error or output and change parameters or strategy.",
                    "If blocked by missing input or permissions, ask the user directly.",
                ],
            }

        if self._detect_oscillation():
            return {
                "thrashing": True,
                "loop_type": "oscillation",
                "tool": name,
                "recent_sequence": list(self._tool_seq)[-self._cfg.oscillation_window :],
                "reason": "Alternating A<->B tool-call oscillation detected.",
                "recovery_hints": [
                    "Break out of the alternating tool cycle and summarize what is known so far.",
                    "Consolidate state before choosing a single decisive next action.",
                ],
            }

        if self._no_progress_streak >= self._cfg.max_no_progress_streak:
            return {
                "thrashing": True,
                "loop_type": "no_progress",
                "tool": name,
                "no_progress_streak": self._no_progress_streak,
                "reason": (
                    f"No progress observed across {self._no_progress_streak} consecutive calls "
                    f"(threshold {self._cfg.max_no_progress_streak})."
                ),
                "recovery_hints": [
                    "Re-evaluate the root hypothesis instead of retrying the same path.",
                    "Narrow the scope or escalate the blocker with concrete diagnostics.",
                ],
            }

        return {
            "thrashing": False,
            "loop_type": None,
            "tool": name,
            "reason": "",
            "recovery_hints": [],
        }

    def evaluate_history(self, calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Evaluate a sequence of historical tool call dicts statelessly."""
        guard = LoopGuard(self._cfg)
        last_verdict: dict[str, Any] = {
            "thrashing": False,
            "loop_type": None,
            "tool": "",
            "reason": "",
            "recovery_hints": [],
        }
        for idx, item in enumerate(calls):
            verdict = guard.check_call(
                str(item.get("tool") or item.get("tool_name") or ""),
                item.get("arguments", ""),
                progress=item.get("progress"),
                result_hash=item.get("result_hash"),
            )
            last_verdict = verdict
            if verdict["thrashing"]:
                verdict["detected_at_step"] = idx
                return verdict
        return last_verdict

    def _detect_oscillation(self) -> bool:
        seq = list(self._tool_seq)
        n = len(seq)
        if n < self._cfg.oscillation_window:
            return False
        for period in (2, 3):
            span = period * 2
            if n < span:
                continue
            tail = seq[-span:]
            pattern = tail[:period]
            if len(set(pattern)) < 2:
                continue
            if all(tail[i] == pattern[i % period] for i in range(span)):
                return True
        return False


class RLMChunkPlanner:
    """Deterministic overlapping chunk planner with map-reduce prompts."""

    def plan(
        self,
        text: str,
        *,
        task: str = "Inspect and extract key findings.",
        chunk_chars: int = 4000,
        overlap_chars: int = 400,
        max_chunks: int = 32,
    ) -> dict[str, Any]:
        source = text if isinstance(text, str) else ""
        size = max(100, int(chunk_chars or 4000))
        overlap = max(0, min(int(overlap_chars or 0), size // 2))
        cap = max(1, min(int(max_chunks or 32), 256))
        step = max(1, size - overlap)

        chunks: list[dict[str, Any]] = []
        pos = 0
        total_len = len(source)
        truncated = False

        if total_len == 0:
            return {
                "task": task,
                "total_chars": 0,
                "chunk_count": 0,
                "truncated": False,
                "chunks": [],
                "reduce_prompt": f"No content provided for task: {task}",
            }

        while pos < total_len:
            if len(chunks) >= cap:
                truncated = True
                break
            end = min(total_len, pos + size)
            slice_text = source[pos:end]
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "start_char": pos,
                    "end_char": end,
                    "char_count": len(slice_text),
                    "text": slice_text,
                }
            )
            if end >= total_len:
                break
            pos += step

        total_chunks = len(chunks)
        for item in chunks:
            idx = item["chunk_index"] + 1
            item["map_prompt"] = (
                f"[RLM MAP {idx}/{total_chunks} | chars {item['start_char']}..{item['end_char']}]\n"
                f"Task: {task}\n"
                "Extract only concrete facts, errors, line numbers, or identifiers relevant to the task. "
                "If nothing in this chunk is relevant, reply 'NO_FINDINGS'.\n\n"
                f"--- CHUNK {idx}/{total_chunks} ---\n{item['text']}"
            )

        reduce_prompt = (
            f"[RLM REDUCE | {total_chunks} chunks]\n"
            f"Task: {task}\n"
            "Synthesize the non-empty chunk findings below into a concise, deduplicated final answer. "
            "Preserve exact error messages, file paths, and identifiers."
        )

        return {
            "task": task,
            "total_chars": total_len,
            "chunk_chars": size,
            "overlap_chars": overlap,
            "chunk_count": total_chunks,
            "truncated": truncated,
            "chunks": chunks,
            "reduce_prompt": reduce_prompt,
        }


_GUARD = LoopGuard()
_PLANNER = RLMChunkPlanner()


def _handle_check_loop(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    cfg = LoopGuardConfig(
        max_identical_calls=int(args.get("max_identical_calls") or 3),
        oscillation_window=int(args.get("oscillation_window") or 6),
        max_no_progress_streak=int(args.get("max_no_progress_streak") or 4),
    )
    history = args.get("calls")
    if isinstance(history, list):
        return LoopGuard(cfg).evaluate_history(history)
    return _GUARD.check_call(
        str(args.get("tool") or args.get("tool_name") or ""),
        args.get("arguments", ""),
        progress=args.get("progress"),
        result_hash=args.get("result_hash"),
    )


def _handle_rlm_chunk(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    return _PLANNER.plan(
        str(args.get("text") or ""),
        task=str(args.get("task") or "Inspect and extract key findings."),
        chunk_chars=int(args.get("chunk_chars") or 4000),
        overlap_chars=int(args.get("overlap_chars") or 400),
        max_chunks=int(args.get("max_chunks") or 32),
    )


def _on_tool_call_hook(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    data = payload or {}
    return _GUARD.check_call(
        str(data.get("tool") or data.get("tool_name") or ""),
        data.get("arguments", ""),
        progress=data.get("progress"),
        result_hash=data.get("result_hash"),
    )


def register(ctx: Any) -> None:
    """Register loop guard and RLM chunk planner tools, hooks, and slot."""
    _GUARD.reset()
    ctx.register_tool(
        "check_loop_thrash",
        _handle_check_loop,
        description="Detect identical tool-call loops, A<->B oscillation, and no-progress streaks with recovery hints.",
        parameters={
            "type": "object",
            "properties": {
                "calls": {"type": "array", "description": "Optional list of historical call dicts to evaluate."},
                "tool": {"type": "string", "description": "Single tool name for stateful checking."},
                "arguments": {"type": "object", "description": "Tool arguments."},
                "max_identical_calls": {"type": "integer"},
                "oscillation_window": {"type": "integer"},
                "max_no_progress_streak": {"type": "integer"},
            },
        },
        read_only=True,
    )
    ctx.register_tool(
        "rlm_chunk_text",
        _handle_rlm_chunk,
        description="Split a large text/log payload into overlapping bounded chunks with deterministic map-reduce prompts.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Large text or log payload."},
                "task": {"type": "string", "description": "Extraction/analysis objective."},
                "chunk_chars": {"type": "integer"},
                "overlap_chars": {"type": "integer"},
                "max_chunks": {"type": "integer"},
            },
            "required": ["text"],
        },
        read_only=True,
    )
    if hasattr(ctx, "on"):
        ctx.on("on_tool_call", _on_tool_call_hook)
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("orchestrator", {"loop_guard": _GUARD, "chunk_planner": _PLANNER})


def teardown() -> None:
    """Reset loop guard tracking state."""
    _GUARD.reset()
