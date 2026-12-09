"""Unit tests for packages/jaeger-choreography (timelines, BPM beats, nested clips, Rehearsal)."""

from __future__ import annotations

import threading

from jaeger_choreography import (
    V1_GIMBAL_LIMITS,
    TimelineClip,
    TimelineKeyframe,
    TimelineLibrary,
    TimelinePlayer,
    rehearse_clip,
)


def test_rehearsal_catches_out_of_bounds_slew_and_cycles() -> None:
    lib = TimelineLibrary(load_builtins=True)

    # Built-in v1 gimbal clips all pass Rehearsal cleanly
    for name in lib.names():
        clip = lib.get(name)
        assert clip is not None
        rep = rehearse_clip(clip, V1_GIMBAL_LIMITS, library=lib)
        assert rep.ok is True, f"{name}: {rep.issues}"

    # Out-of-bounds pan target fails Rehearsal before hardware moves
    bad = TimelineClip(
        name="unsafe_pan",
        keyframes=(TimelineKeyframe(t_s=0.0, targets={"pan_deg": 120.0}),),
    )
    rep_bad = rehearse_clip(bad, V1_GIMBAL_LIMITS, library=lib)
    assert rep_bad.ok is False
    assert any(i.code == "axis_out_of_bounds" for i in rep_bad.errors)

    # Cyclic nested clips are caught deterministically
    c1 = TimelineClip(name="loop_a", keyframes=(TimelineKeyframe(t_s=0.0, nested_clip="loop_b"),))
    c2 = TimelineClip(name="loop_b", keyframes=(TimelineKeyframe(t_s=0.5, nested_clip="loop_a"),))
    lib.register(c1)
    lib.register(c2)
    rep_cyc = rehearse_clip(c1, V1_GIMBAL_LIMITS, library=lib)
    assert rep_cyc.ok is False
    assert rep_cyc.errors[0].code == "cyclic_nested_clip"


def test_bpm_nested_clip_interpolation_barge_in_and_estop() -> None:
    lib = TimelineLibrary(load_builtins=True)
    # 120 BPM => 0.5 s per beat; combines nested "nod" + final center at beat 2 (1.0 s)
    combo = TimelineClip(
        name="greet_combo",
        bpm=120.0,
        keyframes=(
            TimelineKeyframe(beat=0.0, nested_clip="nod"),
            TimelineKeyframe(beat=2.0, targets={"pan_deg": 10.0, "tilt_deg": 4.0}, cue="chime"),
        ),
    )
    # Round-trip JSON serialization
    restored = TimelineClip.from_dict(combo.to_dict())
    player = TimelinePlayer(library=lib, limits=V1_GIMBAL_LIMITS)

    mid = player.evaluate_at(restored, 0.175)
    assert -6.0 < mid["tilt_deg"] < 0.0

    sent: list[tuple[dict[str, float], str]] = []
    res = player.play(restored, lambda t, c: sent.append((dict(t), c)))
    assert res["ok"] is True and res["dispatched"] == 3
    assert sent[-1] == ({"pan_deg": 10.0, "tilt_deg": 4.0}, "chime")

    # E-Stop blocks all dispatches fail-closed
    sent.clear()
    blocked = player.play(restored, lambda t, c: sent.append((dict(t), c)), estop_check=lambda: True)
    assert blocked["ok"] is False and blocked["error"] == "estop_latched" and sent == []

    # Barge-in stop_event cancels playback cleanly
    stop = threading.Event()
    stop.set()
    cancelled = player.play(restored, lambda t, c: sent.append((dict(t), c)), stop_event=stop)
    assert cancelled["ok"] is True and cancelled["cancelled"] is True and sent == []
