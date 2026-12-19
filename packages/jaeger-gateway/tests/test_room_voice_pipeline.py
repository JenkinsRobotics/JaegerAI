import io
import wave

from jaeger_gateway import real_duplex_adapter as audio


def test_room_turn_uses_wav_verified_speech_and_actual_reply(monkeypatch):
    raw = b"\x01\x02" * 16000
    requests = []
    def transcribe(clip, **kwargs):
        with wave.open(io.BytesIO(clip)) as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
            assert wav.readframes(16000) == raw
        assert kwargs["require_speaker_gate"] is True
        return {"transcript": "Who is that?"}

    class Device:
        running = False
        is_playing = False
        def start(self):
            self.running = True
            return {"ok": True}
        def play_pcm16(self, data, *, sample_rate):
            requests.append((data, sample_rate))
        def status(self):
            return {"input_callbacks": 23}
        def interrupt_playback(self):
            self.is_playing = False

    monkeypatch.setenv("JAEGER_VOICE_ALWAYS_ON", "1")
    device = Device()
    adapter = audio.RealDuplexAdapter(native=device, tts_fn=lambda text, **kw: text.encode())
    service = audio.room_service(adapter, transcribe=transcribe,
                                 runner=lambda sid, text: "I can't tell.", estop=lambda: False)
    assert service.start()["ok"]
    adapter.utterance_handler(raw)
    assert requests == [(b"I can't tell.", 24000)]
    assert service.status()["duplex"]["playback_queued"] == 1
    assert service.status()["duplex"]["input_callbacks"] == 23
    service.set_muted(True)
    adapter.utterance_handler(raw)
    assert len(requests) == 1
