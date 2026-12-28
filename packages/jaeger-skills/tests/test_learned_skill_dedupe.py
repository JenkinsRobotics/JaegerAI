"""Regression tests for creation-time deduplication of learned-* skills."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_cognition.reflection import PostTaskReflector
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    read_auto_skill,
    save_auto_skill,
    synthesize_procedural_skill,
)
from jaeger_skills import (
    WorkspaceSkillStore,
    canonicalize_learned_slug,
    find_near_duplicate_learned_skill,
)


def test_canonicalize_learned_slug_is_order_independent_and_drops_tool_traces() -> None:
    s1 = canonicalize_learned_slug([".html", ".css"], ["python3", "node"])
    s2 = canonicalize_learned_slug([".css", ".html"], ["npm", "py"])
    assert s1 == s2
    assert s1 != ""

    assert canonicalize_learned_slug([], ["git", "python3"]) == canonicalize_learned_slug([".py"], ["git"])
    assert canonicalize_learned_slug([], []) == ""
    assert canonicalize_learned_slug([], ["shell", "web_search", "load_workspace_skill"]) == ""


def test_synthesize_procedural_skill_rejects_raw_tool_traces() -> None:
    draft = synthesize_procedural_skill({
        "command_families": [],
        "file_extensions": [],
        "tool_sequence": ["load_workspace_skill", "web_search", "web_fetch", "shell"],
        "failed_tools": ["web_fetch"],
        "recovered_from_errors": True,
        "verified_after_edit": False,
        "tool_count": 4,
    })
    assert draft is None


def test_save_auto_skill_dedupes_near_duplicate_learned_skills_without_touching_manual(tmp_path: Path) -> None:
    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    WorkspaceSkillStore(rt.state_dir).save(
        name="python-git-manual",
        markdown="---\nname: python-git-manual\ndescription: Hand-authored manual playbook.\n---\n# python-git-manual\n\nMANUAL_BODY\n",
    )

    draft1 = synthesize_procedural_skill({
        "command_families": ["git", "python3"],
        "file_extensions": [".py"],
        "tool_sequence": ["read_file", "edit_file", "code_diagnostics", "shell"],
        "failed_tools": ["shell"],
        "recovered_from_errors": True,
        "verified_after_edit": True,
        "tool_count": 4,
    })
    assert draft1 is not None
    rec1 = save_auto_skill(rt, draft1["name"], draft1["markdown"])

    draft2 = synthesize_procedural_skill({
        "command_families": ["python", "git", "pytest"],
        "file_extensions": [".py", ".md"],
        "tool_sequence": ["read_file", "edit_file", "code_diagnostics", "shell"],
        "failed_tools": ["shell"],
        "recovered_from_errors": True,
        "verified_after_edit": True,
        "tool_count": 4,
    })
    assert draft2 is not None
    rec2 = save_auto_skill(rt, draft2["name"], draft2["markdown"])

    assert rec2.parent.name == rec1.parent.name
    learned_dirs = [p.name for p in (rt.state_dir / "skills").iterdir() if p.is_dir() and p.name.startswith("learned-")]
    assert learned_dirs == [rec1.parent.name]
    assert "MANUAL_BODY" in WorkspaceSkillStore(rt.state_dir).load(name="python-git-manual")


def test_find_near_duplicate_matches_existing_permutation_variants(tmp_path: Path) -> None:
    store = WorkspaceSkillStore(tmp_path)
    store.save(
        name="learned-html-css-python3-node",
        markdown=(
            "---\nname: learned-html-css-python3-node\n"
            "description: Verified engineering procedure for .html, .css using python3, node.\n"
            "tags:\n  - procedural-v2\n  - auto-captured\n---\n\n# learned-html-css-python3-node\n\n1. Inspect.\n"
        ),
    )
    dup = find_near_duplicate_learned_skill(
        tmp_path,
        "learned-css-html-node-python",
        "---\nname: learned-css-html-node-python\ntags:\n  - procedural-v2\n---\n# learned-css-html-node-python\n",
    )
    assert dup == "learned-html-css-python3-node"


def test_reflector_returns_deduplicated_skill_name(tmp_path: Path) -> None:
    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    ref = PostTaskReflector(
        skill_saver=lambda name, md: save_auto_skill(rt, name, md),
        skill_evolver=lambda name, md: WorkspaceSkillStore(rt.state_dir).evolve(name=name, markdown=md),
        skill_reader=lambda name: read_auto_skill(rt, name),
        skill_synthesizer=synthesize_procedural_skill,
        allow_generic_template_skills=False,
        min_tools_for_skill=3,
    )
    calls_a = [
        {"tool": "read_file", "arguments": {"path": "app.py"}},
        {"tool": "edit_file", "arguments": {"path": "app.py"}},
        {"tool": "shell", "status": "failed", "arguments": {"command": "python3 app.py"}},
        {"tool": "shell", "status": "completed", "arguments": {"command": "git status && python3 app.py"}},
    ]
    calls_b = [
        {"tool": "read_file", "arguments": {"path": "other.py"}},
        {"tool": "code_diagnostics", "arguments": {"path": "other.py"}},
        {"tool": "edit_file", "arguments": {"path": "other.py"}},
        {"tool": "shell", "status": "failed", "arguments": {"command": "python other.py"}},
        {"tool": "shell", "status": "completed", "arguments": {"command": "python other.py && git diff && pytest"}},
    ]
    out_a = ref.reflect_sync(prompt="Fix app", result={"verdict": "complete", "tool_calls": calls_a})
    out_b = ref.reflect_sync(prompt="Fix other", result={"verdict": "complete", "tool_calls": calls_b})
    assert out_a.skill_captured.startswith("learned-")
    assert out_b.skill_captured == out_a.skill_captured
    learned_dirs = [p.name for p in (rt.state_dir / "skills").iterdir() if p.is_dir() and p.name.startswith("learned-")]
    assert len(learned_dirs) == 1
