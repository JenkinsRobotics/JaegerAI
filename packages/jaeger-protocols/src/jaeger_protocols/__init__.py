"""jaeger-protocols: AG-UI, A2UI, ACP, Hive Mind mesh, and optional ROS 2/Zenoh bridges."""

from .hive import (
    ALLOWED_HIVE_KINDS,
    FORBIDDEN_HIVE_PRIVACY_CLASSES,
    HiveLease,
    HiveMeshNode,
    sign_envelope,
    verify_envelope_signature,
)
from .interop import build_a2ui_surface, to_acp_jsonrpc, to_agui_event
from .ros2_bridge import (
    STANDARD_TOPICS,
    InMemoryROS2Transport,
    ROS2TransportPort,
    ROS2ZenohBridge,
)

__all__ = [
    "ALLOWED_HIVE_KINDS",
    "FORBIDDEN_HIVE_PRIVACY_CLASSES",
    "HiveLease",
    "HiveMeshNode",
    "InMemoryROS2Transport",
    "ROS2TransportPort",
    "ROS2ZenohBridge",
    "STANDARD_TOPICS",
    "build_a2ui_surface",
    "sign_envelope",
    "to_acp_jsonrpc",
    "to_agui_event",
    "verify_envelope_signature",
]
