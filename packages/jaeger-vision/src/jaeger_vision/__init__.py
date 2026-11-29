"""jaeger-vision: Rolling frame buffer + continuous live-camera vision reasoning."""

from .camera import CameraFrame, RollingFrameBuffer
from .live import (
    DEFAULT_PROMPT,
    DEFAULT_VISION_MODEL,
    CameraStream,
    LiveVisionReasoner,
    default_capture_frame,
    ollama_describe_frame,
)

__all__ = [
    "DEFAULT_PROMPT",
    "DEFAULT_VISION_MODEL",
    "CameraFrame",
    "CameraStream",
    "LiveVisionReasoner",
    "RollingFrameBuffer",
    "default_capture_frame",
    "ollama_describe_frame",
]
