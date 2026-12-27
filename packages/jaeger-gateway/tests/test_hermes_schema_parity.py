"""Hermes-vs-Jaeger wire-schema parity & anti-shadow regression tests.

Verifies exact response keys against Hermes Agent's real `web_routers/profiles.py`,
`web_routers/sessions.py`, and Kanban/Projects endpoints, and proves zero shadowed
empty-stub `/api/*` routes exist on the mounted Gateway app.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.phone_api_kanban import register_phone_kanban_routes
from jaeger_gateway.phone_api_profiles_sessions import register_phone_profile_session_routes
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.store import GatewayStore


async def _allow_auth(_req: web.Request) -> str:
    return "device_test"


@pytest.mark.asyncio
async def test_hermes_sidebar_and_sessions_exact_schema_and_filtering(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    state = PhoneBridgeState(tmp_path)

    # 1. Real visible session with 2 messages
    s_real = store.create_session(title="Real Work Chat")
    store.append_message(s_real["session_id"], "user", "hello")
    store.append_message(s_real["session_id"], "assistant", "hi")

    # 2. Empty 0-message session (must be excluded from /sidebar min_messages=1)
    store.create_session(title="Empty Smoke Session")

    # 3. Archived session with messages (must be excluded when archived=exclude)
    s_arch = store.create_session(title="Old Archived Chat")
    store.append_message(s_arch["session_id"], "user", "old")
    store.update_session_preferences(s_arch["session_id"], model=None, workspace=None, archived=True)

    # 4. Internal hidden session (session_profile returns None -> MUST NEVER leak as "default")
    s_int = store.create_session(title="Internal Watchdog", metadata={"internal": True})
    store.append_message(s_int["session_id"], "user", "tick")

    app = web.Application()
    register_phone_profile_session_routes(app, require_auth=_allow_auth, state=state, store=store)
    register_phone_kanban_routes(app, require_auth=_allow_auth, state_dir=tmp_path)

    # Anti-shadow check: no duplicate (METHOD, canonical_path) registrations on /api/*
    seen: Counter[tuple[str, str]] = Counter()
    for resource in app.router.resources():
        canon = getattr(resource, "canonical", "") or ""
        if not canon.startswith("/api/"):
            continue
        for route in resource:
            if route.method == "HEAD":
                continue
            seen[(route.method, canon)] += 1
    dups = {k: v for k, v in seen.items() if v > 1}
    assert not dups, f"Shadowed /api/* routes detected: {dups}"

    async with TestClient(TestServer(app)) as client:
        # Sidebar matches exact Hermes `profiles.py:796-801` schema
        resp = await client.get("/api/profiles/sessions/sidebar?recents_profile=all&recents_limit=20")
        assert resp.status == 200
        sb = await resp.json()
        assert set(sb.keys()) >= {"recents", "cron", "messaging", "errors", "storage"}
        recents = sb["recents"]
        assert "profiles_truncated" in recents
        assert "profiles_usage" in recents
        assert "default" in recents["profiles_usage"]
        assert recents["profiles_usage"]["default"]["sessions"] == 1.0

        titles = [s["title"] for s in recents["sessions"]]
        assert titles == ["Real Work Chat"], f"Unexpected sessions leaked into sidebar: {titles}"
        row = recents["sessions"][0]
        for required_key in (
            "id", "title", "profile", "is_default_profile", "is_active",
            "archived", "pinned", "unread", "preview", "started_at", "last_active", "message_count", "source",
        ):
            assert required_key in row, f"Missing Hermes sidebar row key: {required_key}"
        assert isinstance(row["started_at"], (int, float))
        assert isinstance(row["last_active"], (int, float))
        assert row["is_default_profile"] is True

        # /api/profiles/sessions supports archived=only & profile_totals
        resp_arch = await client.get("/api/profiles/sessions?archived=only")
        assert resp_arch.status == 200
        arch_data = await resp_arch.json()
        assert [s["title"] for s in arch_data["sessions"]] == ["Old Archived Chat"]
        assert "profile_totals" in arch_data

        # Kanban boards GET must NOT be shadowed by an empty stub
        create_b = await client.post("/api/plugins/kanban/boards", json={"name": "Release 0.0.9"})
        assert create_b.status in (200, 201)
        list_b = await client.get("/api/plugins/kanban/boards")
        assert list_b.status == 200
        boards_data = await list_b.json()
        assert any(b["name"] == "Release 0.0.9" for b in boards_data["boards"])


def test_hermes_ws_session_list_resume_and_transcript_parity(tmp_path: Path) -> None:
    """Verify iOS/Hermes WS session.list, session.resume fast-path, and session.transcript paging."""
    from jaeger_gateway.phone_binding import prepare
    from jaeger_gateway.phone_directory import PhoneDirectory
    from jaeger_gateway.phone_protocol import phone_params, phone_result
    from jaeger_gateway.phone_ws_rpc_sessions import handle_session_ws_rpc
    from jaeger_gateway.routes_canonical_ws import CallerContext

    store = GatewayStore(tmp_path / "ws_parity.db")
    state = PhoneBridgeState(tmp_path)

    s1 = store.create_session(title="Project Alpha")
    for idx in range(6):
        store.append_message(s1["session_id"], "user" if idx % 2 == 0 else "assistant", f"msg-{idx}")
    s2 = store.create_session(title="Project Beta")
    store.append_message(s2["session_id"], "user", "beta-1")
    s_grp = store.create_session(title="Hermes + Jaeger · group only")
    store.append_message(s_grp["session_id"], "user", "room-turn")

    class _StubAuthority:
        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return {
                "session_id": row["session_id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "execution_state": "idle",
                "archived": False,
                "pinned": False,
                "unread": False,
                "message_count": row.get("message_count") or 0,
            }

    caller = CallerContext("owner:phone:dev1", frozenset({"chat", "phone:approve"}), True, False)
    directory = PhoneDirectory(store, _StubAuthority(), lambda: {"model": "gpt-6-sol", "provider": "codex"})

    # 1. session.list MUST accept Hermes CanonicalListParams (scope, picker, query, cursor, workspace)
    prof, clean = prepare(
        directory,
        caller,
        "session.list",
        {"scope": "stored", "limit": 1, "picker": True, "query": "Project", "workspace": "/tmp"},
        "dev1",
    )
    assert prof == "default"
    page1 = directory.listing(caller, prof, clean)
    assert page1["scope"] == "stored"
    assert len(page1["sessions"]) == 1
    assert page1["next_cursor"] == "off:1"
    assert page1["total"] == 2  # excludes group-only room session

    wire1 = phone_result("session.list", page1, hermes_wire=True)
    assert wire1["scope"] == "stored"
    assert wire1["next_cursor"] == "off:1"
    assert isinstance(wire1["sessions"][0]["started_at"], float)
    assert isinstance(wire1["sessions"][0]["last_active_at"], float)

    # Cursor page 2
    _, clean2 = prepare(
        directory,
        caller,
        "session.list",
        {"scope": "stored", "limit": 1, "query": "Project", "cursor": wire1["next_cursor"]},
        "dev1",
    )
    page2 = directory.listing(caller, prof, clean2)
    assert len(page2["sessions"]) == 1
    assert page2["next_cursor"] is None

    # Live scope returns valid Literal['live'] without raising -32602
    _, clean_live = prepare(directory, caller, "session.list", {"scope": "live", "limit": 5}, "dev1")
    live_res = phone_result("session.list", directory.listing(caller, prof, clean_live), hermes_wire=True)
    assert live_res["scope"] == "live"
    assert live_res["sessions"] == []

    # 2. session.resume honors lazy=True fast-path AND bounds default inline history to 50 msgs
    lazy_params = phone_params("session.resume", {"session_id": s1["session_id"], "lazy": True})
    assert lazy_params["include_messages"] is False
    bounded_params = phone_params("session.resume", {"session_id": s1["session_id"]})
    assert bounded_params["message_limit"] == 50

    # 3. session.transcript WS RPC pages stored rows with opaque cursor
    t1 = handle_session_ws_rpc(
        "session.transcript",
        {"session_id": s1["session_id"], "limit": 2, "order": "latest"},
        store=store, authority=_StubAuthority(), caller=caller, state=state, workspace_root=tmp_path,
    )
    assert t1 is not None
    assert [r["content"] for r in t1["rows"]] == ["msg-4", "msg-5"]
    assert t1["next_cursor"] is not None and t1["next_cursor"].startswith("b:")
    assert t1["reset"] is True

    t2 = handle_session_ws_rpc(
        "session.transcript",
        {"session_id": s1["session_id"], "limit": 2, "order": "latest", "cursor": t1["next_cursor"]},
        store=store, authority=_StubAuthority(), caller=caller, state=state, workspace_root=tmp_path,
    )
    assert t2 is not None
    assert [r["content"] for r in t2["rows"]] == ["msg-2", "msg-3"]
    assert t2["reset"] is False


@pytest.mark.asyncio
async def test_hermes_messages_cursor_and_around_pagination(tmp_path: Path) -> None:
    """Verify REST /api/sessions/{id}/messages before_cursor/next_cursor and /messages/around row_id."""
    from jaeger_gateway.phone_api_agents_history import register_phone_agent_history_routes
    from jaeger_gateway.phone_transport import PhoneListener

    store = GatewayStore(tmp_path / "hist_parity.db")
    state = PhoneBridgeState(tmp_path)
    s = store.create_session(title="Long Feed")
    sid = s["session_id"]
    msg_ids = []
    for i in range(6):
        m = store.append_message(sid, "user" if i % 2 == 0 else "assistant", f"turn-{i}")
        msg_ids.append(m["id"] if isinstance(m, dict) else int(m))

    def fake_session_list(_did: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert method == "session.history"
        page = store.history_page(
            params["session_id"],
            limit=params["limit"],
            offset=params.get("offset", 0),
            order=params.get("order", "latest"),
            before_id=params.get("before_id"),
            around_id=None,
        )
        return {**page, "profile": "default"}

    class _AllowListener(PhoneListener):
        async def authenticated(self, _token: str) -> str:
            return "dev1"

    listener = _AllowListener(store=store, handler=None, session_list=fake_session_list)
    app = web.Application()
    app.router.add_get("/api/sessions/{session_id}/messages", listener.messages)
    register_phone_agent_history_routes(app, require_auth=_allow_auth, state=state, store=store)

    async with TestClient(TestServer(app)) as client:
        # Latest page returns newest 2 rows + next_cursor
        r1 = await client.get(f"/api/sessions/{sid}/messages?limit=2")
        assert r1.status == 200
        d1 = await r1.json()
        assert [m["content"] for m in d1["messages"]] == ["turn-4", "turn-5"]
        assert d1["pagination"]["order"] == "latest"
        assert d1["pagination"]["has_more"] is True
        cursor1 = d1["pagination"]["next_cursor"]
        assert isinstance(cursor1, str) and cursor1.startswith("b:")

        # Second page via before_cursor returns turns 2 & 3
        r2 = await client.get(f"/api/sessions/{sid}/messages?limit=2&before_cursor={cursor1}")
        assert r2.status == 200
        d2 = await r2.json()
        assert [m["content"] for m in d2["messages"]] == ["turn-2", "turn-3"]
        assert d2["pagination"]["has_more"] is True

        # /messages/around?row_id=... returns Hermes pagination block
        ra = await client.get(f"/api/sessions/{sid}/messages/around?row_id={msg_ids[3]}&limit=3")
        assert ra.status == 200
        da = await ra.json()
        assert da["pagination"]["returned"] == 3
        assert da["pagination"]["has_older"] is True
        assert da["pagination"]["has_newer"] is True


def test_phone_credential_revision_ignores_non_auth_config_edits(tmp_path: Path) -> None:
    """Editing unrelated config.yaml keys must not invalidate paired iPhone tokens; rotating password must."""
    from jaeger_gateway.routes_hermes_iphone_bridge import revision

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "dashboard:\n  basic_auth:\n    username: matthew\n    password_hash: scrypt$1$2$3$a$b\n    secret: sec1\n",
        encoding="utf-8",
    )
    rev1 = revision(cfg)
    assert isinstance(rev1, str) and len(rev1) == 64

    # Non-auth edit changes mtime & size but MUST keep identical credential revision
    cfg.write_text(
        cfg.read_text(encoding="utf-8") + "hosted_rooms:\n  discussion:\n    max_rounds: 6\n",
        encoding="utf-8",
    )
    assert revision(cfg) == rev1

    # Rotating password_hash or secret MUST immediately invalidate old tokens
    cfg.write_text(
        "dashboard:\n  basic_auth:\n    username: matthew\n    password_hash: scrypt$1$2$3$c$d\n    secret: sec1\n",
        encoding="utf-8",
    )
    rev2 = revision(cfg)
    assert rev2 is not None and rev2 != rev1


@pytest.mark.asyncio
async def test_phone_sessions_profile_all_last_session_distinct_and_ws_filters(tmp_path: Path) -> None:
    """Verify profile=all on /api/sessions, distinct last_session vs canonical_session, and Hermes WS list filters."""
    from jaeger_gateway.phone_binding import prepare
    from jaeger_gateway.phone_directory import PhoneDirectory
    from jaeger_gateway.phone_transport import PhoneListener
    from jaeger_gateway.routes_canonical_ws import CallerContext

    store = GatewayStore(tmp_path / "sessions_distinct.db")
    main = store.main_chat_session()
    store.append_message(main["session_id"], "user", "persistent msg")
    other = store.create_session(title="Side Investigation")
    store.append_message(other["session_id"], "user", "investigate bug")
    store.append_message(other["session_id"], "assistant", "found root cause")
    empty = store.create_session(title="Empty Scratch")

    class _AuthStub:
        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return dict(row, execution_state="idle", revision=1, execution_generation=0)

    directory = PhoneDirectory(store, _AuthStub(), lambda: {"model": "gpt-6-sol", "provider": "openai-codex"})
    caller = CallerContext("owner:phone:dev1", frozenset({"chat", "phone:approve"}), True, False)

    # 1. WS session.list accepts Hermes archived/min_messages/exclude_sources filters without -32602
    prof, clean = prepare(
        directory,
        caller,
        "session.list",
        {"limit": 20, "min_messages": 1, "archived": "exclude", "exclude_sources": "cron,bot_room", "order": "recent"},
        "dev1",
    )
    listed = directory.listing(caller, prof, clean)
    listed_ids = [s["session_id"] for s in listed["sessions"]]
    assert other["session_id"] in listed_ids
    assert empty["session_id"] not in listed_ids

    # 2. PhoneListener profile_listing picks a non-canonical session for last_session + accepts ?profile=all
    def _phone_sessions(_did: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "phone.home":
            row = store.get_session(main["session_id"])
            return {"model": "gpt-6-sol", "provider": "openai-codex", "chat": dict(row, message_count=1)}
        if method == "session.list":
            p, c = prepare(directory, caller, method, params, "dev1")
            return directory.listing(caller, p, c)
        raise AssertionError(method)

    _phone_sessions.directory = directory  # type: ignore[attr-defined]

    class _AllowListener(PhoneListener):
        specialist_access = True

        async def authenticated(self, _token: str) -> str:
            return "dev1"

    listener = _AllowListener(store=store, handler=None, session_list=_phone_sessions)
    prof_payload = await listener.profile_listing("dev1", include_sessions=True)
    p0 = prof_payload["profiles"][0]
    assert p0["canonical_session"]["id"] == main["session_id"]
    assert p0["last_session"]["id"] == other["session_id"]
    assert p0["last_session"]["id"] != p0["canonical_session"]["id"]

    app = web.Application()
    app.router.add_get("/api/sessions", listener.list_sessions)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/api/sessions?profile=all&min_messages=1&archived=exclude&order=recent")
        assert resp.status == 200
        body = await resp.json()
        ids = [s["id"] for s in body["sessions"]]
        assert other["session_id"] in ids
        assert main["session_id"] not in ids
        assert empty["session_id"] not in ids


@pytest.mark.asyncio
async def test_patch_session_archive_pin_rename_and_home_dedup(tmp_path: Path) -> None:
    """PATCH /api/sessions/{id} supports archived/pinned/unread/title, and home Bot Chat never duplicates in child listings."""
    from jaeger_gateway.phone_binding import prepare
    from jaeger_gateway.phone_directory import PhoneDirectory
    from jaeger_gateway.phone_protocol import phone_result
    from jaeger_gateway.routes_canonical_ws import CallerContext

    store = GatewayStore(tmp_path / "archive_dedup.db")
    state = PhoneBridgeState(tmp_path)
    main = store.main_chat_session()
    store.append_message(main["session_id"], "user", "persistent ping")
    chat = store.create_session(title="Regular Chat")
    store.append_message(chat["session_id"], "user", "hello")
    cid = chat["session_id"]

    app = web.Application()
    register_phone_profile_session_routes(app, require_auth=_allow_auth, state=state, store=store)

    async with TestClient(TestServer(app)) as client:
        # 1. Home session MUST NOT leak into sidebar or default /api/profiles/sessions
        r_sb = await client.get("/api/profiles/sessions/sidebar?recents_profile=all&recents_limit=20")
        assert r_sb.status == 200
        sb_ids = [s["id"] for s in (await r_sb.json())["recents"]["sessions"]]
        assert cid in sb_ids and main["session_id"] not in sb_ids

        r_ps = await client.get("/api/profiles/sessions?profile=all&limit=20")
        assert r_ps.status == 200
        ps_ids = [s["id"] for s in (await r_ps.json())["sessions"]]
        assert cid in ps_ids and main["session_id"] not in ps_ids

        # include_hidden=true returns home marked hidden=1, is_home=True, is_dispatch=True, title="Bot Chat"
        r_ps_all = await client.get("/api/profiles/sessions?profile=all&limit=20&include_hidden=true")
        assert r_ps_all.status == 200
        home_rows = [s for s in (await r_ps_all.json())["sessions"] if s["id"] == main["session_id"]]
        assert len(home_rows) == 1
        assert home_rows[0]["hidden"] == 1
        assert home_rows[0]["is_home"] is True
        assert home_rows[0]["is_dispatch"] is True
        assert home_rows[0]["title"] == "Bot Chat"

        # 2. PATCH /api/sessions/{id} archives without requiring title (no HTTP 400!)
        r_arch = await client.patch(f"/api/sessions/{cid}", json={"archived": True})
        assert r_arch.status == 200
        d_arch = await r_arch.json()
        assert d_arch["ok"] is True and d_arch["archived"] is True

        # Archived chat disappears from default listing and appears in archived=only
        r_excl = await client.get("/api/profiles/sessions?profile=all&archived=exclude")
        assert cid not in [s["id"] for s in (await r_excl.json())["sessions"]]
        r_only = await client.get("/api/profiles/sessions?profile=all&archived=only")
        assert cid in [s["id"] for s in (await r_only.json())["sessions"]]

        # Unarchive + pin + rename all work via PATCH
        r_unarch = await client.patch(f"/api/sessions/{cid}", json={"archived": False, "pinned": True})
        assert r_unarch.status == 200
        d_unarch = await r_unarch.json()
        assert d_unarch["archived"] is False and d_unarch["pinned"] is True

        # Validation errors & canonical home protection
        assert (await client.patch(f"/api/sessions/{cid}", json={})).status == 400
        assert (await client.patch(f"/api/sessions/{cid}", json={"archived": "yes"})).status == 400
        assert (await client.patch(f"/api/sessions/{main['session_id']}", json={"title": "Nope"})).status == 403
        assert (await client.patch(f"/api/sessions/{main['session_id']}", json={"archived": False})).status == 403

    # 3. WS session.list (hermes_wire=True) hides home by default and preserves hidden=1 when include_hidden=True
    class _AuthStub:
        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return dict(row, execution_state="idle", revision=1, execution_generation=0)

    directory = PhoneDirectory(store, _AuthStub(), lambda: {"model": "gpt-6-sol", "provider": "codex"})
    caller = CallerContext("owner:phone:dev1", frozenset({"chat", "phone:approve"}), True, False)

    _, clean_default = prepare(directory, caller, "session.list", {"limit": 20}, "dev1")
    wire_default = phone_result("session.list", directory.listing(caller, "default", clean_default), hermes_wire=True)
    assert main["session_id"] not in [s["id"] for s in wire_default["sessions"]]
    assert cid in [s["id"] for s in wire_default["sessions"]]

    _, clean_hidden = prepare(directory, caller, "session.list", {"limit": 20, "include_hidden": True}, "dev1")
    assert clean_hidden.get("include_hidden") is True
    wire_hidden = phone_result("session.list", directory.listing(caller, "default", clean_hidden), hermes_wire=True)
    ws_home = next(s for s in wire_hidden["sessions"] if s["id"] == main["session_id"])
    assert ws_home["hidden"] == 1
    assert ws_home["is_home"] is True
    assert ws_home["is_dispatch"] is True
    assert ws_home["title"] == "Bot Chat"
