"""jaeger-vision: Rolling frame buffer + continuous live-camera vision reasoning."""

from .camera import CameraFrame, RollingFrameBuffer
from .camera_hub import SharedCameraHub, SimulatedCameraProducer
from .live import (
    DEFAULT_PROMPT,
    DEFAULT_VISION_MODEL,
    CameraStream,
    LiveVisionReasoner,
    default_capture_frame,
    ollama_describe_frame,
)
from .sentry import PresenceSentry, SentryAlert, StrangerPrompt

__all__ = [
    "DEFAULT_PROMPT",
    "DEFAULT_VISION_MODEL",
    "CameraFrame",
    "CameraStream",
    "LiveVisionReasoner",
    "PresenceSentry",
    "RollingFrameBuffer",
    "SentryAlert",
    "SharedCameraHub",
    "SimulatedCameraProducer",
    "StrangerPrompt",
    "default_capture_frame",
    "ollama_describe_frame",
]
