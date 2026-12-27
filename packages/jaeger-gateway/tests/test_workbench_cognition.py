"""The desktop's scoped loop may react to waking, without starting other workers."""

import time
from unittest.mock import Mock
from uuid import uuid4

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime


def _wait(test):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        if test():
            return
        time.sleep(0.02)
    assert test()


@pytest.mark.parametrize(
    "disabled", [None, "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "JAEGER_DISABLE_AUTONOMY"]
)
def test_workbench_admits_only_companion_ticks(tmp_path, monkeypatch, disabled):
    monkeypatch.setenv("JAEGER_WORKBENCH_ONLY", "1")
    for flag in ("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "JAEGER_DISABLE_AUTONOMY"):
        monkeypatch.delenv(flag, raising=False)
    if disabled:
        monkeypatch.setenv(disabled, "1")
    monkeypatch.setenv("JAEGER_DISABLE_EMBODIMENT", "1")
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state", workspace=tmp_path / "project"
    )
    other = Mock()
    rt.cognition.register_proactive_handler("unrelated", other)
    dispatch = Mock()
    monkeypatch.setattr(rt.board_dispatcher, "start", dispatch)
    try:
        # Bootstrap samples real host pressure; high swap can pause this test's
        # governor even on a fresh state directory. Verify that guard first.
        pressure = rt.sysmon.snapshot_payload()["current"]["pressure_level"]
        if pressure in ("high", "critical"):
            assert rt.governor.can_run_idle_life() == (False, "idle_life_disabled")
            rt.governor.set_idle_life_enabled(True)
        assert rt.governor.can_run_idle_life() == (True, "idle_ready")
        rt.subsystem_supervisor.start_all_nonblocking()
        rt.subsystem_supervisor.wait_settled(timeout_s=2)
        status = rt.subsystem_supervisor.detailed_status()
        assert status["integrations"]["state"] == "disabled"
        assert status["embodiment"]["state"] == "disabled"
        assert rt.cognition.running is (disabled is None)
        dispatch.assert_not_called()
        repo = rt.store.awake
        assert repo.snapshot()["recent_checks"] == []
        cmd = {"operation_id": str(uuid4()), "action": "wake", "revision": 0}
        receipt = repo.apply(cmd)
        assert repo.apply(cmd) == receipt
        if disabled:
            assert repo.snapshot()["recent_checks"] == []
            return
        _wait(
            lambda: any(
                c["decision"] == "nothing_to_review"
                for c in repo.snapshot()["recent_checks"]
            )
        )
        assert repo.snapshot()["settings"]["intelligence"] == "power_saving"
        repo.apply({"operation_id": str(uuid4()), "action": "sleep", "revision": 1})
        rt.cognition.signal_wake()
        time.sleep(0.1)
        assert len(repo.snapshot()["recent_checks"]) == 1
        assert repo.snapshot()["first_wake"] == receipt["first_wake"]
        assert repo.journal() == []
        other.assert_not_called()
    finally:
        rt.close()
