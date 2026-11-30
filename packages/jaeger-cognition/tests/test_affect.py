"""Tests for Conversational Affect, Acting Objectives & Behavioral Rapport Engine."""

from __future__ import annotations

from jaeger_cognition.affect import analyze_assistant_affect, analyze_user_affect


def test_user_affect_greeting_frustration_and_empathy() -> None:
    greet = analyze_user_affect("Hey Jaeger, good morning!")
    assert greet.objective == "greet"
    assert greet.eyebrow_flash is True
    assert greet.nod is True
    assert greet.valence > 0.4

    frust = analyze_user_affect("this avatar is broken and stuck non-stop again!")
    assert frust.objective == "co_regulate"
    assert frust.arousal < 0.45  # calm co-regulation, never mirroring panic
    assert frust.certainty > 0.5
    assert frust.micro_expression == "concern"

    emp = analyze_user_affect("I'm exhausted and overwhelmed today")
    assert emp.objective == "empathize"
    assert emp.head_tilt > 0.2


def test_assistant_affect_completion_eye_contact_lock() -> None:
    done = analyze_assistant_affect("All green — 36 tests passed and the fix is live!")
    assert done.objective == "celebrate"
    assert done.eye_contact_lock is True
    assert done.nod is True

    normal = analyze_assistant_affect("Here is how the architecture works across each layer.")
    assert normal.objective == "present_answer"
    assert normal.eye_contact_lock is True
