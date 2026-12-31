"""Regression tests for creation-time deduplication of learned-* skills."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_cognition.reflection import PostTaskReflector
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    read_auto_skill,
    save_auto_skill,
    save_reflected_skill,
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
    rec1 = save_reflected_skill(rt, draft1["name"], draft1["markdown"])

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
    rec2 = save_reflected_skill(rt, draft2["name"], draft2["markdown"])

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
        skill_saver=lambda name, md: save_reflected_skill(rt, name, md),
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


def test_save_auto_skill_preserves_existing_owner_edited_and_disabled_skills(tmp_path: Path) -> None:
    import json

    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    # 1. Existing auto-captured skill with custom owner notes must NOT be overwritten by a near-duplicate
    original_md = (
        "---\n"
        "name: learned-git-python\n"
        "description: Owner-refined git+python playbook\n"
        "tags:\n"
        "  - procedural-v2\n"
        "  - auto-captured\n"
        "---\n\n"
        "# learned-git-python\n\n"
        "## Owner Notes\n"
        "- NEVER delete this custom owner guidance.\n"
    )
    save_reflected_skill(rt, "learned-git-python", original_md)

    near_dup_md = (
        "---\n"
        "name: learned-git-python-pytest\n"
        "description: Replacement draft that must not clobber existing\n"
        "tags:\n"
        "  - procedural-v2\n"
        "  - auto-captured\n"
        "---\n\n"
        "# learned-git-python-pytest\n\n"
        "## Procedure\n"
        "- Overwrite attempt\n"
    )
    rec = save_reflected_skill(rt, "learned-git-python-pytest", near_dup_md)
    assert rec.parent.name == "learned-git-python"
    persisted = (rt.state_dir / "skills" / "learned-git-python" / "SKILL.md").read_text(encoding="utf-8")
    assert "NEVER delete this custom owner guidance." in persisted
    assert "Owner-refined git+python playbook" in persisted
    assert "- Overwrite attempt" in persisted
    assert not (rt.state_dir / "skills" / "learned-git-python-pytest").exists()

    # 2. Disabled skill must NEVER be touched or recreated
    (rt.state_dir / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {"learned-docker-yaml": True}}),
        encoding="utf-8",
    )
    disabled_md = (
        "---\n"
        "name: learned-docker-yaml\n"
        "description: Disabled skill\n"
        "tags:\n"
        "  - procedural-v2\n"
        "---\n\n"
        "# learned-docker-yaml\n"
    )
    save_reflected_skill(rt, "learned-docker-yaml", disabled_md)
    assert not (rt.state_dir / "skills" / "learned-docker-yaml").exists()


def test_owner_approved_save_auto_skill_writes_and_evolves_without_silent_drop(tmp_path: Path) -> None:
    """AutoDream owner-approved path (save_auto_skill) must actually persist approved updates."""
    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    v1 = (
        "---\n"
        "name: autodream-retry\n"
        "description: Initial autodream playbook\n"
        "tags:\n"
        "  - autodream\n"
        "---\n\n"
        "# autodream-retry\n\n"
        "## Rules\n- Step v1\n"
    )
    v2 = (
        "---\n"
        "name: autodream-retry\n"
        "description: Owner-approved updated autodream playbook\n"
        "tags:\n"
        "  - autodream\n"
        "---\n\n"
        "# autodream-retry\n\n"
        "## Rules\n- Step v2 owner-approved\n"
    )
    p1 = save_auto_skill(rt, "autodream-retry", v1)
    assert p1.is_file()
    p2 = save_auto_skill(rt, "autodream-retry", v2)
    assert p2.is_file()
    persisted = p2.read_text(encoding="utf-8")
    assert "Step v2 owner-approved" in persisted


def test_evolve_auto_skill_preserves_owner_edited_and_disabled_learned_skills(tmp_path: Path) -> None:
    import json

    from jaeger_gateway.runtime_modules.memory_wiki_service import evolve_auto_skill

    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    base_md = (
        "---\n"
        "name: learned-git-python\n"
        "description: Verified engineering procedure for python files.\n"
        "tags:\n"
        "  - procedural-v2\n"
        "  - auto-captured\n"
        "---\n\n"
        "# learned-git-python\n\n"
        "## Procedure\n1. Inspect files.\n"
    )
    save_reflected_skill(rt, "learned-git-python", base_md)
    skill_file = rt.state_dir / "skills" / "learned-git-python" / "SKILL.md"
    owner_md = skill_file.read_text(encoding="utf-8") + "\n## Owner Notes\n- NEVER drop this owner guidance.\n"
    skill_file.write_text(owner_md, encoding="utf-8")

    evolve_auto_skill(rt, "learned-git-python", base_md.replace("1. Inspect files.", "1. Inspect files carefully before editing."))
    merged_text = skill_file.read_text(encoding="utf-8")
    assert "NEVER drop this owner guidance." in merged_text
    assert "1. Inspect files." in merged_text
    assert "- Inspect files carefully before editing." in merged_text
    # Re-evolving with the same content is idempotent (no duplicate lines)
    evolve_auto_skill(rt, "learned-git-python", base_md.replace("1. Inspect files.", "1. Inspect files carefully before editing."))
    assert skill_file.read_text(encoding="utf-8") == merged_text

    # Disabled learned skill is never rewritten, and a disabled missing skill is never created.
    (rt.state_dir / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {"learned-git-python": True, "learned-docker-yaml": True}}),
        encoding="utf-8",
    )
    evolve_auto_skill(rt, "learned-git-python", base_md.replace("1. Inspect files.", "1. Must never be written while disabled."))
    assert skill_file.read_text(encoding="utf-8") == merged_text
    save_reflected_skill(rt, "learned-git-python-pytest", base_md.replace("1. Inspect files.", "1. Must not bypass disabled near-dup."))
    assert skill_file.read_text(encoding="utf-8") == merged_text
    assert not (rt.state_dir / "skills" / "learned-git-python-pytest").exists()
    evolve_auto_skill(rt, "learned-docker-yaml", base_md.replace("learned-git-python", "learned-docker-yaml"))
    assert not (rt.state_dir / "skills" / "learned-docker-yaml").exists()

    # Non-learned automatic skills keep the original evolve behavior.
    auto_v1 = base_md.replace("learned-git-python", "auto-shell")
    auto_v2 = auto_v1.replace("1. Inspect files.", "1. Inspect files, then run checks.")
    evolve_auto_skill(rt, "auto-shell", auto_v1)
    evolve_auto_skill(rt, "auto-shell", auto_v2)
    assert "then run checks" in (rt.state_dir / "skills" / "auto-shell" / "SKILL.md").read_text(encoding="utf-8")


def test_merge_learned_skill_markdown_dedupes_lines_and_caps_size() -> None:
    from jaeger_skills import merge_learned_skill_markdown

    existing = (
        "---\n"
        "name: learned-python-pytest\n"
        "description: Owner playbook\n"
        "tags:\n"
        "  - procedural-v2\n"
        "---\n\n"
        "# learned-python-pytest\n\n"
        "## Procedure\n"
        "1. Run pytest -q before committing changes.\n"
    )
    incoming_dup = (
        "---\nname: learned-pytest-python\ndescription: Dup\n---\n\n"
        "## Procedure\n"
        "- Run pytest -q before committing changes.\n"
    )
    merged_same, changed_same = merge_learned_skill_markdown(existing, incoming_dup)
    assert changed_same is False
    assert merged_same == existing

    huge_incoming = "## Procedure\n" + "\n".join(
        f"- Distinct learned verification step number {i} with concrete details." for i in range(200)
    )
    merged_capped, changed_capped = merge_learned_skill_markdown(existing, huge_incoming, max_chars=500)
    assert changed_capped is True
    assert len(merged_capped) <= 500
    assert "1. Run pytest -q before committing changes." in merged_capped


def test_low_signal_tool_sequence_slugs_rejected_and_deduped(tmp_path: Path) -> None:
    from jaeger_skills import is_low_signal_learned_slug

    assert is_low_signal_learned_slug("learned-load-workspace-skill-shell-web-search") is True
    assert is_low_signal_learned_slug("learned-load-workspace-skill-web-search-web-fetc") is True
    assert is_low_signal_learned_slug("learned-web-fetch-web-search-web-search") is True
    assert is_low_signal_learned_slug("learned-html-css-node-python3") is False
    assert is_low_signal_learned_slug("manual-web-search-guide") is False

    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    rt.state_dir.mkdir()
    rt.workspace.mkdir()

    # Low-signal tool-sequence slugs are never persisted by save_reflected_skill.
    res = save_reflected_skill(
        rt,
        "learned-load-workspace-skill-web-search-web-fetc",
        "---\nname: learned-load-workspace-skill-web-search-web-fetc\ndescription: Noise\n---\n# Noise\n",
    )
    assert res is None
    assert not (rt.state_dir / "skills" / "learned-load-workspace-skill-web-search-web-fetc").exists()

    # Pure search/read sequences without edits are rejected even if recovered_from_errors is True.
    draft = synthesize_procedural_skill({
        "command_families": ["git"],
        "file_extensions": [],
        "tool_sequence": ["web_search", "web_fetch", "load_workspace_skill", "read_file"],
        "failed_tools": ["web_fetch"],
        "recovered_from_errors": True,
        "verified_after_edit": False,
        "tool_count": 4,
    })
    assert draft is None

    # Order-permuted legacy noise-only slugs still match each other in find_near_duplicate_learned_skill.
    store = WorkspaceSkillStore(tmp_path)
    store.save(
        name="learned-web-fetch-web-search-web-search",
        markdown="---\nname: learned-web-fetch-web-search-web-search\ndescription: Legacy\n---\n# Legacy\n",
    )
    dup = find_near_duplicate_learned_skill(
        tmp_path,
        "learned-web-search-web-fetch-web-search",
        "---\nname: learned-web-search-web-fetch-web-search\ndescription: Perm\n---\n# Perm\n",
    )
    assert dup == "learned-web-fetch-web-search-web-search"


def test_retrieval_gates_out_low_signal_and_auto_learned_skills_on_research_turns(tmp_path: Path) -> None:
    from jaeger_skills import classify_query_intent, retrieve_relevant_skills

    for query in ("Research the purpose of example.com using IANA sources",
                  "Compare https://docs.python.org/test.html and example.net",
                  "What is iana.org?", "Research example.com and example.org"):
        assert classify_query_intent(query) == "research"
    assert classify_query_intent("Fix src/app.ts and check example.com") == "engineering"
    assert classify_query_intent("Good morning!") == "conversational"
    assert classify_query_intent(
        "Compare Gemini CLI, OpenAI Codex, and OpenCode agent loop architectures using web search"
    ) == "research"
    assert classify_query_intent("Fix the failing pytest in packages/jaeger-loop/tests/test_read_budget.py") == "engineering"

    store = WorkspaceSkillStore(tmp_path)
    store.save(
        name="learned-load-workspace-skill-shell-web-search",
        markdown=(
            "---\nname: learned-load-workspace-skill-shell-web-search\n"
            "description: Verified procedure for project source files using web search.\n"
            "tags:\n  - procedural-v2\n  - auto-captured\n---\n# learned-load-workspace-skill-shell-web-search\n"
            "1. Apply minimal edits to source files.\n"
        ),
    )
    store.save(
        name="learned-python-pytest",
        markdown=(
            "---\nname: learned-python-pytest\n"
            "description: Verified engineering procedure for .py using pytest and python3.\n"
            "tags:\n  - procedural-v2\n  - auto-captured\n---\n# learned-python-pytest\n"
            "1. Run pytest -q after editing .py files.\n"
        ),
    )
    store.save(
        name="python-testing-handbook",
        markdown=(
            "---\nname: python-testing-handbook\n"
            "description: Curated guide for pytest and python testing in JaegerAI.\n"
            "tags:\n  - python\n  - pytest\n---\n# python-testing-handbook\n"
            "Run targeted pytest checks.\n"
        ),
    )

    stores = [("state", tmp_path, False)]

    # Pure research prompt must NOT pull low-signal or auto-learned coding skills.
    research_res = retrieve_relevant_skills(
        "Compare Gemini CLI, OpenAI Codex, and OpenCode agent loop architectures using web search",
        stores,
    )
    assert [m.name for m in research_res.matches] == []

    # Conversational prompt must NOT pull auto-learned skills.
    conv_res = retrieve_relevant_skills("Hello there!", stores)
    assert [m.name for m in conv_res.matches] == []

    # Engineering prompt retrieves relevant skills, excludes low-signal tool traces,
    # and ranks curated skills ahead of auto-captured learned-* skills.
    eng_res = retrieve_relevant_skills(
        "Fix the failing pytest tests in python modules",
        stores,
    )
    names = [m.name for m in eng_res.matches]
    assert "learned-load-workspace-skill-shell-web-search" not in names
    assert "python-testing-handbook" in names
    if "learned-python-pytest" in names:
        assert names.index("python-testing-handbook") < names.index("learned-python-pytest")
