"""Comprehensive tests for extensions/voice-companion via PluginRuntime & ExtensionSlotRegistry."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
_GW_SRC = str(REPO_ROOT / "packages" / "jaeger-gateway" / "src")
if _GW_SRC not in sys.path:
    sys.path.insert(0, _GW_SRC)

from jaeger_gateway.extension_slots import ExtensionSlotRegistry
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.store import GatewayStore

VOICE_EXT_DIR = REPO_ROOT / "extensions" / "voice-companion"


class _CoreSpeechFallback:
    def snapshot(self) -> dict[str, Any]:
        return {"provider": "core-speech", "state": "idle"}

    def status(self) -> dict[str, Any]:
        return {"provider": "core-speech", "queued_count": 0}


class _CoreOrchestratorFallback:
    def compute_pose(self, expression: str = "neutral_park", **_kwargs: Any) -> dict[str, Any]:
        return {"provider": "core-orchestrator", "actuate": False, "expression": expression}


def _make_runtime(tmp_path: Path) -> PluginRuntime:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    registry = ExtensionSlotRegistry(state_dir=tmp_path)
    registry.register_default("speech", "core-speech", _CoreSpeechFallback())
    registry.register_default("orchestrator", "core-orchestrator", _CoreOrchestratorFallback())
    return PluginRuntime(store, plugins_dir=VOICE_EXT_DIR, slot_registry=registry)


def test_manifests_valid_and_all_three_plugins_load_into_slots(tmp_path: Path) -> None:
    expected = {
        "duplex-bargein-pipeline": ("speech", "voice-duplex-bargein", 60),
        "desk-companion-choreography": ("orchestrator", "voice-desk-choreography", 40),
        "streaming-speech-queue": ("speech", "voice-streaming-tts-queue", 50),
    }

    for pid, (slot_type, slot_name, priority) in expected.items():
        manifest = json.loads((VOICE_EXT_DIR / pid / "plugin.json").read_text(encoding="utf-8"))
        assert manifest["id"] == pid
        assert manifest["slot_type"] == slot_type
        assert manifest["slot_name"] == slot_name
        assert manifest["priority"] == priority
        assert manifest["license"]
        assert manifest["attribution"]

    rt = _make_runtime(tmp_path)
    for pid, (slot_type, slot_name, _priority) in expected.items():
        state = rt.set_enabled(pid, True)
        assert state["loaded"] is True, (pid, state)
        assert state["healthy"] is True, (pid, state)
        assert {"slot_type": slot_type, "name": slot_name} in state["slots"]

    speech_providers = [p["name"] for p in rt.slot_registry.list_slots("speech")["slots"]["speech"]["providers"]]
    assert "voice-duplex-bargein" in speech_providers
    assert "voice-streaming-tts-queue" in speech_providers
    # Priority ordering: voice-duplex-bargein (60) precedes voice-streaming-tts-queue (50)
    assert speech_providers.index("voice-duplex-bargein") < speech_providers.index("voice-streaming-tts-queue")

    orch_providers = [
        p["name"] for p in rt.slot_registry.list_slots("orchestrator")["slots"]["orchestrator"]["providers"]
    ]
    assert "voice-desk-choreography" in orch_providers


def test_duplex_bargein_latency_generation_invalidation_and_stop_intents(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    rt.set_enabled("duplex-bargein-pipeline", True)
    rt.slot_registry.select_active("speech", "voice-duplex-bargein")

    # Drive full turn lifecycle through invoke_safe
    rt.slot_registry.invoke_safe("speech", "process_event", "vad_frame", {"energy": 0.5, "duration_ms": 150.0, "now_s": 1.0})
    assert rt.slot_registry.invoke_safe("speech", "snapshot")["state"] == "listening"

    rt.slot_registry.invoke_safe("speech", "process_event", "vad_frame", {"energy": 0.01, "duration_ms": 100.0, "now_s": 1.1})
    rt.slot_registry.invoke_safe("speech", "process_event", "vad_frame", {"energy": 0.01, "duration_ms": 100.0, "now_s": 2.0})
    assert rt.slot_registry.invoke_safe("speech", "snapshot")["state"] == "thinking"

    speaking = rt.slot_registry.invoke_safe("speech", "process_event", "assistant_start_speaking")
    assert speaking["state"] == "speaking"
    assert speaking["active_tts_generation_id"] == 1

    # Barge-in must flush generation 1 in < 5ms
    interrupted = rt.slot_registry.invoke_safe(
        "speech", "process_event", "vad_frame", {"energy": 0.85, "duration_ms": 120.0, "now_s": 2.2}
    )
    assert interrupted["state"] == "interrupted"
    assert interrupted["active_tts_generation_id"] is None
    assert interrupted["flushed_generation_id"] == 1
    assert interrupted["generation_id"] == 2
    assert interrupted["bargein_latency_ms"] < 5.0

    # Mute flushes any active speech and ignores subsequent VAD
    rt.slot_registry.invoke_safe("speech", "process_event", "assistant_start_speaking")
    muted = rt.slot_registry.invoke_safe("speech", "process_event", "mute")
    assert muted["state"] == "muted"
    assert muted["active_tts_generation_id"] is None
    after_vad = rt.slot_registry.invoke_safe("speech", "process_event", "vad_frame", {"energy": 0.99, "duration_ms": 500.0, "now_s": 3.0})
    assert after_vad["state"] == "muted"

    # Local stop-intent matching
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "Hey Jaeger, stop listening!")["action"] == "stop_audio"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "stop watching me")["action"] == "stop_vision"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "stop everything now")["action"] == "stop_all"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "pause")["action"] == "pause"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "mute")["action"] == "stop_audio"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "cancel")["action"] == "stop_all"
    assert rt.slot_registry.invoke_safe("speech", "check_stop_intent", "How are you?")["matched"] is False


def test_desk_companion_choreography_fail_closed_and_bounds(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    rt.set_enabled("desk-companion-choreography", True)
    rt.slot_registry.select_active("orchestrator", "voice-desk-choreography")

    # Fail-closed defaults
    status = rt.slot_registry.invoke_safe("orchestrator", "status")
    assert status["default_motion_enabled"] is False
    assert status["default_estop_latched"] is True
    assert status["hardware_active"] is False

    for expr in ("listening_tilt", "thinking_gaze", "acknowledgment_nod", "idle_breathe", "neutral_park"):
        blocked = rt.slot_registry.invoke_safe("orchestrator", "compute_pose", expr, elapsed_s=0.5)
        assert blocked["actuate"] is False
        assert blocked["blocked_reason"] == "estop_latched"
        assert "preview_pose" in blocked
        assert "pose" not in blocked

    # E-Stop released, motion still disabled -> motion_disabled
    disabled = rt.slot_registry.invoke_safe(
        "orchestrator", "compute_pose", "acknowledgment_nod", elapsed_s=0.3, motion_enabled=False, estop_latched=False
    )
    assert disabled["actuate"] is False
    assert disabled["blocked_reason"] == "motion_disabled"
    assert "preview_pose" in disabled

    # Explicit unlock + extreme override clamping
    unlocked = rt.slot_registry.invoke_safe(
        "orchestrator",
        "compute_pose",
        "listening_tilt",
        elapsed_s=0.6,
        overrides={"yaw_deg": -200.0, "pitch_deg": 200.0, "antenna_right_deg": 99.0},
        motion_enabled=True,
        estop_latched=False,
    )
    assert unlocked["actuate"] is True
    assert unlocked["blocked_reason"] is None
    assert unlocked["pose"]["yaw_deg"] == -35.0
    assert unlocked["pose"]["pitch_deg"] == 20.0
    assert unlocked["pose"]["antenna_right_deg"] == 30.0


def test_streaming_speech_queue_chunking_edge_cases_and_interrupt(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    rt.set_enabled("streaming-speech-queue", True)
    rt.slot_registry.select_active("speech", "voice-streaming-tts-queue")

    provider = rt.slot_registry.resolve("speech").impl
    # Abbreviations, decimals, markdown, and code blocks
    sample = (
        "### Briefing\n"
        "Dr. Vance and Mr. Chen verified **v0.0.9** at `3.14` GHz! "
        "Here is the snippet:\n```bash\nrm -rf /tmp/demo\n```\n"
        "See [release notes](https://example.org/notes) for details."
    )
    res = rt.slot_registry.invoke_safe("speech", "chunk_text", sample, enqueue=True)
    assert res["chunks"] == [
        "Briefing Dr. Vance and Mr. Chen verified v0.0.9 at 3.14 GHz!",
        "Here is the snippet:",
        "Code block omitted.",
        "See release notes for details.",
    ]
    assert res["queued_count"] == 4

    # Dequeue first chunk, then interrupt -> remaining 3 dropped immediately
    first = provider.queue.dequeue()
    assert first is not None and first["text"].startswith("Briefing Dr. Vance")
    intr = rt.slot_registry.invoke_safe("speech", "interrupt", "barge_in")
    assert intr["generation_id"] == 2
    assert intr["dropped_count"] == 3
    assert provider.queue.dequeue() is None

    # Stale chunk rejected; fresh chunk accepted
    assert provider.queue.enqueue("Stale gen 1", generation_id=1)["accepted"] is False
    assert provider.queue.enqueue("Fresh gen 2")["accepted"] is True
    assert provider.queue.dequeue()["generation_id"] == 2


def test_disable_and_teardown_reverts_slots_to_core_default(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    rt.set_enabled("duplex-bargein-pipeline", True)
    rt.set_enabled("desk-companion-choreography", True)
    rt.set_enabled("streaming-speech-queue", True)

    rt.slot_registry.select_active("speech", "voice-duplex-bargein")
    rt.slot_registry.select_active("orchestrator", "voice-desk-choreography")
    assert rt.slot_registry.resolve("speech").name == "voice-duplex-bargein"
    assert rt.slot_registry.resolve("orchestrator").name == "voice-desk-choreography"

    # Disable active speech plugin -> automatically reverts to core-speech default
    rt.set_enabled("duplex-bargein-pipeline", False)
    resolved_speech = rt.slot_registry.resolve("speech")
    assert resolved_speech is not None and resolved_speech.is_default is True
    assert rt.slot_registry.invoke_safe("speech", "snapshot")["provider"] == "core-speech"

    # Disable active orchestrator plugin -> automatically reverts to core-orchestrator default
    rt.set_enabled("desk-companion-choreography", False)
    resolved_orch = rt.slot_registry.resolve("orchestrator")
    assert resolved_orch is not None and resolved_orch.is_default is True
    assert rt.slot_registry.invoke_safe("orchestrator", "compute_pose")["provider"] == "core-orchestrator"

    # Disable remaining speech plugin cleanly
    rt.set_enabled("streaming-speech-queue", False)
    remaining_speech = [p["name"] for p in rt.slot_registry.list_slots("speech")["slots"]["speech"]["providers"]]
    assert remaining_speech == ["core-speech"]
