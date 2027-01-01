"""Gateway tests for scheduler_service Apple Mail polling + routine dispatch and approval-gated mail tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.scheduler_service import poll_apple_mail_once
from jaeger_macos import AppleMailPoller

FS = "\x1f"
RS = "\x1e"


def test_scheduler_poll_apple_mail_dispatches_email_routines_and_emits_proposals(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    bus_events: list[tuple[str, dict[str, Any]]] = []
    orig_publish = rt.global_bus.publish

    def spy_publish(topic: str, payload: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        bus_events.append((topic, payload))
        return orig_publish(topic, payload, *args, **kwargs)

    rt.global_bus.publish = spy_publish  # type: ignore[method-assign]

    def fake_runner(script: str, **kwargs: Any) -> dict[str, Any]:
        row = FS.join([
            "501",
            "Action required: approve design doc",
            "lead@company.com",
            "Sat Dec 19 2026",
            "false",
            "false",
            "Please review and confirm by Monday.",
        ])
        return {"ok": True, "output": row}

    poller = AppleMailPoller(tmp_path / "state" / "apple_mail_poller.sqlite3", runner=fake_runner)
    try:
        res1 = poll_apple_mail_once(rt, account="iCloud", mailbox="INBOX", poller=poller, dry_run=True)
        assert res1["ok"] is True
        assert res1["new_count"] == 1
        assert len(res1["proposals"]) == 1
        assert res1["proposals"][0]["category"] == "action_needed"
        assert res1["proposals"][0]["requires_approval"] is True
        assert len(res1["routine_dispatches"]) == 1
        assert any(topic == "mail.triage.proposed" for topic, _ in bus_events)

        # Second poll is deduplicated
        res2 = poll_apple_mail_once(rt, account="iCloud", mailbox="INBOX", poller=poller, dry_run=True)
        assert res2["new_count"] == 0
        assert res2["routine_dispatches"] == []
    finally:
        rt.close()


def test_apple_mail_tools_registered_with_expected_read_only_and_approval_gates(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        read_spec = rt.tools.get_spec("read_mail")
        triage_spec = rt.tools.get_spec("plan_mail_triage")
        move_spec = rt.tools.get_spec("move_mail")
        mark_spec = rt.tools.get_spec("mark_mail")

        assert read_spec is not None and read_spec.read_only is True
        assert triage_spec is not None and triage_spec.read_only is True
        assert move_spec is not None and move_spec.read_only is False
        assert mark_spec is not None and mark_spec.read_only is False

        import json
        # Calling move_mail without approved=True is refused cleanly without touching Mail.app
        res_move = move_spec.handler({"message_id": "999", "destination_mailbox": "Archive", "approved": False})
        move_data = json.loads(res_move.output) if hasattr(res_move, "output") else res_move
        assert move_data["ok"] is False
        assert move_data["requires_approval"] is True

        res_mark = mark_spec.handler({"message_id": "999", "read": True, "approved": False})
        mark_data = json.loads(res_mark.output) if hasattr(res_mark, "output") else res_mark
        assert mark_data["ok"] is False
        assert mark_data["requires_approval"] is True
    finally:
        rt.close()
