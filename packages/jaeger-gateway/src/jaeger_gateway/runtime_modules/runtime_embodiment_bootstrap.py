"""Embodiment, avatar, channel, camera, and droid OS initialization stage for ModularGatewayRuntime."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

from jaeger_cognition import CharacterStore
from jaeger_contracts import DroidPowerTier
from jaeger_protocols import HiveMeshNode, ROS2ZenohBridge
from jaeger_realtime import RealtimeVoiceSession

from ..multimodal_turn import PanTiltLandmarkMap
from .channel_bridge_service import register_configured_channels
from .droid_embodiment_bridge import on_droid_reflex_event
from .embodiment_drivers_bridge import build_embodiment_driver_registry
from .people_watch_service import on_media_playback_segment
from .runtime_config_helpers import _env_truthy, legacy_addon_available
from .vision_camera_service import (
    describe_shared_live_vision,
    publish_vision_event,
    shared_live_scene_changed,
    shared_live_vision_frame,
)

logger = logging.getLogger(__name__)


def init_embodiment_and_vision(rt: Any, *, portable_core: bool) -> None:
    from jaeger_avatar import AvatarLink, AvatarStore, SafeAvatarGate, VirtualPerformer
    from jaeger_channels import ChannelConfigStore, ChannelHub, ChannelIngressSupervisor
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
    from jaeger_hardware import JP01Embodiment, PowerManager, StationFilePowerDriver
    from jaeger_vision import LiveVisionReasoner, RollingFrameBuffer, SharedCameraHub
    from jaeger_vision.live import CameraStream
    from jaeger_youtube import (
        FeedStore,
        MediaArchiveStore,
        YouTubeReferenceLibrary,
        YouTubeStudioStore,
    )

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
    except OSError as exc:
        logger.debug("Sibling JaegerAvatar directory check skipped: %s", exc)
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
    rt.avatar_performer = VirtualPerformer()
    rt.avatar_gate = SafeAvatarGate(rt.avatar_link, rt.avatar_performer)
    rt.youtube = YouTubeStudioStore(rt.state_dir)
    rt.youtube_refs = YouTubeReferenceLibrary(rt.state_dir)
    rt.feed = FeedStore(rt.state_dir)
    rt._video_model_lock = threading.Lock()
    rt.media_archive = MediaArchiveStore(rt.state_dir)
    rt.channels = ChannelHub(rt.state_dir)
    rt.channels.recover_interrupted_deliveries()
    rt.channel_config = ChannelConfigStore(rt.state_dir)
    rt.channel_ingress = ChannelIngressSupervisor()
    if not portable_core and not _env_truthy("JAEGER_WORKBENCH_ONLY") and not (
        _env_truthy("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", False) or _env_truthy("JAEGER_DISABLE_INTEGRATIONS", False)
    ):
        register_configured_channels(rt)
    rt.minecraft = None
    rt.minecraft_skills = None
    if legacy_addon_available(rt, "jaeger_embodiment_minecraft"):
        from jaeger_embodiment_minecraft import (
            MinecraftEmbodiment,
            MinecraftSkillLibrary,
        )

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
        camera_input=(os.environ.get("JAEGER_CAMERA_INPUT") or None),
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
            bus = getattr(rt, "global_bus", None)
            if bus is not None and hasattr(bus, "publish"):
                bus.publish("hardware.power_tier", {"tier": tier.value})

    rt.power_manager.register_shedding_hook("gateway_load_shed", _on_power_tier_change)
    rt.expression_sync = ExpressionSynchronizer(supervisor=rt.safety_supervisor, device_id="bust_primary")

    def _voice_turn_runner(session_id: str, text: str) -> str:
        coord = getattr(rt, "coordinator", None)
        if coord is None:
            return ""
        _rid, fut = coord.submit(session_id, text, voice_mode=True)
        res = fut.result(timeout=90.0)
        if isinstance(res, dict):
            return str(res.get("reply") or res.get("text") or res.get("content") or "").strip()
        return str(res or "").strip()

    estop_check = lambda: bool(rt.estop_latch.engaged)
    cancel_turn_fn = lambda _sid: rt.expression_sync.on_barge_in(reason="barge_in")
    rt.headless_voice = None
    rt.voice_registry = None
    rt.wake_backend = None
    rt.voice_duplex_decision = None
    rt.voice_session_hub = None
    rt.wake_service = None
    _modules_reg = getattr(rt, "modules", None)
    _voice_duplex_mod_enabled = (
        bool(_modules_reg.is_enabled("voice_duplex")) if _modules_reg is not None else False
    )
    try:
        from jaeger_realtime import build_default_voice_registry, resolve_duplex_mode

        from jaeger_gateway.voice_session_hub import VoiceSessionHub

        rt.voice_registry = build_default_voice_registry()
        rt.voice_duplex_decision = resolve_duplex_mode(
            receipt_path=rt.state_dir / "voice_duplex_hardware_cert.json",
            registry=rt.voice_registry,
            module_enabled=_voice_duplex_mod_enabled,
        )
        rt.voice_session_hub = VoiceSessionHub(
            registry=rt.voice_registry,
            store=getattr(rt, "store", None),
            modules=_modules_reg,
            state_dir=rt.state_dir,
        )
    except Exception:
        logger.debug("Voice engine registry / duplex policy unavailable at bootstrap", exc_info=True)
    try:
        from jaeger_wake import build_default_backend

        from jaeger_gateway.wake_service import WakeWordService

        rt.wake_backend = build_default_backend()
        rt.wake_service = WakeWordService(backend=rt.wake_backend, hub=rt.voice_session_hub)
    except Exception:
        logger.debug("Wake-word backend unavailable at bootstrap", exc_info=True)
    _enable_real_duplex = bool(
        _voice_duplex_mod_enabled
        and rt.voice_duplex_decision is not None
        and getattr(rt.voice_duplex_decision, "mode", "") == "full_duplex"
    )
    if _modules_reg is not None and hasattr(_modules_reg, "add_change_listener"):
        def _on_voice_duplex_toggle(changed: dict[str, bool]) -> None:
            if "voice_duplex" in changed and not changed["voice_duplex"]:
                hv = getattr(rt, "headless_voice", None)
                if hv is not None and hasattr(hv, "stop"):
                    hv.stop()
        _modules_reg.add_change_listener(_on_voice_duplex_toggle)
    if _enable_real_duplex:
        try:
            from jaeger_gateway.droid_voice import transcribe_clip as _room_transcribe
            from jaeger_gateway.real_duplex_adapter import (
                RealDuplexAdapter,
                room_service,
            )

            rt.headless_voice = room_service(
                RealDuplexAdapter(),
                transcribe=_room_transcribe,
                runner=_voice_turn_runner,
                estop=estop_check,
                cancel_turn_fn=cancel_turn_fn,
            )
        except Exception as exc:
            logger.warning(
                "[jaeger-voice] real duplex unavailable, simulated capture kept: %s", exc, exc_info=True
            )
    if rt.headless_voice is None:
        rt.headless_voice = HeadlessVoiceService(
            duplex=SimulatedAudioDuplex(),
            turn_runner=_voice_turn_runner,
            estop_check=estop_check,
            cancel_turn_fn=cancel_turn_fn,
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
    rt.embodiment_drivers = build_embodiment_driver_registry(
        chassis_profile=getattr(rt, "chassis_profile", None),
        estop_latch=getattr(rt, "estop_latch", None),
        safety_supervisor=getattr(rt, "safety_supervisor", None),
        device_registry=getattr(rt, "device_registry", None),
        dry_run=True,
    )
    if rt._shared_droid_camera:
        rt._droid_scene_gate = WakeOnChangeGate(min_wake_interval_s=3.0, heartbeat_s=30.0)
