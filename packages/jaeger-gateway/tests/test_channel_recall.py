"""Real-execution regression tests for permission-aware channel_recall (specialist DMs + primary chat)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from jaeger_gateway.channel_recall import recall
from jaeger_gateway.client_controls import ClientControls, ClientToolGate
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.tools.tools_memory_goals import register_memory_goals_tools


@pytest.fixture
def room(tmp_path):
    store = GatewayStore(tmp_path / "test.sqlite")
    rt = SimpleNamespace(store=store)
    groups = CoreGroupStore(store)
    dm = store.create_session(metadata={"kind": "bot_dm", "bot_id": "sample"})["session_id"]
    primary_chat = store.create_session(title="Ares", metadata={})["session_id"]

    for gid, workspace in [("grp_here", ""), ("grp_other", "elsewhere")]:
        sid = store.create_session(
            workspace=workspace,
            metadata={"kind": "group", "group_id": gid, "agent_ids": ["jaeger", "sample"]},
        )["session_id"]
        groups.create_group(
            group_id=gid,
            name=gid,
            metadata={"source": "nexus_sessions_groups", "session_id": sid},
        )

        def send(text, *, gid=gid, sid=sid, **meta):
            groups.append_message(gid, sender_id="owner", content=text, metadata={"session_id": sid, **meta})

        send("before")
        groups.upsert_member(gid, {"member_id": "sample", "kind": "agent"})
        groups.upsert_member(gid, {"member_id": "jaeger", "kind": "agent"})
        send("decision")
        send("private", private=True)
        send("internal", internal=True)
        send("recent")

    # Group that jaeger is NOT a member of (must never be visible to primary chat)
    sid_unjoined = store.create_session(
        workspace="",
        metadata={"kind": "group", "group_id": "grp_unjoined", "agent_ids": ["sample"]},
    )["session_id"]
    groups.create_group(
        group_id="grp_unjoined",
        name="grp_unjoined",
        metadata={"source": "nexus_sessions_groups", "session_id": sid_unjoined},
    )
    groups.upsert_member("grp_unjoined", {"member_id": "sample", "kind": "agent"})
    groups.append_message("grp_unjoined", sender_id="owner", content="sample-only", metadata={"session_id": sid_unjoined})

    handlers = {}
    register_memory_goals_tools(rt, lambda name, desc, schema, fn, **kw: handlers.update({name: fn}))
    tools = SimpleNamespace(execute=lambda name, args: handlers[name](args))
    gate_dm = ClientToolGate(ClientControls(), tools, session_id=dm, channel_agent="sample")
    gate_primary = ClientToolGate(ClientControls(), tools, session_id=primary_chat, channel_agent="jaeger")
    return gate_dm, gate_primary, groups, rt


def test_discovery_and_paging(room):
    gate, _, _, _ = room
    channels = [c["group_id"] for c in gate.execute("channel_recall", {})["channels"]]
    assert sorted(channels) == ["grp_here", "grp_unjoined"]
    args = {"group_id": "grp_here"}
    rows = gate.execute("channel_recall", args)["messages"]
    assert [r["content"] for r in rows] == ["recent", "decision"]
    assert gate.execute("channel_recall", dict(args, before_seq=rows[0]["seq"]))["messages"] == rows[1:]
    assert gate.execute("channel_recall", dict(args, query="DECISION"))["messages"] == rows[1:]


def test_primary_chat_can_recall_joined_group_only(room):
    _, gate_primary, _, _ = room
    channels = [c["group_id"] for c in gate_primary.execute("channel_recall", {})["channels"]]
    assert channels == ["grp_here"]
    rows = gate_primary.execute("channel_recall", {"group_id": "grp_here"})["messages"]
    assert [r["content"] for r in rows] == ["recent", "decision"]
    assert gate_primary.execute("channel_recall", {"group_id": "grp_unjoined"})["messages"] == []
    assert gate_primary.execute("channel_recall", {"group_id": "grp_other"})["messages"] == []


def test_removal_and_workspace(room):
    gate, _, groups, _ = room
    assert not gate.execute("channel_recall", {"group_id": "grp_other"})["messages"]
    groups.remove_member("grp_here", "sample")
    assert "grp_here" not in [c["group_id"] for c in gate.execute("channel_recall", {})["channels"]]
    assert not gate.execute("channel_recall", {"group_id": "grp_here"})["messages"]
    groups.upsert_member("grp_here", {"member_id": "sample", "kind": "agent"})
    assert not gate.execute("channel_recall", {"group_id": "grp_here"})["messages"]


def test_scope_and_chat_recall_disabled(room):
    gate, _, _, rt = room
    with pytest.raises(PermissionError):
        gate.execute("channel_recall", {"agent_id": "sample"})
    with pytest.raises(PermissionError):
        recall(rt, {})
    gate.channel_agent = "other"
    assert not gate.execute("channel_recall", {})["channels"]
    gate.channel_agent = ""
    assert not gate.execute("channel_recall", {}).ok
    gate.channel_agent = "sample"
    rt.store.awake.apply({
        "action": "configure",
        "revision": 0,
        "operation_id": str(uuid.uuid4()),
        "settings": {"chat_recall": False},
    })
    with pytest.raises(PermissionError):
        gate.execute("channel_recall", {})
