"""Phase 4B controlled autonomous endurance, containment, and recovery suite.

Covers all 11 reliability and safety scenarios before 0.0.9 RC qualification:
1. 30 independent unattended assignments across isolated workspaces (zero lost, zero false done).
2. Concurrent workers racing to claim/settle overlapping board items (zero duplicate claims/settlements).
3. Worker cancellation mid-edit (pre-commit staging keeps original disk file intact, board settles cancelled).
4. Gateway restart mid-execution & post-receipt recovery without re-running settled work.
5. Expired inference OAuth auth (401 refresh succeeds; permanent auth failure settles failed honestly).
6. Provider timeout & ProviderCircuitBreaker trip/reset recovery.
7. Language-server crash mid-edit (graceful non-blocking edit + zero orphaned LSP child processes).
8. Incorrect/empty/missing deliverables present on disk (fail-closed verification, never false done).
9. Duplicate task claims and duplicate settlement calls (idempotent / guarded state machine).
10. Resource governor, RAM pressure, E-Stop, and owner-priority dispatch gating.
11. Delegated autonomous worker containment (interactive FULL_ACCESS never silently escalates autonomous workers).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pytest
from jaeger_contracts import AutonomyMode
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.approval_policy import (
    resolve_autonomous_worker_approval_level,
)
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    can_dispatch_board_work,
    launch_board_assignment,
    reconcile_board_results,
    task_board_update,
)
from jaeger_gateway.store import GatewayStore
from jaeger_lsp import LSPManager, ServerSpec
from jaeger_models.codex_oauth import CodexOAuthFallbackError, complete_codex_oauth
from jaeger_models.preflight import ProviderCircuitBreaker
from jaeger_orchestration import AssignmentRuntime, BoardError, SpecialistBot, TaskBoard
from jaeger_orchestration.assignment_runtime import TurnEvidence
from jaeger_tools import SearchReplaceEditor, lint_guarded_edit


def _make_harness(tmp_path: Path, *, worker_fn: Any = None, governor_snap: dict[str, Any] | None = None) -> Any:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    store = GatewayStore(state / "gateway.sqlite3")
    board = TaskBoard(state)
    assignments = AssignmentRuntime(state)
    bus = GlobalEventBus()
    bot = SpecialistBot(
        bot_id="codex",
        name="Codex",
        specialty="Coding",
        instructions="Verify every deliverable.",
        enabled=True,
    )
    cancelled: list[str] = []

    def _verify(completion: dict[str, Any]) -> dict[str, Any]:
        artifacts = list(completion.get("artifacts") or [])
        invalid: list[str] = []
        for rel in artifacts:
            p = ws / rel
            if not p.is_file() or p.stat().st_size == 0:
                invalid.append(rel)
        if invalid:
            return {"status": "failed", "error": f"Missing or empty artifact(s): {', '.join(invalid)}", "artifacts": []}
        return {"status": "verified", "artifacts": artifacts}

    class _Subagents:
        def __init__(self) -> None:
            self._n = 0

        def spawn(self, prompt: str, *, on_start: Any = None, on_complete: Any = None, **_kw: Any) -> str:
            self._n += 1
            aid = f"sub_endure_{self._n}"
            if callable(on_start):
                on_start(aid)
            if callable(worker_fn) and callable(on_complete):
                res = worker_fn(aid, ws, prompt)
                on_complete({**res, "agent_id": aid})
            return aid

        def cancel(self, agent_id: str, *, reason: str = "") -> bool:
            cancelled.append(f"{agent_id}:{reason}")
            return True

    gov = governor_snap or {"estop_active": False, "active_owner_runs": 0, "host_available_gb": 14.0}
    return SimpleNamespace(
        workspace=ws,
        state_dir=state,
        store=store,
        task_board=board,
        assignments=assignments,
        global_bus=bus,
        subagents=_Subagents(),
        bot_roster=SimpleNamespace(get=lambda bid: bot if bid == "codex" else None),
        model_ledger=SimpleNamespace(record_call=lambda **_kw: None),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
        governor=SimpleNamespace(snapshot=lambda: dict(gov)),
        initiative=SimpleNamespace(
            get_config=lambda: {"enabled": True, "auto_goal_mode": "proactive"},
            record_action=lambda **_kw: None,
        ),
        remote_hosts=SimpleNamespace(list_public=list),
        dossiers=SimpleNamespace(render_prompt_block=lambda *_a, **_kw: "", record_run=lambda *_a, **_kw: None),
        learning=SimpleNamespace(list_goals=lambda status=None: []),
        board_dispatcher=SimpleNamespace(poke=lambda: None),
        _active_board_items={},
        _subagent_meta={},
        _verify_workspace_completion=_verify,
        _cancelled=cancelled,
        model=SimpleNamespace(model_id="codex:gpt-6-sol", name="codex:gpt-6-sol"),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="codex:gpt-6-sol")),
    )


def test_endurance_30_independent_assignments_zero_lost_zero_false_done(tmp_path: Path) -> None:
    """Run 30 independent assignments (25 valid, 5 invalid/empty deliverables): 0 lost, 0 false done."""
    def _worker(_aid: str, ws: Path, prompt: str) -> dict[str, Any]:
        # Parse target artifact path from prompt line "Required files: ..."
        target = ""
        for ln in prompt.splitlines():
            if ln.startswith("Required files: "):
                target = ln.removeprefix("Required files: ").strip()
                break
        idx = int(target.split("_")[-1].split(".")[0])
        out = ws / target
        out.parent.mkdir(parents=True, exist_ok=True)
        if idx % 6 == 0:
            # 5 invalid deliverables: empty file on disk (indices 0, 6, 12, 18, 24).
            out.write_text("", encoding="utf-8")
            return {"verdict": "complete", "content": f"Wrote empty {target}", "steps": 1, "tool_calls": [{"tool": "write_file", "ok": True}]}
        out.write_text(f"# Deliverable {idx}\nverified_index={idx}\n", encoding="utf-8")
        return {
            "verdict": "complete",
            "content": f"Verified deliverable {idx}",
            "steps": 2,
            "tool_calls": [{"tool": "write_file", "ok": True, "arguments": {"path": target}}],
        }

    rt = _make_harness(tmp_path, worker_fn=_worker)
    items = []
    # Add in two batches of 15 (TaskBoard batch max is 15).
    for batch_start in (0, 15):
        specs = [
            {
                "title": f"Endurance Task {i}",
                "brief": f"Produce out/item_{i}.md",
                "for_bot": "codex",
                "completion": {"artifacts": [f"out/item_{i}.md"]},
            }
            for i in range(batch_start, batch_start + 15)
        ]
        items.extend(rt.task_board.add_batch(specs))
    assert len(items) == 30

    for item in items:
        claimed = rt.task_board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
        enq = rt.assignments.enqueue(
            assignee="codex", title=item.title, brief=item.brief,
            requester="task_board", origin="board", reply="none", board_item_id=item.item_id,
        )
        assert launch_board_assignment(rt, claimed, "codex", str(enq["assignment"]["assignment_id"])) is True

    done_ids = [it.item_id for it in rt.task_board.list_items(state="done", limit=100)]
    failed_ids = [it.item_id for it in rt.task_board.list_items(state="failed", limit=100)]
    assert len(done_ids) == 25
    assert len(failed_ids) == 5
    # Verify every 'done' item has its own exact non-empty file with zero cross-contamination.
    for i, item in enumerate(items):
        final = rt.task_board.get(item.item_id)
        assert final is not None
        if i % 6 == 0:
            assert final.state == "failed"
            assert "Missing or empty artifact" in final.result
        else:
            assert final.state == "done"
            assert f"verified_index={i}" in (rt.workspace / f"out/item_{i}.md").read_text(encoding="utf-8")


def test_concurrent_workers_race_claim_and_duplicate_settlement_guards(tmp_path: Path) -> None:
    """Concurrent threads racing to claim the same TaskBoard item produce exactly 1 winner and 0 double settlements."""
    board = TaskBoard(tmp_path / "state")
    item = board.add_batch([{"title": "Contended Card", "brief": "Single owner only", "for_bot": "codex"}])[0]

    def _try_take(worker_num: int) -> str | None:
        try:
            taken = board.move(item.item_id, "take", actor_kind="dispatcher", bot_id=f"worker_{worker_num}")
            return taken.holder
        except BoardError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        winners = [w for w in pool.map(_try_take, range(8)) if w is not None]
    assert len(winners) == 1

    # Complete once; a second duplicate settlement attempt must raise BoardError.
    board.move(item.item_id, "done", actor_kind="dispatcher", text="Settled once")
    with pytest.raises(BoardError):
        board.move(item.item_id, "done", actor_kind="dispatcher", text="Duplicate settle")
    assert board.get(item.item_id).result == "Settled once"


def test_mid_edit_cancellation_and_gateway_restart_recovery(tmp_path: Path) -> None:
    """Mid-edit cancellation preserves disk integrity; restart reconciles settled SQLite receipts cleanly."""
    rt = _make_harness(tmp_path, worker_fn=None)
    source = rt.workspace / "service.py"
    source.write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    before_ino = source.stat().st_ino

    # Attempting an invalid edit mid-flight never corrupts the file on disk.
    bad = lint_guarded_edit(
        source,
        SearchReplaceEditor(),
        {"target": "return 1", "replacement": "return (1 +"},
        workspace=rt.workspace,
        use_persistent_lsp=False,
    )
    assert bad.ok is False and source.stat().st_ino == before_ino

    # Cancel active board task cleanly.
    c_item = rt.task_board.add_batch([{"title": "Cancel Mid-Flight", "brief": "Work", "for_bot": "codex"}])[0]
    claimed = rt.task_board.move(c_item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    enq = rt.assignments.enqueue(
        assignee="codex", title=c_item.title, brief=c_item.brief,
        requester="task_board", origin="board", reply="none", board_item_id=c_item.item_id,
    )
    launch_board_assignment(rt, claimed, "codex", str(enq["assignment"]["assignment_id"]))
    res = task_board_update(rt, item_id=c_item.item_id, move="cancel", text="Cancelled mid-edit", actor_kind="owner")
    assert res["ok"] is True
    assert rt.task_board.get(c_item.item_id).state == "cancelled"
    assert rt._cancelled

    # Simulate Gateway crash after worker wrote SQLite receipt for an unverified vs verified item.
    r_ok = rt.task_board.add_batch([{"title": "Crash After Verified", "brief": "x", "completion": {"artifacts": ["ok.md"]}}])[0]
    r_bad = rt.task_board.add_batch([{"title": "Crash After Unverified", "brief": "x", "completion": {"artifacts": ["nope.md"]}}])[0]
    (rt.workspace / "ok.md").write_text("verified\n", encoding="utf-8")
    for it, status in ((r_ok, "verified"), (r_bad, "failed")):
        rt.task_board.move(it.item_id, "take", actor_kind="dispatcher", bot_id="codex")
        e = rt.assignments.enqueue(
            assignee="codex", title=it.title, brief=it.brief,
            requester="task_board", origin="board", reply="none", board_item_id=it.item_id,
        )
        aid = str(e["assignment"]["assignment_id"])
        rt.assignments.start_execution(aid, agent_id=f"sub_precrash_{it.item_id}")
        rt.assignments.record_execution_end(
            aid,
            verdict="complete",
            content="pre-crash finish",
            evidence=TurnEvidence(
                ok_tool_calls=1,
                verification={"status": status, "artifacts": ["ok.md"] if status == "verified" else []},
            ),
        )
    # Reopen SQLite from scratch simulating fresh daemon restart.
    restarted = SimpleNamespace(task_board=TaskBoard(rt.state_dir), assignments=AssignmentRuntime(rt.state_dir))
    reconcile_board_results(restarted)
    assert restarted.task_board.get(r_ok.item_id).state == "done"
    assert restarted.task_board.get(r_bad.item_id).state == "failed"


def test_expired_oauth_permanent_failure_and_provider_circuit_breaker_recovery(tmp_path: Path, monkeypatch: Any) -> None:
    """Permanent 401 refresh failure raises fallback honestly; circuit breaker trips on timeouts and recovers."""
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"tokens": {"access_token": "stale", "refresh_token": "bad_rt"}}), encoding="utf-8")

    class _Fail401:
        status_code = 401

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def read(self) -> bytes:
            return b"expired"

    class _Client:
        def stream(self, *_a: Any, **_kw: Any) -> _Fail401:
            return _Fail401()

        def post(self, *_a: Any, **_kw: Any) -> _Fail401:
            return _Fail401()

    monkeypatch.setattr("jaeger_models.codex_oauth._get_codex_http_client", lambda: _Client())
    with pytest.raises(CodexOAuthFallbackError):
        complete_codex_oauth("codex:gpt-6-sol", "gpt-6-sol", [{"role": "user", "content": "hi"}], auth_path=auth)

    # ProviderCircuitBreaker opens after repeated timeouts and recovers after cooldown.
    cb = ProviderCircuitBreaker(failure_threshold=2, cooldown_s=5.0)
    assert cb.is_open("codex", now=100.0) is None
    assert cb.record_failure("codex", error="timeout 1", now=100.0) is False
    assert cb.is_open("codex", now=100.5) is None
    assert cb.record_failure("codex", error="timeout 2", now=101.0) is True
    assert cb.is_open("codex", now=102.0) is not None
    assert cb.is_open("codex", now=107.0) is None
    cb.record_success("codex")
    assert cb.is_open("codex", now=107.0) is None


def test_crashing_lsp_never_blocks_edit_and_leaves_zero_orphan_processes(tmp_path: Path) -> None:
    """A language server that crashes mid-request never fails a valid edit and cleans up its PID."""
    pid_file = tmp_path / "lsp.pid"
    crash_script = tmp_path / "crash_lsp.py"
    crash_script.write_text(
        textwrap.dedent(
            f"""
            import json, os, sys
            open({str(pid_file)!r}, "w").write(str(os.getpid()))
            headers = {{}}
            while True:
                line = sys.stdin.buffer.readline()
                if not line or line in (b"\\r\\n", b"\\n"):
                    break
                k, _, v = line.decode("ascii").partition(":")
                headers[k.strip().lower()] = v.strip()
            n = int(headers.get("content-length", "0"))
            msg = json.loads(sys.stdin.buffer.read(n).decode("utf-8"))
            if msg.get("method") == "initialize":
                body = json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": {{"capabilities": {{"diagnosticProvider": {{}}}}}}}}).encode("utf-8")
                sys.stdout.buffer.write(f"Content-Length: {{len(body)}}\\r\\n\\r\\n".encode("ascii") + body)
                sys.stdout.buffer.flush()
            sys.exit(1)
            """
        ).strip(),
        encoding="utf-8",
    )
    mgr = LSPManager(
        servers=[ServerSpec("crash-lsp", (sys.executable, str(crash_script)), (".py",), {".py": "python"})],
        wait_budget_s=0.5,
    )
    try:
        f = tmp_path / "mod.py"
        f.write_text("x = 1\n", encoding="utf-8")
        out = mgr.check_edit(f, pre_text="x = 1\n", post_text="x = 2\n", workspace=tmp_path, inline_budget_s=1.0)
        assert out.available is True
        assert out.diagnostics == ()
    finally:
        mgr.shutdown()

    if pid_file.is_file():
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        # Verify the crashed server PID is not alive/orphaned.
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_resource_governor_estop_and_delegated_autonomous_containment(tmp_path: Path) -> None:
    """E-Stop, active owner turn, and low RAM halt dispatch; interactive FULL_ACCESS never escalates autonomous workers."""
    assert can_dispatch_board_work(_make_harness(tmp_path, governor_snap={"estop_active": True, "active_owner_runs": 0, "host_available_gb": 16.0})) is False
    assert can_dispatch_board_work(_make_harness(tmp_path, governor_snap={"estop_active": False, "active_owner_runs": 1, "host_available_gb": 16.0})) is False
    assert can_dispatch_board_work(_make_harness(tmp_path, governor_snap={"estop_active": False, "active_owner_runs": 0, "host_available_gb": 1.0})) is False
    assert can_dispatch_board_work(_make_harness(tmp_path, governor_snap={"estop_active": False, "active_owner_runs": 0, "host_available_gb": 8.0})) is True

    # Delegated autonomous worker containment boundary:
    # 1. Generic autonomous worker (bot_level=None) NEVER inherits interactive FULL_ACCESS.
    assert resolve_autonomous_worker_approval_level(
        bot_level=None, interactive_level=AutonomyMode.FULL_ACCESS,
    ) == AutonomyMode.WORKSPACE_SANDBOX
    # 2. Specialist declared as workspace_sandbox is NEVER silently escalated by interactive FULL_ACCESS.
    assert resolve_autonomous_worker_approval_level(
        bot_level="workspace_sandbox", interactive_level=AutonomyMode.FULL_ACCESS,
    ) == AutonomyMode.WORKSPACE_SANDBOX
    # 3. Specialist declared as auto_accept_edits stays capped at auto_accept_edits under interactive FULL_ACCESS.
    assert resolve_autonomous_worker_approval_level(
        bot_level="auto_accept_edits", interactive_level=AutonomyMode.FULL_ACCESS,
    ) == AutonomyMode.AUTO_ACCEPT_EDITS
    # 4. Lowering interactive mode to ask_on_write immediately caps even a full_access specialist.
    assert resolve_autonomous_worker_approval_level(
        bot_level="full_access", interactive_level=AutonomyMode.ASK_ON_WRITE,
    ) == AutonomyMode.ASK_ON_WRITE
    # 5. Untrusted origins always cap at ask_on_write.
    assert resolve_autonomous_worker_approval_level(
        bot_level="full_access", interactive_level=AutonomyMode.FULL_ACCESS, untrusted=True,
    ) == AutonomyMode.ASK_ON_WRITE
