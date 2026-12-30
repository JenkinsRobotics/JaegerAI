import sys
from unittest.mock import MagicMock, Mock

import pytest

from jaeger_droid import avaudio_duplex as mod


class Drained(Exception):
    pass


def schedule(a):
    a.play_pcm16(bytes(128))
    with pytest.raises(Drained):
        a._playback_loop()
    return a._player.scheduleBuffer_completionCallbackType_completionHandler_.call_args.args[-1]


@pytest.fixture
def restarted(monkeypatch):
    av = MagicMock()
    monkeypatch.setitem(sys.modules, 'AVFoundation', av)
    monkeypatch.setattr(mod, '_default_coreaudio_device', lambda direction: 1)
    monkeypatch.setattr(mod, 'avaudio_available', lambda: True)
    engines = [MagicMock() for _ in range(4)]
    for e in engines:
        e.startAndReturnError_.return_value = True, None
        e.outputNode().AUAudioUnit().deviceID.return_value = 2
        fmt = e.inputNode().inputFormatForBus_.return_value
        fmt.sampleRate.return_value = 16000
        fmt.channelCount.return_value = 1
    av.AVAudioEngine.alloc().init.side_effect = engines
    av.AVAudioPlayerNode.alloc().init.side_effect = [Mock(), Mock()]
    av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_.side_effect = [Mock(), Mock()]
    a = mod.NativeFullDuplexAudio(output_device_id=2)
    a._play_worker = Mock()
    a._watchdog_thread = Mock()
    original = a._play_q.get
    get = a._play_q.get_nowait

    def take(timeout):
        if a._play_q.empty():
            raise Drained
        return get()

    monkeypatch.setattr(a._play_q, 'get', lambda block=True, timeout=None: take(timeout) if block else original(False))
    assert a.start()['split_audio_routing']
    old = a._engine, a._play_engine, a._player, a._play_fmt
    done = schedule(a)
    assert done in a._pending_cbs
    assert a._restart_audio_engines(), a.last_error
    new = a._engine, a._play_engine, a._player, a._play_fmt
    assert a.running and a.watchdog_restarts == 1 and not a._pending_cbs
    assert old[:2] + new[:2] == tuple(engines)
    assert all(x is not y for x, y in zip(old, new))
    old[0].inputNode().removeTapOnBus_.assert_called_once_with(0)
    for x, y in zip(old[:3], new[:3]):
        x.stop.assert_called_once_with()
        y.stop.assert_not_called()
    return a, old, new, done


def tap(engine):
    return engine.inputNode().installTapOnBus_bufferSize_format_block_.call_args.args[-1]


def test_restart(restarted):
    a, old, new, _ = restarted
    tap(new[0])(Mock(frameLength=lambda: 0), None)
    assert a._input_callbacks == 1
    a.stop()
    for device in old[:3] + new[:3]:
        device.stop.assert_called_once_with()


def test_old_tap(restarted):
    a, old, _, _ = restarted
    before = a._input_callbacks, a._last_input_cb_at
    tap(old[0])(Mock(frameLength=lambda: 0), None)
    assert (a._input_callbacks, a._last_input_cb_at) == before


def test_old_done(restarted):
    a, _, _, done = restarted
    fresh = schedule(a)
    assert fresh in a._pending_cbs and fresh is not done
    before = a._queued_buffers, a._playing
    done(None)
    assert (a._queued_buffers, a._playing) == before


def test_clean_queue(restarted):
    a, *_ = restarted
    assert (a._queued_buffers, a._playing) == (0, False)


def test_multiple_pending_callbacks(restarted):
    a, _, _, _ = restarted
    a.play_pcm16(bytes(128))
    last = schedule(a)
    first, second = a._pending_cbs
    assert second is last
    first(None)
    assert a._pending_cbs == [second]
    assert a._queued_buffers == 1 and a._playing
    second(None)
    assert not a._pending_cbs and not a._playing and not a._queued_buffers


@pytest.mark.parametrize('seed', range(10))
def test_shuffled_completion_after_restart(restarted, seed):
    import random

    a, _, _, stale = restarted
    for _ in range(31):
        a.play_pcm16(bytes(128))
    schedule(a)
    pending = list(a._pending_cbs)
    assert len(set(pending)) == 32
    order = pending.copy()
    random.Random(seed).shuffle(order)
    for callback in order:
        stale(None)
        callback(None)
        pending.remove(callback)
        assert a._pending_cbs == pending
        assert a._queued_buffers == len(pending)
        assert a._playing == bool(pending)
    a.stop()


def test_restart_during_failed_schedule(restarted):
    a, _, new, _ = restarted
    av = sys.modules['AVFoundation']
    engines = [MagicMock() for _ in range(2)]
    for e in engines:
        e.startAndReturnError_.return_value = True, None
        e.outputNode().AUAudioUnit().deviceID.return_value = 2
        fmt = e.inputNode().inputFormatForBus_.return_value
        fmt.sampleRate.return_value = 16000
        fmt.channelCount.return_value = 1
    av.AVAudioEngine.alloc().init.side_effect = engines
    av.AVAudioPlayerNode.alloc().init.side_effect = [Mock()]
    av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_.side_effect = [Mock()]
    fresh = []

    def fail_after_restart(*args):
        assert a._restart_audio_engines(), a.last_error
        fresh.append(schedule(a))
        raise RuntimeError('old player stopped')

    new[2].scheduleBuffer_completionCallbackType_completionHandler_.side_effect = fail_after_restart
    a.play_pcm16(bytes(128))
    with pytest.raises(Drained):
        a._playback_loop()
    assert len(fresh) == 1 and a._pending_cbs == fresh, a.last_error
    assert a._queued_buffers == 1 and a._playing
    fresh[0](None)
    assert not a._queued_buffers and not a._playing
    a.stop()


def test_teardown_during_callback_creation(restarted, monkeypatch):
    a, _, new, _ = restarted
    create = a._playback_completion

    def interrupted(epoch, buf):
        callback = create(epoch, buf)
        a._teardown_engines_only()
        return callback

    monkeypatch.setattr(a, '_playback_completion', interrupted)
    a.play_pcm16(bytes(128))
    with pytest.raises(Drained):
        a._playback_loop()
    new[2].stop.assert_called_once_with()
    assert not a._pending_cbs and not a._queued_buffers and not a._playing
    new[2].scheduleBuffer_completionCallbackType_completionHandler_.assert_not_called()
