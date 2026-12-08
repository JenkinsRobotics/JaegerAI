"""Opt-in, process-scoped live playback transcription for the existing Gateway."""

from __future__ import annotations

import array
import base64
import queue
import sys
import threading
import time
from typing import Any

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional headless audio dep
    np = None  # type: ignore[assignment]
from jaeger_droid.audio_streams import MacPlaybackTapCapture


class LivePlaybackWatch:
    def __init__(self, screen: Any) -> None:
        self.screen = screen
        self._lock = threading.Lock()
        self._tap: MacPlaybackTapCapture | None = None
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._windows: queue.Queue[tuple[bytes, float, float]] = queue.Queue(maxsize=1)
        self._began = 0.0
        self._dropped = 0
        self._ingested = 0
        self._last_error = ""

    def start(self, pid: int) -> dict:
        if pid <= 1:
            raise ValueError("Watch With Me requires an explicit Mac playback process PID.")
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                raise RuntimeError("Stop the current Watch With Me capture first.")
            self._stop.clear()
            self._windows = queue.Queue(maxsize=1)
            self._began = time.time()
            self._dropped = self._ingested = 0
            self._last_error = ""
            self._tap = MacPlaybackTapCapture(on_pcm_window=self._enqueue, target_pids=(pid,))
            self._tap.start()
            self._worker = threading.Thread(target=self._run, name="jaeger-watch-playback-stt", daemon=True)
            self._worker.start()
            return self.status()

    def stop(self) -> dict:
        with self._lock:
            self._stop.set()
            if self._tap is not None:
                self._tap.stop()
            return self.status()

    def _enqueue(self, pcm: bytes, started: float, ended: float) -> None:
        try:
            self._windows.put_nowait((pcm, started, ended))
        except queue.Full:
            self._dropped += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._tap is None or not self._tap.running:
                return
            try:
                pcm, started, ended = self._windows.get(timeout=0.25)
            except queue.Empty:
                continue
            voice = self.screen.bridge.voice
            if voice is None or not voice.ready or not (voice.report or {}).get("hearing"):
                self._last_error = "Local playback transcription requires the warmed Whisper voice worker"
                continue
            if np is not None:
                audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
                if not audio.size or float(np.mean(audio * audio)) < 64**2:
                    continue
            else:
                usable = len(pcm) - (len(pcm) % 2)
                if usable <= 0:
                    continue
                samples = array.array("h")
                samples.frombytes(pcm[:usable])
                if sys.byteorder != "little":
                    samples.byteswap()
                if not samples or (sum(s * s for s in samples) / len(samples)) < 64**2:
                    continue
            try:
                result = voice.hear(base64.b64encode(pcm).decode("ascii")).strip()
                if result and not self._stop.is_set():
                    code, response = self.screen.bridge.gw.call("POST", "/v1/watch/media-segment", {
                        "text": result, "offset_s": max(0.0, started - self._began),
                        "started_at": started, "ended_at": ended,
                    }, timeout=3.0)
                    if code == 200 and response.get("ingested"):
                        self._ingested += 1
                        self._last_error = ""
                    else:
                        self._last_error = f"Gateway did not ingest media ({code})"
            except (RuntimeError, ValueError, OSError) as exc:
                self._last_error = str(exc)[:250]

    def status(self) -> dict:
        tap = self._tap
        windows = tap.windows_captured if tap else 0
        running = bool(tap and tap.running and not self._stop.is_set())
        awaiting_audio = running and not windows
        return {"ok": True, "running": running, "awaiting_audio": awaiting_audio, "windows": windows,
                "dropped_windows": self._dropped, "segments_ingested": self._ingested,
                "error": self._last_error or (tap.last_error if tap else "")}
