"""Verify Kokoro's standalone manifest, factory, and injected bus contract."""

from __future__ import annotations

import pathlib

import yaml

from jaeger_kokoro_tts import TTSNode, make_tts_node
from jaeger_kokoro_tts._bus_compat import InProcBus, topics

_MODULE_DIR = pathlib.Path(__file__).resolve().parent.parent


def test_module_yaml_validates() -> None:
    doc = yaml.safe_load((_MODULE_DIR / "module.yaml").read_text())
    assert doc["module"] == "kokoro_tts"
    assert doc["slot"] == "tts"
    # 2.0.0: the topic rename is a breaking contract change, and
    # module.yaml's own rule calls for a MAJOR bump on one. Anything
    # pinning 1.x targets the flat namespace and will not find these
    # topics.
    assert doc["version"] == "2.0.0"
    # /act/speaker/* joined the surface when this module stopped
    # opening the output device: it publishes audio for the audio_io
    # driver to play, and listens for the driver's drain signal because
    # a publisher cannot tell "finished sending" from "finished
    # playing" on its own.
    assert doc["consumes"] == ["/act/speech/say", "/act/speech/stop",
                               "/act/speaker/state"]
    assert doc["produces"] == ["/act/speech/spoken", "/act/speech/chunk",
                               "/act/speaker/pcm", "/act/speaker/stop"]
    assert doc["tools"] == ["text_to_speech"]
    assert doc["factory"] == "jaeger_kokoro_tts:make_tts_node"
    assert doc["config"] == "kokoro_tts"


def test_factory_builds_a_live_node_on_an_inproc_bus() -> None:
    """``make_tts_node`` (the ``module.yaml``'s ``factory:`` entrypoint)
    constructs a real ``TTSNode`` wired to a real (but not yet
    warmed/loaded) ``KokoroTTS`` — no model load, no audio device, no
    network. Doesn't call ``.speak()`` (that would need hardware)."""
    bus = InProcBus()
    node = make_tts_node(bus, {
        "voice": "bm_george",
        "lang": "b",
        "warm": False,
        "queue_maxsize": 7,
        "max_text_chars": 321,
    })
    try:
        assert isinstance(node, TTSNode)
        assert node.bus is bus
        # KokoroTTS is lazy — constructing it must not have touched the
        # kokoro library or opened an audio device.
        assert node.synthesizer is not None
        assert getattr(node.synthesizer, "_pipeline", "unset") is None
        assert node.synthesizer.bus is bus
        assert node.synthesizer._PlayerCls.__name__ == "BusPlayer"
        assert node.synthesizer.voice == "bm_george"
        assert node.synthesizer.lang == "b"
        assert node.health()["queue_capacity"] == 7
        assert node._max_text_chars == 321
    finally:
        node.synthesizer.shutdown()


def test_speak_round_trip_with_a_fake_synth() -> None:
    """The node's bus contract, independent of ``make_tts_node``'s real
    engine: publish a SpeechCommand, get a SpokenAck back."""

    class _FakeSynth:
        def __init__(self):
            self.calls = []

        def speak(self, text: str, **kwargs) -> dict:
            self.calls.append((text, kwargs))
            return {"spoken": True, "elapsed_s": 0.01}

        def shutdown(self) -> None:
            pass

    bus = InProcBus()
    synth = _FakeSynth()
    node = TTSNode(bus=bus, synthesizer=synth,
                   warm_on_start=False,
                   install_signal_handlers=False)
    receipts = []
    chunks = []
    bus.subscribe(topics.ACT_SPEECH_SPOKEN, receipts.append)
    bus.subscribe(topics.ACT_SPEECH_CHUNK, chunks.append)
    node.setup()
    try:
        command = topics.SpeechCommand(text="module contract smoke", voice="bm_george", rate=1.2, correlation_id="smoke")
        bus.publish(command)
        node.tick()
        ack, = receipts
        assert ack.ok is True
        assert ack.correlation_id == command.correlation_id
        assert synth.calls[0][1]["voice"] == "bm_george"
        assert synth.calls[0][1]["rate"] == 1.2
        assert synth.calls[0][1]["correlation_id"] == ack.correlation_id
        health = node.health()
        assert health["requests"] == 1
        assert health["completed"] == 1
        assert chunks[-1].is_final and chunks[-1].amplitude == 0.0
    finally:
        node.teardown()


def test_invalid_requests_fail_immediately_without_loading_kokoro() -> None:
    class _NeverCalled:
        def speak(self, text: str) -> dict:
            raise AssertionError("invalid request reached the synthesizer")

        def shutdown(self) -> None:
            pass

    bus = InProcBus()
    node = TTSNode(
        bus=bus,
        synthesizer=_NeverCalled(),
        max_text_chars=5,
        warm_on_start=False,
    )
    receipts = []
    bus.subscribe(topics.ACT_SPEECH_SPOKEN, receipts.append)
    node.setup()
    try:
        for request in (
            topics.SpeechCommand(text="   "),
            topics.SpeechCommand(text="too long"),
            topics.SpeechCommand(text="hello", rate=4.0),
        ):
            bus.publish(request)
        assert len(receipts) == 3
        assert all(not ack.ok for ack in receipts)
        assert node.health()["rejected"] == 3
    finally:
        node.teardown()


if __name__ == "__main__":
    test_module_yaml_validates()
    test_factory_builds_a_live_node_on_an_inproc_bus()
    test_speak_round_trip_with_a_fake_synth()
    print("kokoro_tts module contract smoke: OK")
