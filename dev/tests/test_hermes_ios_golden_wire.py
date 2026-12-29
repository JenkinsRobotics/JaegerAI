"""Hermes iOS Golden Wire Replay Test Suite.

Deterministic, CI-safe golden wire replay suite exercising real
``create_gateway_app`` + ``PhoneListener`` / Hermes iOS bridge against
recorded iOS HTTP & WebSocket JSON-RPC payloads.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.compat.hermes.phone_transport import PhoneListener
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.dispatch import promote
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tool_workspace import ToolWorkspace

_TEST_USER = "golden-owner"
_TEST_PASS = "golden-wire-pass"
_RUNNER_IDS = frozenset({"codex", "hermes", "claude", "gemini", "grok", "omlx", "ollama"})

# Exact recorded Hermes iOS session.create payload for Dispatch home chat.
HERMES_IOS_BOT_CHAT_CREATE: dict[str, Any] = {
    "title": "Bot Chat",
    "hidden": True,
    "cols": 80,
    "source": "mobile",
    "profile": "default",
}


def _seed_phone_login(state_dir: Path) -> None:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(_TEST_PASS.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    pw_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    (state_dir / "phone-login.yaml").write_text(
        f'dashboard:\n  basic_auth:\n    username: {_TEST_USER}\n    password_hash: "{pw_hash}"\n',
        encoding="utf-8",
    )


def _build_golden_gateway_app(
    tmp_path: Path,
    *,
    exec_mode_calls: list[str] | None = None,
) -> tuple[web.Application, GatewayStore]:
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    _seed_phone_login(state_dir)

    store = GatewayStore(state_dir / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: None)
    auth = GatewayAuthPolicy(allow_loopback_unauthenticated=True)

    current_exec: dict[str, str] = {"autonomy_mode": "ask_on_write"}

    def _exec_getter() -> dict[str, Any]:
        return {"ok": True, "autonomy_mode": current_exec["autonomy_mode"]}

    def _exec_setter(*, mode: str) -> dict[str, Any]:
        current_exec["autonomy_mode"] = mode
        if exec_mode_calls is not None:
            exec_mode_calls.append(mode)
        return {"ok": True, "autonomy_mode": mode}

    def _models_provider() -> dict[str, Any]:
        return {
            "selected": "codex:gpt-6-sol",
            "models": [
                {
                    "id": "codex:gpt-6-sol",
                    "name": "ChatGPT GPT-6 Sol",
                    "provider": "codex",
                    "provider_label": "ChatGPT",
                    "is_cloud": True,
                    "available": True,
                    "billing_mode": "included",
                },
            ],
        }

    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=auth,
        tool_workspace=ToolWorkspace(ws_dir),
        models_provider=_models_provider,
        execution_mode_getter=_exec_getter,
        execution_mode_setter=_exec_setter,
    )
    return app, store


async def _login_headers(client: TestClient) -> dict[str, str]:
    resp = await client.post(
        "/auth/password-login",
        json={"provider": "basic", "username": _TEST_USER, "password": _TEST_PASS},
    )
    assert resp.status == 200, f"Hermes password login failed: {await resp.text()}"
    body = await resp.json()
    token = body["access_token"]
    assert token
    return {"Authorization": f"Bearer {token}"}


async def _ws_ticket(client: TestClient, headers: dict[str, str]) -> str:
    resp = await client.post("/api/auth/ws-ticket", headers=headers)
    assert resp.status == 200, f"ws-ticket failed: {await resp.text()}"
    return str((await resp.json())["ticket"])


async def _rpc(ws: Any, rid: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    while True:
        msg = await ws.receive()
        assert msg.type == WSMsgType.TEXT, f"Unexpected WS frame type: {msg.type}"
        frame = json.loads(msg.data)
        if str(frame.get("id")) == str(rid):
            return frame


@pytest.mark.asyncio
async def test_health_and_v1_health_return_ok_and_non_empty_machine_name(tmp_path: Path) -> None:
    """1. GET /health and GET /v1/health return ok=True and non-empty machine_name."""
    app, _store = _build_golden_gateway_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        for path in ("/health", "/v1/health"):
            resp = await client.get(path)
            assert resp.status == 200, f"{path} returned {resp.status}"
            data = await resp.json()
            assert data.get("ok") is True, f"{path} missing ok=True: {data}"
            machine_name = data.get("machine_name")
            assert isinstance(machine_name, str) and machine_name.strip(), (
                f"{path} returned empty or non-string machine_name: {machine_name!r}"
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [False, True])
async def test_profiles_list_returns_canonical_specialists_without_duplicates_or_runners(
    tmp_path: Path, configured: bool,
) -> None:
    """2. profiles.list returns canonical specialist profiles with callsigns, zero duplicates, zero runners."""
    app, _store = _build_golden_gateway_app(tmp_path)
    # Callsigns are optional owner data, not built-in role defaults. Replay both contracts.
    from jaeger_gateway import native_identity

    if configured:
        with _store._connect() as db:
            native_identity.save(db, "systems_principal", {"callsign": "Rivet"})
    async with TestClient(TestServer(app)) as client:
        headers = await _login_headers(client)
        ticket = await _ws_ticket(client, headers)

        async with client.ws_connect(f"/api/ws?ticket={ticket}") as ws:
            ready = await ws.receive_json()
            assert ready.get("params", {}).get("event") == "gateway.ready"

            frame = await _rpc(ws, 1, "profiles.list", {"include_sessions": True})
            assert "result" in frame, f"profiles.list failed: {frame}"
            profiles = frame["result"].get("profiles")
            assert isinstance(profiles, list) and len(profiles) >= 2

            names = [str(p.get("name") or "") for p in profiles]
            assert "default" in names
            assert len(names) == len(set(names)), f"Duplicate profile IDs in profiles.list: {names}"

            leaked_runners = _RUNNER_IDS.intersection(n.lower() for n in names)
            assert not leaked_runners, f"Runner entries leaked into profiles.list: {leaked_runners}"

            display_names = {str(p.get("display_name") or "").strip() for p in profiles}
            expected = "Rivet" if configured else "Systems Principal"
            assert next(p["display_name"] for p in profiles if p["name"] == "systems_principal") == expected
            assert expected in display_names, (
                f"Expected canonical specialist label {expected} in display_names, got {sorted(display_names)}"
            )


@pytest.mark.asyncio
async def test_session_create_bot_chat_resolves_dispatch_and_rejects_invalid_payloads(
    tmp_path: Path,
) -> None:
    """3. Exact Hermes iOS Bot Chat session.create resolves Dispatch home; invalid hidden/BAD keys fail closed."""
    app, store = _build_golden_gateway_app(tmp_path)
    main = store.main_chat_session()
    expected_dispatch_id = str(main["session_id"])

    async with TestClient(TestServer(app)) as client:
        headers = await _login_headers(client)
        ticket = await _ws_ticket(client, headers)

        async with client.ws_connect(f"/api/ws?ticket={ticket}") as ws:
            ready = await ws.receive_json()
            assert ready.get("params", {}).get("event") == "gateway.ready"

            # Golden Hermes iOS Bot Chat creation payload must succeed and bind to Dispatch home.
            ok_frame = await _rpc(ws, 10, "session.create", dict(HERMES_IOS_BOT_CHAT_CREATE))
            assert "error" not in ok_frame, f"Hermes iOS Bot Chat create must not fail: {ok_frame}"
            res = ok_frame["result"]
            created_sid = str(
                res.get("session_id")
                or (res.get("handle") or {}).get("session_id")
                or (res.get("session") or {}).get("id")
                or ""
            )
            assert created_sid == expected_dispatch_id, (
                f"Expected Dispatch home session {expected_dispatch_id!r}, got {res}"
            )

            # Fail-closed: hidden=True with non-"Bot Chat" title MUST be rejected (-32602).
            bad_hidden = await _rpc(
                ws,
                11,
                "session.create",
                {"title": "Secret Side Chat", "hidden": True, "cols": 80, "source": "mobile", "profile": "default"},
            )
            assert "error" in bad_hidden, f"hidden=True non-Bot Chat must fail closed: {bad_hidden}"
            assert bad_hidden["error"]["code"] == -32602

            # Fail-closed: forbidden _BAD key "model" MUST be rejected.
            bad_model = await _rpc(
                ws,
                12,
                "session.create",
                {"title": "Bot Chat", "model": "forbidden-model-override", "source": "mobile", "profile": "default"},
            )
            assert "error" in bad_model, f"Forbidden key 'model' must fail closed: {bad_model}"
            assert bad_model["error"]["code"] in (-32602, 4003)

            # Fail-closed: forbidden _BAD key "agent_id" MUST be rejected (-32602).
            bad_agent = await _rpc(
                ws,
                13,
                "session.create",
                {"title": "Bot Chat", "agent_id": "chief", "source": "mobile", "profile": "default"},
            )
            assert "error" in bad_agent, f"Forbidden key 'agent_id' must fail closed: {bad_agent}"
            assert bad_agent["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_promoted_dispatch_marked_bot_chat_hidden_home_dispatch_in_api_sessions(
    tmp_path: Path,
) -> None:
    """4. After promoting a new Dispatch session, GET /api/sessions marks it Bot Chat + hidden + is_home + is_dispatch."""
    app, store = _build_golden_gateway_app(tmp_path)
    old_dispatch_id = str(store.main_chat_session()["session_id"])
    candidate = store.create_session(title="Promoted Dispatch Candidate")
    new_dispatch_id = str(candidate["session_id"])

    promote(store, new_dispatch_id, expected=old_dispatch_id)
    assert store.dispatch_id == new_dispatch_id

    async with TestClient(TestServer(app)) as client:
        headers = await _login_headers(client)
        # Default /api/sessions hides canonical Bot Chat home so iOS doesn't duplicate it under Jaeger.
        default_resp = await client.get(
            "/api/sessions?archived=exclude&limit=50&offset=0&order=recent&profile=default",
            headers=headers,
        )
        assert default_resp.status == 200
        default_sessions = (await default_resp.json()).get("sessions") or []
        assert all(row.get("id") != new_dispatch_id for row in default_sessions), (
            f"Default /api/sessions leaked hidden Dispatch home {new_dispatch_id}: {default_sessions}"
        )

        # With include_hidden=true, /api/sessions returns promoted Dispatch marked Bot Chat + hidden + is_home + is_dispatch.
        resp = await client.get(
            "/api/sessions?archived=exclude&limit=50&offset=0&order=recent&profile=default&include_hidden=true",
            headers=headers,
        )
        assert resp.status == 200
        payload = await resp.json()
        sessions = payload.get("sessions") or []
        promoted_row = next((row for row in sessions if row.get("id") == new_dispatch_id), None)
        assert promoted_row is not None, f"Promoted Dispatch {new_dispatch_id} missing from /api/sessions: {sessions}"
        assert promoted_row["title"] == "Bot Chat"
        assert bool(promoted_row["hidden"]) is True
        assert promoted_row["is_home"] is True
        assert promoted_row["is_dispatch"] is True

        # Confirm WS session.create with Hermes iOS Bot Chat payload now resolves to the promoted Dispatch ID.
        ticket = await _ws_ticket(client, headers)
        async with client.ws_connect(f"/api/ws?ticket={ticket}") as ws:
            ready = await ws.receive_json()
            assert ready.get("params", {}).get("event") == "gateway.ready"
            frame = await _rpc(ws, 20, "session.create", dict(HERMES_IOS_BOT_CHAT_CREATE))
            assert "error" not in frame, f"Bot Chat create after promotion failed: {frame}"
            res = frame["result"]
            resolved_sid = str(
                res.get("session_id")
                or (res.get("handle") or {}).get("session_id")
                or ""
            )
            assert resolved_sid == new_dispatch_id


@pytest.mark.asyncio
async def test_api_cron_jobs_returns_real_scheduled_jobs_from_gateway_store(tmp_path: Path) -> None:
    """5. GET /api/cron/jobs returns real scheduled jobs from GatewayStore (never hardcoded [])."""
    app, store = _build_golden_gateway_app(tmp_path)
    main = store.main_chat_session()
    created = store.create_scheduled_job(
        session_id=str(main["session_id"]),
        prompt="Run morning telemetry summary",
        due_at=time.time() + 1800.0,
        metadata={"name": "Morning Telemetry", "schedule": "0 8 * * *", "profile": "default"},
    )

    # 5a. Verify via full create_gateway_app Hermes bridge route.
    async with TestClient(TestServer(app)) as client:
        headers = await _login_headers(client)
        resp = await client.get("/api/cron/jobs?profile=all", headers=headers)
        assert resp.status == 200
        jobs = await resp.json()
        assert isinstance(jobs, list) and len(jobs) == 1
        assert jobs[0]["id"] == created["job_id"]
        assert isinstance(jobs[0]["name"], str) and jobs[0]["name"].strip()
        assert jobs[0]["prompt"] == "Run morning telemetry summary"
        assert jobs[0]["enabled"] is True

    # 5b. Verify via PhoneListener.cron_jobs directly as well.
    listener = PhoneListener(store, handler=lambda _req: web.Response(text="ok"))
    listener.sessions["tok-golden"] = ("dev-golden", "bind-golden", time.time() + 3600, None)
    store.valid_chat = lambda *_args, **_kwargs: True  # type: ignore[method-assign]
    listener_app = web.Application()
    listener_app.router.add_get("/api/cron/jobs", listener.cron_jobs)
    async with TestClient(TestServer(listener_app)) as client:
        resp = await client.get("/api/cron/jobs", headers={"Authorization": "Bearer tok-golden"})
        assert resp.status == 200
        jobs = await resp.json()
        assert isinstance(jobs, list) and len(jobs) == 1
        assert jobs[0]["id"] == created["job_id"]
        assert jobs[0]["prompt"] == "Run morning telemetry summary"


@pytest.mark.asyncio
async def test_ws_rpcs_approval_pending_groups_and_config_set_hit_authoritative_stores(
    tmp_path: Path,
) -> None:
    """6. WS RPCs approval.pending, groups.create/list, and config.set hit authoritative Gateway stores."""
    exec_calls: list[str] = []
    app, store = _build_golden_gateway_app(tmp_path, exec_mode_calls=exec_calls)
    main = store.main_chat_session()
    appr = store.create_approval(str(main["session_id"]), "shell_exec", "Run release verification?")
    core_groups = CoreGroupStore(store)

    async with TestClient(TestServer(app)) as client:
        headers = await _login_headers(client)
        ticket = await _ws_ticket(client, headers)

        async with client.ws_connect(f"/api/ws?ticket={ticket}") as ws:
            ready = await ws.receive_json()
            assert ready.get("params", {}).get("event") == "gateway.ready"

            # 6a. approval.pending reads directly from GatewayStore.
            f_appr = await _rpc(ws, 30, "approval.pending", {})
            assert "result" in f_appr, f"approval.pending failed: {f_appr}"
            appr_res = f_appr["result"]
            assert appr_res["count"] >= 1
            matching_appr = next(
                (a for a in appr_res["approvals"] if a.get("approval_id") == appr["approval_id"]),
                None,
            )
            assert matching_appr is not None, f"Seeded approval missing from approval.pending: {appr_res}"
            assert matching_appr["tool_name"] == "shell_exec"

            # 6b. groups.create persists to CoreGroupStore, and groups.list reads it back.
            f_create_grp = await _rpc(
                ws,
                31,
                "groups.create",
                {"name": "Golden Wire Squad", "members": ["jaeger"]},
            )
            assert "result" in f_create_grp, f"groups.create failed: {f_create_grp}"
            grp_res = f_create_grp["result"]
            assert grp_res.get("ok") is True
            room = grp_res.get("room") or {}
            gid = str(room.get("group_id") or room.get("id") or "")
            assert gid

            persisted = core_groups.get_group(gid)
            assert persisted is not None, f"Group {gid} was not persisted in CoreGroupStore"
            assert persisted["name"] == "Golden Wire Squad"

            f_list_grp = await _rpc(ws, 32, "groups.list", {})
            assert "result" in f_list_grp, f"groups.list failed: {f_list_grp}"
            rooms = f_list_grp["result"].get("rooms") or []
            assert any(
                (r.get("group_id") == gid or r.get("id") == gid) and r.get("title") == "Golden Wire Squad"
                for r in rooms
            ), f"Created group {gid} missing from groups.list: {rooms}"

            # 6c. config.set (yolo=True and approval_mode=manual) invokes authoritative execution_mode_setter.
            f_yolo = await _rpc(ws, 33, "config.set", {"key": "yolo", "value": True})
            assert "result" in f_yolo, f"config.set yolo=True failed: {f_yolo}"
            assert f_yolo["result"].get("autonomy_mode") == "full_access"

            f_manual = await _rpc(ws, 34, "config.set", {"key": "approval_mode", "value": "manual"})
            assert "result" in f_manual, f"config.set approval_mode=manual failed: {f_manual}"
            assert f_manual["result"].get("autonomy_mode") == "ask_on_write"

            assert exec_calls == ["full_access", "ask_on_write"]
