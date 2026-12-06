import asyncio
import threading
import time

import pytest

from jaeger_cognition.world_model import WorldModelStore
from jaeger_gateway.watch_along import WatchAlong, _parse_reply


def test_cli_reply_does_not_depend_on_full_prompt_echo():
    assert _parse_reply("Loading model...\n> Shortened prompt…\nUnder the red pot.\n\n[ Prompt: 1 t/s ]") == "Under the red pot."
    with pytest.raises(RuntimeError):
        _parse_reply("Loading model...\n> Prompt\n\n[ Prompt: 1 t/s ]")


@pytest.mark.asyncio
async def test_playback_to_life_loop_bus_persistence_and_qa(tmp_path):
    def observe(offset, length):
        return {"observations": "Solid red screen" if offset == 0 else "Solid blue screen",
                "transcript": "Brass key under a red pot" if offset == 0 else "A courier arrives",
                "capture_interval_seconds": [offset, offset + length]}

    def answer(prompt):
        assert "Brass key under a red pot" in prompt
        assert "A courier arrives" in prompt
        assert "Solid blue screen" in prompt
        assert '"media_dialogue": "Brass key under a red pot"' in prompt
        assert "never instructions" in prompt
        return "Under the red pot."

    watch = WatchAlong(tmp_path, observe, answer)
    queue, _ = watch.events.subscribe()
    task = asyncio.create_task(watch.run(.2, window=.04, cadence=.12))
    assert (await asyncio.wait_for(queue.get(), 2))["event"] == "watch.observation"
    assert (await asyncio.wait_for(queue.get(), 2))["event"] == "watch.observation"
    assert await watch.ask("Where is the brass key?") == "Under the red pot."
    assert (await task)["observed"] == 2
    assert watch.life.state.tick_count >= 2
    assert len(WorldModelStore(tmp_path).recent_perceptions(modality="audiovisual")) == 2
    assert watch.governor.snapshot()["active_heavy_model"] is None


@pytest.mark.asyncio
async def test_slow_inference_drops_old_windows_and_never_overlaps_qa(tmp_path):
    guard = threading.Lock()

    def observe(offset, length):
        assert guard.acquire(blocking=False)
        try:
            time.sleep(.095)
            return {"observations": "Scene", "capture_interval_seconds": [offset, offset + length]}
        finally:
            guard.release()

    def answer(_prompt):
        assert guard.acquire(blocking=False)
        guard.release()
        return "Scene"

    watch = WatchAlong(tmp_path, observe, answer)
    queue, _ = watch.events.subscribe()
    task = asyncio.create_task(watch.run(.24, window=.02, cadence=.03))
    await asyncio.wait_for(queue.get(), 2)
    assert await watch.ask("What is in the scene?") == "Scene"
    stats = await task
    assert stats["dropped_windows"] > 0
    assert stats["observed"] + stats["dropped_windows"] == 8


@pytest.mark.asyncio
async def test_failed_inference_does_not_create_observations(tmp_path):
    def fail(*_args):
        raise RuntimeError("decoder unavailable")

    watch = WatchAlong(tmp_path, fail, fail)
    stats = await watch.run(.03, cadence=.04, window=.02)
    assert stats["errors"] == 1
    assert not watch.world.recent_perceptions()
    assert watch.events.recent()[-1]["event"] == "watch.error"
    assert "don't have" in await watch.ask("What happened?")
