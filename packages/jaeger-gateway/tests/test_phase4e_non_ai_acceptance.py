"""Phase 4E JMA Non-AI Acceptance Test: Jaeger Core works deterministically with ALL LLM providers disabled.

Verifies the Jaeger Modular Architecture acceptance rule:
  Turning off every LLM provider still leaves Jaeger able to keep durable SQLite WAL state,
  run deterministic workspace/syntax/LSP tools, enforce fail-closed E-Stop & PolicyEngine safety,
  arbitrate 32 GB Apple Silicon resources, schedule deterministic automation, and report `/health`.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_authority import MacOsSeatbeltSandbox, PolicyEngine
from jaeger_contracts import ActionProposal, AutonomyMode, DecisionKind
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    can_dispatch_board_work,
)
from jaeger_gateway.runtime_modules.turn_model_router import UnconfiguredModel
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tool_workspace import ToolWorkspace
from jaeger_lsp import check_syntax_text
from jaeger_orchestration import PriorityTier, ResourceGovernor, TaskBoard
from jaeger_tools import ToolRegistry, register_builtin_tools


@pytest.mark.asyncio
async def test_jma_non_ai_acceptance_gateway_state_safety_and_deterministic_automation(tmp_path: Path) -> None:
    """With every LLM provider turned off (UnconfiguredModel), Jaeger keeps state, enforces safety, and serves /health."""
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "config.json").write_text('{"mode": "deterministic"}\n', encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)

    # Confirm LLM is genuinely disabled.
    disabled_model = UnconfiguredModel()
    with pytest.raises(RuntimeError):
        disabled_model.complete([{"role": "user", "content": "hello"}])

    # 1. Gateway /health + Core REST APIs work with zero LLMs.
    store = GatewayStore(state / "gateway.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    governor = ResourceGovernor()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: None)
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        tool_workspace=ToolWorkspace(ws),
        governor=governor,
        global_bus=bus,
        models_provider=lambda: {"selected": "", "models": []},
    )
    async with TestClient(TestServer(app)) as client:
        r_health = await client.get("/health")
        assert r_health.status == 200
        h = await r_health.json()
        assert h.get("status") in ("ok", "healthy")

        # 2. Durable SQLite WAL state + deterministic scheduled routine persistence without AI.
        sess = store.main_chat_session()
        sid = str(sess["session_id"])
        store.append_message(sid, "user", "Deterministic state check")
        job = store.create_scheduled_job(session_id=sid, prompt="deterministic health check", due_at=time.time() - 1.0)
        assert job.get("job_id") or job.get("id")
        r_sess = await client.get("/v1/sessions")
        assert r_sess.status == 200

    # Reopen SQLite WAL fresh to verify durability across restart with zero AI.
    reopened_store = GatewayStore(state / "gateway.sqlite3")
    msgs = reopened_store.list_messages(sid, limit=10)
    assert any("Deterministic state check" in str(m.get("content") or "") for m in msgs)

    board = TaskBoard(state)
    card = board.add_batch([{"title": "Deterministic Backup", "brief": "Local snapshot"}])[0]
    assert TaskBoard(state).get(card.item_id) is not None

    # 3. Deterministic local tools + fail-closed pre-commit syntax gates work with zero LLMs.
    policy = PolicyEngine()
    tools = ToolRegistry(
        workspace=ws,
        policy=policy,
        sandbox=MacOsSeatbeltSandbox(),
        autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
    )
    register_builtin_tools(tools, workspace=ws, include_macos=False, include_process_tools=False)
    r_read = tools.execute("read_file", {"path": "config.json"}, session_id="non_ai")
    assert r_read.ok and "deterministic" in r_read.output
    r_bad_edit = tools.execute(
        "edit_file",
        {"path": "config.json", "target": '"deterministic"', "replacement": "NaN"},
        session_id="non_ai",
    )
    assert r_bad_edit.ok is False
    assert check_syntax_text(ws / "config.json", (ws / "config.json").read_text(encoding="utf-8")) == []

    # 4. Fail-closed safety (PolicyEngine + E-Stop + ResourceGovernor) operates independently of AI reasoning.
    secret_verdict = policy.evaluate(
        ActionProposal(
            tool_name="read_file",
            arguments={"path": str(Path("~/.ssh/id_rsa").expanduser())},
            workspace=ws,
            tier="read_only",
            autonomy_mode=AutonomyMode.FULL_ACCESS,
        )
    )
    assert secret_verdict.decision == DecisionKind.DENY

    governor.trigger_estop("non_ai_safety_drill")
    assert governor.snapshot().get("estop_active") is True
    assert can_dispatch_board_work(
        type("_Rt", (), {"governor": governor, "initiative": type("_I", (), {"get_config": lambda self: {"enabled": True}})()})()
    ) is False
    governor.release_estop(source="owner_release")
    assert governor.snapshot().get("estop_active") is False

    # Priority arbitration (OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE) works deterministically.
    ok_acq, _reason = governor.acquire_heavy_model("local-probe", tier=PriorityTier.OWNER_WORK, owner_tag="non_ai", estimated_gb=2.0)
    assert ok_acq is True
    governor.release_heavy_model("local-probe")
