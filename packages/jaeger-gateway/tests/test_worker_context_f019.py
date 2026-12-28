"""Regression tests for F-019: fuller bounded worker context."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import jaeger_gateway.runtime_modules.worker_context as wc_mod
from jaeger_gateway.runtime_modules.assignment_coordinator import run_assignment_worker
from jaeger_gateway.runtime_modules.subagent_delegator import _update_completed_subagent_meta
from jaeger_gateway.runtime_modules.worker_context import (
    build_bounded_history_context,
    build_prior_execution_trace,
    build_session_worker_context,
)


class _FakeStore:
    def __init__(self, messages_by_session: dict[str, list[dict]]):
        self._messages = messages_by_session

    def list_messages(self, session_id: str, limit: int = 80, latest: bool = True):
        rows = list(self._messages.get(session_id, []))
        return rows[-limit:] if latest else rows[:limit]


def test_bounded_history_preserves_early_constraint_and_recent_messages():
    messages = [
        {"role": "user", "content": "CRITICAL CONSTRAINT: Always output JSON to /tmp/out/report.json and never modify /etc/hosts."},
        {"role": "assistant", "content": "Understood, I will write JSON to /tmp/out/report.json and leave /etc/hosts untouched."},
    ]
    for i in range(1, 22):
        messages.append({"role": "user", "content": f"Intermediate step {i}: check metric value {i * 10} for subsystem alpha."})
        messages.append({"role": "assistant", "content": f"Checked metric {i}: value is {i * 10}."})
    messages.append({"role": "user", "content": "Now produce the final report using the output path we agreed on at the beginning."})

    ctx = build_bounded_history_context(messages, max_total_chars=6000, recent_count=10, drop_last=True)

    assert "[Earlier Thread Summary" in ctx
    assert "/tmp/out/report.json" in ctx
    assert "[Recent Messages]" in ctx
    assert "Intermediate step 21" in ctx
    assert len(ctx) <= 6000


def test_bounded_history_filters_running_status_and_respects_budget():
    messages = [
        {"role": "user", "content": "A" * 2000},
        {"role": "assistant", "content": "still streaming", "metadata": {"status": "running"}},
        {"role": "assistant", "content": "B" * 2000},
    ]
    ctx = build_bounded_history_context(messages, max_total_chars=1200, recent_count=4)
    assert "still streaming" not in ctx
    assert len(ctx) <= 1200
    assert "[...]" in ctx


def test_prior_execution_trace_summarizes_long_runs_instead_of_dropping_early_steps():
    messages = [
        {"role": "user", "content": "Fix bug in packages/jaeger-memory/src/jaeger_memory/store.py line 42"},
        {"role": "tool", "content": "Found failing test test_store_isolation at /repo/tests/test_store.py"},
    ]
    for i in range(20):
        messages.append({"role": "assistant", "content": f"Execution step {i}: inspecting module {i}"})
    trace = build_prior_execution_trace(messages, max_entries=8, max_total_chars=3500)
    joined = "\n".join(trace)
    assert "[Earlier Thread Summary" in joined
    assert "store.py" in joined
    assert "Execution step 19" in joined
    assert len(joined) <= 3600


def test_update_completed_subagent_meta_uses_fuller_bounded_trace():
    rt = SimpleNamespace(_subagent_meta={"agent-1": {}})
    msgs = [{"role": "user", "content": "Anchor decision: use sqlite WAL mode at /tmp/db.sqlite"}]
    msgs.extend({"role": "assistant", "content": f"Step {i} done"} for i in range(22))
    _update_completed_subagent_meta(
        rt,
        "agent-1",
        {"messages": msgs},
        summary="All done",
        status="completed",
        verdict="complete",
        steps=22,
        target_workspace=Path("/tmp"),
    )
    joined = "\n".join(rt._subagent_meta["agent-1"]["prior_transcript"])
    assert "WAL mode" in joined
    assert "Step 21 done" in joined


def test_assignment_worker_followup_receives_earlier_dm_context(monkeypatch):
    import threading

    captured = {}
    session_id = "sess_bot_coder"
    dm_messages = [
        {"role": "user", "content": "IMPORTANT: The target port must be 9443 and format must be YAML."},
        {"role": "assistant", "content": "Got it, port 9443 and YAML format."},
    ]
    for i in range(18):
        dm_messages.append({"role": "user", "content": f"Follow-up chatter {i}"})
        dm_messages.append({"role": "assistant", "content": f"Reply {i}"})
    dm_messages.append({"role": "user", "content": "Generate the config using the port and format from earlier."})

    rec = SimpleNamespace(
        assignment_id="asg-1",
        status="queued",
        assignee="coder",
        requester=session_id,
        origin="person",
        mode="work",
        title="Generate config",
        brief="Generate the config using the port and format from earlier.",
        answer="",
        outcome="",
        outcome_detail="",
        result="",
        parent_id="",
        goal_id="",
        reply="",
        depth=1,
    )
    bot = SimpleNamespace(bot_id="coder", name="Coder", enabled=True, created_at=1.0, model_override="")

    class _FakeSubagents:
        def spawn(self, task, **kwargs):
            captured["task"] = task
            return "sub-1"

    class _FakeAssignments:
        def get(self, aid):
            return rec
        def start_execution(self, aid, agent_id=""):
            rec.status = "running"
            rec.agent_id = agent_id
            return rec

    rt = SimpleNamespace(
        workspace=Path("/tmp"),
        store=_FakeStore({session_id: dm_messages}),
        assignments=_FakeAssignments(),
        subagents=_FakeSubagents(),
        _dispatch_chat_lock=threading.Lock(),
        _subagent_meta={},
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        hub=SimpleNamespace(publish=lambda *a, **k: None),
    )

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.enabled_specialist",
        lambda _rt, _assignee: bot,
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.capture_worker_route",
        lambda _rt, _bot, is_autonomous=False: {"specialist_binding": ("coder", 1.0, ""), "inherited_route": None},
    )

    res = run_assignment_worker(rt, "asg-1")
    assert res.get("ok") is True
    prompt = captured["task"]
    assert "9443" in prompt
    assert "YAML" in prompt
    assert "[Earlier Thread Summary" in prompt
    assert "Follow-up chatter 17" in prompt
    repo_root = Path(__file__).resolve().parents[3]
    assert Path(wc_mod.__file__).resolve().is_relative_to(repo_root / "packages" / "jaeger-gateway")
