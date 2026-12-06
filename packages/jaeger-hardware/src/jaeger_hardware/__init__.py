"""jaeger-hardware: JP01 robotics protocol, L2 E-Stop latch, EmbodimentPort & NexusUI bridge."""

from .jp01 import JP01Embodiment
from .nexus import NexusStationBridge, NexusStationSnapshot, build_jp01_telemetry_channels
from .protocol import AsciiBracketProtocol, JsonLineProtocol, Protocol, WireEvent, make_protocol
from .safety import EStopLatch
from .streamdeck_hid import (
    AVAILABLE_KEY_ACTIONS,
    DEFAULT_KEY_LAYOUT,
    DeckSettings,
    MacIOKitStreamDeckV2,
    NativeStreamDeckController,
    encode_v2_brightness_report,
    encode_v2_key_packets,
    slice_wallpaper_to_keys,
)

__all__ = [
    "AVAILABLE_KEY_ACTIONS",
    "AsciiBracketProtocol",
    "DEFAULT_KEY_LAYOUT",
    "DeckSettings",
    "EStopLatch",
    "JP01Embodiment",
    "JsonLineProtocol",
    "MacIOKitStreamDeckV2",
    "NativeStreamDeckController",
    "NexusStationBridge",
    "NexusStationSnapshot",
    "Protocol",
    "WireEvent",
    "build_jp01_telemetry_channels",
    "encode_v2_brightness_report",
    "encode_v2_key_packets",
    "make_protocol",
    "slice_wallpaper_to_keys",
]
