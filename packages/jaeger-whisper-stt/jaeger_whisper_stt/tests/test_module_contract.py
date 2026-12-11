"""Verify Whisper's manifest and bus contract with an injected speech adapter."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import yaml

from jaeger_whisper_stt import AudioSessionNode, make_audio_session_node
from jaeger_whisper_stt._bus_compat import InProcBus, topics

_MODULE_DIR = pathlib.Path(__file__).resolve().parent.parent


class _FakeAdapter:
    """Drop-in for the :class:`STTAdapter` Protocol — no mic, no model."""

    def __init__(self) -> None:
        self._phrases: list[str] = []
        self.started = False
        self.stopped = False
        self.on_speech_detected = None

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def next_phrase(self, timeout: float | None = 1.0) -> str | None:
        return self._phrases.pop(0) if self._phrases else None

    def set_paused(self, paused: bool) -> None:
        pass

    def set_on_speech_detected(self, callback) -> None:
        self.on_speech_detected = callback

    def open_followup(self) -> None:
        pass

    def drain_pending(self) -> None:
        pass

    def health(self) -> dict:
        return {
            "started": self.started,
            "running": self.started and not self.stopped,
            "decode_failures": 0,
            "output_drops": 0,
            "mic": {},
        }

    def feed_phrase(self, text: str) -> None:
        self._phrases.append(text)


def test_module_yaml_validates() -> None:
    doc = yaml.safe_load((_MODULE_DIR / "module.yaml").read_text())
    assert doc["module"] == "whisper_stt"
    assert doc["slot"] == "stt"
    # 2.0.0: the topic rename is a breaking contract change, and
    # module.yaml's own rule calls for a MAJOR bump on one. Anything
    # pinning 1.x targets the flat namespace and will not find these
    # topics.
    assert doc["version"] == "2.0.0"
    # Was [] until the audio driver existed — which was a lie by
    # omission: this module consumed audio constantly, just not from a
    # topic, so the manifest could not see it.
    assert doc["consumes"] == ["/sense/mic/pcm"]
    assert doc["produces"] == [
        "/sense/stt/transcript", "/sense/stt/speech_start",
        "/sys/gate/decision",
    ]
    assert doc["tools"] == ["listen"]
    assert doc["factory"] == "jaeger_whisper_stt:make_audio_session_node"
    assert doc["config"] == "whisper_stt"
    assert doc["requires_libraries"] == [
        "pywhispercpp", "webrtcvad", "numpy",
    ]


def test_factory_import_does_not_import_optional_engine_methods() -> None:
    """App discovery needs the factory, not every experimental algorithm.

    A broken caption-mode export must not prevent a proven two-pass app from
    reaching the point where its configured method is selected.
    """
    code = """
import sys
from jaeger_whisper_stt import make_audio_session_node
optional = ('.engine.window', '.engine.phrase_word', '.engine.local_agreement')
assert not any(any(part in name for part in optional) for name in sys.modules)
assert callable(make_audio_session_node)
"""
    result = subprocess.run(
        [sys.executable, "-c", code], text=True, capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_node_builds_on_an_inproc_bus_with_a_fake_adapter() -> None:
    """The manifest factory binds the host's adapter without loading weights."""
    bus = InProcBus()
    adapter = _FakeAdapter()
    node = make_audio_session_node(bus, {"adapter": adapter})
    assert isinstance(node, AudioSessionNode)
    assert node.bus is bus
    assert node.session.adapter is adapter


def test_transcript_round_trip_with_a_fake_adapter() -> None:
    """Speech-start and the committed phrase reach independent subscribers."""
    bus = InProcBus()
    adapter = _FakeAdapter()
    node = AudioSessionNode(
        bus=bus, adapter=adapter, poll_timeout_s=0.1,
        install_signal_handlers=False,
    )
    received = []
    speech_starts = []
    bus.subscribe(topics.SENSE_STT_TRANSCRIPT, received.append)
    bus.subscribe(topics.SENSE_STT_SPEECH_START, speech_starts.append)
    node.setup()
    try:
        assert adapter.on_speech_detected is not None
        adapter.on_speech_detected()
        assert len(speech_starts) == 1
        assert not received
        adapter.feed_phrase("module contract smoke")
        node.tick()
        transcript, = received
        assert transcript.text == "module contract smoke"
        assert transcript.is_final
        health = node.health()
        assert health["final_transcripts"] == 1
        assert health["engine"]["running"] is True
    finally:
        node.teardown()
    assert adapter.stopped and adapter.on_speech_detected is None


if __name__ == "__main__":
    test_module_yaml_validates()
    test_node_builds_on_an_inproc_bus_with_a_fake_adapter()
    test_transcript_round_trip_with_a_fake_adapter()
    print("whisper_stt module contract smoke: OK")
