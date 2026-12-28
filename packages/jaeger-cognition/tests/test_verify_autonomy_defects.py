"""Regression tests for verify-autonomy defects D1-D5."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway.runtime_modules.memory_wiki_service import (
    save_auto_skill,
    save_reflected_skill,
)
from jaeger_gateway.runtime_modules.skill_activation_service import _session_lineage
from jaeger_gateway.runtime_modules.slash_commands import _dispatch_common_slash
from jaeger_gateway.runtime_modules.worker_decisions import WorkerOrigin
from jaeger_orchestration.deep_research import extract_citations
from jaeger_skills import WorkspaceSkillStore, find_near_duplicate_learned_skill

BT = chr(96)


def _skill(name: str, body: str, *, markers: bool = True) -> str:
    tags = "tags:\n  - procedural-v2\n  - auto-captured\n" if markers else "tags:\n  - owner-rewritten\n"
    return f"---\nname: {name}\ndescription: Playbook for {name}\n{tags}---\n\n# {name}\n\n{body}\n"


def test_d1_near_duplicate_matches_learned_skill_after_owner_removes_markers(tmp_path: Path) -> None:
    state = tmp_path / "state"
    skill_dir = state / "skills" / "learned-python-pytest"
    skill_dir.mkdir(parents=True)
    owner = _skill(
        "learned-python-pytest",
        "## Owner Notes\n- Keep this owner rewrite of the pytest workflow intact.\n",
        markers=False,
    )
    (skill_dir / "SKILL.md").write_text(owner, encoding="utf-8")
    incoming = _skill(
        "learned-python-pytest-retry",
        "## Procedure\n- Retry the failing pytest case after isolating fixtures.\n",
    )
    assert find_near_duplicate_learned_skill(state, "learned-python-pytest-retry", incoming) == "learned-python-pytest"

    rt = SimpleNamespace(state_dir=state, workspace=tmp_path / "ws")
    rt.workspace.mkdir()
    save_reflected_skill(rt, "learned-python-pytest-retry", incoming)
    assert not (state / "skills" / "learned-python-pytest-retry").exists()
    persisted = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert "Keep this owner rewrite of the pytest workflow intact." in persisted
    learned = [p.name for p in (state / "skills").iterdir() if p.is_dir() and p.name.startswith("learned-")]
    assert learned == ["learned-python-pytest"]


def test_d2_owner_approval_merges_into_owner_edited_learned_skill(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    rt = SimpleNamespace(state_dir=state, workspace=tmp_path / "ws")
    rt.workspace.mkdir()
    original = _skill(
        "learned-python-pytest",
        "## Procedure\n- Owner edited step that must survive approval.\n",
    )
    WorkspaceSkillStore(state).save(name="learned-python-pytest", markdown=original)
    approved = _skill(
        "learned-python-pytest",
        "## Procedure\n- Approved draft step that should be appended.\n",
    )
    save_auto_skill(rt, "learned-python-pytest", approved)
    persisted = (state / "skills" / "learned-python-pytest" / "SKILL.md").read_text(encoding="utf-8")
    assert "Owner edited step that must survive approval." in persisted
    assert "Approved draft step that should be appended." in persisted


def test_d3_skills_slash_reply_omits_disabled_skills(tmp_path: Path) -> None:
    state = tmp_path / "state"
    ws = tmp_path / "ws"
    state.mkdir()
    ws.mkdir()
    store = WorkspaceSkillStore(state)
    store.save(name="visible-skill", markdown=_skill("visible-skill", "Visible procedure text here."))
    store.save(name="secret-disabled", markdown=_skill("secret-disabled", "Secret disabled procedure text."))
    (state / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {"secret-disabled": True}}),
        encoding="utf-8",
    )
    rt = SimpleNamespace(state_dir=state, workspace=ws)
    text, payload = _dispatch_common_slash("/skills", "", rt=rt, session_id="chat-1")
    names = [str(s.get("name") or "") for s in payload["skills"]]
    assert "visible-skill" in names
    assert "secret-disabled" not in names
    assert "secret-disabled" not in text


def test_d4_research_citations_ignore_code_indexes_and_links() -> None:
    md = (
        "items[1] and data[2]\n"
        + BT * 3 + "\n[1]\n" + BT * 3 + "\n"
        + "inline " + BT + "[2]" + BT + "\n"
        + "[1](https://example.com)\n"
    )
    only_noise = extract_citations(md, 2)
    assert only_noise["cited_indices"] == []
    assert only_noise["citation_count"] == 0

    real = extract_citations(md + "\nSee the source [2].\n", 2)
    assert real["cited_indices"] == [2]
    assert real["invalid_citations"] == []


def test_d5_owner_origin_namedtuple_contributes_session_lineage() -> None:
    origin = WorkerOrigin(
        session_id="owner-chat-session",
        generation=1,
        created_at=1.0,
        name="worker",
        project=(0, 0),
        checkout=(0, 0),
    )
    rt = SimpleNamespace(
        _subagent_meta={"child-1": {"owner_origin": origin}},
        subagents=None,
    )
    lineage = _session_lineage(rt, "child-1")
    assert "owner-chat-session" in lineage


def test_n1_approving_disabled_learned_skill_returns_error_without_saving(tmp_path: Path) -> None:
    """N1: approving a draft for a disabled learned-* skill must not report saved or mark approved."""
    import json
    from types import SimpleNamespace
    import pytest
    from jaeger_cognition.autodream import AutoDreamEngine
    from jaeger_gateway.runtime_modules.memory_wiki_service import save_auto_skill

    state_dir = tmp_path / "state"
    skill_dir = state_dir / "skills" / "learned-python-pytest"
    skill_dir.mkdir(parents=True)
    skill_md = skill_dir / "SKILL.md"
    original_text = (
        "---\nname: learned-python-pytest\ndescription: Owner pytest skill\n---\n\n"
        "# learned-python-pytest\n\n## Procedure\n1. Keep owner instructions.\n"
    )
    skill_md.write_text(original_text, encoding="utf-8")

    (state_dir / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {"learned-python-pytest": True}}),
        encoding="utf-8",
    )

    rt = SimpleNamespace(state_dir=state_dir, workspace=tmp_path)
    draft_md = (
        "---\nname: learned-python-pytest\ndescription: Draft pytest skill\n---\n\n"
        "# learned-python-pytest\n\n## Procedure\n1. Run pytest with -q and inspect failures.\n"
    )

    with pytest.raises(PermissionError, match="disabled"):
        save_auto_skill(rt, "learned-python-pytest", draft_md)
    assert skill_md.read_text(encoding="utf-8") == original_text

    dream = AutoDreamEngine(
        state_dir,
        skill_saver=lambda slug, md: save_auto_skill(rt, slug, md),
    )
    prop = dream.submit_skill_proposal(
        slug="learned-python-pytest",
        title="Pytest draft",
        content_md=draft_md,
        verify=False,
    )
    res = dream.approve_proposal(prop["proposal_id"], require_sandbox_probe=False)
    assert res["ok"] is False
    assert "disabled" in res["error"].lower()
    assert "saved" not in res
    assert skill_md.read_text(encoding="utf-8") == original_text
    pending = [p for p in dream.list_proposals(status="pending") if p["proposal_id"] == prop["proposal_id"]]
    assert len(pending) == 1
