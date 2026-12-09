"""jaeger-hardware: Droid OS HAL, durable E-Stop, Safety Supervisor, Registry, Power, Bust & Mobility."""

from .bust import (
    DEFAULT_BUST_AXES,
    AnimatronicBustDriver,
    AxisLimit,
    LoopbackSerialTransport,
    PySerialTransport,
    SerialTransportPort,
    SimulatedAnimatronicBustDriver,
)
from .jp01 import JP01Embodiment
from .mobility import MobilityController, ReflexSafetyConfig, SimulatedDiffDriveDriver
from .nexus import NexusStationBridge, NexusStationSnapshot, build_jp01_telemetry_channels
from .power import PowerManager, SimulatedPowerDriver, StationFilePowerDriver
from .protocol import AsciiBracketProtocol, JsonLineProtocol, Protocol, WireEvent, make_protocol
from .registry import (
    ChassisProfile,
    DeviceRegistry,
    SimulatedActuatorDriver,
    SimulatedSensorDriver,
)
from .safety import EStopLatch
from .safety_supervisor import (
    FORBIDDEN_PARAM_KEYS,
    SafetySupervisorDaemon,
    SafetySupervisorSocketServer,
    send_supervisor_rpc,
)
from .servo_bus import (
    ServoBusDriverPort,
    ServoCalibration,
    ServoCalibrationWizard,
    SimulatedServoBus,
    decode_feetech_packet,
    encode_feetech_packet,
)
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
    "AnimatronicBustDriver",
    "AsciiBracketProtocol",
    "AxisLimit",
    "ChassisProfile",
    "DEFAULT_BUST_AXES",
    "DEFAULT_KEY_LAYOUT",
    "DeckSettings",
    "DeviceRegistry",
    "EStopLatch",
    "FORBIDDEN_PARAM_KEYS",
    "JP01Embodiment",
    "JsonLineProtocol",
    "LoopbackSerialTransport",
    "MacIOKitStreamDeckV2",
    "MobilityController",
    "NativeStreamDeckController",
    "NexusStationBridge",
    "NexusStationSnapshot",
    "PowerManager",
    "Protocol",
    "PySerialTransport",
    "ReflexSafetyConfig",
    "SafetySupervisorDaemon",
    "SafetySupervisorSocketServer",
    "SerialTransportPort",
    "ServoBusDriverPort",
    "ServoCalibration",
    "ServoCalibrationWizard",
    "SimulatedActuatorDriver",
    "SimulatedAnimatronicBustDriver",
    "SimulatedDiffDriveDriver",
    "SimulatedPowerDriver",
    "SimulatedSensorDriver",
    "SimulatedServoBus",
    "StationFilePowerDriver",
    "WireEvent",
    "build_jp01_telemetry_channels",
    "decode_feetech_packet",
    "encode_feetech_packet",
    "encode_v2_brightness_report",
    "encode_v2_key_packets",
    "make_protocol",
    "send_supervisor_rpc",
    "slice_wallpaper_to_keys",
]
