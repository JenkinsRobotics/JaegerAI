"""Compatibility re-export of ``jaeger_droid.real_duplex_adapter`` for Gateway callers.

The canonical implementation lives in standalone ``jaeger-droid`` alongside
``NativeFullDuplexAudio`` and ``HeadlessVoiceService`` so droid voice adapters stay
free of upward Gateway dependencies.
"""

from __future__ import annotations

from jaeger_droid.real_duplex_adapter import (
    KokoroTTSAdapter,
    RealDuplexAdapter,
    WakeTriggerAdapter,
    _pcm_to_wav,
    _tts_say,
    float32_samples_to_pcm16,
    room_service,
)

__all__ = [
    "KokoroTTSAdapter",
    "RealDuplexAdapter",
    "WakeTriggerAdapter",
    "_pcm_to_wav",
    "_tts_say",
    "float32_samples_to_pcm16",
    "room_service",
]
