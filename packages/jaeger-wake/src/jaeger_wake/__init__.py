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

__all__ = [
    "CallbackWakeBackend",
    "OpenWakeWordBackend",
    "SherpaOnnxWakeBackend",
    "WakeDetection",
    "WakeWordBackend",
    "WakeWordGate",
    "build_default_backend",
]
