"""jaeger-droid: Droid Mode connecting host gimbal camera, mic & speakers to EmbodimentPort."""

from .audio_streams import (
    AttributionDecision,
    AudioStreamSource,
    DualStreamAudioHub,
    MacPlaybackTapCapture,
    TranscriptSegment,
    default_audio_tap_bin,
    default_audio_tap_source,
    ensure_audio_tap_binary,
    list_audio_playback_processes,
    token_overlap_ratio,
)
from .avaudio_duplex import (
    DuplexModeGate,
    EchoCheckResult,
    NativeFullDuplexAudio,
    OwnVoiceGuard,
    avaudio_available,
    list_coreaudio_devices,
)
from .host_droid import HostDroidEmbodiment, discover_host_peripherals
from .people import DetectedFace, PeopleRegistry, RoomPeopleScan
from .reflex import DroidReflexController
from .sensory_gate import (
    ABSTAIN_OR_ESCALATE,
    ACT_LOCAL,
    VETO,
    CrossSensorSurpriseGate,
    ElapsedTimePresenceTracker,
    EpistemicRoute,
    EpistemicTurnRouter,
    SenseHealth,
    WakeDecision,
    WakeOnChangeGate,
)

__all__ = [
    "ABSTAIN_OR_ESCALATE",
    "ACT_LOCAL",
    "AttributionDecision",
    "AudioStreamSource",
    "CrossSensorSurpriseGate",
    "DetectedFace",
    "DroidReflexController",
    "DualStreamAudioHub",
    "DuplexModeGate",
    "EchoCheckResult",
    "ElapsedTimePresenceTracker",
    "EpistemicRoute",
    "EpistemicTurnRouter",
    "HostDroidEmbodiment",
    "MacPlaybackTapCapture",
    "NativeFullDuplexAudio",
    "OwnVoiceGuard",
    "PeopleRegistry",
    "RoomPeopleScan",
    "SenseHealth",
    "TranscriptSegment",
    "VETO",
    "WakeDecision",
    "WakeOnChangeGate",
    "avaudio_available",
    "list_coreaudio_devices",
    "default_audio_tap_bin",
    "default_audio_tap_source",
    "discover_host_peripherals",
    "ensure_audio_tap_binary",
    "list_audio_playback_processes",
    "token_overlap_ratio",
]
