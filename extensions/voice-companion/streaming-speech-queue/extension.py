"""Streaming Sentence TTS Chunker & Interruptible Utterance Queue extension.

Inspired by Hugging Face speech-to-speech (Apache-2.0) sentence-boundary
streaming TTS pipeline. Pure Python standard library, zero hardware activation.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
import logging
import re
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

_ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "vs",
        "etc",
        "fig",
        "no",
        "inc",
        "ltd",
        "co",
        "e.g",
        "i.e",
        "u.s",
        "u.k",
    }
)

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_)(.*?)\1")
_MD_LINE_PREFIX_RE = re.compile(r"(?m)^\s*(?:#{1,6}\s+|>\s+|[-*+]\s+|\d+\.\s+)")
_WHITESPACE_RE = re.compile(r"\s+")


def _strip_markdown(text: str) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _MD_INLINE_CODE_RE.sub(r"\1", cleaned)
    # Apply emphasis stripping twice for nested bold/italic
    cleaned = _MD_EMPHASIS_RE.sub(r"\2", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub(r"\2", cleaned)
    cleaned = _MD_LINE_PREFIX_RE.sub("", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _is_abbreviation_boundary(text: str, dot_index: int) -> bool:
    """Return True if the period at *dot_index* terminates a known abbreviation or decimal."""
    # Decimal / version number: digit immediately before and after '.'
    if dot_index > 0 and dot_index + 1 < len(text):
        if text[dot_index - 1].isdigit() and text[dot_index + 1].isdigit():
            return True

    # Extract trailing token before the dot
    start = dot_index
    while start > 0 and (text[start - 1].isalpha() or text[start - 1] == "."):
        start -= 1
    token = text[start:dot_index].lower()
    if not token:
        return False
    if token in _ABBREVIATIONS:
        return True
    # Single-letter initial like "A." or "U.S."
    if len(token) == 1 and token.isalpha():
        return True
    return False


class StreamingSentenceChunker:
    """Incremental LLM-to-TTS chunker for minimum time-to-first-audio."""

    def __init__(
        self,
        *,
        max_chunk_chars: int = 180,
        code_block_summary: str = "Code block omitted.",
    ) -> None:
        self.max_chunk_chars = max(32, int(max_chunk_chars))
        self.code_block_summary = str(code_block_summary or "").strip()
        self._buffer: str = ""
        self._in_code_block: bool = False
        self._emitted_count: int = 0

    def reset(self) -> None:
        self._buffer = ""
        self._in_code_block = False

    def _emit_clean(self, raw_chunk: str, out: list[str]) -> None:
        cleaned = _strip_markdown(raw_chunk)
        if cleaned:
            out.append(cleaned)
            self._emitted_count += 1

    def _extract_ready_chunks(self, *, final: bool) -> list[str]:
        out: list[str] = []
        while self._buffer:
            split_idx = self._find_split_index(self._buffer, final=final)
            if split_idx is None:
                break
            head = self._buffer[:split_idx]
            self._buffer = self._buffer[split_idx:].lstrip()
            self._emit_clean(head, out)
        if final and self._buffer.strip():
            self._emit_clean(self._buffer, out)
            self._buffer = ""
        return out

    def _find_split_index(self, buf: str, *, final: bool) -> int | None:
        n = len(buf)
        for idx, ch in enumerate(buf):
            if ch in ".!?":
                # Consume repeated punctuation like "!!" or "..."
                end = idx + 1
                while end < n and buf[end] in ".!?\"')]}":
                    end += 1
                if ch == "." and _is_abbreviation_boundary(buf, idx):
                    continue
                if end < n and buf[end].isspace():
                    return end
                if final and end == n:
                    return end
            elif ch == "\n" and idx + 1 < n and buf[idx + 1] == "\n":
                return idx + 2

        # Soft clause boundary split when buffer exceeds max_chunk_chars
        if n >= self.max_chunk_chars:
            window = buf[: self.max_chunk_chars]
            for sep in ("; ", ": ", ", "):
                pos = window.rfind(sep)
                if pos >= 24:
                    return pos + len(sep)
            space_pos = window.rfind(" ")
            if space_pos >= 24:
                return space_pos + 1
            return self.max_chunk_chars
        return None

    def feed(self, delta: str) -> list[str]:
        """Accept a streamed text delta and return any speakable chunks ready now."""
        if not isinstance(delta, str) or not delta:
            return []

        out: list[str] = []
        remaining = delta
        while remaining:
            fence_idx = remaining.find("```")
            if fence_idx == -1:
                if not self._in_code_block:
                    self._buffer += remaining
                    out.extend(self._extract_ready_chunks(final=False))
                break

            before = remaining[:fence_idx]
            remaining = remaining[fence_idx + 3 :]
            if not self._in_code_block:
                self._buffer += before
                out.extend(self._extract_ready_chunks(final=True))
                self._in_code_block = True
            else:
                self._in_code_block = False
                if self.code_block_summary:
                    out.append(self.code_block_summary)
                    self._emitted_count += 1
        return out

    def flush(self) -> list[str]:
        """Flush any remaining buffered text at end of stream."""
        if self._in_code_block:
            self._in_code_block = False
            self._buffer = ""
            if self.code_block_summary:
                self._emitted_count += 1
                return [self.code_block_summary]
            return []
        return self._extract_ready_chunks(final=True)

    def chunk_text(self, text: str) -> list[str]:
        """Statelessly chunk a complete text string without mutating active stream state."""
        scratch = StreamingSentenceChunker(
            max_chunk_chars=self.max_chunk_chars,
            code_block_summary=self.code_block_summary,
        )
        chunks = scratch.feed(text)
        chunks.extend(scratch.flush())
        return chunks


class InterruptibleUtteranceQueue:
    """Thread-safe generation-tagged FIFO queue with instant barge-in invalidation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._queue: deque[dict[str, Any]] = deque()
        self._generation_id: int = 1
        self._total_enqueued: int = 0
        self._total_dequeued: int = 0
        self._total_dropped: int = 0
        self._interrupt_count: int = 0
        self._last_interrupt_reason: str | None = None

    @property
    def generation_id(self) -> int:
        with self._lock:
            return self._generation_id

    def enqueue(self, text: str, *, generation_id: int | None = None) -> dict[str, Any]:
        """Enqueue a speakable chunk; stale generation IDs are immediately dropped."""
        clean = str(text or "").strip()
        if not clean:
            return {"accepted": False, "reason": "empty_text", "generation_id": self.generation_id}
        with self._lock:
            target_gen = self._generation_id if generation_id is None else int(generation_id)
            if target_gen < self._generation_id:
                self._total_dropped += 1
                return {
                    "accepted": False,
                    "reason": "stale_generation",
                    "chunk_generation_id": target_gen,
                    "current_generation_id": self._generation_id,
                }
            if target_gen > self._generation_id:
                self._generation_id = target_gen
            item = {
                "text": clean,
                "generation_id": target_gen,
                "enqueued_at": time.monotonic(),
            }
            self._queue.append(item)
            self._total_enqueued += 1
            return {
                "accepted": True,
                "generation_id": target_gen,
                "queued_count": len(self._queue),
            }

    def dequeue(self) -> dict[str, Any] | None:
        """Pop the next valid utterance chunk for the current generation."""
        with self._lock:
            while self._queue:
                item = self._queue.popleft()
                if item["generation_id"] < self._generation_id:
                    self._total_dropped += 1
                    continue
                self._total_dequeued += 1
                return dict(item)
            return None

    def interrupt(self, reason: str = "barge_in") -> dict[str, Any]:
        """Bump generation_id and immediately drop all stale queued chunks."""
        with self._lock:
            previous_gen = self._generation_id
            dropped = len(self._queue)
            self._queue.clear()
            self._generation_id += 1
            self._total_dropped += dropped
            self._interrupt_count += 1
            self._last_interrupt_reason = str(reason or "barge_in")
            return {
                "previous_generation_id": previous_gen,
                "generation_id": self._generation_id,
                "dropped_count": dropped,
                "reason": self._last_interrupt_reason,
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "generation_id": self._generation_id,
                "queued_count": len(self._queue),
                "total_enqueued": self._total_enqueued,
                "total_dequeued": self._total_dequeued,
                "total_dropped": self._total_dropped,
                "interrupt_count": self._interrupt_count,
                "last_interrupt_reason": self._last_interrupt_reason,
            }


class StreamingSpeechQueueProvider:
    """Slot provider facade for `slot:speech` (`voice-streaming-tts-queue`)."""

    def __init__(self, *, max_chunk_chars: int = 180) -> None:
        self.chunker = StreamingSentenceChunker(max_chunk_chars=max_chunk_chars)
        self.queue = InterruptibleUtteranceQueue()

    def chunk_text(self, text: str, *, enqueue: bool = False) -> dict[str, Any]:
        chunks = self.chunker.chunk_text(text)
        if enqueue:
            for chunk in chunks:
                self.queue.enqueue(chunk)
        return {
            "chunks": chunks,
            "chunk_count": len(chunks),
            "generation_id": self.queue.generation_id,
            "queued_count": self.queue.status()["queued_count"],
        }

    def status(self) -> dict[str, Any]:
        return self.queue.status()

    def interrupt(self, reason: str = "barge_in") -> dict[str, Any]:
        return self.queue.interrupt(reason=reason)


_PROVIDER = StreamingSpeechQueueProvider()


def _handle_chunk_text(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    text = str(args.get("text") or "")
    enqueue = bool(args.get("enqueue", False))
    return _PROVIDER.chunk_text(text, enqueue=enqueue)


def _handle_queue_status(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    _ = arguments
    return _PROVIDER.status()


def register(ctx: Any) -> None:
    """Register streaming TTS chunker/queue tools and `slot:speech` provider."""
    global _PROVIDER
    cfg = dict(getattr(ctx, "config", {}) or {})
    max_chars = int(cfg.get("max_chunk_chars", 180))
    _PROVIDER = StreamingSpeechQueueProvider(max_chunk_chars=max_chars)

    ctx.register_tool(
        "voice_chunk_text",
        _handle_chunk_text,
        description="Split LLM text into speakable sentence/clause chunks (markdown/code-block/abbreviation/decimal safe) and optionally enqueue them.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to chunk for streaming TTS."},
                "enqueue": {"type": "boolean", "description": "If true, push resulting chunks onto the interruptible queue."},
            },
            "required": ["text"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "voice_queue_status",
        _handle_queue_status,
        description="Return current generation ID, queued count, and drop/interrupt counters for the streaming speech queue.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "speech",
            "voice-streaming-tts-queue",
            _PROVIDER,
            priority=50,
            description="Streaming sentence-boundary TTS chunker and generation-tagged interruptible utterance queue.",
            capabilities=("streaming_sentence_chunker", "interruptible_tts_queue"),
        )


def teardown() -> None:
    """Reset chunker and interruptible utterance queue on plugin unload."""
    global _PROVIDER
    _PROVIDER = StreamingSpeechQueueProvider()
    logger.debug("streaming-speech-queue torn down")
