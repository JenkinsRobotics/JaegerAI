"""Tests for status-aware assignment using ModuleStatusPort."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_contracts.status import (
    HealthState,
    ImpactReport,
    MaturityLevel,
    ModuleNode,
    ModuleStatus,
)
from jaeger_gateway.runtime_modules.assignment_coordinator import run_assignment_worker
from jaeger_gateway.runtime_modules.module_status_adapter import MODULE_STATUS_FLAG
from jaeger_gateway.runtime_modules.status_aware_assignment import (
    evaluate_assignment_status,
    pick_status_aware_specialist,
)


class _StubStatusPort:
    def __init__(self, *, failing_module: str = "jaeger-memory", require_approval: bool = False):
        self.calls = 0
        self._failing_module = failing_module
        self._require_approval = require_approval

    def list_nodes(self):
        return (
            ModuleNode(name="jaeger-memory", folder="packages/jaeger-memory"),
            ModuleNode(name="jaeger-gateway", folder="packages/jaeger-gateway"),
        )

    def status_answer(self, module=None):
        self.calls += 1
        st = ModuleStatus(
            module=self._failing_module,
            maturity=MaturityLevel.UNIT_TESTED,
            health=HealthState.FAILING,
            evidence_ids=("ev_fail_01",),
            reasons=("test_store failed",),
            degraded_by=(),
        )
        return (st,) if (module is None or module == self._failing_module) else ()

    def plan_impact(self, paths):
        self.calls += 1
        st = ModuleStatus(
            module=self._failing_module,
            maturity=MaturityLevel.UNIT_TESTED,
            health=HealthState.DEGRADED,
            evidence_ids=("ev_deg_02",),
            reasons=("dependency failing",),
            degraded_by=("jaeger-contracts",),
        )
        return ImpactReport(
            paths=tuple(paths),
            affected_modules=(self._failing_module,),
            transitive_dependents=("jaeger-gateway",),
            module_statuses=(st,),
            evidence_ids=("ev_deg_02",),
            requires_owner_approval=self._require_approval,
            approval_reasons=("touches security-sensitive module",) if self._require_approval else (),
        )


def test_flag_off_keeps_assignment_behavior_unchanged(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(MODULE_STATUS_FLAG, raising=False)
    port = _StubStatusPort()
    rt = SimpleNamespace(module_status=SimpleNamespace(service=port))

    assert evaluate_assignment_status(rt, title="Fix packages/jaeger-memory/src/jaeger_memory/store.py") is None
    bot = SimpleNamespace(bot_id="researcher", enabled=True)
    picked, adv = pick_status_aware_specialist(rt, "Investigate jaeger-memory", default_bot=bot)
    assert picked is bot
    assert adv is None
    assert port.calls == 0


def test_port_absent_when_flag_on_is_noop(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    rt = SimpleNamespace(module_status=None)
    assert evaluate_assignment_status(rt, title="Fix jaeger-memory") is None


def test_flag_on_injects_evidence_backed_advisory_and_prefers_repair_specialist(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    port = _StubStatusPort(failing_module="jaeger-memory", require_approval=True)
    researcher = SimpleNamespace(bot_id="researcher", name="Researcher", enabled=True, created_at=1.0, model_override="")
    coder = SimpleNamespace(bot_id="coder", name="Coder", enabled=True, created_at=1.0, model_override="")
    roster = SimpleNamespace(list_bots=lambda enabled_only=True: [researcher, coder])

    rt = SimpleNamespace(
        module_status=SimpleNamespace(service=port),
        bot_roster=roster,
    )

    picked, adv = pick_status_aware_specialist(
        rt,
        "Fix regression in packages/jaeger-memory/src/jaeger_memory/store.py",
        default_bot=researcher,
    )
    assert picked.bot_id == "coder"
    assert adv is not None
    assert adv["requires_owner_approval"] is True
    assert "ev_deg_02" in adv["evidence_ids"]
    assert "[Module Status Advisory (evidence-backed)]" in adv["prompt_block"]
    assert "OWNER APPROVAL REQUIRED" in adv["prompt_block"]


def test_run_assignment_worker_includes_status_advisory_when_enabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    port = _StubStatusPort(failing_module="jaeger-memory", require_approval=False)
    captured = {}

    rec = SimpleNamespace(
        assignment_id="asg-status-1",
        status="queued",
        assignee="coder",
        requester="chief",
        origin="person",
        mode="work",
        title="Repair jaeger-memory store",
        brief="Investigate failing tests in packages/jaeger-memory/src/jaeger_memory/store.py",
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
            if callable(kwargs.get("on_start")):
                kwargs["on_start"]("sub-status-1")
            return "sub-status-1"

    class _FakeAssignments:
        def get(self, aid):
            return rec
        def start_execution(self, aid, agent_id=""):
            rec.status = "running"
            rec.agent_id = agent_id
            return rec

    rt = SimpleNamespace(
        workspace=Path("/tmp"),
        store=SimpleNamespace(list_messages=lambda *a, **k: [], get_session=lambda *a, **k: None),
        assignments=_FakeAssignments(),
        subagents=_FakeSubagents(),
        module_status=SimpleNamespace(service=port),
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
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.ensure_bot_dm_session",
        lambda _rt, _assignee: "sess_bot_coder",
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.append_agent_session",
        lambda *a, **k: None,
    )

    res = run_assignment_worker(rt, "asg-status-1")
    assert res["ok"] is True
    assert "[Module Status Advisory (evidence-backed)]" in captured["task"]
    assert "ev_deg_02" in captured["task"]
    assert rt._subagent_meta["sub-status-1"]["status_advisory"]["affected_modules"] == ["jaeger-memory"]


def _bot(bot_id):
    return SimpleNamespace(bot_id=bot_id, name=bot_id, enabled=True, created_at=1.0, model_override="")


def _rt_with(monkeypatch, bots):
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    port = _StubStatusPort(failing_module="jaeger-memory")
    return SimpleNamespace(
        module_status=SimpleNamespace(service=port),
        bot_roster=SimpleNamespace(list_bots=lambda enabled_only=True: list(bots)),
    )


def test_canonical_repair_specialists_are_recognized_and_preferred(monkeypatch: pytest.MonkeyPatch):
    from jaeger_gateway.runtime_modules.status_aware_assignment import is_repair_specialist

    for rid in ("systems_principal", "coder", "rivet", "reliability_auditor", "ops", "vale"):
        assert is_repair_specialist(_bot(rid)), rid
    assert not is_repair_specialist(_bot("research_strategist"))

    research = _bot("research_strategist")
    systems = _bot("systems_principal")
    rt = _rt_with(monkeypatch, [research, systems])
    picked, adv = pick_status_aware_specialist(
        rt, "Fix the failing tests in packages/jaeger-memory/src/jaeger_memory/store.py", default_bot=research,
    )
    assert picked is systems
    assert adv is not None

    # Legacy roster + callsign repair bots are also found as repair targets.
    for repair_id in ("coder", "rivet", "vale"):
        repair = _bot(repair_id)
        rt = _rt_with(monkeypatch, [research, repair])
        picked, _ = pick_status_aware_specialist(
            rt, "Debug the crash in packages/jaeger-memory", default_bot=research,
        )
        assert picked is repair, repair_id

    # A canonical repair specialist already selected is kept.
    auditor = _bot("reliability_auditor")
    rt = _rt_with(monkeypatch, [auditor, systems])
    picked, _ = pick_status_aware_specialist(rt, "Fix packages/jaeger-memory", default_bot=auditor)
    assert picked is auditor


def test_research_task_mentioning_degraded_module_keeps_research_specialist(monkeypatch: pytest.MonkeyPatch):
    research = _bot("research_strategist")
    systems = _bot("systems_principal")
    rt = _rt_with(monkeypatch, [research, systems])
    picked, adv = pick_status_aware_specialist(
        rt,
        "Research and compare alternative designs for packages/jaeger-memory/src/jaeger_memory/store.py",
        default_bot=research,
    )
    assert picked is research
    assert adv is not None and adv["unhealthy_modules"]  # advisory still attached


def test_evaluate_assignment_status_has_no_unused_role_parameter():
    import inspect
    from jaeger_gateway.runtime_modules.status_aware_assignment import evaluate_assignment_status as fn

    assert "role" not in inspect.signature(fn).parameters
