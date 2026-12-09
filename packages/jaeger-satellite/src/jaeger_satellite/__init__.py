"""JaegerAI edge MCU / ESP32-S3 voice & actuator satellite bridge."""

from .protocol import (
    AudioFramePacket,
    ClosedLoopStallGuard,
    SatelliteControlFrame,
    SatelliteNodeRecord,
    SatelliteRegistry,
    ServoTelemetry,
)

__all__ = [
    "AudioFramePacket",
    "ClosedLoopStallGuard",
    "SatelliteControlFrame",
    "SatelliteNodeRecord",
    "SatelliteRegistry",
    "ServoTelemetry",
]
