"""Embodiment, avatar, channel, camera, and droid OS initialization stage for ModularGatewayRuntime."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from jaeger_avatar import AvatarLink, AvatarStore
from jaeger_business import BusinessStore
from jaeger_channels import ChannelConfigStore, ChannelHub, ChannelIngressSupervisor
from jaeger_cognition import CharacterStore
from jaeger_contracts import DroidPowerTier
from jaeger_droid import (
    DualStreamAudioHub,
    ExpressionSynchronizer,
    HeadlessVoiceService,
    HostDroidEmbodiment,
    OwnVoiceGuard,
    PeopleRegistry,
    SimulatedAudioDuplex,
    WakeOnChangeGate,
)
from jaeger_embodiment_minecraft import MinecraftEmbodiment, MinecraftSkillLibrary
from jaeger_hardware import JP01Embodiment, PowerManager, StationFilePowerDriver
from jaeger_models import HybridRoutingStore, ModelUsageLedger
from jaeger_protocols import HiveMeshNode, ROS2ZenohBridge
from jaeger_realtime import RealtimeVoiceSession
from jaeger_skills import ensure_starter_skills
from jaeger_vision import LiveVisionReasoner, RollingFrameBuffer, SharedCameraHub
from jaeger_vision.live import CameraStream
from jaeger_youtube import FeedStore, MediaArchiveStore, YouTubeReferenceLibrary, YouTubeStudioStore

from ..multimodal_turn import PanTiltLandmarkMap
from .channel_bridge_service import register_configured_channels
from .droid_embodiment_bridge import on_droid_reflex_event
from .people_watch_service import on_media_playback_segment
from .vision_camera_service import (
    describe_shared_live_vision,
    publish_vision_event,
    shared_live_scene_changed,
    shared_live_vision_frame,
)


def init_embodiment_and_vision(rt: Any, *, portable_core: bool) -> None:
    pack_dirs: list[Path] = [
        rt.state_dir / "avatars" / "packs",
        rt.state_dir / "avatars",
    ]
    env_pack_dirs = (os.environ.get("JAEGER_AVATAR_PACK_DIRS") or "").strip()
    if env_pack_dirs:
        for raw_dir in env_pack_dirs.split(os.pathsep):
            if raw_dir.strip():
                pack_dirs.append(Path(raw_dir.strip()).expanduser())
    sibling_ja = Path.home() / "GitHub" / "JaegerAvatar" / "avatars"
    try:
        if sibling_ja.is_dir():
            pack_dirs.append(sibling_ja)
    except OSError:
        pass
    asset_candidates: list[Path] = []
    for cand in (
        getattr(rt, "static_ui_dir", None),
    ):
        if isinstance(cand, Path) and cand not in asset_candidates:
            asset_candidates.append(cand)
    rt.characters = CharacterStore(
        rt.state_dir,
        pack_dirs=pack_dirs,
        asset_dirs=tuple(asset_candidates),
    )
    rt.avatars = AvatarStore(rt.state_dir)
    rt.avatar_link = AvatarLink(state_dir=rt.state_dir)
    rt.routing = HybridRoutingStore(rt.state_dir)
    rt.model_ledger = ModelUsageLedger(rt.state_dir / "model_telemetry.sqlite3")
    try:
        ensure_starter_skills(rt.state_dir / "skills")
    except Exception:  # noqa: BLE001
        pass
    rt.business = BusinessStore(rt.state_dir)
    rt.youtube = YouTubeStudioStore(rt.state_dir)
    rt.youtube_refs = YouTubeReferenceLibrary(rt.state_dir)
    rt.feed = FeedStore(rt.state_dir)
    rt._video_model_lock = threading.Lock()
    rt.media_archive = MediaArchiveStore(rt.state_dir)
    rt.channels = ChannelHub(rt.state_dir)
    rt.channels.recover_interrupted_deliveries()
    rt.channel_config = ChannelConfigStore(rt.state_dir)
    rt.channel_ingress = ChannelIngressSupervisor()
    if not portable_core:
        register_configured_channels(rt)
    rt.minecraft = MinecraftEmbodiment(rt.state_dir)
    rt.minecraft_skills = MinecraftSkillLibrary(rt.state_dir)
    rt._skills_discovery_cache = None
    rt.jp01 = JP01Embodiment(dry_run=True, estop_latch=rt.estop_latch)
    rt.voice_presence = RealtimeVoiceSession()
    rt.vision = RollingFrameBuffer(max_frames=6, max_total_mb=24.0)
    rt.camera_hub = SharedCameraHub(device_id="cam_primary", buffer=rt.vision)
    rt._shared_droid_camera = os.environ.get("JAEGER_DROID_SHARED_CAMERA") == "1"
    rt.people = PeopleRegistry(rt.state_dir)
    rt.room_landmarks = PanTiltLandmarkMap(rt.state_dir / "spatial_landmarks.json")
    rt.droid = HostDroidEmbodiment(
        vision_buffer=rt.vision,
        world_model=rt.world,
        probe_on_init=False,
        on_reflex_event=lambda ev, pl: on_droid_reflex_event(rt, ev, pl),
        is_busy=lambda: bool(
            (hasattr(rt, "modules") and rt.modules.is_enabled("voice_duplex"))
            or (hasattr(rt, "coordinator") and getattr(rt.coordinator, "active_count", lambda: 0)() > 0)
        ),
        camera_stream_factory=(lambda: CameraStream(fps=8)) if rt._shared_droid_camera else None,
        people_registry=rt.people,
        estop_latch=rt.estop_latch,
    )
    rt.audio_streams = DualStreamAudioHub(on_media_segment=lambda seg: on_media_playback_segment(rt, seg))
    rt._watch_own_voice = OwnVoiceGuard()
    rt.live_vision = LiveVisionReasoner(
        buffer=rt.vision,
        publish=lambda ev, pl: publish_vision_event(rt, ev, pl),
        estop_check=lambda: bool(rt.governor.snapshot().get("estop_active")),
        frame_fn=(lambda: shared_live_vision_frame(rt)) if rt._shared_droid_camera else None,
        describe_fn=(lambda raw: describe_shared_live_vision(rt, raw)) if rt._shared_droid_camera else None,
        scene_gate=(lambda raw: shared_live_scene_changed(rt, raw)) if rt._shared_droid_camera else None,
        governor=rt.governor,
        camera_hub=rt.camera_hub,
        node_id=rt.chassis_profile.node_id,
        boot_id=rt.estop_latch.boot_id,
    )
    power_station_file = rt.state_dir / "droid" / "power_station.json"
    rt.power_manager = PowerManager(
        driver=StationFilePowerDriver(power_station_file) if power_station_file.is_file() else None,
    )

    def _on_power_tier_change(tier: DroidPowerTier, _snap: Any) -> None:
        if tier in (DroidPowerTier.LOW_POWER, DroidPowerTier.CRITICAL_SHUTDOWN):
            if rt.live_vision.running:
                rt.live_vision.stop(reason=f"power:{tier.value}")
            rt.governor.evict_active_model(reason=f"power:{tier.value}")

    rt.power_manager.register_shedding_hook("gateway_load_shed", _on_power_tier_change)
    rt.expression_sync = ExpressionSynchronizer(supervisor=rt.safety_supervisor, device_id="bust_primary")
    rt.headless_voice = HeadlessVoiceService(
        duplex=SimulatedAudioDuplex(),
        estop_check=lambda: bool(rt.estop_latch.engaged),
        cancel_turn_fn=lambda _sid: rt.expression_sync.on_barge_in(reason="barge_in"),
    )
    from jaeger_cognition import SpatialWorldStore
    rt.spatial_world = SpatialWorldStore(rt.state_dir / "droid" / "spatial_world.sqlite3")
    owner_id = (rt.identity.get().owner_name or "local_owner").strip().lower().replace(" ", "_")
    rt.hive_node = HiveMeshNode(
        state_dir=rt.state_dir / "hive",
        owner_id=owner_id or "local_owner",
        display_name=rt.chassis_profile.profile_name,
        chassis_class=rt.chassis_profile.chassis_class,
        boot_id=rt.estop_latch.boot_id,
    )
    rt.ros2_bridge = ROS2ZenohBridge(supervisor=rt.safety_supervisor)
    if rt._shared_droid_camera:
        rt._droid_scene_gate = WakeOnChangeGate(min_wake_interval_s=3.0, heartbeat_s=30.0)
