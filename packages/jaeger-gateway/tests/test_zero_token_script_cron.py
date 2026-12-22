from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models import ReplayModel


def test_script_cron_rejects_destructive_argv(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        main_sid = rt.store.main_chat_session()["session_id"]
        with pytest.raises(ValueError, match="destructive"):
            rt.store.propose_scheduled_job(
                main_sid,
                prompt="bad",
                due_at=time.time() - 1,
                script={"argv": ["rm", "-rf", "/tmp/x"], "wake_on": "always"},
            )
    finally:
        rt.close()


def test_zero_token_script_cron_silent_and_changed_wake(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "SHOULD NOT BE CALLED"}])
    try:
        main_sid = rt.store.main_chat_session()["session_id"]
        before_msgs = len(rt.store.list_messages(main_sid))

        # 1) wake_on="nonzero" on a passing command -> 0 LLM calls, silent (no chat spam)
        prop_ok = rt.store.propose_scheduled_job(
            main_sid,
            prompt="Health check",
            due_at=time.time() - 1,
            script={"argv": [sys.executable, "-c", "print('healthy')"], "wake_on": "nonzero"},
        )
        res_ok = rt.store.resolve_approval(prop_ok["approval_id"], decision="approve", allow_schedule_approval=True)
        job_ok = res_ok["job_id"]
        rt._dispatch_due_scheduled_job()
        deadline = time.monotonic() + 5.0
        settled_ok = None
        while time.monotonic() < deadline:
            row = rt.store.get_scheduled_job(job_ok)
            if row and row["status"] == "done":
                settled_ok = row
                break
            time.sleep(0.05)
        assert settled_ok is not None
        res_payload = json.loads(settled_ok["result_json"])
        assert res_payload["tokens_used"] == 0
        assert res_payload["silent"] is True
        assert len(rt.model.calls) == 0
        assert len(rt.store.list_messages(main_sid)) == before_msgs

        # 2) wake_on="always" -> 0 LLM calls, posts stdout verbatim to Main Chat
        prop_emit = rt.store.propose_scheduled_job(
            main_sid,
            prompt="NAS status probe",
            due_at=time.time() - 1,
            script={"argv": [sys.executable, "-c", "print('NAS_WRITE_OK')"], "wake_on": "always"},
        )
        res_emit = rt.store.resolve_approval(prop_emit["approval_id"], decision="approve", allow_schedule_approval=True)
        job_emit = res_emit["job_id"]
        rt._dispatch_due_scheduled_job()
        deadline = time.monotonic() + 5.0
        settled_emit = None
        while time.monotonic() < deadline:
            row = rt.store.get_scheduled_job(job_emit)
            if row and row["status"] == "done":
                settled_emit = row
                break
            time.sleep(0.05)
        assert settled_emit is not None
        assert len(rt.model.calls) == 0
        msgs = rt.store.list_messages(main_sid)
        assert len(msgs) == before_msgs + 1
        assert "NAS_WRITE_OK" in msgs[-1]["content"]

        # 3) wake_on="nonzero" on a failing command (exit 2) -> settles as status="failed", ok=False, verdict="failed"
        prop_fail = rt.store.propose_scheduled_job(
            main_sid,
            prompt="Broken watchdog probe",
            due_at=time.time() - 1,
            script={"argv": [sys.executable, "-c", "import sys; print('missing file'); sys.exit(2)"], "wake_on": "nonzero"},
        )
        res_fail = rt.store.resolve_approval(prop_fail["approval_id"], decision="approve", allow_schedule_approval=True)
        job_fail = res_fail["job_id"]
        rt._dispatch_due_scheduled_job()
        deadline = time.monotonic() + 5.0
        settled_fail = None
        while time.monotonic() < deadline:
            row = rt.store.get_scheduled_job(job_fail)
            if row and row["status"] in ("done", "failed"):
                settled_fail = row
                break
            time.sleep(0.05)
        assert settled_fail is not None
        assert settled_fail["status"] == "failed"
        fail_payload = json.loads(settled_fail["result_json"])
        assert fail_payload["ok"] is False
        assert fail_payload["verdict"] == "failed"
        assert fail_payload["script_exit"] == 2
        assert "exited with code 2" in fail_payload["error"]
    finally:
        rt.close()
