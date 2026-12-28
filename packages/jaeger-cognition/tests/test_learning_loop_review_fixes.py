"""Regression tests for the 4ad36b8da review fixes (model path, gate, budget, cooldowns, drafts, merge)."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_cognition import AutoDreamEngine, ClosedLearningLoop, InitiativeEngine
from jaeger_cognition.learning_loop_model import (
    citation_indices,
    extract_research_sources,
    learning_cooldown_active,
    normalize_model_draft,
)
from jaeger_skills.dedupe import merge_learned_skill_markdown
from jaeger_skills.skill_sandbox_probe import sandbox_probe_skill

BT = chr(96)
RESEARCH = {
    "markdown": "## Synthesis\nUse WAL mode [2].",
    "sources": [
        {"index": 1, "title": "Empty", "url": "https://example.com/empty", "excerpt": ""},
        {"index": 2, "title": "SQLite", "url": "https://sqlite.org/wal.html", "excerpt": "PRAGMA journal_mode=WAL"},
    ],
}
GAP = {"proposal_id": "p1", "type": "skill_draft", "cluster_key": "sqlite_wal", "title": "SQLite WAL concurrency"}


class _Model:
    def __init__(self, *, verify_raw: str | None = None, verify_pass: bool = True, draft: str | None = None, raise_verify: bool = False) -> None:
        self.verify_raw = verify_raw
        self.verify_pass = verify_pass
        self.draft = draft
        self.raise_verify = raise_verify
        self.verifier_users: list[str] = []
        self.calls = 0

    def complete(self, messages: Sequence[Mapping[str, Any]], **_kw: Any) -> dict[str, Any]:
        self.calls += 1
        sys_txt = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        usr_txt = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        if "independent, skeptical security and quality reviewer" in sys_txt:
            self.verifier_users.append(usr_txt)
            if self.raise_verify:
                raise RuntimeError("verifier down")
            if self.verify_raw is not None:
                return {"content": self.verify_raw}
            ok = self.verify_pass
            return {"content": json.dumps({"passed": ok, "checks": {"addresses_gap": ok, "grounded_in_research": ok, "actionable_procedure": ok, "sandbox_clean": True}, "reasons": []})}
        if self.draft is not None:
            return {"content": self.draft}
        return {"content": (
            "---\nname: gap-sqlite-wal\ndescription: Synthesized remediation playbook for sqlite wal\n"
            "tags:\n  - autodream\n---\n\n# gap\n\n## Procedure\n1. Enable WAL mode for concurrent writers [2].\n"
            "2. Set busy_timeout before retrying writes [2].\n\n## Verification\n- Re-run the failing test.\n"
        )}


def _engine(tmp_path: Path) -> AutoDreamEngine:
    return AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)


def _rt(tmp_path: Path, **over: Any) -> SimpleNamespace:
    init = InitiativeEngine(tmp_path / "state")
    init.update_config(enabled=True, auto_goal_mode="balanced", max_actions_per_hour=50)
    rt = SimpleNamespace(
        state_dir=tmp_path / "state",
        autodream=_engine(tmp_path),
        initiative=init,
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
        model=_Model(),
        store=SimpleNamespace(get_session_checkpoints=lambda _sid: {"checkpoints": []}),
        memory=SimpleNamespace(list_facts=list),
        world=SimpleNamespace(snapshot=dict),
        learning=SimpleNamespace(list_goals=lambda **_kw: [], generalized_entries=lambda **_kw: []),
    )
    for k, v in over.items():
        setattr(rt, k, v)
    return rt


def test_gate_uses_autonomous_background_model_and_preflight(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_gateway.runtime_modules import autodream_coordinator as coord
    from jaeger_gateway.runtime_modules import turn_model_router as router

    bg = _Model()
    seen: dict[str, Any] = {}
    rt = _rt(tmp_path)

    def background(*, is_autonomous: bool = False) -> Any:
        seen["is_autonomous"] = is_autonomous
        return bg

    rt._background_model = background

    def guard(rt_: Any, model: Any, *, is_autonomous: bool = False, allow_local_fallback: bool = True) -> Any:
        seen["guard"] = (model is bg, is_autonomous, allow_local_fallback)
        return model

    monkeypatch.setattr(router, "guard_with_preflight", guard)
    monkeypatch.setattr(router, "base_model", lambda _rt: (_ for _ in ()).throw(AssertionError("base_model used")))
    ok, reason, model = coord._learning_loop_gate(rt)
    assert ok is True and reason == "enabled"
    assert model is bg
    assert seen["is_autonomous"] is True
    assert seen["guard"] == (True, True, True)

    rt._background_model = lambda *, is_autonomous=False: None
    assert coord._learning_loop_gate(rt)[:2] == (False, "model_unavailable")
    rt._background_model = lambda *, is_autonomous=False: router.UnconfiguredModel()
    assert coord._learning_loop_gate(rt)[:2] == (False, "model_unavailable")


def test_gate_matches_network_policy_and_fails_closed(tmp_path: Path) -> None:
    from jaeger_contracts import AutonomyMode
    from jaeger_gateway.runtime_modules.autodream_coordinator import _learning_loop_gate

    rt = _rt(tmp_path)
    assert _learning_loop_gate(rt)[0] is True
    rt.initiative.update_config(auto_goal_mode="proactive")
    assert _learning_loop_gate(rt)[0] is True
    rt.initiative.update_config(auto_goal_mode="conservative")
    assert _learning_loop_gate(rt)[0] is False
    rt.initiative.update_config(auto_goal_mode="balanced")

    rt._autonomy_mode = AutonomyMode.ASK_ON_WRITE
    assert _learning_loop_gate(rt)[:2] == (False, "autonomy_ask_on_write")
    rt._autonomy_mode = AutonomyMode.WORKSPACE_SANDBOX

    rt.authorized_grants = SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=False))
    assert _learning_loop_gate(rt)[0] is False
    rt.authorized_grants = None
    assert _learning_loop_gate(rt)[0] is False

    def boom() -> Any:
        raise RuntimeError("grants unreadable")

    rt.authorized_grants = SimpleNamespace(get_settings=boom)
    assert _learning_loop_gate(rt)[0] is False
    rt.authorized_grants = SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True))

    good_init = rt.initiative
    rt.initiative = None
    assert _learning_loop_gate(rt)[0] is False
    rt.initiative = SimpleNamespace(get_config=boom)
    assert _learning_loop_gate(rt)[0] is False
    rt.initiative = good_init
    assert _learning_loop_gate(rt)[0] is True


def test_gated_off_cycle_does_not_rebuild_loop_for_status_gaps(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_gateway.runtime_modules import autodream_coordinator as coord

    rt = _rt(tmp_path)
    rt.initiative.update_config(auto_goal_mode="conservative")
    rt.module_status = SimpleNamespace(learning_gap_proposals=lambda: [dict(GAP, suggested_artifact={"source": "jaeger-status", "skill_slug": "sqlite_wal"})])
    built: list[Any] = []
    monkeypatch.setattr(coord, "_build_learning_loop", lambda *a, **k: built.append(1))
    out = coord.run_autodream_cycle(rt)
    assert out["learning_loop"]["active"] is False
    assert built == []
    assert rt.autodream.list_proposals() == []


def test_budget_records_only_actual_loop_attempts_once(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_gateway.runtime_modules import autodream_coordinator as coord

    recorded: list[dict[str, Any]] = []
    rt = _rt(tmp_path)
    real_record = rt.initiative.record_action

    def record(**kw: Any) -> Any:
        recorded.append(kw)
        return real_record(**kw)

    rt.initiative.record_action = record
    monkeypatch.setattr(rt.autodream, "run_cycle", lambda **_kw: {"proposals_created": 3})
    monkeypatch.setattr(coord, "_learning_loop_gate", lambda _rt: (True, "enabled", rt.model))

    class _Idle:
        research_attempts = 0

    monkeypatch.setattr(coord, "_build_learning_loop", lambda *a, **k: _Idle())
    monkeypatch.setattr(coord, "ingest_status_learning_gaps", lambda *a, **k: {"ingested": 0})
    coord.run_autodream_cycle(rt)
    assert [r for r in recorded if r.get("kind") == "learning_loop"] == []

    class _Busy:
        research_attempts = 2

    monkeypatch.setattr(coord, "_build_learning_loop", lambda *a, **k: _Busy())
    coord.run_autodream_cycle(rt)
    hits = [r for r in recorded if r.get("kind") == "learning_loop"]
    assert len(hits) == 1
    assert hits[0]["detail"]["research_attempts"] == 2


def test_transient_failures_cooldown_without_burning_slug(tmp_path: Path) -> None:
    ad = _engine(tmp_path)
    calls = {"n": 0}

    def failing(_q: str) -> Any:
        calls["n"] += 1
        raise RuntimeError("offline")

    loop = ClosedLearningLoop(ad, research_fn=failing, model=_Model())
    assert loop.run_for_proposal(GAP).stage == "research"
    assert ad.list_proposals(status=None) == []
    again = loop.run_for_proposal(GAP)
    assert again.stage == "cooldown"
    assert calls["n"] == 1
    assert learning_cooldown_active(ad, "gap-sqlite-wal")

    ad2 = AutoDreamEngine(tmp_path / "state2", skill_probe_fn=sandbox_probe_skill)
    bad_draft = ClosedLearningLoop(ad2, research_fn=lambda _q: RESEARCH, model=_Model(draft="not a skill"))
    out = bad_draft.run_for_proposal(GAP)
    assert out.stage == "draft" and out.proposal_id == ""
    assert ad2.list_proposals(status=None) == []
    assert bad_draft.run_for_proposal(GAP).stage == "cooldown"

    ad3 = AutoDreamEngine(tmp_path / "state3", skill_probe_fn=sandbox_probe_skill)
    unparsable = ClosedLearningLoop(ad3, research_fn=lambda _q: RESEARCH, model=_Model(verify_raw="nope"))
    out = unparsable.run_for_proposal(GAP)
    assert out.verified is False and out.proposal_id == ""
    assert ad3.list_proposals(status=None) == []
    assert unparsable.run_for_proposal(GAP).stage == "cooldown"

    ad4 = AutoDreamEngine(tmp_path / "state4", skill_probe_fn=sandbox_probe_skill)
    rejected = ClosedLearningLoop(ad4, research_fn=lambda _q: RESEARCH, model=_Model(verify_pass=False))
    out = rejected.run_for_proposal(GAP)
    assert out.status == "blocked" and out.proposal_id
    assert len(ad4.list_proposals(status=None)) == 1
    assert rejected.run_for_proposal(GAP).stage == "deduplicated"


def test_loop_exception_does_not_abort_cycle_and_profile_stays_old_path(tmp_path: Path) -> None:
    entries = [
        SimpleNamespace(scope="decision_log", tags=["reflexion", "sqlite"], content="database is locked one"),
        SimpleNamespace(scope="decision_log", tags=["reflexion", "sqlite"], content="database is locked two"),
        SimpleNamespace(scope="user_profile", tags=["reflexion", "tone"], content="owner prefers short answers one"),
        SimpleNamespace(scope="user_profile", tags=["reflexion", "tone"], content="owner prefers short answers two"),
    ]
    learning = SimpleNamespace(generalized_entries=lambda scope="decision_log", limit=60: [e for e in entries if e.scope == scope])
    ad = AutoDreamEngine(tmp_path / "state", learning_store=learning, skill_probe_fn=sandbox_probe_skill)
    queries: list[str] = []

    class _Boom:
        research_attempts = 0

        def run_batch(self, *_a: Any, **_k: Any) -> Any:
            raise RuntimeError("loop exploded")

    res = ad.run_cycle(learning_loop=_Boom())
    assert isinstance(res, dict)
    rows = ad.list_proposals(status=None)
    assert [r["slug"] for r in rows] == ["autodream-tone"]

    ad2 = AutoDreamEngine(tmp_path / "state2", learning_store=learning, skill_probe_fn=sandbox_probe_skill)

    def research(q: str) -> Any:
        queries.append(q)
        return RESEARCH

    loop = ClosedLearningLoop(ad2, research_fn=research, model=_Model())
    ad2.run_cycle(learning_loop=loop)
    slugs = sorted(r["slug"] for r in ad2.list_proposals(status=None))
    assert "autodream-tone" in slugs
    assert all("short answers" not in q for q in queries)
    assert all("tone" not in q for q in queries)


def test_friction_slug_matches_autodream_slugify() -> None:
    from jaeger_cognition.autodream import _slugify
    from jaeger_cognition.learning_loop_model import build_friction_gap_proposals

    bucket = "very_long_bucket_name_that_exceeds_thirty_six_chars_total"
    entries = [SimpleNamespace(scope="decision_log", tags=["reflexion", bucket], content="x") for _ in range(2)]
    props = build_friction_gap_proposals(entries, existing_slugs=set())
    assert props[0]["suggested_artifact"]["skill_slug"] == f"autodream-{_slugify(bucket)}"


def test_draft_normalization_forces_name_and_autodream_tag() -> None:
    raw = (
        "<think>drafting</think>\nSure, here is the skill:\n" + BT * 3 + "markdown\n"
        "---\nname: model-chosen\ndescription: A useful playbook\ntags:\n  - reflexion\n---\n\n# Title\n\n## Procedure\n1. Do it [1].\n"
        + BT * 3
    )
    md = normalize_model_draft(raw, "gap-target")
    assert md.startswith("---\nname: gap-target\n")
    assert "  - autodream\n" in md and "  - reflexion\n" in md
    assert BT not in md and "Sure" not in md


def test_sources_keep_original_indices_and_verifier_ignores_code() -> None:
    srcs = extract_research_sources(RESEARCH)
    assert [s["index"] for s in srcs] == ["2"]
    assert citation_indices("claim [2] items[0] " + BT + "x[9]" + BT + "\n" + BT * 3 + "\ny[8]\n" + BT * 3) == [2]


def test_verifier_sees_full_candidate_and_rejects_oversized(tmp_path: Path) -> None:
    from jaeger_cognition.learning_loop_model import (
        MAX_CANDIDATE_CHARS,
        verify_skill_with_model,
    )

    body = "---\nname: gap-x\ndescription: Valid skill playbook for testing independent verification\n---\n\n# gap-x\n\n## Procedure\n1. Apply the cited fix carefully [2].\n"
    tail = "\nUNIQUE_TAIL_MARKER_AFTER_3500\n"
    md = body + ("filler line for size.\n" * 200) + tail
    assert 3500 < len(md) < MAX_CANDIDATE_CHARS
    model = _Model()
    passed, _checks, _reasons = verify_skill_with_model(md, {}, RESEARCH, {"verdict": "PASS", "safe": True}, model=model)
    assert passed is True
    assert "UNIQUE_TAIL_MARKER_AFTER_3500" in model.verifier_users[0]

    huge = body + ("filler line for size.\n" * 2000)
    assert len(huge) > MAX_CANDIDATE_CHARS
    model2 = _Model()
    passed, checks, _reasons = verify_skill_with_model(huge, {}, RESEARCH, {"verdict": "PASS", "safe": True}, model=model2)
    assert passed is False and checks["within_size_bound"] is False
    assert model2.verifier_users == []


def test_merge_skips_fenced_code_and_inserts_inside_refinements() -> None:
    existing = (
        "---\nname: learned-python\ndescription: owner edited\n---\n\n# learned-python\n\n"
        "## Learned Refinements\n- Keep the owner note intact here\n\n## Notes\nOwner trailing section stays last.\n"
    )
    incoming = (
        "---\nname: learned-python\ndescription: incoming\n---\n\n## Procedure\n- Run the linter before committing changes\n"
        + BT * 3 + "python\n- not a refinement inside code block\n" + BT * 3 + "\n"
    )
    merged, changed = merge_learned_skill_markdown(existing, incoming)
    assert changed is True
    assert "not a refinement inside code block" not in merged
    assert merged.index("Run the linter before committing changes") < merged.index("## Notes")
    assert merged.index("Keep the owner note intact here") < merged.index("Run the linter before committing changes")
    assert merged.rstrip().endswith("Owner trailing section stays last.")


def test_evolve_failure_leaves_existing_skill(tmp_path: Path, monkeypatch: Any) -> None:
    from jaeger_gateway.runtime_modules import memory_wiki_service as mws

    skill_dir = tmp_path / "skills" / "learned-python"
    skill_dir.mkdir(parents=True)
    original = "---\nname: learned-python\ndescription: owner edited skill text\ntags:\n  - autodream\n---\n\n# learned-python\n\n- Keep the owner note intact here\n"
    (skill_dir / "SKILL.md").write_text(original, encoding="utf-8")

    class _Store:
        def __init__(self, *_a: Any, **_k: Any) -> None:
            pass

        def load(self, *, name: str) -> str:
            return (tmp_path / "skills" / name / "SKILL.md").read_text(encoding="utf-8")

        def evolve(self, **_kw: Any) -> Any:
            raise RuntimeError("evolve failed")

    monkeypatch.setattr(mws, "WorkspaceSkillStore", _Store)
    out = mws._merge_into_existing_learned_skill(
        _Store(), tmp_path, "learned-python",
        "---\nname: learned-python\ndescription: incoming\n---\n\n- Run the linter before committing changes\n",
        eff_disabled=(),
    )
    assert Path(out) == skill_dir / "SKILL.md"
    assert (skill_dir / "SKILL.md").read_text(encoding="utf-8") == original
