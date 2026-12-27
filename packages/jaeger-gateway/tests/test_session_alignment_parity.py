"""Regression tests proving WebUI `/v1/sessions` and iOS `/api/sessions` stay aligned and junk-free.

Verifies:
1. Both `GET /v1/sessions` (Nexus WebUI) and `GET /api/sessions` (Hermes iOS app) return the
   exact same ordered set of active human conversations — excluding internal/hidden jobs,
   one-shot CLI probes (`source="oneshot"`), group-room carriers (`hermes_room`), and archived
   sessions by default, while surfacing `pinned: true` at top level and supporting `archived=only`.
2. Non-destructive `store.auto_archive_sessions(idle_days=3.0)` soft-archives sessions idle >= 3 days,
   automated watchdog/verification/benchmark noise, and >= 1h empty 0-message drafts without deleting
   any messages, while keeping `sess_jaeger_chat`, pinned sessions, and recent user chats active.
"""

from __future__ import annotations

import base64
import hashlib
import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app


def _write_portal_login_yaml(path: Path, username: str = "matthew", password: str = "test-portal-passphrase") -> str:
    salt = b"0123456789abcdef"
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    scrypt_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    path.write_text(
        f'dashboard:\n  basic_auth:\n    username: {username}\n    password_hash: "{scrypt_hash}"\n',
        encoding="utf-8",
    )
    return password


def _set_updated_at(store: GatewayStore, session_id: str, ts: float) -> None:
    with store._lock, store._connect() as conn:  # noqa: SLF001
        conn.execute("UPDATE sessions SET created_at = ?, updated_at = ? WHERE session_id = ?", (ts, ts, session_id))


@pytest.mark.asyncio
async def test_webui_and_ios_sessions_match_and_auto_archive_cleans_junk_non_destructively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "phone-login.yaml"
    pw = _write_portal_login_yaml(cfg)
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(cfg))
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", "1")

    now = time.time()
    store = GatewayStore(tmp_path / "gateway.db")

    # 1. Canonical main chat (always active even if idle)
    main_sid = store.main_chat_session()["session_id"]
    store.append_message(main_sid, "user", "Hello Jaeger")
    _set_updated_at(store, main_sid, now - 5 * 86400)

    # 2. Recent real user conversation (1 day old -> stays active)
    recent_chat = store.create_session(title="Worldview extension planning")["session_id"]
    store.append_message(recent_chat, "user", "Let's plan Worldview")
    store.append_message(recent_chat, "assistant", "Ready.")
    _set_updated_at(store, recent_chat, now - 86400)

    # 3. Older pinned user conversation (10 days old, pinned -> exempt from auto-archive!)
    pinned_chat = store.create_session(title="Pinned architecture roadmap", metadata={"pinned": True})["session_id"]
    store.append_message(pinned_chat, "user", "Keep this pinned")
    _set_updated_at(store, pinned_chat, now - 10 * 86400)

    # 4. Brand-new empty user draft (< 5 minutes old -> stays active while user is typing!)
    fresh_draft = store.create_session(title="New Session")["session_id"]
    _set_updated_at(store, fresh_draft, now - 60)

    # 5. Stale idle user conversation (6 days old, unpinned -> auto-archived, messages preserved!)
    old_idle = store.create_session(title="Last week debugging notes")["session_id"]
    store.append_message(old_idle, "user", "Important note from last week")
    _set_updated_at(store, old_idle, now - 6 * 86400)

    # 6. Automated junk / verification / watchdog / oneshot / internal / group-carrier sessions
    junk_watchdog = store.create_session(title="Watchdog check. Reply with exactly: ok")["session_id"]
    store.append_message(junk_watchdog, "user", "Watchdog check. Reply with exactly: ok")
    _set_updated_at(store, junk_watchdog, now - 600)

    junk_release = store.create_session(title="[P12] Live Release Verification")["session_id"]
    store.append_message(junk_release, "user", "Verify release")
    _set_updated_at(store, junk_release, now - 300)

    stale_empty_probe = store.create_session(title="Live Persona Verification")["session_id"]
    _set_updated_at(store, stale_empty_probe, now - 7200)

    oneshot_cli = store.create_session(title="Reply with single word OK", metadata={"source": "oneshot", "hidden": True})["session_id"]
    store.append_message(oneshot_cli, "user", "Reply with single word OK")

    internal_yt = store.create_session(
        title="YouTube KB Synthesis (Internal)",
        metadata={"internal": True, "hidden": True, "source": "youtube_kb"},
    )["session_id"]
    store.append_message(internal_yt, "assistant", "Synthesized")

    group_carrier = store.create_session(
        title="Hermes + Jaeger · group only",
        metadata={"hermes_room": "room-123"},
    )["session_id"]
    store.append_message(group_carrier, "user", "Hello group")

    # Run non-destructive auto-archive sweep (Hermes 3-day default)
    archived_ids = store.auto_archive_sessions(idle_days=3.0, now=now)
    assert set(archived_ids) >= {old_idle, junk_watchdog, junk_release, stale_empty_probe}
    assert main_sid not in archived_ids
    assert pinned_chat not in archived_ids
    assert recent_chat not in archived_ids
    assert fresh_draft not in archived_ids

    # Auto-archive is 100% non-destructive: messages in old_idle remain intact
    assert [m["content"] for m in store.list_messages(old_idle)] == ["Important note from last week"]

    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda **_kw: {"ok": True, "content": "ok"})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    async with TestClient(TestServer(app)) as client:
        # Authenticate phone client
        r_login = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "matthew", "password": pw},
        )
        assert r_login.status == 200
        phone_token = (await r_login.json())["access_token"]

        r_ios = await client.get(
            "/api/sessions?archived=exclude&limit=50&order=recent",
            headers={"Authorization": f"Bearer {phone_token}"},
        )
        assert r_ios.status == 200
        ios_sessions = (await r_ios.json())["sessions"]
        ios_ids = [s["session_id"] for s in ios_sessions]

        r_web = await client.get("/v1/sessions?limit=100")
        assert r_web.status == 200
        web_sessions = (await r_web.json())["sessions"]
        web_ids = [s["session_id"] for s in web_sessions]

        expected_active = [fresh_draft, recent_chat, main_sid, pinned_chat]
        # Default iOS child session list deduplicates canonical home (`main_sid` lives on the agent tile);
        # requesting `include_hidden=true` exposes the exact same full active set as WebUI `/v1/sessions`.
        assert ios_ids == [s for s in expected_active if s != main_sid], f"Unexpected iOS list: {ios_ids}"
        r_ios_all = await client.get(
            "/api/sessions?archived=exclude&limit=50&order=recent&include_hidden=true",
            headers={"Authorization": f"Bearer {phone_token}"},
        )
        assert r_ios_all.status == 200
        ios_all_ids = [s["session_id"] for s in (await r_ios_all.json())["sessions"]]
        assert main_sid in ios_all_ids and set(expected_active).issubset(set(ios_all_ids)), (
            f"iOS include_hidden missing active sessions: ios={ios_all_ids} expected={expected_active}"
        )
        assert web_ids == expected_active, f"WebUI /v1/sessions diverged from expected: web={web_ids}"

        # Top-level `pinned` boolean is exposed on `/v1/sessions` for Nexus `toSessionSummary`
        pinned_row = next(s for s in web_sessions if s["session_id"] == pinned_chat)
        assert pinned_row.get("pinned") is True

        # Archived user conversations remain retrievable via `?archived=only` on BOTH WebUI and iOS
        r_web_arch = await client.get("/v1/sessions?archived=only&limit=100")
        assert r_web_arch.status == 200
        web_arch_ids = [s["session_id"] for s in (await r_web_arch.json())["sessions"]]

        r_ios_arch = await client.get(
            "/api/sessions?archived=only&limit=50&order=recent",
            headers={"Authorization": f"Bearer {phone_token}"},
        )
        assert r_ios_arch.status == 200
        ios_arch_ids = [s["session_id"] for s in (await r_ios_arch.json())["sessions"]]

        assert web_arch_ids == [old_idle]
        assert ios_arch_ids == [old_idle]

        # Sending a new user message into an auto-archived conversation automatically un-archives it
        store.append_message(old_idle, "user", "Picking this back up today")
        r_web_resumed = await client.get("/v1/sessions?limit=100")
        r_ios_resumed = await client.get(
            "/api/sessions?archived=exclude&limit=50&order=recent",
            headers={"Authorization": f"Bearer {phone_token}"},
        )
        resumed_web_ids = [s["session_id"] for s in (await r_web_resumed.json())["sessions"]]
        resumed_ios_ids = [s["session_id"] for s in (await r_ios_resumed.json())["sessions"]]
        assert resumed_web_ids[0] == old_idle
        assert [s for s in resumed_web_ids if s != main_sid] == resumed_ios_ids


@pytest.mark.asyncio
async def test_legacy_agent_id_sessions_and_profiles_sessions_stay_aligned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Specialist chats with metadata.agent_id (without kind=agent_chat) route to their specialist profile
    on Hermes iOS (not default Jaeger), and /api/profiles/sessions excludes group-room carriers."""
    from jaeger_gateway.compat.hermes.phone_profiles import session_profile

    cfg = tmp_path / "phone-login.yaml"
    pw = _write_portal_login_yaml(cfg)
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(cfg))
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", "1")

    store = GatewayStore(tmp_path / "gateway.db")
    jaeger_chat = store.create_session(title="Jaeger direct chat")["session_id"]
    store.append_message(jaeger_chat, "user", "hi jaeger")

    legacy_specialist = store.create_session(
        title="Chat · reliability_auditor",
        metadata={"agent_id": "reliability_auditor"},
    )["session_id"]
    store.append_message(legacy_specialist, "user", "audit this")

    group_room = store.create_session(
        title="Hermes + Jaeger · group only",
        metadata={"source": "bot_room", "room_id": "room_sync_1"},
    )["session_id"]
    store.append_message(group_room, "user", "group hello")

    # Unit invariant: session_profile resolves metadata.agent_id even when kind is absent
    assert session_profile(store.get_session(legacy_specialist)) == "reliability_auditor"
    assert session_profile(store.get_session(jaeger_chat)) == "default"

    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda **_kw: {"ok": True, "content": "ok"})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    async with TestClient(TestServer(app)) as client:
        r_login = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "matthew", "password": pw},
        )
        assert r_login.status == 200
        headers = {"Authorization": f"Bearer {(await r_login.json())['access_token']}"}

        # Default profile must NOT absorb specialist sessions created with metadata.agent_id
        r_def = await client.get("/api/sessions?archived=exclude&limit=50&profile=default", headers=headers)
        assert r_def.status == 200
        def_ids = [s["session_id"] for s in (await r_def.json())["sessions"]]
        assert jaeger_chat in def_ids
        assert legacy_specialist not in def_ids
        assert group_room not in def_ids

        # /api/profiles/sessions must route legacy_specialist to reliability_auditor and exclude bot_room
        r_prof = await client.get("/api/profiles/sessions?archived=exclude&limit=50&profile=all", headers=headers)
        assert r_prof.status == 200
        prof_rows = (await r_prof.json())["sessions"]
        prof_by_id = {row["id"]: row for row in prof_rows}
        assert group_room not in prof_by_id, f"Group room leaked into /api/profiles/sessions: {prof_rows}"
        assert prof_by_id[legacy_specialist]["profile"] == "reliability_auditor"
        assert prof_by_id[jaeger_chat]["profile"] == "default"

        # Legacy archived agent_chat rows with reserved alias bot_id='hermes' map to 'default' (never None)
        legacy_hermes = store.create_session(
            title="Bot Chat",
            metadata={"kind": "agent_chat", "bot_id": "hermes", "archived": True},
        )["session_id"]
        store.update_session_preferences(legacy_hermes, model=None, workspace=None, archived=True)
        assert session_profile(store.get_session(legacy_hermes)) == "default"
        r_arch = await client.get("/api/sessions?archived=only&limit=50&profile=default", headers=headers)
        assert r_arch.status == 200
        arch_ids = [s["session_id"] for s in (await r_arch.json())["sessions"]]
        assert legacy_hermes in arch_ids
