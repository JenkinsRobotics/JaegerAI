"""Self-contained local bus/logging compatibility layer (zero jaeger_os imports)."""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

_NON_SPEECH_RE = re.compile(r"^\s*(?:\[[^\]]+\]|\([^)]+\)|\*[^*]+\*|[.,!?;:\-—\s]+)+\s*$")


def log(source: str, message: str, *, level: str = "info") -> None:
    print(f"[{source}:{level}] {message}", file=sys.stderr, flush=True)


def kv(source: str, key: str, value: Any) -> None:
    print(f"[{source}] {key}={value}", file=sys.stderr, flush=True)


def is_non_speech_marker(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return True
    return bool(_NON_SPEECH_RE.match(s))


class _Topics:
    SENSE_MIC_PCM = "/sense/mic/pcm"
    SENSE_STT_TRANSCRIPT = "/sense/stt/transcript"
    SENSE_STT_SPEECH_START = "/sense/stt/speech_start"
    SYS_GATE_DECISION = "/sys/gate/decision"
    ACT_SPEAKER_PCM = "/act/speaker/pcm"
    ACT_SPEAKER_STATE = "/act/speaker/state"
    ACT_SPEAKER_STOP = "/act/speaker/stop"
    ACT_SPEECH_SPEAK = "/act/speech/speak"
    ACT_SPEECH_ACK = "/act/speech/ack"
    HEALTH_OK = "OK"
    HEALTH_WARN = "WARN"
    HEALTH_ERROR = "ERROR"

    @dataclass
    class AudioInFrame:
        samples: bytes
        sample_rate: int
        channels: int
        topic: str = "/sense/mic/pcm"

    @dataclass
    class Transcript:
        text: str = ""
        is_final: bool = True
        confidence: float = 1.0
        language: str = "en"
        correlation_id: str | None = None
        node_id: str = ""
        speech_end_pc: float = 0.0
        stt_done_pc: float = 0.0
        topic: str = "/sense/stt/transcript"

    @dataclass
    class SpeechStart:
        ts: float = 0.0
        source: str = "vad"

    @dataclass
    class UserSpeechStart:
        node_id: str = ""
        topic: str = "/sense/stt/speech_start"

    @dataclass
    class GateDecision:
        accepted: bool = True
        reason: str = ""
        text: str = ""
        node_id: str = ""
        topic: str = "/sys/gate/decision"


topics = _Topics()


class Bus(Protocol):
    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> Any: ...
    def unsubscribe(self, topic: str, handler: Callable[[Any], None]) -> Any: ...
    def publish(self, msg: Any, topic: str | None = None) -> Any: ...


class InProcBus:
    """Minimal thread-safe in-process pub/sub bus."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subs: dict[str, list[Callable[[Any], None]]] = {}

    def close(self) -> None:
        """Release subscriptions held by this in-process bus."""
        with self._lock:
            self._subs.clear()

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> None:
        with self._lock:
            self._subs.setdefault(topic, []).append(handler)

    def unsubscribe(self, topic: str, handler: Callable[[Any], None]) -> None:
        with self._lock:
            handlers = self._subs.get(topic)
            if handlers and handler in handlers:
                handlers.remove(handler)

    def publish(self, msg: Any, topic: str | None = None) -> None:
        key = topic or getattr(msg, "topic", "")
        with self._lock:
            handlers = list(self._subs.get(key, ()))
        for fn in handlers:
            fn(msg)


class Node:
    """Lightweight standalone base node compatible with AudioSessionNode."""

    def __init__(self, *, bus: Any, name: str = "node", install_signal_handlers: bool = False) -> None:
        self.bus = bus
        self.name = name
        self.install_signal_handlers = install_signal_handlers
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def publish(self, message: Any) -> None:
        self.bus.publish(message)

    def _log(self, message: str) -> None:
        log(self.name, message)

    def health(self) -> dict[str, Any]:
        return {"name": self.name, "running": self._running}

    def health_level(self) -> str:
        return topics.HEALTH_OK


class STTAdapter(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def next_phrase(self, timeout: float | None = 1.0) -> str | None: ...
    def set_on_speech_detected(self, callback: Callable[[], None] | None) -> None: ...


class AudioSession:
    """Minimal standalone audio session container wrapping an STTAdapter."""

    def __init__(self, *, adapter: Any, **_kwargs: Any) -> None:
        self.adapter = adapter

    def start(self) -> None:
        if hasattr(self.adapter, "start"):
            self.adapter.start()

    def stop(self) -> None:
        if hasattr(self.adapter, "stop"):
            self.adapter.stop()

    def next_phrase(self, timeout: float | None = 1.0) -> str | None:
        return self.adapter.next_phrase(timeout=timeout)

    def set_on_speech_detected(self, callback: Callable[[], None] | None) -> None:
        self.adapter.set_on_speech_detected(callback)


class AudioIONode(Node):
    """Stub placeholder when standalone CLI audio bus driver is not injected."""

    def __init__(self, *, bus: Any, **_kwargs: Any) -> None:
        super().__init__(bus=bus, name="audio_io")
        self.config = dict(_kwargs)


__all__ = [
    "AudioIONode",
    "AudioSession",
    "Bus",
    "InProcBus",
    "Node",
    "STTAdapter",
    "is_non_speech_marker",
    "kv",
    "log",
    "topics",
]
