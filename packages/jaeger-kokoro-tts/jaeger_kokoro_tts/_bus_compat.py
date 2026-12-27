"""Self-contained local bus/logging compatibility layer (zero jaeger_os imports)."""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Protocol


def log(source: str, message: str, *, level: str = "info") -> None:
    print(f"[{source}:{level}] {message}", file=sys.stderr, flush=True)


class _Topics:
    ACT_SPEAKER_PCM = "/act/speaker/pcm"
    ACT_SPEAKER_STATE = "/act/speaker/state"
    ACT_SPEAKER_STOP = "/act/speaker/stop"
    ACT_SPEECH_SAY = "/act/speech/say"
    ACT_SPEECH_STOP = "/act/speech/stop"
    ACT_SPEECH_SPOKEN = "/act/speech/spoken"
    ACT_SPEECH_CHUNK = "/act/speech/chunk"
    ACT_SPEECH_SPEAK = SPEAK_COMMAND = ACT_SPEECH_SAY
    ACT_SPEECH_ACK = SPOKEN_ACK = ACT_SPEECH_SPOKEN

    @dataclass
    class SpeakerState:
        state: str
        error: str = ""
        amplitude: float = 0.0
        correlation_id: str | None = None
        topic: str = "/act/speaker/state"

    @dataclass
    class AudioOutFrame:
        samples: bytes
        sample_rate: int = 24000
        channels: int = 1
        correlation_id: str | None = None
        topic: str = "/act/speaker/pcm"

    @dataclass
    class SpeakerStop:
        correlation_id: str | None = None
        topic: str = "/act/speaker/stop"

    @dataclass
    class SpeechCommand:
        text: str
        voice: str | None = None
        rate: float = 1.0
        correlation_id: str | None = None
        node_id: str = ""
        topic: str = "/act/speech/say"

    SpeakCommand = SpeechCommand

    @dataclass
    class SpeechStop:
        correlation_id: str | None = None
        topic: str = "/act/speech/stop"

    @dataclass
    class SpokenAck:
        ok: bool = False
        correlation_id: str | None = None
        reason: str | None = None
        duration_s: float = 0.0
        node_id: str = ""
        topic: str = "/act/speech/spoken"

    @dataclass
    class TtsChunk:
        amplitude: float = 0.0
        is_final: bool = False
        correlation_id: str | None = None
        node_id: str = ""
        topic: str = "/act/speech/chunk"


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
    """Lightweight standalone base node compatible with KokoroTTSNode."""

    def __init__(self, *, bus: Any, name: str = "kokoro_tts", install_signal_handlers: bool = False) -> None:
        self.bus = bus
        self.name = name
        self.install_signal_handlers = install_signal_handlers
        self._running = False

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def subscribe(self, topic: str, handler: Callable[[Any], None]) -> None:
        self.bus.subscribe(topic, handler)

    def unsubscribe(self, topic: str, handler: Callable[[Any], None]) -> None:
        self.bus.unsubscribe(topic, handler)

    def publish(self, message: Any) -> None:
        self.bus.publish(message)

    def _log(self, message: str) -> None:
        log(self.name, message)

    def health(self) -> dict[str, Any]:
        return {"name": self.name, "running": self._running}


class AudioIONode(Node):
    """Stub placeholder when standalone CLI audio bus driver is not injected."""

    def __init__(self, *, bus: Any, **_kwargs: Any) -> None:
        super().__init__(bus=bus, name="audio_io")
        self.config = dict(_kwargs)


__all__ = ["AudioIONode", "Bus", "InProcBus", "Node", "log", "topics"]
