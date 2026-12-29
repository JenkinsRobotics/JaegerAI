"""Pluggable live-voice engine registry (TTS, STT, S2S) with ordered preference and automatic fallback."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

EngineKind = Literal["tts", "stt", "s2s"]


@dataclass(frozen=True, slots=True)
class EngineCapability:
    name: str
    kind: EngineKind
    model_id: str
    streaming: bool = False
    local_only: bool = True
    sample_rate: int = 24000
    notes: str = ""


@dataclass(frozen=True, slots=True)
class EngineProbeResult:
    name: str
    kind: EngineKind
    model_id: str
    available: bool
    reason: str
    streaming: bool = False
    sample_rate: int = 24000


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    engine: str
    model_id: str
    audio: Any  # float32 1-D numpy array (or sequence of floats)
    sample_rate: int
    latency_ms: float
    fallback_chain: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    engine: str
    model_id: str
    text: str
    latency_ms: float
    fallback_chain: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class S2sTurnResult:
    engine: str
    model_id: str
    text: str
    audio: Any
    sample_rate: int
    latency_ms: float
    fallback_chain: tuple[str, ...] = ()


@runtime_checkable
class TtsEngine(Protocol):
    capability: EngineCapability

    def probe(self) -> EngineProbeResult: ...

    def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0) -> SynthesisResult: ...

    def synthesize_stream(
        self, text: str, *, voice: str | None = None, speed: float = 1.0
    ) -> Iterator[tuple[Any, int]]: ...


@runtime_checkable
class SttEngine(Protocol):
    capability: EngineCapability

    def probe(self) -> EngineProbeResult: ...

    def transcribe(self, audio_or_path: Any, *, sample_rate: int = 16000) -> TranscriptionResult: ...


@runtime_checkable
class S2sEngine(Protocol):
    capability: EngineCapability

    def probe(self) -> EngineProbeResult: ...

    def converse(self, audio_or_path: Any, *, sample_rate: int = 24000) -> S2sTurnResult: ...


def _parse_preference_env(env_key: str) -> tuple[str, ...]:
    raw = (os.environ.get(env_key) or "").strip()
    if not raw:
        return ()
    return tuple(p.strip().lower() for p in raw.split(",") if p.strip())


@dataclass
class VoiceEngineRegistry:
    """Registry of pluggable local MLX voice engines with capability probing and automatic fallback."""

    tts_engines: dict[str, TtsEngine] = field(default_factory=dict)
    stt_engines: dict[str, SttEngine] = field(default_factory=dict)
    s2s_engines: dict[str, S2sEngine] = field(default_factory=dict)
    tts_preference: tuple[str, ...] = ()
    stt_preference: tuple[str, ...] = ()
    s2s_preference: tuple[str, ...] = ()

    def register_tts(self, engine: TtsEngine) -> None:
        self.tts_engines[engine.capability.name] = engine

    def register_stt(self, engine: SttEngine) -> None:
        self.stt_engines[engine.capability.name] = engine

    def register_s2s(self, engine: S2sEngine) -> None:
        self.s2s_engines[engine.capability.name] = engine

    def _ordered(self, kind: EngineKind, preferred: Sequence[str] | None = None) -> list[str]:
        if kind == "tts":
            pool = list(self.tts_engines.keys())
            pref = tuple(preferred) if preferred else (self.tts_preference or _parse_preference_env("JAEGER_TTS_ENGINES"))
        elif kind == "stt":
            pool = list(self.stt_engines.keys())
            pref = tuple(preferred) if preferred else (self.stt_preference or _parse_preference_env("JAEGER_STT_ENGINES"))
        else:
            pool = list(self.s2s_engines.keys())
            pref = tuple(preferred) if preferred else (self.s2s_preference or _parse_preference_env("JAEGER_S2S_ENGINES"))

        seen: set[str] = set()
        ordered: list[str] = []
        for name in pref:
            if name in pool and name not in seen:
                ordered.append(name)
                seen.add(name)
        for name in pool:
            if name not in seen:
                ordered.append(name)
                seen.add(name)
        return ordered

    def probe_kind(self, kind: EngineKind) -> list[EngineProbeResult]:
        table: dict[str, Any] = (
            self.tts_engines if kind == "tts" else (self.stt_engines if kind == "stt" else self.s2s_engines)
        )
        results: list[EngineProbeResult] = []
        for name in self._ordered(kind):
            eng = table[name]
            try:
                results.append(eng.probe())
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                logger.warning("Engine probe failed for %s/%s: %s", kind, name, exc)
                cap = eng.capability
                results.append(
                    EngineProbeResult(
                        name=cap.name,
                        kind=cap.kind,
                        model_id=cap.model_id,
                        available=False,
                        reason=f"probe_error:{exc}",
                        streaming=cap.streaming,
                        sample_rate=cap.sample_rate,
                    )
                )
        return results

    def probe_all(self) -> dict[EngineKind, list[EngineProbeResult]]:
        return {
            "tts": self.probe_kind("tts"),
            "stt": self.probe_kind("stt"),
            "s2s": self.probe_kind("s2s"),
        }

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float = 1.0,
        preferred: Sequence[str] | None = None,
    ) -> SynthesisResult:
        errors: list[str] = []
        tried: list[str] = []
        for name in self._ordered("tts", preferred):
            eng = self.tts_engines[name]
            probe = eng.probe()
            if not probe.available:
                errors.append(f"{name}:unavailable({probe.reason})")
                logger.info("Skipping unavailable TTS engine %s: %s", name, probe.reason)
                continue
            tried.append(name)
            try:
                res = eng.synthesize(text, voice=voice, speed=speed)
                return SynthesisResult(
                    engine=res.engine,
                    model_id=res.model_id,
                    audio=res.audio,
                    sample_rate=res.sample_rate,
                    latency_ms=res.latency_ms,
                    fallback_chain=tuple(tried),
                )
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                errors.append(f"{name}:{exc}")
                logger.warning("TTS engine %s failed, falling back: %s", name, exc)
        raise RuntimeError(f"All TTS engines failed: {'; '.join(errors) or 'none registered'}")

    def synthesize_stream(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float = 1.0,
        preferred: Sequence[str] | None = None,
    ) -> tuple[str, Iterator[tuple[Any, int]]]:
        """Return (engine_name, chunk_iterator) from the first working TTS engine."""
        errors: list[str] = []
        for name in self._ordered("tts", preferred):
            eng = self.tts_engines[name]
            probe = eng.probe()
            if not probe.available:
                errors.append(f"{name}:unavailable({probe.reason})")
                logger.info("Skipping unavailable streaming TTS engine %s: %s", name, probe.reason)
                continue
            try:
                it = eng.synthesize_stream(text, voice=voice, speed=speed)
                first = next(it, None)
                if first is None:
                    raise RuntimeError("empty_audio_stream")

                def _chained(first_item: tuple[Any, int], rest: Iterator[tuple[Any, int]]) -> Iterator[tuple[Any, int]]:
                    yield first_item
                    yield from rest

                return name, _chained(first, it)
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                errors.append(f"{name}:{exc}")
                logger.warning("Streaming TTS engine %s failed, falling back: %s", name, exc)
        raise RuntimeError(f"All streaming TTS engines failed: {'; '.join(errors) or 'none registered'}")

    def transcribe(
        self,
        audio_or_path: Any,
        *,
        sample_rate: int = 16000,
        preferred: Sequence[str] | None = None,
    ) -> TranscriptionResult:
        errors: list[str] = []
        tried: list[str] = []
        for name in self._ordered("stt", preferred):
            eng = self.stt_engines[name]
            probe = eng.probe()
            if not probe.available:
                errors.append(f"{name}:unavailable({probe.reason})")
                logger.info("Skipping unavailable STT engine %s: %s", name, probe.reason)
                continue
            tried.append(name)
            try:
                res = eng.transcribe(audio_or_path, sample_rate=sample_rate)
                return TranscriptionResult(
                    engine=res.engine,
                    model_id=res.model_id,
                    text=res.text,
                    latency_ms=res.latency_ms,
                    fallback_chain=tuple(tried),
                )
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                errors.append(f"{name}:{exc}")
                logger.warning("STT engine %s failed, falling back: %s", name, exc)
        raise RuntimeError(f"All STT engines failed: {'; '.join(errors) or 'none registered'}")

    def converse_s2s(
        self,
        audio_or_path: Any,
        *,
        sample_rate: int = 24000,
        preferred: Sequence[str] | None = None,
    ) -> S2sTurnResult:
        errors: list[str] = []
        tried: list[str] = []
        for name in self._ordered("s2s", preferred):
            eng = self.s2s_engines[name]
            probe = eng.probe()
            if not probe.available:
                errors.append(f"{name}:unavailable({probe.reason})")
                logger.info("Skipping unavailable S2S engine %s: %s", name, probe.reason)
                continue
            tried.append(name)
            try:
                res = eng.converse(audio_or_path, sample_rate=sample_rate)
                return S2sTurnResult(
                    engine=res.engine,
                    model_id=res.model_id,
                    text=res.text,
                    audio=res.audio,
                    sample_rate=res.sample_rate,
                    latency_ms=res.latency_ms,
                    fallback_chain=tuple(tried),
                )
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                errors.append(f"{name}:{exc}")
                logger.warning("S2S engine %s failed, falling back: %s", name, exc)
        raise RuntimeError(f"All S2S engines failed: {'; '.join(errors) or 'none registered'}")

    def status(self) -> dict[str, Any]:
        probed = self.probe_all()
        return {
            "checked_at": round(time.time(), 3),
            "tts": [asdict(r) for r in probed["tts"]],
            "stt": [asdict(r) for r in probed["stt"]],
            "s2s": [asdict(r) for r in probed["s2s"]],
            "ready_for_duplex": any(r.available for r in probed["tts"])
            and any(r.available for r in probed["stt"]),
        }


__all__ = [
    "EngineCapability",
    "EngineKind",
    "EngineProbeResult",
    "S2sEngine",
    "S2sTurnResult",
    "SttEngine",
    "SynthesisResult",
    "TranscriptionResult",
    "TtsEngine",
    "VoiceEngineRegistry",
]
