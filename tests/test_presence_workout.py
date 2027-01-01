"""Project Presence P0 isolated verification suite.

Covers all 4 named P0 gates without activating any hardware sensors, external
devices, or live production state:
  - ``phone_contract``  (PRES-01)
  - ``skill_turn``      (PRES-02, PRES-03)
  - ``one_timer``       (PRES-05, PRES-06, PRES-07)
  - ``surface_handoff`` (PRES-04, Bluebird multi-surface rehearsal)
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.compat.hermes.phone_api_cron import register_phone_cron_routes
from jaeger_gateway.compat.hermes.phone_api_profiles_sessions import register_phone_profile_session_routes
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_catalog import parse_choice, picker
from jaeger_gateway.compat.hermes.phone_directory import PhoneDirectory
from jaeger_gateway.compat.hermes.phone_protocol import phone_result
from jaeger_gateway.compat.hermes.phone_switch import switch_local
from jaeger_gateway.compat.hermes.phone_ws_rpc_sessions import (
    handle_profiles_projects_rollback_ws_rpc,
)
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.routes_canonical_ws import CallerContext
from jaeger_gateway.routes_presence_workout import WORKOUT_SERVICE_KEY
from jaeger_gateway.runtime_modules.skill_activation_service import (
    load_unified_skill_bundle,
    search_unified_skills_impl,
)
from jaeger_gateway.runtime_modules.workout_session import (
    WorkoutConflictError,
    WorkoutSessionService,
)
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_workout import register_workout_tools
from jaeger_skills import retrieve_relevant_skills
from jaeger_tools import ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeClock:
    """Deterministic monotonic clock for exact timer math tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


async def _allow_phone_auth(_req: web.Request) -> str:
    return "dev_disposable_ios"


def _build_presence_app(
    tmp_path: Path,
    *,
    clock: _FakeClock | None = None,
    tokens: dict[str, str] | None = None,
) -> tuple[web.Application, GatewayStore, WorkoutSessionService]:
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda _sid, _prompt, _gen, _hub, _imgs: {"content": "ok"},
    )
    auth = GatewayAuthPolicy(
        tokens=tokens
        or {
            "tok_owner_web": "owner:loopback",
            "tok_owner_phone": "owner:phone:iphone_1",
            "tok_other_owner": "owner:other_user",
            "tok_guest": "guest:readonly",
        },
        allow_loopback_unauthenticated=False,
    )
    from jaeger_gateway.plugin_runtime import PluginRuntime

    plugins = PluginRuntime(store)
    plugins.install("fitness-coach")
    assert plugins.set_enabled("fitness-coach", True)["loaded"]
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, auth=auth, plugin_runtime=plugins)
    if clock is not None:
        svc = app[WORKOUT_SERVICE_KEY]
        svc._clock = clock  # noqa: SLF001 - inject deterministic clock for isolated test
    return app, store, app[WORKOUT_SERVICE_KEY]


# ── 1. phone_contract (PRES-01) ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_phone_contract_routines_sessions_projects_thinking_and_model_switch(tmp_path: Path) -> None:
    """Disposable profile verifies collapsed Routines, Codable Sessions/Projects, and thinking/model round-trip."""
    store = GatewayStore(tmp_path / "phone_contract.db")
    state = PhoneBridgeState(tmp_path)
    session = store.create_session(title="Bluebird Disposable Phone Session")
    store.append_message(session["session_id"], "user", "Set up a five-minute workout called Bluebird")

    # Seed 4 ticks of one recurring interval series -> must collapse to 1 routine with zero duplicate ticks
    base_ts = time.time() - 1800.0
    for seq in range(4):
        rec = store.create_scheduled_job(
            session_id=session["session_id"],
            prompt="Check workout reminder state",
            due_at=base_ts + seq * 300.0,
            metadata={"series_id": "series_presence_check", "interval_s": 300, "profile": "disposable_p0"},
        )
        with store._connect() as conn:  # noqa: SLF001
            conn.execute(
                "UPDATE scheduled_jobs SET status = ?, completed_at = ?, interval_s = ?, series_id = ?, fire_seq = ? WHERE job_id = ?",
                ("done" if seq < 3 else "pending", base_ts + seq * 300.0 + 1.0, 300.0, "series_presence_check", seq, rec["job_id"]),
            )

    app = web.Application()
    register_phone_cron_routes(app, require_auth=_allow_phone_auth, state=state, store=store)
    register_phone_profile_session_routes(app, require_auth=_allow_phone_auth, state=state, store=store)

    async with TestClient(TestServer(app)) as client:
        # Routines: collapsed single interval series, no duplicate ticks
        r_cron = await client.get("/api/cron/jobs?profile=all")
        assert r_cron.status == 200
        jobs = await r_cron.json()
        assert isinstance(jobs, list) and len(jobs) == 1
        assert jobs[0]["schedule"]["kind"] == "interval"
        assert jobs[0]["schedule"]["minutes"] == 5
        assert jobs[0]["repeat"]["completed"] == 3

        # Disposable profile routine creation & filtering round-trip
        r_disp_post = await client.post(
            "/api/cron/jobs",
            json={"name": "Disposable Check", "prompt": "Ping disposable profile", "schedule": "0 9 * * *", "profile": "disposable_p0"},
        )
        assert r_disp_post.status == 201
        r_disp_list = await client.get("/api/cron/jobs?profile=disposable_p0")
        assert r_disp_list.status == 200
        disp_jobs = await r_disp_list.json()
        assert len(disp_jobs) == 1 and disp_jobs[0]["profile"] == "disposable_p0"

        # Sessions: strict Codable keys including billing_base_url
        r_sess = await client.get("/api/profiles/sessions?profile=all&limit=20")
        assert r_sess.status == 200
        sess_payload = await r_sess.json()
        assert len(sess_payload["sessions"]) >= 1
        row = sess_payload["sessions"][0]
        for key in ("id", "billing_base_url", "billing_provider", "billing_mode", "cost_status", "profile_name"):
            assert key in row and isinstance(row[key], str)

    # Projects WS RPC round-trip on disposable profile
    proj_created = handle_profiles_projects_rollback_ws_rpc(
        "projects.create",
        {"name": "Bluebird Presence Test", "path": str(tmp_path)},
        store=store,
        state=state,
        workspace_root=tmp_path,
    )
    assert proj_created is not None and proj_created.get("project")
    pid = proj_created["project"]["id"]
    proj_got = handle_profiles_projects_rollback_ws_rpc(
        "projects.get",
        {"id": pid},
        store=store,
        state=state,
        workspace_root=tmp_path,
    )
    assert proj_got is not None and proj_got["project"]["name"] == "Bluebird Presence Test"

    # Thinking controls & authorized model switch round-trip + restore
    inventory = {
        "selected": "codex:gpt-6-sol",
        "models": [
            {"id": "codex:gpt-6-sol", "provider": "codex", "provider_label": "ChatGPT", "chat_capable": True, "is_cloud": True},
            {"id": "grok:grok-4.7", "provider": "grok", "provider_label": "Grok", "chat_capable": True, "is_cloud": True},
        ],
    }
    pick = picker(inventory, "codex:gpt-6-sol")
    caps = pick["providers"][0]["capabilities"]["gpt-6-sol"]
    assert caps["reasoning"] is True
    assert caps["can_disable_reasoning"] is True
    assert "none" not in caps.get("reasoning_efforts", [])
    assert parse_choice(inventory, {"value": "grok/grok-4.7 --session"}) == "grok:grok-4.7"

    class _SwitchAuth:
        def __init__(self) -> None:
            self.model = "codex:gpt-6-sol"

        def _check_session_visible(self, _caller: Any, _sid: str) -> bool:
            return True

        def _session_handle(self, row: dict[str, Any], *, caller: Any = None) -> dict[str, Any]:
            return dict(row, execution_state="idle", revision=1, execution_generation=0, model=self.model)

        def dispatch(self, method: str, params: dict[str, Any], _sub: Any, *, caller: Any = None) -> dict[str, Any]:
            assert method == "session.mutate"
            self.model = params["model"]
            return {"session_id": params["session_id"], "model": self.model}

    auth_stub = _SwitchAuth()
    directory = PhoneDirectory(store, auth_stub, lambda: {"model": "gpt-6-sol", "provider": "codex"})
    caller = CallerContext(
        "owner:phone:dev_disposable_ios",
        frozenset({"chat", "phone:approve", "phone:specialist"}),
        True,
        False,
    )

    switched = switch_local(directory, caller, "default", {"key": "model", "session_id": session["session_id"], "value": "grok-4.7 --session"}, inventory)
    assert switched["value"] == "grok:grok-4.7"
    assert auth_stub.model == "grok:grok-4.7"

    restored = switch_local(directory, caller, "default", {"key": "model", "session_id": session["session_id"], "value": "reset"}, inventory)
    assert restored["value"] == "codex:gpt-6-sol"
    assert auth_stub.model == "codex:gpt-6-sol"

    ws_list = phone_result("session.list", directory.listing(caller, "default", {"limit": 10}), hermes_wire=True)
    assert ws_list["sessions"][0]["billing_base_url"] == ""


# ── 2. skill_turn (PRES-02, PRES-03) ─────────────────────────────────────────


def test_skill_turn_natural_retrieval_loading_disabled_exclusion_and_unrelated_silence(tmp_path: Path) -> None:
    """Natural workout request retrieves skills/workout-companion/SKILL.md without naming it; disabled & unrelated stay silent."""
    stores = [("workspace", REPO_ROOT, False)]
    cache_dir = tmp_path / "skill-cache"

    # Natural request WITHOUT naming "workout-companion"
    natural_prompt = (
        "Jaeger, set up a five-minute workout. Call it Bluebird. "
        "Give me quiet cues and keep the camera off."
    )
    res = retrieve_relevant_skills(natural_prompt, stores, cache_dir=cache_dir, limit=3)
    assert res.matches, "Expected workout-companion to match natural workout prompt"
    assert res.matches[0].name == "workout-companion"
    assert res.below_threshold is False

    # Load full instructions via unified skill bundle loader
    class _RtStub:
        workspace = REPO_ROOT
        state_dir = tmp_path / "state"
        portable_core = False

    bundle = load_unified_skill_bundle(_RtStub(), name=res.matches[0].name, workspace=REPO_ROOT)
    assert bundle["name"] == "workout-companion"
    assert "Propose before starting" in bundle["procedure_data"]
    assert "camera off" in bundle["procedure_data"].lower()
    assert "Apple Watch" in bundle["procedure_data"]

    # Disabled skill exclusion (PRES-03)
    disabled_res = search_unified_skills_impl(
        _RtStub(),
        workspace=REPO_ROOT,
        query=natural_prompt,
        disabled_ids=["skill:workout-companion"],
        request_aware=True,
    )
    assert all(m["name"] != "workout-companion" for m in disabled_res["matches"])
    assert disabled_res["excluded_count"] >= 1

    # Unrelated casual request stays silent (no false skill activation)
    unrelated = retrieve_relevant_skills(
        "What is the capital of Portugal and how is pastel de nata made?",
        stores,
        cache_dir=cache_dir,
        limit=3,
    )
    assert all(m.name != "workout-companion" for m in unrelated.matches)

    # Agent workout tools execute cleanly against GatewayStore
    store = GatewayStore(tmp_path / "tools.db")

    class _ToolRt:
        portable_core = False
        default_owner_id = "owner"

        def __init__(self) -> None:
            self.store = store
            self.tools = ToolRegistry(workspace=tmp_path)

    trt = _ToolRt()
    register_workout_tools(trt, make_tool_registrar(trt))
    proposed = trt.tools.execute(
        "workout_manage",
        {"action": "propose", "title": "Bluebird", "duration_s": 300, "cue_mode": "quiet"},
    )
    assert proposed.ok is True
    proposed_data = json.loads(proposed.output)
    assert proposed_data["workout"]["phase"] == "proposed"
    assert proposed_data["workout"]["camera_enabled"] is False

    inspected = trt.tools.execute("workout_status", {"title": "Bluebird"})
    assert inspected.ok is True
    assert json.loads(inspected.output)["workout"]["title"] == "Bluebird"


# ── 3. one_timer (PRES-05, PRES-06, PRES-07) ─────────────────────────────────


def test_one_timer_state_machine_monotonic_clock_idempotency_isolation_and_recovery(tmp_path: Path) -> None:
    """Strict state machine, exact monotonic clock, duplicate action idempotency, stale rev, isolation, restart & memory."""
    clock = _FakeClock(start=500.0)
    store = GatewayStore(tmp_path / "one_timer.db")
    svc = WorkoutSessionService(store, clock=clock)
    sid = store.main_chat_session()["session_id"]

    # Create proposed workout (camera off, save_memory off by default)
    wk = svc.create_workout(
        owner_id="owner_a",
        profile="default",
        session_id=sid,
        title="Bluebird",
        duration_s=300.0,
        next_rest_s=60.0,
        cue_mode="quiet",
    )
    wid = wk["workout_id"]
    assert wk["phase"] == "proposed"
    assert wk["revision"] == 1
    assert wk["camera_enabled"] is False
    assert wk["save_memory_authorized"] is False

    # Cannot skip proposed -> active without confirming ready first
    with pytest.raises(WorkoutConflictError, match="Cannot 'start'"):
        svc.transition(wid, owner_id="owner_a", profile="default", action="start")

    # proposed -> ready -> active
    r_ready = svc.transition(wid, owner_id="owner_a", profile="default", action="ready", action_id="act_ready_1")
    assert r_ready["workout"]["phase"] == "ready"
    assert r_ready["workout"]["revision"] == 2

    r_start = svc.transition(
        wid,
        owner_id="owner_a",
        profile="default",
        action="start",
        action_id="act_start_1",
        emitter_id="desk_1",
        surface="desk",
    )
    assert r_start["workout"]["phase"] == "active"
    assert r_start["workout"]["active_cue_emitter"] == "desk_1"
    assert r_start["emitted_cue"] is True
    assert r_start["idempotent_replay"] is False
    rev_after_start = r_start["workout"]["revision"]

    # Duplicate start with same action_id -> idempotent replay, zero duplicate timer/cue, same revision
    r_start_dup = svc.transition(
        wid,
        owner_id="owner_a",
        profile="default",
        action="start",
        action_id="act_start_1",
        emitter_id="desk_2",
        surface="iphone",
    )
    assert r_start_dup["idempotent_replay"] is True
    assert r_start_dup["emitted_cue"] is False
    assert r_start_dup["workout"]["revision"] == rev_after_start
    assert r_start_dup["workout"]["active_cue_emitter"] == "desk_1"

    # Reusing same action_id for a different action raises conflict
    with pytest.raises(WorkoutConflictError, match="already committed"):
        svc.transition(wid, owner_id="owner_a", profile="default", action="pause", action_id="act_start_1")

    # Monotonic clock elapsed/remaining math while active (45s elapsed -> 255s remaining)
    clock.advance(45.0)
    live = svc.get_workout(wid, owner_id="owner_a", profile="default")
    assert live["elapsed_s"] == 45.0
    assert live["remaining_s"] == 255.0

    # Cross-owner & cross-profile isolation (even by guessed workout_id or title!)
    with pytest.raises(PermissionError):
        svc.get_workout(wid, owner_id="owner_b", profile="default")
    with pytest.raises(PermissionError):
        svc.get_workout(wid, owner_id="owner_a", profile="guest_profile")
    with pytest.raises(PermissionError):
        svc.find_by_title("Bluebird", owner_id="owner_a", profile="guest_profile")
    assert svc.list_workouts(owner_id="owner_b", profile="default") == []

    # Stale revision update rejected
    with pytest.raises(WorkoutConflictError, match="Stale revision"):
        svc.update_workout(wid, owner_id="owner_a", profile="default", expected_revision=1, next_rest_s=45.0)

    # Simulate camera toggled on before crash, then restart recovery -> paused, camera off, emitter cleared
    svc.update_workout(wid, owner_id="owner_a", profile="default", expected_revision=rev_after_start, camera_enabled=True)
    clock.advance(15.0)  # total active elapsed = 60s
    recovered_ids = svc.recover_on_restart()
    assert wid in recovered_ids
    after_restart = svc.get_workout(wid, owner_id="owner_a", profile="default")
    assert after_restart["phase"] == "paused"
    assert after_restart["camera_enabled"] is False
    assert after_restart["active_cue_emitter"] is None
    assert after_restart["remaining_s"] == 240.0

    # Time advancing while paused does NOT tick remaining_s down
    clock.advance(120.0)
    still_paused = svc.get_workout(wid, owner_id="owner_a", profile="default")
    assert still_paused["remaining_s"] == 240.0

    # Finish WITHOUT save_memory_authorized -> zero preferences retained; ended is terminal
    finished = svc.transition(wid, owner_id="owner_a", profile="default", action="finish", action_id="act_fin_1")
    assert finished["workout"]["phase"] == "ended"
    assert finished["summary"]["apple_workout_recorded"] is False
    assert finished["summary"]["memory_saved"] is False
    assert finished["summary"]["saved_preferences"] == {}
    assert svc.recall_approved_preferences(owner_id="owner_a", profile="default")["preferences"] == {}

    # Terminal ended rejects further transitions and edits
    with pytest.raises(WorkoutConflictError):
        svc.transition(wid, owner_id="owner_a", profile="default", action="resume")
    with pytest.raises(WorkoutConflictError):
        svc.update_workout(wid, owner_id="owner_a", profile="default", expected_revision=finished["workout"]["revision"], next_rest_s=30.0)

    # Cancel allowed from any open phase and is terminal
    wk2 = svc.create_workout(owner_id="owner_a", profile="default", session_id=sid, title="CancelMe", duration_s=180.0)
    cancelled = svc.transition(wk2["workout_id"], owner_id="owner_a", profile="default", action="cancel", action_id="act_c1")
    assert cancelled["workout"]["phase"] == "cancelled"
    with pytest.raises(WorkoutConflictError):
        svc.transition(wk2["workout_id"], owner_id="owner_a", profile="default", action="ready")


# ── 4. surface_handoff (PRES-04 + Full Bluebird Rehearsal) ───────────────────


@pytest.mark.asyncio
async def test_surface_handoff_full_bluebird_rehearsal_across_iphone_nexus_desk_and_web(tmp_path: Path) -> None:
    """End-to-end 5-minute Bluebird flow across iPhone -> Nexus -> Desk -> Web edit -> reconnect -> finish -> next chat."""
    clock = _FakeClock(start=2000.0)
    app, store, _svc = _build_presence_app(tmp_path, clock=clock)
    sid = store.main_chat_session()["session_id"]

    hdr_phone = {"Authorization": "Bearer tok_owner_phone", "X-Jaeger-Profile": "default"}
    hdr_web = {"Authorization": "Bearer tok_owner_web", "X-Jaeger-Profile": "default"}
    hdr_other_profile = {"Authorization": "Bearer tok_owner_web", "X-Jaeger-Profile": "other_profile"}
    hdr_other_owner = {"Authorization": "Bearer tok_other_owner", "X-Jaeger-Profile": "default"}

    async with TestClient(TestServer(app)) as client:
        # 1. Fail-closed camera guard: requesting camera_enabled=True before /v1/perception/policy grant -> 403
        r_cam_block = await client.post(
            "/v1/presence/workouts",
            headers=hdr_phone,
            json={"session_id": sid, "title": "BlockedCam", "duration_s": 300, "camera_enabled": True},
        )
        assert r_cam_block.status == 403

        # 2. iPhone proposes Bluebird: 5 min, quiet cues, camera off, opt-in save_memory_authorized
        r_create = await client.post(
            "/v1/presence/workouts",
            headers=hdr_phone,
            json={
                "session_id": sid,
                "title": "Bluebird",
                "duration_s": 300,
                "next_rest_s": 60,
                "cue_mode": "quiet",
                "camera_enabled": False,
                "save_memory_authorized": True,
                "surface": "iphone",
            },
        )
        assert r_create.status == 201
        wk = (await r_create.json())["workout"]
        wid = wk["workout_id"]
        assert wk["title"] == "Bluebird"
        assert wk["duration_s"] == 300.0
        assert wk["cue_mode"] == "quiet"
        assert wk["camera_enabled"] is False
        assert wk["phase"] == "proposed"

        # 3. Nexus opens same conversation/workout and verifies exact parity, then marks ready
        r_nexus = await client.get(f"/v1/presence/workouts/{wid}", headers=hdr_web)
        assert r_nexus.status == 200
        nexus_wk = (await r_nexus.json())["workout"]
        assert (nexus_wk["title"], nexus_wk["duration_s"], nexus_wk["cue_mode"], nexus_wk["camera_enabled"], nexus_wk["owner_id"]) == (
            "Bluebird",
            300.0,
            "quiet",
            False,
            "owner",
        )
        r_ready = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_web,
            json={"action": "ready", "action_id": "bluebird_ready", "expected_revision": nexus_wk["revision"], "surface": "nexus"},
        )
        assert r_ready.status == 200
        rev = (await r_ready.json())["workout"]["revision"]

        # 4. Desk Droid starts Bluebird, then mid-sentence interrupt pauses at +60s
        r_start = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_web,
            json={
                "action": "start",
                "action_id": "bluebird_start",
                "expected_revision": rev,
                "emitter_id": "desk_droid_1",
                "surface": "desk",
            },
        )
        assert r_start.status == 200
        start_body = await r_start.json()
        assert start_body["workout"]["phase"] == "active"
        assert start_body["workout"]["active_cue_emitter"] == "desk_droid_1"
        rev = start_body["workout"]["revision"]

        clock.advance(60.0)
        r_pause = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_web,
            json={"action": "pause", "action_id": "bluebird_pause", "expected_revision": rev, "surface": "desk"},
        )
        assert r_pause.status == 200
        pause_wk = (await r_pause.json())["workout"]
        assert pause_wk["phase"] == "paused"
        assert pause_wk["remaining_s"] == 240.0
        rev = pause_wk["revision"]

        # 5. Web edits next_rest_s=45 while paused; stale revision rejected with 409
        r_stale = await client.patch(
            f"/v1/presence/workouts/{wid}",
            headers=hdr_web,
            json={"expected_revision": rev - 1, "next_rest_s": 90, "surface": "web"},
        )
        assert r_stale.status == 409

        r_patch = await client.patch(
            f"/v1/presence/workouts/{wid}",
            headers=hdr_web,
            json={"expected_revision": rev, "next_rest_s": 45, "surface": "web"},
        )
        assert r_patch.status == 200
        patched_wk = (await r_patch.json())["workout"]
        assert patched_wk["next_rest_s"] == 45.0
        assert patched_wk["phase"] == "paused"
        rev = patched_wk["revision"]

        # Desk reads saved state by title -> answers 45 seconds from committed authority
        r_desk_read = await client.get("/v1/presence/workouts?title=Bluebird", headers=hdr_web)
        assert r_desk_read.status == 200
        assert (await r_desk_read.json())["workout"]["next_rest_s"] == 45.0

        # 6. Desk resumes + duplicate resume retry -> single timer, single emitter, no extra cue
        r_res1 = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_web,
            json={"action": "resume", "action_id": "bluebird_resume_1", "expected_revision": rev, "emitter_id": "desk_droid_1", "surface": "desk"},
        )
        assert r_res1.status == 200
        res1_body = await r_res1.json()
        assert res1_body["emitted_cue"] is True
        assert res1_body["idempotent_replay"] is False
        rev = res1_body["workout"]["revision"]

        r_res_dup = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_web,
            json={"action": "resume", "action_id": "bluebird_resume_1", "expected_revision": rev, "emitter_id": "desk_droid_1", "surface": "desk"},
        )
        assert r_res_dup.status == 200
        res_dup_body = await r_res_dup.json()
        assert res_dup_body["idempotent_replay"] is True
        assert res_dup_body["emitted_cue"] is False
        assert res_dup_body["workout"]["revision"] == rev

        # 7. Phone reconnects across Wi-Fi -> cellular using since_revision -> zero replayed audio cues!
        clock.advance(30.0)
        r_reconn = await client.post(
            f"/v1/presence/workouts/{wid}/emitter",
            headers=hdr_phone,
            json={"emitter_id": "iphone_1", "surface": "iphone", "since_revision": 2},
        )
        assert r_reconn.status == 200
        reconn = await r_reconn.json()
        assert reconn["active_cue_emitter"] == "iphone_1"
        assert reconn["previous_emitter"] == "desk_droid_1"
        assert reconn["replayed_audio_cues"] == []
        assert all(ev["event_type"] != "workout.audio_cue" for ev in reconn["state_events"])
        assert reconn["workout"]["phase"] == "active"
        assert reconn["workout"]["remaining_s"] == 210.0

        # 8. Separate Apple TV external playback status NEVER conflates with local coaching phase
        r_tv = await client.patch(
            f"/v1/presence/workouts/{wid}",
            headers=hdr_phone,
            json={
                "expected_revision": rev,
                "external_playback": {"provider": "apple_fitness_plus", "tv_state": "paused", "confirmed": False},
                "surface": "iphone",
            },
        )
        assert r_tv.status == 200
        tv_wk = (await r_tv.json())["workout"]
        assert tv_wk["phase"] == "active"
        assert tv_wk["external_playback"]["tv_state"] == "paused"
        rev = tv_wk["revision"]

        # 9. Finish from Phone (plus duplicate finish retry) -> single summary, apple_workout_recorded=False
        r_fin = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_phone,
            json={"action": "finish", "action_id": "bluebird_finish_1", "expected_revision": rev, "surface": "iphone"},
        )
        assert r_fin.status == 200
        fin_body = await r_fin.json()
        assert fin_body["workout"]["phase"] == "ended"
        assert fin_body["workout"]["active_cue_emitter"] is None
        assert fin_body["workout"]["camera_enabled"] is False
        assert fin_body["summary"]["apple_workout_recorded"] is False
        assert fin_body["summary"]["reminders_created"] == 0
        assert fin_body["summary"]["memory_saved"] is True
        assert fin_body["summary"]["saved_preferences"] == {"cue_mode": "quiet", "next_rest_s": 45.0}

        r_fin_dup = await client.post(
            f"/v1/presence/workouts/{wid}/transition",
            headers=hdr_phone,
            json={"action": "finish", "action_id": "bluebird_finish_1", "surface": "iphone"},
        )
        assert r_fin_dup.status == 200
        assert (await r_fin_dup.json())["idempotent_replay"] is True

        # 10. Next conversation: approved preference recalled for owner/default; denied for other profile/owner
        r_prefs = await client.get("/v1/presence/workouts/preferences", headers=hdr_web)
        assert r_prefs.status == 200
        assert (await r_prefs.json())["preferences"] == {"cue_mode": "quiet", "next_rest_s": 45.0}

        r_other_get = await client.get(f"/v1/presence/workouts/{wid}", headers=hdr_other_profile)
        assert r_other_get.status == 403
        r_other_title = await client.get("/v1/presence/workouts?title=Bluebird", headers=hdr_other_profile)
        assert r_other_title.status == 403
        r_other_prefs = await client.get("/v1/presence/workouts/preferences", headers=hdr_other_profile)
        assert r_other_prefs.status == 200
        assert (await r_other_prefs.json())["preferences"] == {}

        r_other_owner = await client.get(f"/v1/presence/workouts/{wid}", headers=hdr_other_owner)
        assert r_other_owner.status == 403
