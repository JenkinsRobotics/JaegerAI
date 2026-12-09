"""Standalone unit tests for packages/jaeger-rooms."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_rooms import (
    MAX_REACTIONS_PER_MESSAGE,
    RoomError,
    RoomStore,
    RoomTurnRouter,
    extract_mentions,
    install_team_pack,
    parse_team_pack,
    render_team_pack,
)


def test_extract_mentions_handles_all_and_ignores_emails() -> None:
    members = ["coder", "ops", "researcher"]
    assert extract_mentions("Hey @coder and @ops check alice@coder.com", members) == ["coder", "ops"]
    assert extract_mentions("Status update @all please", members, exclude="ops") == ["coder", "researcher"]
    assert extract_mentions("No mentions here, email ops@example.com", members) == []


def test_room_store_quote_reply_and_reaction_limits(tmp_path: Path) -> None:
    store = RoomStore(tmp_path)
    room = store.upsert_room(name="Engineering War Room", members=["coder", "ops"], lead_bot_id="coder", pinned=True)
    assert room.slug == "engineering-war-room"
    assert room.lead_bot_id == "coder"

    m1 = store.append_message(room_id=room.room_id, author="owner", content="Let's ship v1.0.9 tonight!")
    m2 = store.append_message(
        room_id=room.room_id, author="coder", author_kind="bot", content="On it!", reply_to_id=m1.entry_id
    )
    assert m2.reply_to_id == m1.entry_id
    assert "owner: Let's ship v1.0.9" in m2.reply_to_preview

    # Reactions toggle & enforce 8 unique emoji cap
    emojis = ["🔥", "✅", "🚀", "👀", "❤️", "🎉", "💡", "⚡"]
    for em in emojis:
        store.toggle_reaction(room.room_id, m2.entry_id, emoji=em, actor="owner")
    with pytest.raises(RoomError) as err:
        store.toggle_reaction(room.room_id, m2.entry_id, emoji="🧠", actor="owner")
    assert err.value.code == "reaction_limit"
    # Toggling existing emoji removes it cleanly
    toggled = store.toggle_reaction(room.room_id, m2.entry_id, emoji="🔥", actor="owner")
    assert "🔥" not in toggled.reactions
    assert len(toggled.reactions) == MAX_REACTIONS_PER_MESSAGE - 1


def test_multi_round_room_router_and_turn_brakes(tmp_path: Path) -> None:
    store = RoomStore(tmp_path)
    room = store.upsert_room(
        name="Release Room",
        members=["coder", "ops", "researcher"],
        lead_bot_id="coder",
        max_rounds=2,
        max_replies=4,
    )
    router = RoomTurnRouter(store)

    def invoke(_room, bot_id: str, _prompt: str, round_num: int) -> str:
        if bot_id == "coder" and round_num == 1:
            return "Tests are green. @ops can you check deploy readiness? @researcher anything to add?"
        if bot_id == "researcher":
            return "(pass)"  # silent decline!
        if bot_id == "ops":
            return "Staging looks ready — tagging @coder for final signoff."
        return "Done"

    # Unmentioned message auto-routes to lead_bot_id (`coder`)
    res = router.run_turn(room.room_id, sender="owner", text="Are we ready to release?", invoke_bot=invoke)
    assert res["ok"] is True
    assert res["rounds_executed"] == 2
    assert res["group_turn_limited"] is True  # ops tagged @coder on round 2 == max_rounds -> brake tripped!
    authors = [r["author"] for r in res["replies"]]
    assert authors == ["coder", "ops"]  # researcher replied (pass) and stayed silent!


def test_team_pack_roundtrip_and_install(tmp_path: Path) -> None:
    md = """---
name: Launch Squad
description: Multi-bot launch team
lead: coder
bots:
  - id: coder
    name: Coder
    specialty: Code & tests
  - id: ops
    name: Ops
    specialty: Releases & monitoring
rooms:
  - name: Launch War Room
    slug: launch-war-room
    kind: group
    members: [coder, ops]
    pinned: true
---

# Launch Playbook

Ship cleanly and verify every build.
"""
    pack = parse_team_pack(md)
    assert pack.name == "Launch Squad"
    assert pack.lead == "coder"
    assert len(pack.bots) == 2

    rendered = render_team_pack(pack)
    reparsed = parse_team_pack(rendered)
    assert reparsed.name == pack.name
    assert reparsed.playbook == pack.playbook

    store = RoomStore(tmp_path)
    seen_bots: list[dict] = []
    out = install_team_pack(pack, room_store=store, bot_upserter=seen_bots.append)
    assert out["ok"] is True
    assert out["bots"] == ["coder", "ops"]
    assert len(seen_bots) == 2
    assert store.get("launch-war-room") is not None
