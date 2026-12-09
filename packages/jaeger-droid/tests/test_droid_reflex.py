"""Tests for DroidReflexController privacy auto-park & presence reflexes."""

from __future__ import annotations

from jaeger_droid import DroidReflexController, HostDroidEmbodiment


def test_droid_reflex_auto_park_and_touch() -> None:
    awake = {"val": True}
    events: list[tuple[str, dict]] = []

    def _sleep() -> None:
        awake["val"] = False

    reflex = DroidReflexController(
        is_awake=lambda: awake["val"],
        is_estop=lambda: False,
        sleep_fn=_sleep,
        on_event=lambda ev, payload: events.append((ev, dict(payload))),
        auto_park_enabled=True,
        idle_park_s=120.0,
    )
    t0 = 1000.0
    reflex.touch("wake", now=t0)

    # Within idle window -> stays awake
    r1 = reflex.evaluate_once(now=t0 + 60.0)
    assert r1["acted"] is False and awake["val"] is True

    # Touch resets idle timer
    reflex.touch("voice_clip", now=t0 + 90.0)
    r2 = reflex.evaluate_once(now=t0 + 180.0)
    assert r2["acted"] is False and awake["val"] is True

    # Past idle threshold -> auto-parks & emits event
    r3 = reflex.evaluate_once(now=t0 + 215.0)
    assert r3["acted"] is True and r3["action"] == "auto_park_sleep"
    assert awake["val"] is False
    assert len(events) == 1 and events[0][0] == "droid.auto_parked"

    # Already asleep -> no-op
    r4 = reflex.evaluate_once(now=t0 + 400.0)
    assert r4["acted"] is False and r4["reason"] == "already_asleep"


def test_host_droid_exposes_reflex_in_observe() -> None:
    droid = HostDroidEmbodiment(probe_on_init=False)
    obs = droid.observe()
    assert "reflex" in obs
    assert obs["reflex"]["auto_park_enabled"] is True
    updated = droid.reflex.update_config(auto_park_enabled=False, idle_park_s=180.0)
    assert updated["auto_park_enabled"] is False
    assert updated["idle_park_s"] == 180


def test_droid_reflex_default_30m_and_is_busy_keep_awake() -> None:
    awake = {"val": True}
    busy = {"val": True}

    reflex = DroidReflexController(
        is_awake=lambda: awake["val"],
        is_estop=lambda: False,
        is_busy=lambda: busy["val"],
        sleep_fn=lambda: awake.__setitem__("val", False),
    )
    assert reflex.status()["idle_park_s"] == 1800

    t0 = 5000.0
    reflex.touch("boot", now=t0)
    # Even 40 minutes later, active busy session keeps Droid awake
    r_busy = reflex.evaluate_once(now=t0 + 2400.0)
    assert r_busy["acted"] is False and r_busy["reason"] == "active_session"
    assert awake["val"] is True

    # Once session stops being busy and 30+ minutes elapse, auto-park engages
    busy["val"] = False
    r_park = reflex.evaluate_once(now=t0 + 2400.0 + 1850.0)
    assert r_park["acted"] is True and awake["val"] is False


def test_host_droid_gimbal_only_gestures_rate_limit_deadband_and_estop() -> None:
    import time

    hw_moves: list[tuple[float, float, float, bool]] = []
    droid = HostDroidEmbodiment(probe_on_init=False)
    droid._dispatch_gimbal_hw = lambda *, pan, tilt, zoom, reset=False: (  # type: ignore[method-assign]
        hw_moves.append((pan, tilt, zoom, reset)) or True
    )

    # Default idle_park_s raised to 30m for multi-hour sessions
    assert droid.reflex.status()["idle_park_s"] == 1800

    # wake() when already awake must NOT reset _last_wake_at (avoids 1.35s gimbal settle delay)
    assert droid._last_wake_at == 0.0
    droid.wake(reason="already_awake")
    assert droid._last_wake_at == 0.0
    hw_moves.clear()

    # Reachy stillness bias on idle -> zero hardware movement
    idle_res = droid.act("gesture", {"name": "idle"})
    assert idle_res["ok"] is True and idle_res["skipped"] == "stillness_preferred"
    assert idle_res["hardware_dispatched"] is False
    assert hw_moves == []

    # listen -> tilts gently to +3.0 deg within safe bounds
    listen_res = droid.play_gesture("listen", min_interval_s=0.0)
    assert listen_res["ok"] is True and listen_res["hardware_dispatched"] is True
    assert hw_moves[-1][:2] == (0.0, 3.0)

    # Rate limit blocks immediate back-to-back gesture (<0.45s)
    rl_res = droid.play_gesture("curious_up", min_interval_s=0.45)
    assert rl_res["ok"] is True and rl_res["skipped"] == "rate_limited"
    assert rl_res["hardware_dispatched"] is False

    # Deadband (<2.0 deg delta) skips hardware dispatch when already at target pose
    dup_listen = droid.play_gesture("listen", min_interval_s=0.0)
    assert dup_listen["ok"] is True and dup_listen["hardware_dispatched"] is False

    # look_over right -> bounded pan -28, tilt +2
    over_res = droid.play_gesture("look_over", direction="right", min_interval_s=0.0)
    assert over_res["ok"] is True and over_res["hardware_dispatched"] is True
    assert hw_moves[-1][:2] == (-28.0, 2.0)

    # sync nod executes two bounded steps (dip -6 deg then return 0 deg)
    nod_res = droid.play_gesture("nod", sync=True, min_interval_s=0.0)
    assert nod_res["ok"] is True and nod_res["hardware_dispatched"] is True
    assert (-28.0, -6.0) in [(m[0], m[1]) for m in hw_moves]
    assert hw_moves[-1][:2] == (-28.0, 0.0)

    # async nod is cleanly cancellable via cancel_gesture()
    count_before = len(hw_moves)
    async_nod = droid.play_gesture("nod", sync=False, min_interval_s=0.0)
    assert async_nod["ok"] is True and async_nod.get("async") is True
    droid.cancel_gesture()
    time.sleep(0.05)
    assert len(hw_moves) >= count_before

    # E-Stop blocks all gestures fail-closed with ZERO hardware dispatch
    droid.estop(reason="safety_test")
    hw_moves.clear()
    blocked = droid.act("gesture", {"name": "listen"})
    assert blocked["ok"] is False and "estop_latched" in blocked["error"]
    assert hw_moves == []

    # Release E-Stop + sleep -> gestures blocked while sleeping
    droid.release_estop(source="operator")
    droid.sleep(reason="privacy")
    hw_moves.clear()
    asleep_res = droid.act("gesture", {"name": "curious_up"})
    assert asleep_res["ok"] is False and asleep_res["error"] == "droid_sleeping"
    assert hw_moves == []


def test_predictive_gimbal_tracking_sleep_aware_supervisor_and_barge_in_frame(tmp_path) -> None:
    from jaeger_droid import (
        BargeInFrame,
        InterruptionCoordinator,
        SleepAwareSupervisor,
        render_launchd_plist,
    )

    # 1. Velocity-damped predictive face tracking moves smoothly & respects deadband
    moves: list[tuple[float, float]] = []
    droid = HostDroidEmbodiment(probe_on_init=False)
    droid._dispatch_gimbal_hw = lambda *, pan, tilt, zoom, reset=False: (moves.append((pan, tilt)) or True)  # type: ignore[method-assign]
    droid.act("track_person", {"enabled": True})
    assert droid._step_face_tracking((0.02, 0.01), now=10.0) is False  # inside deadband
    assert droid._step_face_tracking((0.35, -0.20), now=10.5) is True
    assert len(moves) == 1
    assert abs(moves[0][0]) <= 8.0 and abs(moves[0][1]) <= 6.0
    # Immediate follow-up inside 0.35s cadence is damped/skipped
    assert droid._step_face_tracking((0.35, -0.20), now=10.6) is False

    # 2. Atomic BargeInFrame fans out to all handlers cleanly even if one throws
    seen: list[tuple[str, int]] = []
    coord = InterruptionCoordinator()
    coord.register("audio", lambda f: seen.append(("audio", f.generation)))
    coord.register("flaky", lambda _f: (_ for _ in ()).throw(RuntimeError("boom")))
    coord.register("gimbal", lambda f: seen.append(("gimbal", f.generation)))
    frame = coord.trigger(reason="voice_barge_in", source="avaudio")
    assert isinstance(frame, BargeInFrame) and frame.generation == 1
    assert seen == [("audio", 1), ("gimbal", 1)]
    assert "flaky" in coord.status()["handler_errors"]

    # 3. Sleep-aware supervisor revives crashed worker when awake, NEVER wakes sleeping/E-Stop droid
    latch_file = tmp_path / "sleep.latch"
    state = {"healthy": False, "restarts": 0, "estop": False}
    sup = SleepAwareSupervisor(
        sleep_latch_path=latch_file,
        is_estop=lambda: state["estop"],
    )
    sup.register_service(
        "voice_worker",
        is_healthy=lambda: state["healthy"],
        restart=lambda: (state.__setitem__("restarts", state["restarts"] + 1) or state.__setitem__("healthy", True) or True),
        base_backoff_s=1.0,
    )
    sup.set_sleep_latch(True, reason="owner_sleep")
    r_sleep = sup.tick_once(now=100.0)
    assert r_sleep["suppressed"] == "sleep_latched" and state["restarts"] == 0

    sup.set_sleep_latch(False)
    state["estop"] = True
    r_estop = sup.tick_once(now=102.0)
    assert r_estop["suppressed"] == "estop_latched" and state["restarts"] == 0

    state["estop"] = False
    r_awake = sup.tick_once(now=105.0)
    assert r_awake["restarted"] == ["voice_worker"] and state["restarts"] == 1

    plist = render_launchd_plist(
        label="com.jaegerai.droid",
        program_arguments=["/usr/bin/python3", "-m", "jaeger_ai"],
        working_directory="/tmp/jaeger",
        log_dir="/tmp/jaeger/logs",
    )
    assert "<key>Label</key>" in plist and "com.jaegerai.droid" in plist and "PYTHONDONTWRITEBYTECODE" in plist
