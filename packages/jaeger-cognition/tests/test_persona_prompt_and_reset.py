"""Tests for clean non-jargon system prompt layering, custom instructions, and persona reset."""
from __future__ import annotations

from pathlib import Path

from jaeger_cognition.characters import compile_layered_system_prompt
from jaeger_cognition.identity import IdentityProfile, IdentityStore


def test_clean_prompt_separates_internal_rules_and_honors_custom_persona(tmp_path: Path) -> None:
    store = IdentityStore(tmp_path)
    updated = store.update(
        ai_name="Jaeger",
        owner_name="Alex",
        mission="Help Alex ship clean software and manage daily projects.",
        personality="Warm, concise, and direct.",
        custom_instructions="Prefer bullet points only when comparing 3+ options.",
    )
    compiled = store.compile_system_prompt()
    layered = compile_layered_system_prompt(updated)

    for text in (compiled, layered):
        assert "You are Jaeger, partnering with Alex." in text
        assert "Mission: Help Alex ship clean software and manage daily projects." in text
        assert "Style: Warm, concise, and direct." in text
        assert "Custom instructions: Prefer bullet points only when comparing 3+ options." in text
        # User-editable mission/style must appear BEFORE internal runtime/safety boundary notes.
        assert text.index("Mission:") < text.index("<internal_runtime_context>")
        # Explicit anti-parroting instruction must exist internally.
        assert "never recite" in text.lower() or "do not recite" in text.lower()
        # No hardcoded "persistent, local-first" boilerplate in the persona intro line.
        first_line = text.splitlines()[0]
        assert "local-first" not in first_line.lower()
        assert "persistent" not in first_line.lower()

    # Reset restores default mission/personality/custom_instructions while preserving owner_name & ai_name.
    reset_prof = store.reset_persona()
    defaults = IdentityProfile()
    assert reset_prof.ai_name == "Jaeger"
    assert reset_prof.owner_name == "Alex"
    assert reset_prof.mission == defaults.mission
    assert reset_prof.personality == defaults.personality
    assert reset_prof.custom_instructions == ""
