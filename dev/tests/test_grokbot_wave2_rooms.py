"""Wave 2 verification: Gateway Group Rooms, Context Channels, @mention multi-round turns & TEAM.md packs."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.grokbot_rooms_service import (
    export_team_pack_markdown,
    import_team_pack_markdown,
    post_room_message,
)


def test_gateway_rooms_multi_round_badges_and_team_pack(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        # Tools registered
        tools = {t["name"] for t in rt.tools.list_tools(limit=500)}
        for name in ("list_rooms", "post_room_message", "import_team_pack"):
            assert name in tools

        # Import 1-file TEAM.md pack installing custom bot + room + routine + live page
        pack_md = """---
name: Release Crew
description: Coordinated engineering & release team
lead: coder
bots:
  - id: qa_bot
    name: QA Bot
    specialty: Automated QA and regression verification
    approval_level: full_access
rooms:
  - name: Release Desk
    slug: release-desk
    kind: channel
    members: [coder, ops, qa_bot]
    lead: coder
    pinned: true
routines:
  - bot_id: ops
    name: Health Sweep
    trigger_type: interval
    interval_s: 3600
    instruction: Check gateway health and report anomalies.
pages:
  - title: Release Status Board
    slug: release-status-board
    bot_id: ops
    format: markdown
    pinned: true
    content: "# Release Status\\nAll systems nominal."
---

# Release Playbook

Always run full tests before tagging.
"""
        installed = import_team_pack_markdown(rt, pack_md)
        assert installed["ok"] is True
        assert "qa_bot" in installed["bots"]
        assert rt.bot_roster.get("qa_bot") is not None
        room = rt.rooms.get("release-desk")
        assert room is not None
        assert room.kind == "channel"
        assert "qa_bot" in room.members
        assert rt.live_pages.get("release-status-board") is not None
        assert len(rt.routines.list_routines(bot_id="ops")) == 1

        # Multi-round turn with deterministic fake bot invoker + global_bus unread badge update
        def fake_invoke(_rm, bot_id: str, _prompt: str, round_num: int) -> str:
            if bot_id == "coder" and round_num == 1:
                return "Build green. @qa_bot please verify."
            if bot_id == "qa_bot":
                return "Smoke tests passed!"
            return "(pass)"

        turn = post_room_message(
            rt,
            room.room_id,
            sender="owner",
            text="@coder check the release build",
            async_turn=False,
            sync_invoke=fake_invoke,
        )
        assert turn["ok"] is True
        assert [r["author"] for r in turn["replies"]] == ["coder", "qa_bot"]
        assert rt.global_bus.chat_badge(room.room_id)["dot"] == "white"

        # Mark read clears room unread dot
        rt.global_bus.mark_read(room.room_id)
        assert rt.global_bus.chat_badge(room.room_id)["dot"] == "none"

        # Export back to TEAM.md
        exported = export_team_pack_markdown(rt, name="Exported Crew")
        assert "name: Exported Crew" in exported
        assert "release-desk" in exported

        # Gateway app registers Wave 2 + Wave 3 routes
        app = rt.build_app(serve_ui=False)
        route_paths = {r.resource.canonical for r in app.router.routes() if r.resource is not None}
        for path in ("/v1/rooms", "/v1/team-packs/import", "/v1/team-packs/export", "/v1/acp/agents"):
            assert path in route_paths
    finally:
        rt.close()
