"""Tests for native core `/v1/groups` GroupChat CRUD, SQLite WAL store, E-Stop & hop-loop guards."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.routes_groups_core import (
    CORE_GROUP_STORE_KEY,
    CoreGroupStore,
    register_core_groups_routes,
)


def _make_app(
    tmp_path: Path,
    *,
    governor: Any = None,
    state_dir: Path | None = None,
    global_bus: Any = None,
    relay_dispatcher: Any = None,
):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback", "guest-tok": "guest:viewer"}),
    )
    register_core_groups_routes(
        app,
        store,
        governor=governor,
        state_dir=state_dir,
        global_bus=global_bus,
        relay_dispatcher=relay_dispatcher,
    )
    return app, store


def test_core_groups_independent_of_compat_hermes() -> None:
    """Native `/v1/groups` modules must have zero imports from `compat` or `hermes`."""
    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "jaeger_gateway"
    for fname in ("routes_groups_core.py", "core_groups_store.py"):
        tree = ast.parse((pkg_dir / fname).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "compat" not in alias.name and "hermes" not in alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert "compat" not in node.module and "hermes" not in node.module


def test_core_group_store_wal_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "groups.sqlite3"
    s1 = CoreGroupStore(db_path)
    created = s1.create_group(
        group_id="team-alpha",
        name="Alpha Room",
        description="Core engineering coordination",
        max_hops=3,
        members=[{"member_id": "jaeger", "display_name": "Jaeger", "kind": "agent", "role": "owner"}],
    )
    assert created["group_id"] == "team-alpha"
    assert created["max_hops"] == 3
    assert len(created["members"]) == 1

    msg, replayed = s1.append_message("team-alpha", sender_id="owner", content="Hello @jaeger")
    assert replayed is False
    assert msg["seq"] == 1
    assert msg["mentions"] == ["jaeger"]

    # Re-open fresh CoreGroupStore on same SQLite WAL DB
    s2 = CoreGroupStore(db_path)
    loaded = s2.get_group("team-alpha")
    assert loaded is not None
    assert loaded["message_count"] == 1
    assert loaded["last_seq"] == 1
    msgs = s2.list_messages("team-alpha")
    assert msgs is not None and len(msgs) == 1 and msgs[0]["content"] == "Hello @jaeger"


@pytest.mark.asyncio
async def test_core_groups_http_crud_members_and_messages(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    class _Bus:
        def publish(self, event: str, payload: dict[str, Any]) -> None:
            events.append((event, payload))

    app, _store = _make_app(tmp_path, global_bus=_Bus())
    assert isinstance(app[CORE_GROUP_STORE_KEY], CoreGroupStore)
    owner = {"Authorization": "Bearer owner-tok"}
    guest = {"Authorization": "Bearer guest-tok"}

    async with TestClient(TestServer(app)) as client:
        # Auth checks
        assert (await client.get("/v1/groups")).status == 401
        assert (await client.get("/v1/groups", headers=guest)).status == 403
        assert (await client.post("/v1/groups", headers=guest, json={"name": "Nope"})).status == 403

        # Create group
        r_create = await client.post(
            "/v1/groups",
            headers=owner,
            json={
                "group_id": "ops-room",
                "name": "Ops Room",
                "description": "Release room",
                "max_hops": 2,
                "members": [{"member_id": "jaeger", "kind": "agent", "role": "owner"}],
            },
        )
        assert r_create.status == 201
        grp = (await r_create.json())["group"]
        assert grp["group_id"] == "ops-room" and grp["max_hops"] == 2

        # Duplicate conflict & invalid max_hops
        assert (await client.post("/v1/groups", headers=owner, json={"group_id": "ops-room", "name": "Dup"})).status == 409
        assert (await client.post("/v1/groups", headers=owner, json={"name": "Bad", "max_hops": 99})).status == 400

        # Add & remove member
        r_mem = await client.post(
            "/v1/groups/ops-room/members",
            headers=owner,
            json={"member_id": "reviewer", "display_name": "Reviewer Bot", "kind": "agent", "role": "member"},
        )
        assert r_mem.status == 200
        assert len((await r_mem.json())["group"]["members"]) == 2

        r_del_mem = await client.delete("/v1/groups/ops-room/members/reviewer", headers=owner)
        assert r_del_mem.status == 200
        assert len((await r_del_mem.json())["group"]["members"]) == 1

        # Post messages & poll with after_seq
        r_m1 = await client.post(
            "/v1/groups/ops-room/messages",
            headers=owner,
            json={"sender_id": "owner", "content": "Kickoff @jaeger"},
        )
        assert r_m1.status == 201
        m1 = (await r_m1.json())["message"]
        assert m1["seq"] == 1 and m1["mentions"] == ["jaeger"]

        r_m2 = await client.post(
            "/v1/groups/ops-room/messages",
            headers=owner,
            json={"sender_id": "jaeger", "sender_kind": "agent", "content": "Acknowledged"},
        )
        assert r_m2.status == 201
        r_list = await client.get("/v1/groups/ops-room/messages?after_seq=1", headers=owner)
        assert r_list.status == 200
        listed = await r_list.json()
        assert listed["count"] == 1 and listed["messages"][0]["content"] == "Acknowledged"

        # Patch & delete
        r_patch = await client.patch("/v1/groups/ops-room", headers=owner, json={"name": "Ops Room v2"})
        assert r_patch.status == 200 and (await r_patch.json())["group"]["name"] == "Ops Room v2"
        r_del = await client.delete("/v1/groups/ops-room", headers=owner)
        assert r_del.status == 200 and (await r_del.json())["deleted"] is True
        assert (await client.get("/v1/groups/ops-room", headers=owner)).status == 404
    assert any(ev == "groups.created" for ev, _ in events)


@pytest.mark.asyncio
async def test_core_groups_relay_estop_hop_loop_and_idempotency_guards(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    dispatched: list[dict[str, Any]] = []

    class _Gov:
        estop_active = False

    gov = _Gov()
    app, _store = _make_app(
        tmp_path,
        governor=gov,
        state_dir=state_dir,
        relay_dispatcher=lambda grp, msg: (dispatched.append(msg), {"accepted": True})[1],
    )
    owner = {"Authorization": "Bearer owner-tok"}

    async with TestClient(TestServer(app)) as client:
        assert (
            await client.post(
                "/v1/groups",
                headers=owner,
                json={"group_id": "relay-room", "name": "Relay Room", "max_hops": 2},
            )
        ).status == 201

        blocked = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-a", "content": "private note", "metadata": {"private": True}},
        )
        assert blocked.status == 403
        assert (await blocked.json())["code"] == "private_relay"
        assert not dispatched
        assert CoreGroupStore(_store).list_messages("relay-room") == []

        # 1. Valid relay increments hop_count, updates relay_chain, and dispatches
        r1 = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={
                "sender_id": "agent-a",
                "content": "Handing off to @agent-b",
                "hop_count": 0,
                "relay_chain": [],
                "idempotency_key": "relay-key-1",
            },
        )
        assert r1.status == 201
        d1 = await r1.json()
        assert d1["message"]["hop_count"] == 1
        assert d1["message"]["relay_chain"] == ["agent-a"]
        assert d1["replayed"] is False
        assert d1["dispatched"] == {"accepted": True}
        assert len(dispatched) == 1

        # 2. Idempotent replay returns 200 and does NOT re-dispatch
        r1_replay = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={
                "sender_id": "agent-a",
                "content": "Handing off to @agent-b",
                "hop_count": 0,
                "relay_chain": [],
                "idempotency_key": "relay-key-1",
            },
        )
        assert r1_replay.status == 200
        assert (await r1_replay.json())["replayed"] is True
        assert len(dispatched) == 1

        # 3. Conflicting payload on same idempotency_key fails closed with 409
        r1_conflict = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={
                "sender_id": "agent-a",
                "content": "DIFFERENT PAYLOAD",
                "hop_count": 0,
                "relay_chain": [],
                "idempotency_key": "relay-key-1",
            },
        )
        assert r1_conflict.status == 409
        assert (await r1_conflict.json())["code"] == "idempotency_conflict"

        # 4. Relay cycle guard (agent-a already in relay_chain) -> 409 relay_loop_detected
        r_loop = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-a", "content": "Looping back", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
        assert r_loop.status == 409
        assert (await r_loop.json())["code"] == "relay_loop_detected"

        # 5. Hop limit guard (max_hops=2 -> hop_count=2 would become 3) -> 409 hop_limit_exceeded
        r_hop = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={
                "sender_id": "agent-c",
                "content": "Too many hops",
                "hop_count": 2,
                "relay_chain": ["agent-a", "agent-b"],
            },
        )
        assert r_hop.status == 409
        assert (await r_hop.json())["code"] == "hop_limit_exceeded"

        # 6. E-Stop guard via governor -> 423 estop_active
        gov.estop_active = True
        r_estop_gov = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-b", "content": "Blocked by gov E-Stop", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
        assert r_estop_gov.status == 423
        assert (await r_estop_gov.json())["code"] == "estop_active"
        gov.estop_active = False

        # 7. E-Stop guard via persisted file & corrupt lock file (fail-closed!) -> 423
        estop_file = state_dir / "estop.json"
        estop_file.write_text(json.dumps({"engaged": True}), encoding="utf-8")
        r_estop_file = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-b", "content": "Blocked by file E-Stop", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
        assert r_estop_file.status == 423
        estop_file.write_text("{corrupt-json", encoding="utf-8")
        r_estop_corrupt = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-b", "content": "Blocked by corrupt E-Stop", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
        assert r_estop_corrupt.status == 423
        estop_file.unlink()

        # 8. Stop group -> subsequent relay blocked with 409 group_not_active
        r_stop = await client.post("/v1/groups/relay-room/stop", headers=owner)
        assert r_stop.status == 200 and (await r_stop.json())["group"]["status"] == "stopped"
        r_after_stop = await client.post(
            "/v1/groups/relay-room/relay",
            headers=owner,
            json={"sender_id": "agent-b", "content": "After stop", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
        assert r_after_stop.status == 409
        assert (await r_after_stop.json())["code"] == "group_not_active"
