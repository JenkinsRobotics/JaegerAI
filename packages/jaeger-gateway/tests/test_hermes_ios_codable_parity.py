"""Strict Hermes iOS Swift-Codable contract parity test suite.

Prevents regressions where the official Hermes iOS app fails to decode JSON
from Jaeger (e.g., ``DecodingError.keyNotFound("billing_base_url")``,
``GET /api/cron/jobs`` returning a dict instead of a list, or ``config.set``
rejecting overlapping bare model names or ``--session`` flags).

Every assertion below is derived directly from Hermes Agent's actual wire
contracts (``persistence/conversation/sessions.py``, ``web_routers/cron.py``,
``web_routers/skills.py``, ``hermes_cli/model_switch.py``).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.phone_api_cron import register_phone_cron_routes
from jaeger_gateway.phone_api_profiles_sessions import register_phone_profile_session_routes
from jaeger_gateway.phone_api_skills import register_phone_skill_routes
from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_catalog import parse_choice, picker
from jaeger_gateway.phone_directory import PhoneDirectory
from jaeger_gateway.phone_protocol import phone_result
from jaeger_gateway.phone_switch import switch_local
from jaeger_gateway.phone_transport import PhoneListener
from jaeger_gateway.routes_canonical_ws import CallerContext
from jaeger_gateway.store import GatewayStore

# Exact Hermes `SESSION_ROW_COLUMNS` minus `COMPACT_EXCLUDED_COLUMNS` & `_SESSION_LIST_HEAVY_FIELDS`
HERMES_SESSION_REQUIRED_STR_KEYS = (
    "id",
    "source",
    "created_source",
    "user_id",
    "session_key",
    "chat_id",
    "chat_type",
    "model",
    "billing_provider",
    "billing_base_url",
    "billing_mode",
    "cost_status",
    "cost_source",
    "title",
    "last_activity_description",
    "last_activity_provenance",
    "profile",
    "profile_name",
    "transport_profile",
    "preview",
)
HERMES_SESSION_REQUIRED_INT_KEYS = (
    "runtime_revision",
    "runtime_generation",
    "expiry_finalized",
    "message_count",
    "tool_call_count",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "api_call_count",
    "compression_fallback_streak",
    "compression_ineffective_count",
    "compression_overload_streak",
    "rewind_count",
    "hidden",
    "auto_archived",
    "transcript_revision",
)
HERMES_SESSION_REQUIRED_FLOAT_KEYS = (
    "started_at",
    "last_active",
    "last_activity_at",
    "estimated_cost_usd",
    "actual_cost_usd",
)
HERMES_SESSION_REQUIRED_BOOL_KEYS = (
    "archived",
    "pinned",
    "unread",
    "is_active",
    "is_default_profile",
)
HERMES_SESSION_REQUIRED_NULLABLE_KEYS = (
    "display_name",
    "origin_json",
    "parent_session_id",
    "ended_at",
    "end_reason",
    "cwd",
    "git_branch",
    "git_repo_root",
    "pricing_version",
    "title_source",
    "handoff_state",
    "handoff_platform",
    "handoff_error",
    "compression_failure_cooldown_until",
    "compression_failure_error",
    "compression_recovery_deadline",
    "last_read_at",
    "tool_names",
    "prompt_cache_clock",
    "project_id",
    "thread_id",
)


def _assert_hermes_codable_session_row(row: dict[str, Any], *, surface: str) -> None:
    for key in HERMES_SESSION_REQUIRED_STR_KEYS:
        assert key in row, f"{surface}: missing required str key {key!r}"
        assert isinstance(row[key], str), f"{surface}: {key!r} must be str, got {type(row[key]).__name__}"
    for key in HERMES_SESSION_REQUIRED_INT_KEYS:
        assert key in row, f"{surface}: missing required int key {key!r}"
        assert type(row[key]) is int, f"{surface}: {key!r} must be int, got {type(row[key]).__name__}"
    for key in HERMES_SESSION_REQUIRED_FLOAT_KEYS:
        assert key in row, f"{surface}: missing required float key {key!r}"
        assert isinstance(row[key], (int, float)) and not isinstance(row[key], bool), (
            f"{surface}: {key!r} must be number, got {type(row[key]).__name__}"
        )
    for key in HERMES_SESSION_REQUIRED_BOOL_KEYS:
        assert key in row, f"{surface}: missing required bool key {key!r}"
        assert isinstance(row[key], bool), f"{surface}: {key!r} must be bool, got {type(row[key]).__name__}"
    for key in HERMES_SESSION_REQUIRED_NULLABLE_KEYS:
        assert key in row, f"{surface}: missing required nullable key {key!r}"


async def _allow_auth(_req: web.Request) -> str:
    return "dev_ios"


@pytest.mark.asyncio
async def test_all_session_endpoints_satisfy_strict_hermes_codable_keys(tmp_path: Path) -> None:
    """GET /api/sessions, /api/profiles/sessions, /sidebar, /{id}, and WS session.list all pass strict Codable."""
    store = GatewayStore(tmp_path / "codable.db")
    state = PhoneBridgeState(tmp_path)
    s1 = store.create_session(title="iOS Codable Session")
    store.append_message(s1["session_id"], "user", "hello jaeger")
    store.append_message(s1["session_id"], "assistant", "ready")

    class _AuthStub:
        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return dict(row, execution_state="idle", revision=1, execution_generation=0)

    directory = PhoneDirectory(store, _AuthStub(), lambda: {"model": "gpt-6-sol", "provider": "codex"})
    caller = CallerContext("owner:phone:dev_ios", frozenset({"chat", "phone:approve", "phone:specialist"}), True, False)

    def _session_list(_did: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert method == "session.list"
        return directory.listing(caller, "default", params)

    _session_list.directory = directory  # type: ignore[attr-defined]

    class _Listener(PhoneListener):
        specialist_access = True

        async def authenticated(self, _token: str) -> str:
            return "dev_ios"

    listener = _Listener(store=store, handler=None, session_list=_session_list)
    app = web.Application()
    app.router.add_get("/api/sessions", listener.list_sessions)
    register_phone_profile_session_routes(app, require_auth=_allow_auth, state=state, store=store)

    async with TestClient(TestServer(app)) as client:
        r_sess = await client.get("/api/sessions?archived=exclude&limit=50&offset=0&order=recent&profile=default")
        assert r_sess.status == 200
        d_sess = await r_sess.json()
        assert len(d_sess["sessions"]) >= 1
        _assert_hermes_codable_session_row(d_sess["sessions"][0], surface="GET /api/sessions")

        r_ps = await client.get("/api/profiles/sessions?profile=all&limit=20")
        assert r_ps.status == 200
        d_ps = await r_ps.json()
        _assert_hermes_codable_session_row(d_ps["sessions"][0], surface="GET /api/profiles/sessions")

        r_sb = await client.get("/api/profiles/sessions/sidebar?recents_profile=all&recents_limit=20")
        assert r_sb.status == 200
        d_sb = await r_sb.json()
        _assert_hermes_codable_session_row(d_sb["recents"]["sessions"][0], surface="GET /api/profiles/sessions/sidebar")

        r_det = await client.get(f"/api/sessions/{s1['session_id']}")
        assert r_det.status == 200
        d_det = await r_det.json()
        _assert_hermes_codable_session_row(d_det, surface="GET /api/sessions/{id}")

    ws_wire = phone_result("session.list", directory.listing(caller, "default", {"limit": 20}), hermes_wire=True)
    _assert_hermes_codable_session_row(ws_wire["sessions"][0], surface="WS session.list")


@pytest.mark.asyncio
async def test_routines_and_skills_match_hermes_ios_array_codable_schema(tmp_path: Path) -> None:
    """GET /api/cron/jobs and GET /api/skills return strict Hermes JSON arrays with ISO dates and schedule dicts."""
    store = GatewayStore(tmp_path / "routines.db")
    state = PhoneBridgeState(tmp_path)
    main = store.main_chat_session()
    store.create_scheduled_job(
        session_id=main["session_id"],
        prompt="Morning digest check",
        due_at=time.time() + 3600.0,
        metadata={"name": "Morning Digest", "schedule": "0 8 * * *", "profile": "default"},
    )

    app = web.Application()
    register_phone_cron_routes(app, require_auth=_allow_auth, state=state, store=store)
    register_phone_skill_routes(
        app,
        require_auth=_allow_auth,
        state=state,
        skills_provider=lambda: [{"name": "clean-code", "security_verdict": "safe"}],
    )

    async with TestClient(TestServer(app)) as client:
        r_cron = await client.get("/api/cron/jobs?profile=all")
        assert r_cron.status == 200
        jobs = await r_cron.json()
        assert isinstance(jobs, list), f"GET /api/cron/jobs must return JSON array, got {type(jobs).__name__}"
        assert len(jobs) == 1
        job = jobs[0]
        assert isinstance(job["id"], str) and job["id"]
        assert isinstance(job["name"], str)
        assert isinstance(job["prompt"], str)
        assert isinstance(job["schedule"], dict)
        assert set(job["schedule"].keys()) >= {"kind", "expr", "display"}
        assert isinstance(job["schedule_display"], str)
        assert isinstance(job["repeat"], dict) and {"times", "completed"} <= set(job["repeat"].keys())
        assert isinstance(job["enabled"], bool)
        assert job["state"] in {"scheduled", "paused", "completed", "error"}
        assert isinstance(job["skills"], list)
        assert isinstance(job["failure_streak"], int)
        assert isinstance(job["next_run_at"], str) and "T" in job["next_run_at"]
        assert isinstance(job["created_at"], str) and "T" in job["created_at"]
        assert "latest_execution" in job and "live_execution" in job

        r_skills = await client.get("/api/skills")
        assert r_skills.status == 200
        skills = await r_skills.json()
        assert isinstance(skills, list) and len(skills) == 1
        sk = skills[0]
        assert {"name", "description", "category", "enabled", "locked", "usage", "provenance"} <= set(sk.keys())


def test_ios_model_switch_handles_overlapping_providers_flags_and_reset(tmp_path: Path) -> None:
    """Every model advertised by model.options switches cleanly via config.set even without provider or with --session."""
    store = GatewayStore(tmp_path / "switch.db")
    s1 = store.create_session(title="Switch Thread")

    class _AuthStub:
        def __init__(self) -> None:
            self.current_model = "codex:gpt-6-sol"

        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return dict(row, execution_state="idle", revision=1, execution_generation=0, model=self.current_model)

        def dispatch(self, method: str, params: dict[str, Any], _sub: Any, *, caller: Any = None) -> dict[str, Any]:
            assert method == "session.mutate"
            self.current_model = params["model"]
            return {"session_id": params["session_id"], "model": self.current_model}

    inventory = {
        "selected": "codex:gpt-6-sol",
        "models": [
            {"id": "codex:gpt-6-sol", "provider": "codex", "provider_label": "ChatGPT (Subscription)", "chat_capable": True, "is_cloud": True},
            {"id": "codex:gpt-5.6-sol", "provider": "codex", "provider_label": "ChatGPT (Subscription)", "chat_capable": True, "is_cloud": True},
            {"id": "grok:gpt-6-sol", "provider": "grok", "provider_label": "Grok (Subscription)", "chat_capable": True, "is_cloud": True},
            {"id": "grok:gpt-5.6-sol", "provider": "grok", "provider_label": "Grok (Subscription)", "chat_capable": True, "is_cloud": True},
            {"id": "grok:grok-4.7", "provider": "grok", "provider_label": "Grok (Subscription)", "chat_capable": True, "is_cloud": True},
            {"id": "agy-acp:gemini-4-neon-high", "provider": "agy-acp", "provider_label": "Antigravity ACP (Warm)", "chat_capable": True, "is_cloud": True},
            {"id": "agy-gemini:gemini-4-neon-high", "provider": "agy-gemini", "provider_label": "Gemini (Antigravity)", "chat_capable": True, "is_cloud": True},
            {"id": "agy-acp:claude-opus-5-5-high", "provider": "agy-acp", "provider_label": "Antigravity ACP (Warm)", "chat_capable": True, "is_cloud": True},
            {"id": "agy-claude:claude-opus-5-5-high", "provider": "agy-claude", "provider_label": "Claude (Antigravity)", "chat_capable": True, "is_cloud": True},
        ],
    }

    auth = _AuthStub()
    directory = PhoneDirectory(store, auth, lambda: {"model": "gpt-6-sol", "provider": "codex"})
    caller = CallerContext("owner:phone:dev_ios", frozenset({"chat", "phone:approve", "phone:specialist"}), True, False)

    # Every bare model, explicit provider flag, and --session/--reasoning flag must resolve cleanly
    pick = picker(inventory, "codex:gpt-6-sol")
    for prov in pick["providers"]:
        for model_name in prov["models"]:
            assert parse_choice(inventory, {"value": model_name})
            assert parse_choice(inventory, {"value": f"{model_name} --session"})
            assert parse_choice(inventory, {"value": f"{model_name} --provider {prov['slug']} --session"})

    # Exact iPhone wire payload: only key, session_id, value (no provider!)
    r_gpt = switch_local(directory, caller, "default", {"key": "model", "session_id": s1["session_id"], "value": "gpt-5.6-sol"}, inventory)
    assert r_gpt["value"] == "codex:gpt-5.6-sol"

    r_gem = switch_local(directory, caller, "default", {"key": "model", "session_id": s1["session_id"], "value": "gemini-4-neon-high --session"}, inventory)
    assert r_gem["value"] == "agy-acp:gemini-4-neon-high"

    r_grok = switch_local(directory, caller, "default", {"key": "model", "session_id": s1["session_id"], "value": "grok-4.7"}, inventory)
    assert r_grok["value"] == "grok:grok-4.7"

    # Server Default / reset + Fast / Approve toggles
    r_reset = switch_local(directory, caller, "default", {"key": "model", "session_id": s1["session_id"], "value": "reset"}, inventory)
    assert r_reset["value"] == "codex:gpt-6-sol"

    r_fast = switch_local(directory, caller, "default", {"key": "fast", "session_id": s1["session_id"], "value": "on"}, inventory)
    assert r_fast["key"] == "fast"

    # Hermes slash notation (`provider/model`), `--no-fast`, and `-900k` fallback resolve cleanly
    assert parse_choice(inventory, {"value": "codex/gpt-6-sol"}) == "codex:gpt-6-sol"
    assert parse_choice(inventory, {"value": "openai-codex/gpt-6-sol --no-fast"}) == "codex:gpt-6-sol"
    assert parse_choice(inventory, {"value": "gpt-6-sol-900k --provider openai"}) == "codex:gpt-6-sol"
    assert parse_choice(inventory, {"value": "xai/grok-4.7 --no-reasoning"}) == "grok:grok-4.7"

    # Thinking slider capabilities never emit "none" as a slider stop and include full GPT-6 ladder
    codex_caps = pick["providers"][0]["capabilities"]["gpt-6-sol"]
    assert codex_caps["reasoning"] is True
    assert codex_caps["can_disable_reasoning"] is True
    assert "none" not in codex_caps.get("reasoning_efforts", [])
    assert codex_caps["reasoning_efforts"] == ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]


@pytest.mark.asyncio
async def test_routines_collapse_series_and_match_hermes_interval_schema(tmp_path: Path) -> None:
    """Multiple historical ticks in one recurring series collapse into a single Hermes routine."""
    store = GatewayStore(tmp_path / "series.db")
    state = PhoneBridgeState(tmp_path)
    main = store.main_chat_session()
    base_ts = time.time() - 3600.0
    for seq in range(5):
        rec = store.create_scheduled_job(
            session_id=main["session_id"],
            prompt="Workforce watchdog: Jaeger watches Hermes",
            due_at=base_ts + seq * 600.0,
            metadata={"series_id": "series_watchdog_1", "interval_s": 600},
        )
        with store._connect() as conn:
            conn.execute(
                "UPDATE scheduled_jobs SET status = ?, completed_at = ?, interval_s = ?, series_id = ?, fire_seq = ? WHERE job_id = ?",
                ("done" if seq < 4 else "cancelled", base_ts + seq * 600.0 + 1.0, 600.0, "series_watchdog_1", seq, rec["job_id"]),
            )

    app = web.Application()
    register_phone_cron_routes(app, require_auth=_allow_auth, state=state, store=store)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/api/cron/jobs?profile=all")
        assert resp.status == 200
        jobs = await resp.json()
        assert isinstance(jobs, list) and len(jobs) == 1
        job = jobs[0]
        assert job["schedule"]["kind"] == "interval"
        assert job["schedule"]["minutes"] == 10
        assert job["repeat"]["completed"] == 4
        assert job["state"] in {"scheduled", "paused", "completed", "disabled"}
        assert job["last_status"] in {"ok", "error", None}
        for key in (
            "profile_name",
            "hermes_home",
            "scheduler_heartbeat_age_s",
            "external_scheduler",
            "last_run_silent",
            "paused_at",
            "paused_reason",
            "failure_deliver",
            "canonical_completions",
        ):
            assert key in job, f"Missing Hermes CronJob key {key!r}"


@pytest.mark.asyncio
async def test_standalone_sessions_fallback_includes_billing_base_url(tmp_path: Path) -> None:
    """Standalone GET /api/sessions fallback emits full Hermes Codable keys including billing_base_url."""
    from jaeger_gateway.compat.hermes.routes_hermes_iphone_bridge import _standalone_account_routes

    store = GatewayStore(tmp_path / "standalone.db")
    store.create_session(title="Fallback Thread")

    class _FakeReq:
        path = "/api/sessions"
        method = "GET"

    resp = await _standalone_account_routes(
        _FakeReq(),  # type: ignore[arg-type]
        path="/api/sessions",
        method="GET",
        rev="1",
        basic={"username": "matthew"},
        has_basic=True,
        store=store,
        fallback_tokens={},
        auth_user=lambda: {"user_id": "owner"},
    )
    assert resp is not None and resp.status == 200
    import json
    payload = json.loads(resp.text)
    assert len(payload["sessions"]) >= 1
    _assert_hermes_codable_session_row(payload["sessions"][0], surface="Standalone GET /api/sessions")
