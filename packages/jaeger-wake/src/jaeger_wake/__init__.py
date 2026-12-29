"""JaegerAI pre-STT offline wake-word engine and room-standby gate."""

from .engine import (
    CallbackWakeBackend,
    OpenWakeWordBackend,
    SherpaOnnxWakeBackend,
    WakeDetection,
    WakeWordBackend,
    WakeWordGate,
    build_default_backend,
)
from .mlx_keyword import (
    DEFAULT_MLX_WAKE_MODEL,
    DEFAULT_WAKE_PHRASES,
    MlxKeywordWakeBackend,
    WakeWordDetector,
    probe_mlx_keyword_available,
)

__all__ = [
    "DEFAULT_MLX_WAKE_MODEL",
    "DEFAULT_WAKE_PHRASES",
    "CallbackWakeBackend",
    "MlxKeywordWakeBackend",
    "OpenWakeWordBackend",
    "SherpaOnnxWakeBackend",
    "WakeDetection",
    "WakeWordBackend",
    "WakeWordDetector",
    "WakeWordGate",
    "build_default_backend",
    "probe_mlx_keyword_available",
]
