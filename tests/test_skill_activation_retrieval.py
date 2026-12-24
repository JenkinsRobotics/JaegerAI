"""Comprehensive edge-case tests for scalable request-aware skill retrieval,
companion reference loading, and non-invasive per-turn AgentLoop skill hints."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_gateway.runtime_modules.memory_wiki_service import search_unified_skills
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_coding_workspace import register_workspace_skills
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel
from jaeger_skills import (
    discover_skill_references,
    format_relevant_skills_hint,
    load_skill_reference,
    retrieve_relevant_skills,
)
from jaeger_tools import ToolRegistry, register_builtin_tools


def _write_skill(
    root: Path,
    name: str,
    description: str,
    *,
    tags: list[str] | None = None,
    triggers: list[str] | None = None,
    conflicts: list[str] | None = None,
    quarantined: bool = False,
    headings: list[str] | None = None,
    body_extra: str = "",
    references: dict[str, str] | None = None,
    quarantine_meta: bool = False,
) -> Path:
    sdir = root / "skills" / name
    sdir.mkdir(parents=True, exist_ok=True)
    fm_lines = ["---", f"name: {name}", f"description: {description}"]
    if tags:
        fm_lines.append("tags:")
        fm_lines.extend(f"  - {t}" for t in tags)
    if triggers:
        fm_lines.append("triggers:")
        fm_lines.extend(f"  - {t}" for t in triggers)
    if conflicts:
        fm_lines.append("conflicts:")
        fm_lines.extend(f"  - {c}" for c in conflicts)
    if quarantined:
        fm_lines.append("quarantined: true")
    fm_lines.append("---")

    sec_lines = [f"# {name}", ""]
    for h in headings or ["Procedure", "Verification"]:
        sec_lines.append(f"## {h}")
        sec_lines.append("1. Inspect inputs and constraints carefully.")
        sec_lines.append("2. Apply focused changes and check invariants.")
        sec_lines.append("3. Run verification checks before finishing.")
        sec_lines.append("")
    if body_extra:
        sec_lines.append(body_extra)

    (sdir / "SKILL.md").write_text("\n".join(fm_lines) + "\n\n" + "\n".join(sec_lines) + "\n", encoding="utf-8")
    if quarantine_meta:
        (sdir / "quarantine_meta.json").write_text('{"reason": "pending review"}\n', encoding="utf-8")
    for rel, content in (references or {}).items():
        ref_file = sdir / rel
        ref_file.parent.mkdir(parents=True, exist_ok=True)
        ref_file.write_text(content, encoding="utf-8")
    return sdir


def _seed_domain_skills(root: Path) -> None:
    _write_skill(
        root,
        "jaeger-ui-craft",
        "Craft interactive 3D WebGL, ThreeJS shader visuals, motion choreography, and responsive dashboards.",
        tags=["webgl", "threejs", "3d", "shaders", "dashboard"],
        triggers=["threejs scene", "webgl dashboard"],
        headings=["3D Scene & Shader Architecture", "Responsive Dashboard Layout"],
        references={
            "references/shaders.md": "# WebGL Shader Notes\nUse GLSL highp precision and clamp DPR to 2.\n",
            "assets/palette.json": '{"accent": "#38bdf8", "surface": "#0b1220"}\n',
        },
    )
    _write_skill(
        root,
        "wcag-accessibility-audit",
        "Audit web interfaces for WCAG 2.2 AA conformance, ARIA landmarks, focus order, and screen reader a11y.",
        tags=["a11y", "wcag", "accessibility", "aria", "contrast"],
        triggers=["wcag audit", "screen reader conformance"],
        headings=["WCAG 2.2 AA Checklist", "Keyboard Focus & Contrast Verification"],
        references={"references/checklist.md": "# WCAG Checklist\nVerify 4.5:1 contrast and focus-visible rings.\n"},
    )
    _write_skill(
        root,
        "pytest-triage-debug",
        "Diagnose flaky pytest failures, isolate traceback root causes, and add minimal regression tests.",
        tags=["pytest", "debugging", "traceback", "regression", "fixtures"],
        headings=["Reproducing Failing Pytest Cases", "Root Cause & Fixture Isolation"],
    )
    _write_skill(
        root,
        "package-layering-hygiene",
        "Enforce standalone wheel packaging boundaries, pyproject dependencies, and zero upward package layering imports.",
        tags=["packaging", "layering", "pyproject", "wheels", "imports"],
        headings=["Package Layering Audit", "Wheel Manifest Verification"],
    )


def test_natural_language_retrieval_without_naming_skills(tmp_path: Path) -> None:
    _seed_domain_skills(tmp_path)
    stores = [("workspace", tmp_path, False)]
    cache = tmp_path / "cache"

    cases = [
        ("Can you design an interactive Three.js 3D shader visualization for telemetry?", "jaeger-ui-craft"),
        ("Please review our checkout screen for WCAG 2.2 contrast and screen reader a11y issues.", "wcag-accessibility-audit"),
        ("Our CI has a flaky pytest traceback in the fixture teardown — diagnose it.", "pytest-triage-debug"),
        ("Verify our standalone wheel pyproject dependencies and package layering boundaries.", "package-layering-hygiene"),
    ]
    for query, expected in cases:
        res = retrieve_relevant_skills(query, stores, cache_dir=cache, limit=3)
        assert res.matches, f"Expected match for {query!r}"
        assert res.matches[0].name == expected, f"Expected {expected}, got {[m.name for m in res.matches]}"
        assert res.below_threshold is False
        hint = format_relevant_skills_hint(res)
        assert expected in hint
        assert len(hint) <= 420


def test_large_catalog_150_plus_skills_is_fast_and_accurate(tmp_path: Path) -> None:
    _seed_domain_skills(tmp_path)
    for idx in range(150):
        _write_skill(
            tmp_path,
            f"synthetic-helper-{idx:03d}",
            f"Routine helper catalog entry number {idx:03d} for general administrative record sorting.",
            tags=["routine", f"batch{idx:03d}"],
        )
    stores = [("workspace", tmp_path, False)]
    cache = tmp_path / "cache"

    # Prime scan cache once, then measure retrieval across 154 installed skills
    warm = retrieve_relevant_skills("inspect webgl shader scene", stores, cache_dir=cache, limit=3)
    assert warm.catalog_size == 154

    t0 = time.perf_counter()
    res = retrieve_relevant_skills(
        "Audit the landing page for WCAG 2.2 accessibility and ARIA contrast issues",
        stores,
        cache_dir=cache,
        limit=3,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 200.0, f"Expected <200ms warm retrieval over 154 skills, took {elapsed_ms:.1f}ms"
    assert res.matches and res.matches[0].name == "wcag-accessibility-audit"
    hint = format_relevant_skills_hint(res)
    assert len(hint) <= 420
    assert "synthetic-helper-" not in hint


def test_irrelevant_casual_requests_produce_zero_matches_and_zero_hint(tmp_path: Path) -> None:
    _seed_domain_skills(tmp_path)
    stores = [("workspace", tmp_path, False)]

    for casual in ("hello how are you", "what is 2 + 2", "help me make a file", "tell me a poem about autumn rain"):
        res = retrieve_relevant_skills(casual, stores, cache_dir=tmp_path / "cache")
        assert res.matches == [], f"Unexpected matches for {casual!r}: {res.matches}"
        assert res.below_threshold is True
        assert format_relevant_skills_hint(res) == ""


def test_ambiguous_overlapping_skills_sets_flag_and_note(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "postgres-schema-migration",
        "Plan zero-downtime SQL database schema migrations with expand-contract columns.",
        tags=["sql", "database", "schema", "migration", "postgres"],
    )
    _write_skill(
        tmp_path,
        "sqlite-schema-migration",
        "Plan safe SQL database schema migrations with transactional table rebuilds.",
        tags=["sql", "database", "schema", "migration", "sqlite"],
    )
    res = retrieve_relevant_skills(
        "Plan a safe SQL database schema migration for our app",
        [("workspace", tmp_path, False)],
        cache_dir=tmp_path / "cache",
        limit=3,
    )
    assert len(res.matches) == 2
    assert res.ambiguous is True
    assert res.ambiguity_note
    assert "postgres-schema-migration" in res.ambiguity_note
    assert "sqlite-schema-migration" in res.ambiguity_note
    hint = format_relevant_skills_hint(res, max_chars=420)
    assert "Ambiguous:" in hint


def test_conflicting_skills_are_surfaced_in_result_and_hint(tmp_path: Path) -> None:
    _write_skill(
        tmp_path,
        "tailwind-utility-tokens",
        "Apply Tailwind CSS utility tokens and responsive layout primitives.",
        tags=["css", "styling", "tokens", "layout", "tailwind"],
        conflicts=["legacy-bem-stylesheet"],
    )
    _write_skill(
        tmp_path,
        "legacy-bem-stylesheet",
        "Maintain legacy BEM CSS stylesheets, tokens, and responsive layout rules.",
        tags=["css", "styling", "tokens", "layout", "bem"],
    )
    res = retrieve_relevant_skills(
        "Refactor our CSS styling tokens and responsive layout rules",
        [("workspace", tmp_path, False)],
        cache_dir=tmp_path / "cache",
        limit=3,
    )
    names = {m.name for m in res.matches}
    assert names == {"tailwind-utility-tokens", "legacy-bem-stylesheet"}
    assert ("legacy-bem-stylesheet", "tailwind-utility-tokens") in res.conflicts
    by_name = {m.name: m for m in res.matches}
    assert "legacy-bem-stylesheet" in by_name["tailwind-utility-tokens"].conflict_with
    assert "tailwind-utility-tokens" in by_name["legacy-bem-stylesheet"].conflict_with
    hint = format_relevant_skills_hint(res)
    assert "Conflicts:" in hint


def test_disabled_and_quarantined_skills_are_strictly_excluded(tmp_path: Path) -> None:
    _seed_domain_skills(tmp_path)
    _write_skill(
        tmp_path,
        "quarantined-meta-webgl",
        "WebGL shader playbook awaiting security review.",
        tags=["webgl", "threejs", "shader"],
        quarantine_meta=True,
    )
    _write_skill(
        tmp_path,
        "quarantined-fm-webgl",
        "WebGL shader playbook quarantined via frontmatter flag.",
        tags=["webgl", "threejs", "shader"],
        quarantined=True,
    )
    stores = [("workspace", tmp_path, False)]

    res = retrieve_relevant_skills(
        "Build a ThreeJS WebGL shader scene",
        stores,
        cache_dir=tmp_path / "cache",
        disabled_ids=["skill:jaeger-ui-craft"],
    )
    returned = {m.name for m in res.matches}
    assert "jaeger-ui-craft" not in returned
    assert "quarantined-meta-webgl" not in returned
    assert "quarantined-fm-webgl" not in returned
    assert res.excluded_count >= 3

    # Global disable flags shut off retrieval cleanly
    for global_flag in ("skills:index", "skills:auto"):
        disabled_res = retrieve_relevant_skills(
            "Audit WCAG 2.2 accessibility contrast",
            stores,
            cache_dir=tmp_path / "cache",
            disabled_ids=[global_flag],
        )
        assert disabled_res.matches == []
        assert format_relevant_skills_hint(disabled_res) == ""


def test_multi_skill_request_returns_both_non_conflicting_domains(tmp_path: Path) -> None:
    _seed_domain_skills(tmp_path)
    res = retrieve_relevant_skills(
        "build a 3D WebGL dashboard and verify WCAG 2.2 accessibility",
        [("workspace", tmp_path, False)],
        cache_dir=tmp_path / "cache",
        limit=3,
    )
    returned = [m.name for m in res.matches]
    assert "jaeger-ui-craft" in returned
    assert "wcag-accessibility-audit" in returned
    assert res.ambiguous is False
    assert res.conflicts == []


def test_companion_reference_discovery_loading_and_traversal_rejection(tmp_path: Path) -> None:
    sdir = _write_skill(
        tmp_path,
        "playwright-e2e-audit",
        "Verify live web apps using Playwright traces, screenshots, and DOM assertions.",
        tags=["playwright", "browser", "e2e"],
        references={
            "references/guide.md": "# Playwright Guide\nCapture trace on first retry and assert zero console errors.\n",
            "scripts/check.py": "print('ok')\n",
            "assets/viewport.json": '{"desktop": [1440, 900]}\n',
        },
    )
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET_VALUE", encoding="utf-8")
    link = sdir / "references" / "escape.md"
    link.symlink_to(outside)

    refs = discover_skill_references(sdir, allow_symlinks=False)
    assert refs == ["assets/viewport.json", "references/guide.md", "scripts/check.py"]
    assert "references/escape.md" not in refs

    content = load_skill_reference(sdir, "references/guide.md")
    assert "Capture trace on first retry" in content

    for bad_path in ("../secret.txt", "references/../../secret.txt", "/etc/passwd", "references/escape.md"):
        with pytest.raises(ValueError):
            load_skill_reference(sdir, bad_path, allow_symlinks=False)

    # Remove escaping symlink so skills_guard classifies the clean skill directory safe
    link.unlink()

    # Wired gateway load_workspace_skill tool supports reference_path & include_references and blocks traversal
    state = tmp_path / "state"
    state.mkdir()
    reg_store = ToolRegistry(workspace=tmp_path)
    rt = SimpleNamespace(workspace=tmp_path, state_dir=state, tools=reg_store, portable_core=False)
    reg = make_tool_registrar(rt, registry=reg_store)
    register_workspace_skills(rt, reg, tmp_path)

    loaded = reg_store.execute(
        "load_workspace_skill",
        {"name": "playwright-e2e-audit", "reference_path": "references/guide.md", "include_references": True},
    )
    assert loaded.ok, loaded.error
    data = json.loads(loaded.output)
    assert data["name"] == "playwright-e2e-audit"
    assert "procedure_data" in data
    assert "references/guide.md" in data["available_references"]
    assert "Capture trace on first retry" in data["reference_content"]
    assert "references/guide.md" in data["references"]

    blocked = reg_store.execute(
        "load_workspace_skill",
        {"name": "playwright-e2e-audit", "reference_path": "../secret.txt"},
    )
    assert blocked.ok is False

    searched = search_unified_skills(rt, workspace=tmp_path, query="Playwright browser e2e trace", limit=3)
    assert searched["matches"] and searched["matches"][0]["name"] == "playwright-e2e-audit"
    assert "references/guide.md" in searched["matches"][0]["references"]
    assert "<relevant_skills>" in searched["hint"]


def test_agent_loop_end_to_end_zero_cache_thrash_and_reference_driven_artifact(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    state = tmp_path / "state"
    ws.mkdir()
    state.mkdir()
    _seed_domain_skills(ws)

    tools = ToolRegistry(workspace=ws)
    register_builtin_tools(tools, workspace=ws)
    rt = SimpleNamespace(workspace=ws, state_dir=state, tools=tools, portable_core=False)
    reg = make_tool_registrar(rt, registry=tools)
    register_workspace_skills(rt, reg, ws)

    static_system_prompt = "You are Jaeger, a focused engineering agent."

    # 1. Irrelevant turn: ZERO <relevant_skills> injection, static messages[0] untouched
    casual_model = ReplayModel([{"content": "Doing well! Ready when you are.", "tool_calls": []}])
    casual_loop = AgentLoop(model=casual_model, tools=tools, system_prompt=static_system_prompt, workspace=ws)
    casual_res = casual_loop.run_turn("hello how are you doing today?")
    assert casual_res["verdict"] == "complete"
    casual_msgs = casual_model.calls[0]["messages"]
    assert casual_msgs[0]["content"] == static_system_prompt
    assert len(casual_msgs[0]["content"]) < 7200
    assert "<relevant_skills>" not in casual_msgs[-1]["content"]

    # 2. Relevant turn: <relevant_skills> injected ONLY into trailing user message;
    #    model loads SKILL.md + companion reference -> writes verified artifact
    skill_model = ReplayModel([
        {
            "content": "Loading the WebGL craft skill and shader companion guide.",
            "tool_calls": [
                {
                    "id": "tc_load_1",
                    "name": "load_workspace_skill",
                    "arguments": {"name": "jaeger-ui-craft", "reference_path": "references/shaders.md"},
                }
            ],
        },
        {
            "content": "Writing verified WebGL artifact following the loaded guide.",
            "tool_calls": [
                {
                    "id": "tc_write_1",
                    "name": "write_file",
                    "arguments": {
                        "path": "dashboard.html",
                        "content": "<!doctype html><canvas data-dpr-cap='2' data-precision='highp'></canvas>\n",
                    },
                }
            ],
        },
        {"content": "Created dashboard.html using highp GLSL precision and clamped DPR=2.", "tool_calls": []},
    ])
    skill_loop = AgentLoop(model=skill_model, tools=tools, system_prompt=static_system_prompt, workspace=ws)
    res = skill_loop.run_turn("Design a 3D WebGL dashboard using ThreeJS shaders")
    assert res["verdict"] == "complete"

    first_call_msgs = skill_model.calls[0]["messages"]
    # Static system prompt messages[0] is 100% identical across casual & skill-matched turns (KV-cache stable!)
    assert first_call_msgs[0]["content"] == static_system_prompt == casual_msgs[0]["content"]
    assert len(first_call_msgs[0]["content"]) < 7200
    assert "<relevant_skills>" not in first_call_msgs[0]["content"]

    # Trailing user message received bounded <relevant_skills> hint with companion ref pointer
    tail_user = first_call_msgs[-1]["content"]
    assert "<relevant_skills>" in tail_user
    assert "jaeger-ui-craft" in tail_user
    assert "references/shaders.md" in tail_user

    # Model received the companion reference content and created the verified artifact
    tool_msgs = [m for m in res["messages"] if m.get("role") == "tool" and m.get("name") == "load_workspace_skill"]
    assert len(tool_msgs) == 1
    assert "clamp DPR to 2" in tool_msgs[0]["content"]
    artifact = ws / "dashboard.html"
    assert artifact.is_file()
    assert "data-dpr-cap='2'" in artifact.read_text(encoding="utf-8")
