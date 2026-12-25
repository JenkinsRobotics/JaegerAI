"""Dual-stream audio separation (room mic vs. Mac playback audio via Core Audio Process Tap).

Keeps human room speech strictly separated from Mac media playback (YouTube, TV, movies):
  - ``media_playback`` segments are archived as timestamped passive evidence (never triggering replies or barge-in).
  - ``room_mic`` segments are checked against recent ``media_playback`` transcripts so speaker bleed
    from a movie or show does not trigger false activations.
  - ``jaeger_audio_tap.swift`` compiles outside the repo into ``~/.cache/jaeger/bin/jaeger-audio-tap``
    (or an explicit isolated path) using Apple's public Core Audio Process Taps API.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from enum import Enum
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable
import logging

logger = logging.getLogger(__name__)


class AudioStreamSource(str, Enum):
    ROOM_MIC = "room_mic"
    MEDIA_PLAYBACK = "media_playback"
    ASSISTANT_TTS = "assistant_tts"


@dataclass(frozen=True)
class TranscriptSegment:
    source: AudioStreamSource
    text: str
    started_at: float
    ended_at: float
    stream_offset_s: float | None = None
    app_bundle: str = ""
    confidence: float = 1.0


@dataclass
class AttributionDecision:
    accepted: bool
    source: AudioStreamSource
    reason: str
    overlap_ratio: float = 0.0
    matched_media_text: str = ""


_WORD_RE = re.compile(r"[a-z0-9']+")
_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "they", "them", "their",
    "what", "where", "when", "who", "whom", "which", "how", "why", "did", "does",
    "was", "were", "are", "been", "being", "have", "has", "had", "not", "but",
    "you", "your", "our", "out", "into", "onto", "over", "under", "about", "near",
    "just", "then", "than", "also", "very", "here", "there", "some", "any", "all",
    "she", "him", "her", "his", "its", "can", "could", "would", "should", "will",
    "check", "notes", "watch", "along", "earlier", "start", "beginning", "mentioned",
    "said", "tell", "use", "recall", "remember", "minute",
})


def _token_set(text: str, *, drop_stopwords: bool = False) -> set[str]:
    toks = {w for w in _WORD_RE.findall((text or "").lower()) if len(w) >= 3}
    if drop_stopwords:
        filtered = toks - _STOPWORDS
        return filtered if filtered else toks
    return toks


def token_overlap_ratio(candidate: str, reference: str) -> float:
    """Fraction of meaningful candidate tokens that appear verbatim in recent media dialogue."""
    c_toks = _token_set(candidate)
    if not c_toks:
        return 0.0
    r_toks = _token_set(reference)
    if not r_toks:
        return 0.0
    return len(c_toks & r_toks) / len(c_toks)


def default_audio_tap_source() -> Path:
    return Path(__file__).resolve().parents[2] / "swift" / "jaeger_audio_tap.swift"


def default_audio_tap_bin() -> Path:
    env = os.environ.get("JAEGER_AUDIO_TAP_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".cache/jaeger/bin/jaeger-audio-tap"


def ensure_audio_tap_binary(bin_path: Path | None = None) -> Path:
    """Compile jaeger_audio_tap.swift outside the repo if missing or stale."""
    src = default_audio_tap_source()
    if not src.is_file():
        raise FileNotFoundError(f"Missing Swift audio tap source: {src}")
    target = (bin_path or default_audio_tap_bin()).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_mtime >= src.stat().st_mtime:
        return target
    swiftc = shutil.which("swiftc")
    if not swiftc:
        raise RuntimeError("swiftc not found; install Xcode Command Line Tools to build jaeger-audio-tap.")
    cmd = [
        swiftc,
        "-O",
        str(src),
        "-framework", "AudioToolbox",
        "-framework", "CoreAudio",
        "-framework", "AVFoundation",
        "-framework", "Foundation",
        "-o", str(target),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"swiftc failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:400]}")
    return target


def list_audio_playback_processes(bin_path: Path | None = None) -> list[dict[str, Any]]:
    """Query active macOS Core Audio processes via jaeger-audio-tap --list."""
    binary = ensure_audio_tap_binary(bin_path)
    proc = subprocess.run([str(binary), "--list"], capture_output=True, text=True, timeout=10, check=False)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or f"jaeger-audio-tap --list failed ({proc.returncode})")
    data = json.loads(proc.stdout or "{}")
    return list(data.get("processes") or [])


class MacPlaybackTapCapture:
    """Background Core Audio Process Tap reader that feeds 16 kHz mono PCM windows into a callback."""

    def __init__(
        self,
        *,
        on_pcm_window: Callable[[bytes, float, float], None],
        exclude_pids: tuple[int, ...] = (),
        target_pids: tuple[int, ...] = (),
        window_seconds: float = 4.0,
        bin_path: Path | None = None,
    ) -> None:
        self._on_pcm_window = on_pcm_window
        self._exclude_pids = tuple(int(p) for p in exclude_pids if p)
        self._target_pids = tuple(int(p) for p in target_pids if p)
        self._window_s = max(1.0, min(15.0, float(window_seconds)))
        self._bin_path = bin_path
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._started_at = 0.0
        self.last_error: str = ""
        self.windows_captured: int = 0

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "already_running": True, "pid": self._proc.pid if self._proc else None}
        binary = ensure_audio_tap_binary(self._bin_path)
        cmd = [str(binary)]
        if self._target_pids:
            cmd += ["--pid", ",".join(str(p) for p in self._target_pids)]
        if self._exclude_pids:
            cmd += ["--exclude-pid", ",".join(str(p) for p in self._exclude_pids)]
        self._stop.clear()
        self.last_error = ""
        self._started_at = time.time()
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._thread = threading.Thread(target=self._reader_loop, name="jaeger-media-tap", daemon=True)
        self._thread.start()
        return {"ok": True, "pid": self._proc.pid, "binary": str(binary)}

    def _reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        # 16 kHz * 2 bytes/sample * window_s
        chunk_bytes = int(16000 * 2 * self._window_s)
        buf = bytearray()
        win_start = time.time()
        try:
            while not self._stop.is_set():
                data = proc.stdout.read(min(8192, chunk_bytes - len(buf)))
                if not data:
                    break
                if not buf:
                    win_start = time.time()
                buf.extend(data)
                if len(buf) >= chunk_bytes:
                    win_end = time.time()
                    payload = bytes(buf[:chunk_bytes])
                    del buf[:chunk_bytes]
                    self.windows_captured += 1
                    try:
                        self._on_pcm_window(payload, win_start, win_end)
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)
                    win_start = win_end
        finally:
            if proc.stderr is not None:
                try:
                    err_txt = proc.stderr.read().decode("utf-8", "replace").strip()
                    if err_txt:
                        self.last_error = err_txt
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)


class DualStreamAudioHub:
    """Maintains separate room-mic and media-playback timelines with bleed suppression."""

    def __init__(
        self,
        *,
        bleed_window_s: float = 12.0,
        bleed_overlap_threshold: float = 0.65,
        max_media_segments: int = 1200,
        on_media_segment: Callable[[TranscriptSegment], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._bleed_window_s = float(bleed_window_s)
        self._bleed_threshold = float(bleed_overlap_threshold)
        self._media_segments: deque[TranscriptSegment] = deque(maxlen=max_media_segments)
        self._room_segments: deque[TranscriptSegment] = deque(maxlen=256)
        self._on_media_segment = on_media_segment
        self.media_segments_total = 0
        self.room_segments_accepted = 0
        self.room_bleed_suppressed = 0
        self.unsolicited_media_replies = 0  # invariant: always 0

    def ingest_media(
        self,
        text: str,
        *,
        started_at: float | None = None,
        ended_at: float | None = None,
        stream_offset_s: float | None = None,
        app_bundle: str = "",
    ) -> TranscriptSegment | None:
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        now = time.time()
        seg = TranscriptSegment(
            source=AudioStreamSource.MEDIA_PLAYBACK,
            text=cleaned,
            started_at=now if started_at is None else float(started_at),
            ended_at=now if ended_at is None else float(ended_at),
            stream_offset_s=stream_offset_s,
            app_bundle=app_bundle,
        )
        with self._lock:
            self._media_segments.append(seg)
            self.media_segments_total += 1
        if self._on_media_segment is not None:
            try:
                self._on_media_segment(seg)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return seg

    def evaluate_room_mic(
        self,
        text: str,
        *,
        now: float | None = None,
    ) -> AttributionDecision:
        """Decide whether a room-mic utterance is genuine human speech or TV/speaker bleed."""
        cleaned = (text or "").strip()
        if not cleaned:
            return AttributionDecision(False, AudioStreamSource.ROOM_MIC, "empty")
        ts = time.time() if now is None else float(now)
        with self._lock:
            recent_media = [
                seg for seg in self._media_segments
                if (ts - seg.ended_at) <= self._bleed_window_s and (ts - seg.started_at) >= -2.0
            ]
        best_ratio = 0.0
        best_match = ""
        # Check both per-segment and combined recent media text
        if recent_media:
            combined = " ".join(s.text for s in recent_media)
            best_ratio = token_overlap_ratio(cleaned, combined)
            best_match = recent_media[-1].text
            for seg in recent_media:
                r = token_overlap_ratio(cleaned, seg.text)
                if r >= best_ratio:
                    best_ratio = r
                    best_match = seg.text

        # Suppress only when utterance closely echoes recent playback dialogue (>= 3 meaningful tokens)
        if len(_token_set(cleaned)) >= 3 and best_ratio >= self._bleed_threshold:
            with self._lock:
                self.room_bleed_suppressed += 1
            return AttributionDecision(
                accepted=False,
                source=AudioStreamSource.MEDIA_PLAYBACK,
                reason="speaker_bleed_filtered",
                overlap_ratio=round(best_ratio, 3),
                matched_media_text=best_match[:200],
            )

        seg = TranscriptSegment(
            source=AudioStreamSource.ROOM_MIC,
            text=cleaned,
            started_at=ts,
            ended_at=ts,
        )
        with self._lock:
            self._room_segments.append(seg)
            self.room_segments_accepted += 1
        return AttributionDecision(
            accepted=True,
            source=AudioStreamSource.ROOM_MIC,
            reason="owner_speech",
            overlap_ratio=round(best_ratio, 3),
            matched_media_text=best_match[:200],
        )

    def retrieve_evidence(self, question: str, *, recent_k: int = 3, top_k: int = 8) -> list[dict[str, Any]]:
        """Retrieve both recent context AND IDF-ranked early-clue media segments across an hour+ timeline."""
        with self._lock:
            all_segs = list(self._media_segments)
        if not all_segs:
            return []
        q_tokens = _token_set(question, drop_stopwords=True)
        n_docs = len(all_segs)
        doc_tokens = [_token_set(seg.text, drop_stopwords=True) for seg in all_segs]
        df: Counter[str] = Counter()
        for toks in doc_tokens:
            for tok in toks:
                df[tok] += 1

        scored: list[tuple[float, int, TranscriptSegment]] = []
        for idx, (seg, s_tokens) in enumerate(zip(all_segs, doc_tokens)):
            hits = q_tokens & s_tokens
            if not hits:
                continue
            score = sum(math.log((n_docs + 1.0) / (df[t] + 1.0)) + 1.0 for t in hits)
            scored.append((score, idx, seg))

        top_matches = [
            idx for score, idx, _ in sorted(scored, key=lambda x: (x[0], -x[1]), reverse=True)
            if score > 0
        ][:top_k]
        recent_indices = set(range(max(0, len(all_segs) - recent_k), len(all_segs)))
        # Keep all top IDF matches plus recent tail (never evict a high-IDF early clue!)
        selected = sorted(set(top_matches) | recent_indices)
        return [
            {
                "index": idx,
                "source": all_segs[idx].source.value,
                "offset_s": all_segs[idx].stream_offset_s,
                "started_at": round(all_segs[idx].started_at, 2),
                "text": all_segs[idx].text,
            }
            for idx in selected
        ]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "media_segments_buffered": len(self._media_segments),
                "media_segments_total": self.media_segments_total,
                "room_segments_accepted": self.room_segments_accepted,
                "room_bleed_suppressed": self.room_bleed_suppressed,
                "unsolicited_media_replies": self.unsolicited_media_replies,
                "latest_media_preview": self._media_segments[-1].text[:160] if self._media_segments else "",
            }


__all__ = [
    "AttributionDecision",
    "AudioStreamSource",
    "DualStreamAudioHub",
    "MacPlaybackTapCapture",
    "TranscriptSegment",
    "default_audio_tap_bin",
    "default_audio_tap_source",
    "ensure_audio_tap_binary",
    "list_audio_playback_processes",
    "token_overlap_ratio",
]
