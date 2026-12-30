from unittest.mock import Mock

import pytest
from jaeger_droid.avaudio_duplex import NativeFullDuplexAudio


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("failure", ["player", "output", "tap"])
def test_cleanup_continues_after_failure(restart, failure):
    audio = NativeFullDuplexAudio()
    audio._running = True
    audio.interrupt_playback = Mock()
    player = audio._player = Mock()
    output = audio._play_engine = Mock()
    capture = audio._engine = Mock()
    tap = capture.inputNode.return_value.removeTapOnBus_
    steps = {"player": player.stop, "output": output.stop, "tap": tap}
    steps[failure].side_effect = RuntimeError(failure)
    if restart:
        audio.start = Mock(side_effect=RuntimeError("restart failed"))
        assert not audio._restart_audio_engines()
        audio.start.assert_called_once()
    else:
        audio.stop()
    player.stop.assert_called_once()
    output.stop.assert_called_once()
    tap.assert_called_once_with(0)
    capture.stop.assert_called_once()
