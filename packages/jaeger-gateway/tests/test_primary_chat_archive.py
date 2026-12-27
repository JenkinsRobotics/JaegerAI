"""Primary chat archive must replace the dispatch home without moving history."""

from __future__ import annotations

import threading

import pytest

from jaeger_gateway.compat.hermes.phone_profiles import home_id
from jaeger_gateway.dispatch import archive_home
from jaeger_gateway.store import GatewayStore


def _ids(store: GatewayStore) -> set[str]:
    return {row["session_id"] for row in store.list_sessions(limit=50)}


def test_archive_home_replaces_primary_and_keeps_history_and_memory(tmp_path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "remember the blue envelope")
    assert store.patch_session_metadata(
        old,
        {
            "smart_checkpoints": [{"message_id": 1, "pinned": True, "summary": "blue envelope"}],
            "memory_note": "owner prefers concise replies",
        },
    )

    created = archive_home(store, old)

    new = created["session_id"]
    assert new != old
    assert store.dispatch_id == home_id("default", store) == new
    archived = store.get_session(old)
    assert archived is not None
    assert archived["status"] == "archived"
    assert archived["metadata"]["archived"] is True
    assert archived["metadata"]["former_dispatch"] is True
    assert archived["metadata"]["smart_checkpoints"] == [
        {"message_id": 1, "pinned": True, "summary": "blue envelope"}
    ]
    assert archived["metadata"]["memory_note"] == "owner prefers concise replies"
    assert [m["content"] for m in store.list_messages(old)] == ["remember the blue envelope"]
    fresh = store.get_session(new)
    assert fresh is not None
    assert fresh["status"] == "idle"
    assert "agent_id" not in fresh["metadata"]
    assert "bot_id" not in fresh["metadata"]
    assert "smart_checkpoints" not in fresh["metadata"]
    assert "memory_note" not in fresh["metadata"]
    assert store.list_messages(new) == []

    before = _ids(store)
    with pytest.raises(ValueError, match="stale"):
        archive_home(store, old)
    assert _ids(store) == before
    assert store.dispatch_id == new
    assert [m["content"] for m in store.list_messages(old)] == ["remember the blue envelope"]


def test_archive_home_refuses_stale_or_busy_without_a_replacement(tmp_path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    side = store.create_session(title="Side chat")["session_id"]
    store.append_message(side, "user", "keep me")
    before = _ids(store)

    with pytest.raises(ValueError, match="stale"):
        archive_home(store, side)
    with pytest.raises(ValueError, match="busy"):
        archive_home(store, old, busy=True)

    assert _ids(store) == before
    assert store.dispatch_id == old
    assert store.get_session(old)["status"] == "idle"
    assert store.get_session(side)["status"] == "idle"
    assert [m["content"] for m in store.list_messages(side)] == ["keep me"]


def test_concurrent_archive_home_creates_one_replacement(tmp_path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "history stays")
    barrier = threading.Barrier(2)
    created: list[str] = []
    errors: list[str] = []

    def _run() -> None:
        barrier.wait()
        try:
            created.append(archive_home(store, old)["session_id"])
        except ValueError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert created and len(set(created)) == 1
    assert len(errors) == 1 and "stale" in errors[0]
    assert store.dispatch_id == created[0]
    assert [m["content"] for m in store.list_messages(old)] == ["history stays"]
    assert store.list_messages(created[0]) == []
    assert len(_ids(store)) == 2


def test_archive_home_route_requires_local_owner_and_returns_one_replacement(tmp_path) -> None:
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from jaeger_gateway.routes_helpers import ACTOR_KEY
    from jaeger_gateway.routes_sessions import register_session_routes

    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "kept history")
    assert store.patch_session_metadata(old, {"memory_note": "stay"})
    path = f"/v1/sessions/{old}/archive-home"
    role = "guest"
    busy = {"on": False}

    class _Coordinator:
        def queue_state(self, session_id: str) -> dict[str, object]:
            active = busy["on"] and session_id == old
            return {"active": active, "count": 1 if active else 0, "queue": []}

        def active_generation(self, session_id: str) -> int:
            return 1 if busy["on"] and session_id == old else 0

    @web.middleware
    async def actor(request, handler):
        request[ACTOR_KEY] = role
        return await handler(request)

    async def run() -> None:
        nonlocal role
        app = web.Application(middlewares=[actor])
        register_session_routes(app, store=store, coordinator=_Coordinator(), hub=None)
        async with TestClient(TestServer(app)) as client:
            denied = await client.post(path, json={})
            assert denied.status == 403
            role = "owner:phone"
            remote_owner = await client.post(path, json={})
            assert remote_owner.status == 403
            assert store.dispatch_id == old
            assert _ids(store) == {old}

            role = "owner:loopback"
            rejected = await client.post(path, json={"force": True})
            assert rejected.status == 400
            busy["on"] = True
            blocked = await client.post(path, json={})
            assert blocked.status == 409
            assert "busy" in (await blocked.json())["error"]
            assert store.dispatch_id == old

            busy["on"] = False
            ok = await client.post(path, json={})
            assert ok.status == 200
            body = await ok.json()
            session = body["session"]
            assert body["ok"] is True
            assert session["session_id"] != old
            assert session["agent_id"] == "jaeger"
            assert session["is_dispatcher"] is True
            assert session["is_home"] is True
            assert store.dispatch_id == home_id("default", store) == session["session_id"]
            assert [row["content"] for row in store.list_messages(old)] == ["kept history"]
            assert store.get_session(old)["metadata"]["memory_note"] == "stay"
            assert store.list_messages(session["session_id"]) == []

            again = await client.post(path, json={})
            assert again.status == 409
            assert "stale" in (await again.json())["error"]
            assert store.dispatch_id == session["session_id"]
            assert len(_ids(store)) == 2

    asyncio.run(run())


def test_hermes_session_archive_replaces_default_home_without_bypassing_auth(tmp_path) -> None:
    from jaeger_gateway.contracts import ContractValidationError
    from jaeger_gateway.phone_mutations import mutate

    store = GatewayStore(tmp_path / "gateway.db")
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "ios history")
    assert store.patch_session_metadata(old, {"memory_note": "kept"})
    specialist = store.create_session(title="Rivet home", session_id="sess_phone_home_rivet")["session_id"]

    class _Caller:
        def __init__(self, *, owner: bool = True, scopes: set[str] | None = None) -> None:
            self.is_owner = owner
            self.scopes = {"phone:specialist"} if scopes is None else scopes

    class _Authority:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def _session_handle(self, row, caller):
            return {"execution_state": "idle", "revision": 1, "execution_generation": 0}

        def dispatch(self, method, payload, _subscribe, caller):
            self.calls.append(method)
            return {"archived": payload.get("archived"), "session_id": payload["session_id"]}

    class _Directory:
        def __init__(self) -> None:
            self.store = store
            self.authority = _Authority()

        def require_session(self, caller, sid, profile):
            row = store.get_session(sid)
            assert row is not None
            return row

    directory = _Directory()
    with pytest.raises(ContractValidationError) as denied:
        mutate(directory, _Caller(owner=False), "session.archive", {"session_id": old}, "default")
    assert denied.value.code == 4002
    with pytest.raises(ContractValidationError) as titled:
        mutate(directory, _Caller(), "session.title", {"session_id": old, "title": "Nope"}, "default")
    assert titled.value.code == 4003
    with pytest.raises(ContractValidationError) as unarchive:
        mutate(directory, _Caller(), "session.archive", {"session_id": old, "archived": False}, "default")
    assert unarchive.value.code == 4003
    with pytest.raises(ContractValidationError) as specialist_home:
        mutate(directory, _Caller(), "session.archive", {"session_id": specialist}, "rivet")
    assert specialist_home.value.code == 4003
    busy = _Directory()

    def _busy_handle(row, caller):
        return {"execution_state": "running", "revision": 1, "execution_generation": 2}

    busy.authority._session_handle = _busy_handle  # type: ignore[method-assign]
    with pytest.raises(ContractValidationError) as running:
        mutate(busy, _Caller(), "session.archive", {"session_id": old}, "default")
    assert running.value.code == 4003
    assert "busy" in str(running.value)
    assert store.dispatch_id == old
    assert directory.authority.calls == []

    out = mutate(directory, _Caller(), "session.archive", {"session_key": old}, "default")
    assert out["archived"] is True
    assert out["session_key"] == old
    new = out["replacement_session_id"]
    assert new != old
    assert store.dispatch_id == home_id("default", store) == new
    assert [row["content"] for row in store.list_messages(old)] == ["ios history"]
    archived = store.get_session(old)
    assert archived is not None
    assert archived["metadata"]["memory_note"] == "kept"
    assert archived["status"] == "archived"
    assert store.list_messages(new) == []
    assert "session.mutate" not in directory.authority.calls

    before = _ids(store)
    mutate(directory, _Caller(), "session.archive", {"session_id": old}, "default")
    assert store.dispatch_id == new
    assert _ids(store) == before


@pytest.mark.asyncio
async def test_patch_home_archive_replaces_primary_without_bypassing_auth(tmp_path) -> None:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from jaeger_gateway.phone_api_profiles_sessions import register_phone_profile_session_routes
    from jaeger_gateway.phone_api_state import PhoneBridgeState

    store = GatewayStore(tmp_path / "gateway.db")
    state = PhoneBridgeState(tmp_path)
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "patched history")
    assert store.patch_session_metadata(old, {"memory_note": "patched"})
    seen = {"auth": 0}

    async def require_auth(request: web.Request) -> str:
        seen["auth"] += 1
        if request.headers.get("Authorization") != "Bearer owner":
            raise web.HTTPUnauthorized(text="unauthorized")
        return "device"

    app = web.Application()
    register_phone_profile_session_routes(app, require_auth=require_auth, state=state, store=store)
    headers = {"Authorization": "Bearer owner"}
    async with TestClient(TestServer(app)) as client:
        denied = await client.patch(f"/api/sessions/{old}", json={"archived": True})
        assert denied.status == 401
        assert seen["auth"] == 1
        assert store.dispatch_id == old

        store.set_session_status(old, "running")
        blocked = await client.patch(f"/api/sessions/{old}", json={"archived": True}, headers=headers)
        assert blocked.status == 409
        assert "busy" in (await blocked.json())["detail"] or "busy" in (await blocked.text()).lower()
        assert store.dispatch_id == old
        store.set_session_status(old, "idle")

        renamed = await client.patch(f"/api/sessions/{old}", json={"title": "Nope"}, headers=headers)
        assert renamed.status == 403
        restored = await client.patch(f"/api/sessions/{old}", json={"archived": False}, headers=headers)
        assert restored.status == 403

        ok = await client.patch(f"/api/sessions/{old}", json={"archived": True}, headers=headers)
        assert ok.status == 200
        body = await ok.json()
        new = body["session_id"]
        assert body["ok"] is True and body["archived"] is False
        assert body["archived_session_id"] == old and new != old
        assert store.dispatch_id == home_id("default", store) == new
        assert [row["content"] for row in store.list_messages(old)] == ["patched history"]
        archived = store.get_session(old)
        assert archived is not None
        assert archived["status"] == "archived"
        assert archived["metadata"]["memory_note"] == "patched"
        assert store.list_messages(new) == []

        before = _ids(store)
        again = await client.patch(f"/api/sessions/{old}", json={"archived": True}, headers=headers)
        assert again.status == 200
        assert store.dispatch_id == new
        assert _ids(store) == before


def test_phone_and_desktop_resolve_the_same_replacement_after_restart(tmp_path) -> None:
    from types import SimpleNamespace

    from jaeger_gateway import RunCoordinator, SessionEventHub
    from jaeger_gateway.contracts import ContractValidationError
    from jaeger_gateway.phone_directory import PhoneDirectory
    from jaeger_gateway.routes_canonical_ws import CallerContext, CanonicalRpcAuthority
    from jaeger_gateway.routes_sessions import _replacement_session_payload
    from jaeger_gateway.session_visibility import FULL_JOURNAL

    db = tmp_path / "gateway.db"
    store = GatewayStore(db)
    old = store.main_chat_session()["session_id"]
    store.append_message(old, "user", "shared history")
    assert store.patch_session_metadata(old, {"smart_checkpoints": [{"message_id": 1, "summary": "shared history"}]})
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_args: {})
    try:
        authority = CanonicalRpcAuthority(store=store, coordinator=coordinator, hub=hub)
        with pytest.raises(ContractValidationError):
            authority.dispatch(
                "session.mutate",
                {"session_id": old, "archived": True},
                lambda *_args: None,
                caller=CallerContext("guest", frozenset(), False, False),
            )
        assert store.dispatch_id == old
        handle = authority.dispatch(
            "session.mutate",
            {"session_id": old, "archived": True},
            lambda *_args: None,
            caller=CallerContext("owner:loopback", frozenset({"*"}), True, True),
        )
    finally:
        coordinator.close()

    new = handle["session_id"]
    assert new != old and handle["archived"] is False
    restarted = GatewayStore(db)
    assert restarted.dispatch_id == home_id("default", restarted) == new
    assert [row["content"] for row in restarted.list_messages(old)] == ["shared history"]
    archived = restarted.get_session(old)
    assert archived is not None
    assert archived["metadata"]["smart_checkpoints"] == [{"message_id": 1, "summary": "shared history"}]
    assert restarted.list_messages(new) == []

    desktop = _replacement_session_payload(restarted, restarted.get_session(new) or {})
    assert desktop["session_id"] == new
    assert desktop["agent_id"] == "jaeger"
    assert desktop["is_dispatcher"] is True
    assert desktop["is_home"] is True

    phone = PhoneDirectory(
        restarted,
        SimpleNamespace(_session_handle=lambda row, caller: {"id": row["session_id"], "execution_state": "idle"}),
        None,
    )
    caller = SimpleNamespace(approvals=SimpleNamespace(sessions=FULL_JOURNAL))
    rows = phone.listing(caller, "default", {"scope": "stored", "archived": "include", "include_hidden": True})["sessions"]
    assert [row["id"] for row in rows if row["is_dispatch"]] == [new]
    assert [row["id"] for row in rows if row["is_home"]] == [new]


def _wait_for_assistant(store: GatewayStore, session_id: str, content: str, timeout: float = 20.0) -> None:
    import time

    deadline = time.monotonic() + timeout
    seen: list[str] = []
    while time.monotonic() < deadline:
        seen = [row["content"] for row in store.list_messages(session_id) if row["role"] == "assistant"]
        if content in seen:
            return
        time.sleep(0.05)
    raise AssertionError(f"assistant reply {content!r} not stored; saw {seen!r}")


def test_real_turn_runner_accepts_fresh_archive_and_previous_primary_aliases(tmp_path, monkeypatch) -> None:
    """A new primary and an already-stored primary alias must stay the owner home.

    Phone resume and prompt.submit have to land on that same home. Missing
    specialists and retained guest chats stay refused.
    """
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.routes_canonical_ws import CallerContext, CanonicalRpcAuthority
    from jaeger_gateway.routes_sessions import _replacement_session_payload
    from jaeger_models import CallableModel

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = ModularGatewayRuntime(
        state_dir=tmp_path / "state", workspace=workspace, portable_core=True,
    )
    runtime.model = CallableModel(
        "local/primary-home", lambda _messages, _options: {"content": "primary home ready"},
    )
    try:
        store = runtime.store
        old = store.main_chat_session()["session_id"]
        created = archive_home(store, old)
        new = created["session_id"]

        def turn(session_id: str, prompt: str) -> dict:
            generation = runtime.hub.open_generation(session_id, request_id=f"turn-{prompt}")
            return dict(runtime._execute_turn(session_id, prompt, generation, runtime.hub))

        fresh_turn = turn(new, "hello fresh home")
        assert fresh_turn.get("content") == "primary home ready", fresh_turn
        assert "unavailable" not in str(fresh_turn.get("error") or "").lower()

        fresh = store.get_session(new)
        assert fresh is not None
        assert "agent_id" not in fresh["metadata"]
        assert "bot_id" not in fresh["metadata"]
        desktop = _replacement_session_payload(store, fresh)
        assert desktop["agent_id"] == "jaeger"
        assert desktop["session_id"] == new
        assert desktop["is_home"] is True

        for alias in ("jaeger", "default"):
            assert store.patch_session_metadata(new, {"agent_id": alias, "kind": "chat", "source": "local"})
            resumed = turn(new, f"hello stored {alias}")
            assert resumed.get("content") == "primary home ready", alias

        assert store.patch_session_metadata(new, {"agent_id": "jaeger", "kind": "chat", "source": "local"})
        missing = store.create_session(
            title="Missing specialist",
            metadata={"kind": "chat", "source": "local", "agent_id": "missing_specialist_zz"},
        )["session_id"]
        blocked = turn(missing, "hello missing specialist")
        assert blocked.get("ok") is False
        assert "agent is unavailable" in str(blocked.get("content") or "")

        guest = store.create_session(
            title="Retained guest", session_id="sess_guest_probe", metadata={"kind": "chat"},
        )["session_id"]
        denied = turn(guest, "hello guest")
        assert denied.get("ok") is False
        assert "guest profile is unavailable" in str(denied.get("content") or "")

        authority = CanonicalRpcAuthority(
            store=store, coordinator=runtime.coordinator, hub=runtime.hub,
        )
        phone = CallerContext("owner:phone:device", frozenset({"chat"}), True, False)
        snapshot = authority.dispatch(
            "session.resume",
            {"session_id": new, "include_messages": False, "subscribe": False},
            lambda *_args: None,
            caller=phone,
        )
        assert snapshot["handle"]["session_id"] == new
        runtime.model = CallableModel(
            "local/primary-home", lambda _messages, _options: {"content": "phone turn delivered"},
        )
        submitted = authority.dispatch(
            "prompt.submit",
            {"session_id": new, "input_id": "phone-home-1", "prompt": "hello phone home"},
            lambda *_args: None,
            caller=phone,
        )
        assert submitted["admitted"] is True
        assert submitted["session_id"] == new
        assert submitted["refusal_reason"] is None
        _wait_for_assistant(store, new, "phone turn delivered")
        refused = authority.dispatch(
            "prompt.submit",
            {"session_id": missing, "input_id": "phone-missing-1", "prompt": "hello missing"},
            lambda *_args: None,
            caller=phone,
        )
        assert refused["admitted"] is False
        assert refused["refusal_reason"] == "agent_unavailable"
        assert store.dispatch_id == home_id("default", store) == new
    finally:
        runtime.close()
