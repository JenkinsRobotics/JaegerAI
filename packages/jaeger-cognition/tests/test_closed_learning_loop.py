"""End-to-end tests for model-backed ClosedLearningLoop (CB-018, D-03, D-04) and D10/D11 bridge."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_cognition import (
    AutoDreamEngine,
    CapabilityGapDetector,
    ClosedLearningLoop,
    InitiativeEngine,
    default_independent_verifier,
    draft_skill_from_gap,
    sanitize_research_query,
)
from jaeger_orchestration.deep_research import DeepResearchEngine
from jaeger_skills.skill_sandbox_probe import sandbox_probe_skill


def _make_evidence(**kwargs: Any) -> Any:
    """Construct Evidence with empty evidence_id so status-lane content-derivation works, with 27e3c56c8 fallback."""
    from jaeger_contracts import Evidence

    ev = Evidence(evidence_id="", **kwargs)
    if not ev.evidence_id:
        ev = Evidence(evidence_id=f"ev_{kwargs['module']}_{kwargs['producer']}", **kwargs)
    return ev


class _FakeLearningModel:
    """Deterministic ModelPort test double for research synthesis, skill drafting, and independent verification."""

    def __init__(
        self,
        *,
        verify_pass: bool = True,
        verify_raw: str | None = None,
        draft_override: str | None = None,
        include_script: bool = False,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._verify_pass = verify_pass
        self._verify_raw = verify_raw
        self._draft_override = draft_override
        self._include_script = include_script

    @property
    def name(self) -> str:
        return "fake-learning-model"

    def complete(self, messages: Sequence[Mapping[str, Any]], **_kwargs: Any) -> dict[str, Any]:
        sys_txt = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        usr_txt = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        role_tag = "other"
        if "independent, skeptical security and quality reviewer" in sys_txt:
            role_tag = "verifier"
            self.calls.append({"role": role_tag, "system": sys_txt, "user": usr_txt})
            if self._verify_raw is not None:
                return {"content": self._verify_raw}
            payload = {
                "passed": self._verify_pass,
                "checks": {
                    "addresses_gap": self._verify_pass,
                    "grounded_in_research": self._verify_pass,
                    "actionable_procedure": self._verify_pass,
                    "sandbox_clean": True,
                },
                "reasons": [] if self._verify_pass else ["procedure_insufficient"],
            }
            return {"content": json.dumps(payload)}
        if "writing a concise, concrete JaegerAI SKILL.md playbook" in sys_txt:
            role_tag = "drafter"
            self.calls.append({"role": role_tag, "system": sys_txt, "user": usr_txt})
            if self._draft_override is not None:
                return {"content": self._draft_override}
            slug = "gap-synthesized"
            for ln in usr_txt.splitlines():
                if ln.startswith("Gap Slug: "):
                    slug = ln.split(": ", 1)[1].strip()
                    break
            script_block = ""
            if self._include_script:
                script_block = "\n```python\nprint('sandbox-practice-ok')\n```\n"
            md = (
                f"---\nname: {slug}\ndescription: Synthesized remediation playbook for {slug}\n"
                "tags:\n  - autodream\n  - capability-gap\n---\n\n"
                f"# {slug}\n\n## Problem Statement\nAddresses the observed failure pattern.\n\n"
                "## Observed Failure Evidence\n- Captured from runtime failure records.\n\n"
                "## Procedure\n1. Configure the recommended setting from the research synthesis [1].\n"
                "2. Validate pagination or concurrency behavior before retrying [1].\n"
                f"{script_block}\n## Verification\n- Re-run the targeted test suite and confirm zero errors.\n\n"
                "## Citations\n- [1] Primary Technical Documentation\n"
            )
            return {"content": md}
        role_tag = "research"
        self.calls.append({"role": role_tag, "system": sys_txt, "user": usr_txt})
        if "Generate " in usr_txt and "web search queries" in usr_txt:
            return {"content": "sqlite wal concurrency busy_timeout"}
        return {"content": "## Executive Summary\nEnable WAL mode and busy_timeout for concurrent SQLite writers [1].\n"}


def test_detect_from_status_gaps_defaults_timestamp_to_now_d11() -> None:
    detector = CapabilityGapDetector(min_occurrences=3)
    proposals = detector.detect_from_status_gaps(
        [
            {
                "gap_id": "gap_1",
                "module": "jaeger-finance",
                "kind": "failing_module",
                "summary": "jaeger-finance unit tests failing",
                "severity": "high",
                "evidence_ids": ["ev_1"],
            }
        ]
    )
    assert len(proposals) == 1
    assert proposals[0].evidence.first_seen_at > 1_700_000_000.0
    assert proposals[0].evidence.last_seen_at > 1_700_000_000.0


def test_sanitize_research_query_strips_private_paths_emails_and_draft_prefix() -> None:
    q = sanitize_research_query(
        {
            "title": "Draft skill: jaeger-finance",
            "summary": "Failing tests at /Users/matthew/secret/file.py for bob@example.com sk-1234567890abcdef",
        }
    )
    assert "Draft" not in q
    assert "/Users/" not in q
    assert "bob@example.com" not in q
    assert "sk-1234567890abcdef" not in q
    assert "jaeger-finance" in q


def test_non_skill_types_and_missing_model_stay_proposals_without_fabricating(tmp_path: Path) -> None:
    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    loop_no_research = ClosedLearningLoop(ad, research_fn=None, model=_FakeLearningModel())
    out_plan = loop_no_research.run_for_proposal(
        {"proposal_id": "p_plan", "type": "objective_plan", "cluster_key": "multi_step", "title": "Multi-step plan"}
    )
    assert out_plan.stage == "proposal_only"
    out_no_res = loop_no_research.run_for_proposal(
        {"proposal_id": "p_skill", "type": "skill_draft", "cluster_key": "sqlite_wal", "title": "SQLite WAL"}
    )
    assert out_no_res.stage == "proposal_only_no_research"

    loop_no_model = ClosedLearningLoop(ad, research_fn=lambda _q: {"sources": [{"title": "T", "snippet": "S"}]}, model=None)
    out_no_model = loop_no_model.run_for_proposal(
        {"proposal_id": "p_skill2", "type": "skill_draft", "cluster_key": "sqlite_wal", "title": "SQLite WAL"}
    )
    assert out_no_model.stage == "proposal_only_no_model"
    assert ad.list_proposals() == []


def test_model_backed_loop_end_to_end_with_sandbox_practice_independent_verify_and_approval(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )
    fake_model = _FakeLearningModel(verify_pass=True, include_script=True)
    research_engine = DeepResearchEngine(
        search_fn=lambda q, lim: {
            "provider": "ddgs",
            "results": [
                {
                    "title": "SQLite WAL Mode",
                    "url": "https://sqlite.org/wal.html",
                    "snippet": "Enable PRAGMA journal_mode=WAL and busy_timeout for concurrent writers.",
                }
            ],
        },
        fetch_fn=lambda url: "Use PRAGMA journal_mode=WAL and PRAGMA busy_timeout=5000 for SQLite concurrency.",
        model=fake_model,
    )
    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda topic: research_engine.run(topic, max_queries=1, max_sources=2, fetch_pages=True, save=False),
        model=fake_model,
    )
    proposal = {
        "proposal_id": "cap_wal_1",
        "type": "skill_draft",
        "cluster_key": "sqlite_wal",
        "title": "SQLite WAL Concurrency",
        "summary": "Database locked under concurrent writes.",
        "suggested_artifact": {"source": "capability-gap", "evidence_ids": ["ev_wal_1"]},
        "evidence": {
            "occurrence_count": 3,
            "failure_patterns": ["OperationalError: database is locked"],
            "trigger_intents": ["Persist concurrent turn receipts"],
        },
    }
    outcome = loop.run_for_proposal(proposal)
    assert outcome.verified is True
    assert outcome.stage == "ready_for_promotion"
    assert outcome.status == "pending"
    assert saved_skills == []  # Owner approval still required

    # Verify separate drafter and verifier model calls happened
    roles = [c["role"] for c in fake_model.calls]
    assert "drafter" in roles
    assert "verifier" in roles
    drafter_call = next(c for c in fake_model.calls if c["role"] == "drafter")
    assert "Executive Summary" in drafter_call["user"]  # Research synthesis passed to drafter
    assert "OperationalError: database is locked" in drafter_call["user"]  # Gap evidence passed to drafter
    verifier_call = next(c for c in fake_model.calls if c["role"] == "verifier")
    assert "embedded_1.py" in verifier_call["user"]  # Real sandbox practice script execution passed to verifier

    # Receipt persisted and preserved across re-verification
    verified = ad.verify_proposal_for_promotion(outcome.proposal_id)
    assert verified["ok"] is True
    row = next(r for r in ad.list_proposals(status=None) if r["proposal_id"] == outcome.proposal_id)
    receipt = json.loads(row["sandbox_report_json"])
    assert receipt["independent_verification"]["passed"] is True
    assert receipt["independent_verification"]["checks"]["independent_model_review"] is True

    # Owner approval promotes the skill
    approved = ad.approve_proposal(outcome.proposal_id)
    assert approved["ok"] is True
    assert len(saved_skills) == 1


def test_independent_verifier_fails_closed_on_missing_model_unparseable_or_rejection(tmp_path: Path) -> None:
    sample_md = "---\nname: gap-x\ndescription: Valid skill playbook for testing independent verification\n---\n\n# gap-x\n\n## Procedure\n1. Apply the cited fix carefully [1].\n2. Re-run tests to confirm.\n"
    research = {"sources": [{"title": "Doc", "url": "https://example.com", "excerpt": "Details."}]}
    sb = {"verdict": "PASS", "safe": True}

    # 1. No model -> fail closed
    v_none = default_independent_verifier(sample_md, research, sb, model=None)
    assert v_none.passed is False
    assert "verifier_model_unavailable" in v_none.reasons

    # 2. Unparseable output -> fail closed
    v_bad = default_independent_verifier(sample_md, research, sb, model=_FakeLearningModel(verify_raw="looks good to me!"))
    assert v_bad.passed is False
    assert "verifier_unparseable_output" in v_bad.reasons

    # 3. Verifier rejects -> blocked before approvable
    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda _q: research,
        model=_FakeLearningModel(verify_pass=False),
    )
    out = loop.run_for_proposal({"proposal_id": "p_rej", "type": "skill_draft", "cluster_key": "rej", "title": "Reject me"})
    assert out.verified is False
    assert out.status == "blocked"
    assert ad.approve_proposal(out.proposal_id)["ok"] is False


def test_friction_proposals_route_through_learning_loop_without_duplicates(tmp_path: Path) -> None:
    entries = [
        SimpleNamespace(scope="decision_log", tags=["reflexion", "sqlite"], content="OperationalError: database is locked on turn 1"),
        SimpleNamespace(scope="decision_log", tags=["reflexion", "sqlite"], content="OperationalError: database is locked on turn 2"),
    ]
    learning = SimpleNamespace(generalized_entries=lambda scope="decision_log", limit=60: entries if scope == "decision_log" else [])
    ad = AutoDreamEngine(tmp_path / "state", learning_store=learning, skill_probe_fn=sandbox_probe_skill)
    fake_model = _FakeLearningModel(verify_pass=True)
    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda _q: {"markdown": "## Synthesis\nUse WAL mode [1].", "sources": [{"title": "SQLite", "url": "https://sqlite.org/wal.html", "excerpt": "PRAGMA journal_mode=WAL"}]},
        model=fake_model,
    )
    res1 = ad.run_cycle(learning_loop=loop)
    assert res1["proposals_created"] == 1
    rows = ad.list_proposals(status=None)
    assert len(rows) == 1
    assert rows[0]["slug"] == "autodream-sqlite"
    assert rows[0]["kind"] == "capability_gap_skill"
    assert json.loads(rows[0]["sandbox_report_json"])["independent_verification"]["passed"] is True

    # Second cycle must NOT create a duplicate proposal for the same friction bucket
    res2 = ad.run_cycle(learning_loop=loop)
    assert res2["proposals_created"] == 0
    assert len(ad.list_proposals(status=None)) == 1


def test_learning_loop_approval_bypass_is_blocked_without_independent_verification_receipt(tmp_path: Path) -> None:
    saved: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda n, m: saved.append((n, m)) or n,
        skill_probe_fn=sandbox_probe_skill,
    )
    sub = ad.submit_skill_proposal(
        slug="gap-bypass-test",
        title="Bypass attempt",
        content_md="---\nname: gap-bypass-test\ndescription: test\n---\n# gap-bypass-test\nBody\n",
        kind="status_learning_gap",
        verify=False,
    )
    pid = sub["proposal_id"]
    assert ad.verify_proposal_for_promotion(pid)["ok"] is False
    assert ad.approve_proposal(pid)["ok"] is False
    assert saved == []


def test_citation_original_indices_and_capped_research_attempts(tmp_path: Path) -> None:
    from jaeger_cognition.learning_loop_model import extract_research_sources

    sources = extract_research_sources(
        {
            "sources": [
                {"title": "Empty", "url": "https://example.com/empty", "snippet": ""},
                {"title": "SQLite WAL", "url": "https://sqlite.org/wal.html", "excerpt": "Enable PRAGMA journal_mode=WAL."},
            ]
        }
    )
    assert len(sources) == 1
    assert sources[0]["index"] == "2"  # original index kept so report citations still match

    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    calls = {"n": 0}

    def failing_research(_topic: str) -> dict[str, Any]:
        calls["n"] += 1
        raise RuntimeError("offline")

    loop = ClosedLearningLoop(ad, research_fn=failing_research, model=_FakeLearningModel())
    proposals = [{"proposal_id": f"p{i}", "type": "skill_draft", "cluster_key": f"gap_{i}", "title": f"Gap {i}"} for i in range(5)]
    outcomes = loop.run_batch(proposals, max_proposals=3, max_research_attempts=2)
    assert calls["n"] == 2
    assert len(outcomes) == 2


def test_coordinator_gating_and_d10_durable_board_cards_with_evidence(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_contracts import EvidenceKind, EvidenceOutcome, ModuleNode
    from jaeger_gateway.runtime_modules.autodream_coordinator import (
        _learning_loop_gate,
        ingest_status_learning_gaps,
        run_autodream_cycle,
    )
    from jaeger_orchestration.board import KanbanBoard
    from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService

    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    board = KanbanBoard(tmp_path / "state" / "task_board.sqlite3")
    init_eng = InitiativeEngine(tmp_path / "state")
    init_eng.update_config(enabled=True, auto_goal_mode="balanced", max_actions_per_hour=5)
    fake_model = _FakeLearningModel(verify_pass=True)

    graph = ModuleGraph((ModuleNode(name="jaeger-finance", folder="packages/jaeger-finance", category="integration", python_package="jaeger_finance", content_hash="hash_fin"),))
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        ev = _make_evidence(
            module="jaeger-finance",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.FAIL,
            commit_sha="deadbeef",
            package_hash="hash_fin",
            timestamp=1_700_000_000.0,
            producer="test_d10_board",
        )
        svc.record_evidence(ev)

        class _Adapter:
            def learning_gap_proposals(self) -> list[dict[str, Any]]:
                return [p.to_dict() for p in CapabilityGapDetector().detect_from_status_gaps(svc.learning_gaps())]

        rt = SimpleNamespace(
            state_dir=tmp_path / "state",
            autodream=ad,
            board=board,
            initiative=init_eng,
            authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
            model=fake_model,
            module_status=_Adapter(),
            store=SimpleNamespace(get_session_checkpoints=lambda _sid: {"checkpoints": []}),
            memory=SimpleNamespace(list_facts=list),
            world=SimpleNamespace(snapshot=dict),
            learning=SimpleNamespace(list_goals=lambda **_kw: [], generalized_entries=lambda **_kw: []),
        )

        # 1. Normal operation: gate allows when model + initiative + owner_autonomy + budget allow
        monkeypatch.delenv("JAEGER_AUTODREAM_LEARNING_LOOP_ENABLED", raising=False)
        monkeypatch.delenv("JAEGER_AUTODREAM_RESEARCH_ENABLED", raising=False)
        ok, reason, _m = _learning_loop_gate(rt)
        assert ok is True and reason == "enabled"

        # 2. Manual mode or opt-out env disables the loop cleanly
        init_eng.update_config(auto_goal_mode="manual")
        assert _learning_loop_gate(rt)[:2] == (False, "initiative_manual_mode")
        init_eng.update_config(auto_goal_mode="balanced")
        monkeypatch.setenv("JAEGER_AUTODREAM_LEARNING_LOOP_ENABLED", "0")
        assert _learning_loop_gate(rt)[:2] == (False, "disabled_by_env")

        # 3. With loop disabled, run_autodream_cycle falls back to durable D10 board card (needs-decision, deduped)
        r1 = run_autodream_cycle(rt)
        assert r1["learning_loop"]["active"] is False
        assert r1["status_gap_proposals"]["durable_cards_created"] == 1
        cards = board.list_cards(limit=500)
        assert len(cards) == 1
        assert "needs-decision" in cards[0].tags
        assert ev.evidence_id in cards[0].notes
        assert ad.list_proposals() == []

        # 4. Re-enable and ingest with fake research_fn + fake_model -> verified proposal
        monkeypatch.delenv("JAEGER_AUTODREAM_LEARNING_LOOP_ENABLED", raising=False)
        sg = ingest_status_learning_gaps(
            rt,
            research_fn=lambda _q: {"markdown": "## Synthesis\nIsolate fixtures [1].", "sources": [{"title": "Pytest", "url": "https://docs.pytest.org/", "excerpt": "Use pytest -vv"}]},
            model=fake_model,
        )
        assert sg["ingested"] == 1
        assert len(ad.list_proposals(status="pending")) == 1


def test_d10_durable_cards_capped_and_deduped_across_cycles(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_gateway.runtime_modules.autodream_coordinator import (
        ingest_status_learning_gaps,
    )
    from jaeger_orchestration.board import KanbanBoard

    monkeypatch.setenv("JAEGER_AUTODREAM_LEARNING_LOOP_ENABLED", "0")
    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    board = KanbanBoard(tmp_path / "state" / "task_board.sqlite3")
    gaps = [
        {
            "proposal_id": f"status_gap_{i}",
            "type": "skill_draft",
            "cluster_key": f"status:module-{i}",
            "title": f"Draft skill: module-{i}",
            "summary": f"module-{i} failing",
            "suggested_artifact": {"source": "jaeger-status", "skill_slug": f"module-{i}", "evidence_ids": [f"ev_{i}"]},
        }
        for i in range(4)
    ]
    rt = SimpleNamespace(
        state_dir=tmp_path / "state",
        autodream=ad,
        board=board,
        module_status=SimpleNamespace(learning_gap_proposals=lambda: list(gaps)),
    )
    r1 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r1["durable_cards_created"] == 3
    assert all("needs-decision" in c.tags for c in board.list_cards(limit=500))
    r2 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r2["durable_cards_created"] == 1
    assert len(board.list_cards(limit=500)) == 4
    r3 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r3["durable_cards_created"] == 0
    assert ad.list_proposals() == []


def test_draft_skill_from_gap_fails_closed_without_model() -> None:
    import pytest

    with pytest.raises(ValueError, match="Model unavailable"):
        draft_skill_from_gap({"title": "Gap", "cluster_key": "g"}, research_payload={"sources": [{"title": "T", "snippet": "S"}]}, model=None)
