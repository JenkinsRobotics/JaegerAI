"""Amendment B: End-to-end Core Agent Reliability Contract test suite.

Verifies all 9 core agent reliability invariants against real Jaeger Gateway,
Loop, Skills, Tools, Checkpoints, and Orchestration primitives:
1. Accurate runtime model/provider awareness
2. Conversational settings discovery & modification
3. Effective vs configured settings distinction
4. Automatic skill discovery & selection
5. Tool discovery (Direct/Deferred/Hidden, append-only prefix, domain routing)
6. Background task execution & parent/child delegation integrity
7. Task checkpointing & crash/restart recovery
8. Cancellation & mid-task steering
9. Independent verification receipt before reporting completion
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from jaeger_checkpoints import ShadowCheckpointStore
from jaeger_gateway.checkpoints import build_heuristic_checkpoints
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT, RunCoordinator
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.settings_capability_truth import detect_setting_source
from jaeger_gateway.runtime_modules.settings_control_service import (
    apply_settings_change,
    diff_saved_vs_running,
    explain_active_route,
    inspect_settings,
    rollback_settings,
)
from jaeger_gateway.runtime_modules.task_continuity import resolve_turn_toolset_and_context
from jaeger_gateway.runtime_modules.turn_context_builder import volatile_turn_tail
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.work_completion import verify_workspace_completion
from jaeger_loop.interrupt import AgentInterrupted, CancelScope, interruptible_call
from jaeger_loop.verification_receipt import TurnVerificationReceipt
from jaeger_orchestration import AssignmentRuntime, BoardError, TaskBoard
from jaeger_skills.index import build_skills_index_prompt, discover_safe_skill_entries
from jaeger_tools import ToolDiscoverySession, ToolRouter, ToolVisibility


@dataclass
class _ContractRoutingConfig:
    primary: str = "chatgpt:gpt-5.4"
    primary_pinned: bool = True
    reasoning_effort: str = "medium"
    fallback: str = "omlx:qwen3-4b"
    coding_model: str = "chatgpt:gpt-5.4"
    research_model: str = ""
    background: str = "omlx:qwen3-4b"
    vision: str = ""
    routing_mode: str = "primary_fallback"
    jev_decider_model: str = ""
    jev_local_model: str = "omlx:qwen3-4b"
    jev_cloud_model: str = "chatgpt:gpt-5.4"
    jev_min_confidence: float = 0.7
    jev_sensitive_local_only: bool = True
    daily_cloud_budget_usd: float = 10.0
    autonomous_cloud_budget_usd: float = 2.0
    overnight_local_first: bool = True
    quiet_start_hour: int = 23
    quiet_end_hour: int = 7
    ram_pressure_cloud_threshold_pct: float = 82.0
    provider_error_circuit_threshold: int = 3

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class _ContractRoutingStore:
    def __init__(self) -> None:
        self._cfg = _ContractRoutingConfig()

    def load(self) -> _ContractRoutingConfig:
        return self._cfg

    def update(self, **kwargs: Any) -> _ContractRoutingConfig:
        for k, v in kwargs.items():
            if v is not None and hasattr(self._cfg, k):
                setattr(self._cfg, k, v)
        return self._cfg


class _ContractPrefsStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._sessions: dict[str, dict[str, Any]] = {}
        with self._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS nexus_preferences (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self._db_path))

    def set_session_meta(self, session_id: str, metadata: dict[str, Any]) -> None:
        self._sessions[session_id] = {"session_id": session_id, "metadata": dict(metadata)}

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        return self._sessions.get(session_id)


def _make_settings_runtime(tmp_path: Path) -> SimpleNamespace:
    routing = _ContractRoutingStore()
    store = _ContractPrefsStore(tmp_path / "contract_settings.sqlite3")
    events: list[tuple[str, dict[str, Any]]] = []
    bus = SimpleNamespace(events=events, publish=lambda name, payload: events.append((name, payload)))
    rt = SimpleNamespace(
        state_dir=tmp_path,
        routing=routing,
        store=store,
        global_bus=bus,
        model=SimpleNamespace(model_id="chatgpt:gpt-5.4", name="chatgpt:gpt-5.4"),
        _autonomy_mode=SimpleNamespace(value="balanced"),
        _elevated_mode=False,
        sandbox=SimpleNamespace(name="workspace_write"),
        _boot_app_version="0.0.9",
        _boot_git_commit="abc123456",
        nudges=SimpleNamespace(consume_hint=lambda _sid: ""),
        subagents=SimpleNamespace(list_agents=lambda **_kw: []),
        task_board=SimpleNamespace(list_items=lambda **_kw: []),
        check_backs=SimpleNamespace(list_items=lambda **_kw: []),
        mailbox=SimpleNamespace(drain=lambda _sid: []),
    )
    rt._build_active_model = lambda explicit_model_id=None, **_kw: SimpleNamespace(
        model_id=explicit_model_id or routing.load().primary,
        name=explicit_model_id or routing.load().primary,
    )
    return rt


def test_1_runtime_model_and_provider_awareness(tmp_path: Path) -> None:
    rt = _make_settings_runtime(tmp_path)
    tail = volatile_turn_tail(
        rt,
        "sess_jaeger_chat",
        "Which model and provider are active right now?",
        active_model_info={
            "model_id": "omlx:qwen3-4b",
            "provider": "omlx",
            "route": "session_override",
            "saved_primary": "chatgpt:gpt-5.4",
            "reasoning_effort": "high",
        },
    )
    assert "Active turn model: omlx:qwen3-4b" in tail
    assert "provider=omlx" in tail and "route=session_override" in tail
    assert "reasoning_effort=high" in tail
    assert "saved_primary=chatgpt:gpt-5.4 (differs from active turn model)" in tail

    rt.model = SimpleNamespace(model_id="openai:gpt-5.4", name="openai:gpt-5.4")
    rt.routing.update(primary="openai:gpt-5.4")
    route_exp = explain_active_route(rt)
    assert route_exp["ok"] is True
    assert route_exp["running_now"]["active_model_id"] == "openai:gpt-5.4"
    assert route_exp["running_now"]["active_provider"] == "openai"

    tok = ACTIVE_RUN_CONTEXT.set({
        "session_id": "sess_jaeger_chat",
        "owner_local": True,
        "active_model_info": {
            "model_id": "omlx:qwen3-4b",
            "provider": "omlx_local",
            "route": "session_override",
            "saved_primary": "openai:gpt-5.4",
            "reasoning_effort": "high",
        },
    })
    try:
        live_exp = explain_active_route(rt)
        assert live_exp["running_now"]["active_model_id"] == "omlx:qwen3-4b"
        assert live_exp["running_now"]["active_provider"] == "omlx_local"
        assert live_exp["running_now"]["active_route"] == "session_override"
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)


def test_2_conversational_settings_discovery_modification_and_rollback(tmp_path: Path) -> None:
    rt = _make_settings_runtime(tmp_path)
    snap = inspect_settings(rt, section="all")
    assert snap["ok"] is True
    assert {"reasoning_effort", "appearance.theme"}.issubset(snap["configurable_schema"])

    assert apply_settings_change(rt, {"openai_api_key": "sk-forbidden"})["status_code"] == 403
    gated = apply_settings_change(rt, {"daily_cloud_budget_usd": 45.0})
    assert gated["ok"] is False and gated["requires_approval"] is True

    upd = apply_settings_change(
        rt,
        {"model": "chatgpt:gpt-6.3-astra", "reasoning_effort": "high", "appearance.theme": "light"},
        reason="contract verification update",
    )
    assert upd["ok"] is True and upd["verified"] is True and upd["mismatches"] == []
    assert upd["running_now"]["active_model_id"] == "chatgpt:gpt-6.3-astra"
    assert upd["saved_routing"]["reasoning_effort"] == "high"
    assert {"settings.updated", "models.updated"}.issubset({e[0] for e in rt.global_bus.events})

    rb = rollback_settings(rt, revision_id=upd["revision_id"])
    assert rb["ok"] is True and rb["verified"] is True
    assert rb["running_now"]["active_model_id"] == "chatgpt:gpt-5.4"
    assert rb["saved_routing"]["reasoning_effort"] == "medium"


def test_3_effective_vs_configured_settings_distinction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt = _make_settings_runtime(tmp_path)
    rt.store.set_session_meta("sess_custom", {"model": "omlx:qwen3-4b"})
    tok = ACTIVE_RUN_CONTEXT.set({
        "session_id": "sess_custom",
        "owner_local": True,
        "active_model_info": {
            "model_id": "omlx:qwen3-4b",
            "provider": "omlx",
            "route": "session_override",
            "saved_primary": "chatgpt:gpt-5.4",
            "reasoning_effort": "high",
        },
    })
    try:
        snap = inspect_settings(rt, section="all", session_id="sess_custom")
        assert snap["ok"] is True
        assert snap["running_now"]["active_model_id"] == "omlx:qwen3-4b"
        assert snap["saved_routing"]["primary"] == "chatgpt:gpt-5.4"
        diff = diff_saved_vs_running(rt, session_id="sess_custom")
        assert diff["ok"] is True and diff["in_sync"] is False
        assert any(d["field"] == "model" for d in diff["differences"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)

    monkeypatch.setenv("JAEGER_DAILY_CLOUD_BUDGET_USD", "25.0")
    source_info = detect_setting_source(
        "daily_cloud_budget_usd", saved_value=10.0, default_value=5.0
    )
    assert source_info["source"] == "environment"
    assert source_info["env_var"] == "JAEGER_DAILY_CLOUD_BUDGET_USD"
    assert source_info["env_override_present"] is True


def test_4_automatic_skill_discovery_and_query_selection(tmp_path: Path) -> None:
    ws_skills = tmp_path / "workspace" / "skills"
    for name, desc, body in (
        (
            "sqlite-wal-recovery",
            "Recover and verify SQLite WAL databases and inspect integrity after crashes.",
            "## Procedure\n1. Run PRAGMA integrity_check on the SQLite WAL database.\n"
            "2. Verify pending obligations and claimed jobs.\n3. Capture verification receipt.\n",
        ),
        (
            "cad-mesh-export",
            "Export watertight STL and STEP meshes for 3D printing tolerances.",
            "## Procedure\n1. Inspect manifold edges.\n2. Export binary STL.\n3. Verify dimensions.\n",
        ),
        (
            "auto-other-tool-spam",
            "general workflow using shell",
            "Select an authorized tool and verify the result.\n",
        ),
    ):
        (ws_skills / name).mkdir(parents=True)
        (ws_skills / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\n{body}", encoding="utf-8"
        )

    stores = [("workspace", ws_skills, False)]
    entries = discover_safe_skill_entries(stores, cache_dir=tmp_path / "skill_cache")
    assert {e.name for e in entries} == {"sqlite-wal-recovery", "cad-mesh-export"}

    block = build_skills_index_prompt(
        stores, query="recover SQLite WAL database integrity after a crash", cache_dir=tmp_path / "skill_cache"
    )
    assert "<available_skills>" in block
    assert block.index("sqlite-wal-recovery") < block.index("cad-mesh-export")


def test_5_tool_discovery_tiers_prefix_cache_and_continuity(tmp_path: Path) -> None:
    router = ToolRouter()
    router.register("read_file", visibility=ToolVisibility.DIRECT, read_only=True)
    router.register("web_search", visibility=ToolVisibility.DEFERRED, read_only=True)
    router.register("internal_secret_dump", visibility=ToolVisibility.HIDDEN, read_only=True)

    assert router.can_dispatch("read_file") is True
    assert router.can_dispatch("internal_secret_dump") is False
    assert router.promote("internal_secret_dump") is False
    assert router.promote("web_search") is True
    assert {t.name for t in router.direct_tools()} == {"read_file", "web_search"}

    disc = ToolDiscoverySession(base_tools=["read_file", "shell"])
    assert disc.activate(["web_search", "read_file", "git_diff"]) == ["web_search", "git_diff"]
    assert disc.active_names() == ("read_file", "shell", "web_search", "git_diff")

    store = GatewayStore(tmp_path / "tools.sqlite3")
    sid = store.main_chat_session()["session_id"]
    avail = ("read_file", "edit_file", "shell", "jaeger_settings_inspect", "jaeger_settings_update", "tool_search")
    plan1, _, task1 = resolve_turn_toolset_and_context(
        store=store, session_id=sid, prompt="Fix the bug in app.py and run pytest",
        turn_workspace=tmp_path, available_tools=avail, guest=False, needs_target=False,
    )
    assert "coding_workspace" in plan1.domains and task1 is not None

    plan_shift, _, task_shift = resolve_turn_toolset_and_context(
        store=store, session_id=sid, prompt="New topic: what LLM model are you using right now?",
        turn_workspace=tmp_path, available_tools=avail, guest=False, needs_target=False,
    )
    assert task_shift is None and "settings_runtime" in plan_shift.domains


def test_6_background_task_execution_and_delegation_integrity(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "bg.sqlite3")
    owner = store.main_chat_session()["session_id"]
    hub = SessionEventHub()

    def _worker(_sid: str, prompt: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        assert "Compile nightly metrics" in prompt
        (tmp_path / "metrics.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
        return {"ok": True, "verdict": "complete", "content": "Metrics compiled."}

    coord = RunCoordinator(store=store, hub=hub, executor=_worker)
    job = store.create_scheduled_job(
        session_id=owner, prompt="Compile nightly metrics", due_at=1,
        metadata={"completion": {"artifacts": ["metrics.json"]}},
    )
    runtime = SimpleNamespace(
        store=store, governor=SimpleNamespace(snapshot=dict), hub=hub,
        _scheduler_stop=SimpleNamespace(is_set=lambda: False), coordinator=coord, workspace=tmp_path,
        _verify_workspace_completion=lambda spec: verify_workspace_completion(tmp_path, spec),
    )
    try:
        ModularGatewayRuntime._dispatch_due_scheduled_job(runtime)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = store.get_scheduled_job(job["job_id"])
            if cur and cur["status"] == "done":
                break
            time.sleep(0.02)
        settled = store.get_scheduled_job(job["job_id"])
        assert settled is not None and settled["status"] == "done"
        assert json.loads(settled["result_json"])["verification"]["status"] == "verified"
        assert any("(verified)" in m["content"] for m in store.list_messages(owner))
    finally:
        coord.close()

    assign = AssignmentRuntime(tmp_path / "assign")
    parent = assign.enqueue(assignee="chief", title="Parent", brief="Ship release")["assignment"]["assignment_id"]
    child = assign.enqueue(
        assignee="worker", title="Child", brief="Run check", parent_id=parent, required_for_parent=True
    )["assignment"]["assignment_id"]
    assign.start_execution(parent)
    assign.start_execution(child)
    assign.record_execution_end(parent, verdict="complete", content="Delegated")
    assign.record_execution_end(child, verdict="blocked", content="Build failed")
    assign.start_execution(parent)
    end = assign.record_execution_end(parent, verdict="complete", content="Claiming done")["assignment"]
    assert end["status"] == "failed" and end["outcome"] == "dependency_failed"


def test_7_task_checkpointing_and_interrupted_run_recovery(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "module.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")

    cp_store = ShadowCheckpointStore(tmp_path / "checkpoints")
    cp1 = cp_store.snapshot(ws, label="initial")
    assert not (ws / ".git").exists()
    target.write_text("VALUE = 999\n", encoding="utf-8")
    diff_txt = cp_store.diff(ws, cp1.checkpoint_id)
    assert "-VALUE = 1" in diff_txt and "+VALUE = 999" in diff_txt
    assert cp_store.restore(ws, cp1.checkpoint_id)["ok"] is True
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"

    db_path = tmp_path / "recover.sqlite3"
    store1 = GatewayStore(db_path)
    sid = store1.main_chat_session()["session_id"]
    store1.admit_request(sid, "Long migration task", request_id="req_interrupted_1")
    store1.settle_request("req_interrupted_1", "running", {"tool_receipts": []})
    store1.admit_request(sid, "Queued follow-up task", request_id="req_queued_2")
    del store1

    store2 = GatewayStore(db_path)
    store2.recover_interrupted_runs()
    req1 = store2.get_request("req_interrupted_1")
    req2 = store2.get_request("req_queued_2")
    assert req1 is not None and req1["status"] == "failed"
    assert req2 is not None and req2["status"] == "interrupted"
    assert any("Gateway restarted during this run" in m["content"] for m in store2.list_messages(sid))

    cps = build_heuristic_checkpoints(
        [
            {"id": 1, "role": "user", "content": "ok", "created_at": 100.0},
            {"id": 2, "role": "user", "content": "Design Jaeger SQLite WAL backup manifest", "created_at": 110.0},
            {"id": 3, "role": "user", "content": "Organize Apple Mail inbox triage rules", "created_at": 4000.0},
        ],
        existing=[{"id": "cp_pin", "message_id": 2, "title": "Pinned WAL Plan", "project": "Storage", "pinned": True}],
    )
    assert any(c["pinned"] and c["title"] == "Pinned WAL Plan" for c in cps["checkpoints"])
    assert len(cps["checkpoints"]) == 2


def test_8_cancellation_and_mid_task_steering(tmp_path: Path) -> None:
    parent = CancelScope()
    child_a, child_b = parent.child(), parent.child()
    child_a.cancel("child_a_stop")
    assert child_a.is_cancelled is True and parent.is_cancelled is False and child_b.is_cancelled is False
    with pytest.raises(AgentInterrupted):
        interruptible_call(lambda: time.sleep(0.5), child_a.event, poll_interval=0.01)
    parent.cancel("owner_abort")
    assert child_b.is_cancelled is True

    store = GatewayStore(tmp_path / "steer.sqlite3")
    sid = store.main_chat_session()["session_id"]
    hub = SessionEventHub()
    started = threading.Event()
    received_steer: list[str] = []
    coord_holder: dict[str, RunCoordinator] = {}

    def _steerable_worker(session_id: str, _prompt: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        started.set()
        mb = coord_holder["coord"].get_active_mailbox(session_id)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if mb is not None and hasattr(mb, "drain"):
                msgs = mb.drain()
                if msgs:
                    received_steer.extend(str(getattr(m, "text", getattr(m, "content", m))) for m in msgs)
                    break
            time.sleep(0.01)
        return {"ok": True, "verdict": "complete", "content": "steered_done"}

    coord = RunCoordinator(store=store, hub=hub, executor=_steerable_worker)
    coord_holder["coord"] = coord
    try:
        _rid1, fut1 = coord.submit(sid, "Primary long task", multitask_strategy="enqueue")
        assert started.wait(timeout=3.0)
        rid2, fut2 = coord.submit(sid, "Queued follow-up to cancel", multitask_strategy="enqueue")
        assert coord.cancel_queued(sid, rid2) is True
        assert fut2.result(timeout=2.0)["verdict"] == "cancelled"

        active_gen = coord.active_generation(sid)
        stale = coord.steer(sid, "ignored", expected_generation=active_gen + 99)
        assert stale["ok"] is False and stale["mode"] == "stale_generation"

        steered = coord.steer(sid, "Focus only on failing unit tests")
        assert steered["ok"] is True and steered["steered"] is True
        assert fut1.result(timeout=4.0)["ok"] is True
        assert any("Focus only on failing unit tests" in s for s in received_steer)
    finally:
        coord.close()


def test_9_independent_verification_receipt_before_completion(tmp_path: Path) -> None:
    receipt = TurnVerificationReceipt(workspace=tmp_path)
    receipt.record_tool("edit_file", {"path": "src/service.py"}, ok=True)
    assert receipt.unverified_edits == ["src/service.py"] and receipt.unit_tests_passed is False

    receipt.record_tool("shell", {"command": "pytest -q tests/test_service.py"}, ok=False, returncode=1)
    assert receipt.unit_tests_passed is False
    receipt.record_tool("shell", {"command": "pytest -q tests/test_service.py"}, ok=True, returncode=0)
    assert receipt.unit_tests_passed is True and receipt.live_verified is False

    # Post-test edit invalidates prior test pass via edit_epoch ratchet.
    receipt.record_tool("write_file", {"path": "src/service.py"}, ok=True)
    assert receipt.unit_tests_passed is False

    receipt.record_tool("shell", {"command": "pytest -q tests/test_service.py"}, ok=True, returncode=0)
    receipt.record_tool("shell", {"command": "python scripts/check_health.py"}, ok=True, returncode=0)
    receipt.record_tool(
        "shell", {"command": "curl -fsS http://127.0.0.1:8790/health"},
        ok=True, returncode=0, output="ok commit=deadbeef1",
    )
    snap = receipt.to_dict()
    assert snap["unit_tests_passed"] and snap["health_checks_passed"] and snap["probe_command_succeeded"]
    assert not snap["live_verified"] and snap["live_commit"] is None
    assert snap["probe_reported_commit"] == "deadbeef1"

    board = TaskBoard(tmp_path / "board")
    first, second = board.add_batch([
        {"key": "gen", "title": "Generate artifact", "completion": {"artifacts": ["deliverable.md"]}},
        {"title": "Publish summary", "needs": ["gen"]},
    ])
    board.move(first.item_id, "take", bot_id="worker")
    with pytest.raises(BoardError) as exc:
        board.move(first.item_id, "done", actor_kind="bot", actor_id="worker", text="All done!")
    assert exc.value.code == "board_unverified" and board.get(second.item_id).state == "waiting"

    (tmp_path / "deliverable.md").write_text("# Verified Deliverable\n", encoding="utf-8")
    check = verify_workspace_completion(tmp_path, first.completion)
    assert check["status"] == "verified" and len(check["artifacts"][0]["sha256"]) == 64
    board.move(first.item_id, "done", verification=check)
    assert board.get(second.item_id).state == "ready"
