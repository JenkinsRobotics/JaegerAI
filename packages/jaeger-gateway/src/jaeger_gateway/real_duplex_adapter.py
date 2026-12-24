"""Optional compatibility bridge to ``jaeger_droid.real_duplex_adapter`` for Gateway callers.

The canonical implementation lives in optional package ``jaeger-droid`` alongside
``NativeFullDuplexAudio`` and ``HeadlessVoiceService`` so portable Core installs
(``--profile core``) never require ``jaeger-droid`` at import time.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_DROID_MISSING_MSG = (
    "Optional package 'jaeger-droid' is not installed. "
    "Install with '--profile droid' or '--profile full' to enable real duplex voice."
)


def _missing_droid(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError(_DROID_MISSING_MSG)


class _MissingDroidAdapter:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(_DROID_MISSING_MSG)


try:
    from jaeger_droid.real_duplex_adapter import (
        KokoroTTSAdapter,
        RealDuplexAdapter,
        WakeTriggerAdapter,
        _pcm_to_wav,
        _tts_say,
        float32_samples_to_pcm16,
        room_service,
    )

    DROID_DUPLEX_AVAILABLE = True
except ImportError:
    logger.debug("Optional jaeger-droid package unavailable; real_duplex_adapter running in Core stub mode", exc_info=True)
    DROID_DUPLEX_AVAILABLE = False
    KokoroTTSAdapter = _MissingDroidAdapter  # type: ignore[assignment,misc]
    RealDuplexAdapter = _MissingDroidAdapter  # type: ignore[assignment,misc]
    WakeTriggerAdapter = _MissingDroidAdapter  # type: ignore[assignment,misc]
    _pcm_to_wav = _missing_droid  # type: ignore[assignment]
    _tts_say = _missing_droid  # type: ignore[assignment]
    float32_samples_to_pcm16 = _missing_droid  # type: ignore[assignment]
    room_service = _missing_droid  # type: ignore[assignment]

__all__ = [
    "DROID_DUPLEX_AVAILABLE",
    "KokoroTTSAdapter",
    "RealDuplexAdapter",
    "WakeTriggerAdapter",
    "_pcm_to_wav",
    "_tts_say",
    "float32_samples_to_pcm16",
    "room_service",
]
