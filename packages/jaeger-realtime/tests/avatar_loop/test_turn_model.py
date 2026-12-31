"""Acceptance tests for dynamic oMLX AvatarTurnModel discovery and weight-license gating."""

from __future__ import annotations

import json

import pytest
from jaeger_realtime.avatar_loop.turn_model import AvatarTurnModel, infer_model_license
from jaeger_skills.plugin_catalog import check_weight_fetch


def test_turn_model_dynamically_resolves_omlx_model_without_hardcoding() -> None:
    seen_models: list[str] = []

    def fake_discover() -> tuple[list[str], str]:
        return ["mlx-community/Qwen3-VL-4B-Instruct-4bit", "Qwen3-4B-Instruct-2507-4bit"], "ok"

    def fake_complete(model_id: str, messages: list[dict[str, str]], _max_tokens: int) -> str:
        seen_models.append(model_id)
        assert messages[-1]["content"] == "Hey Ares, how are you?"
        return json.dumps({
            "reply": "Doing great! Ready when you are.",
            "emotion": "warm",
            "gaze": "user",
            "backchannel": "nod",
            "handoff": False,
        })

    tm = AvatarTurnModel(
        discover_fn=fake_discover,
        completion_fn=fake_complete,
        weight_license_checker=check_weight_fetch,
    )
    model_id, reason = tm.resolve_model()
    assert model_id == "Qwen3-4B-Instruct-2507-4bit"
    assert reason == "omlx_resolved"

    decision = tm.plan_turn("Hey Ares, how are you?")
    assert seen_models == ["Qwen3-4B-Instruct-2507-4bit"]
    assert decision.reply_text == "Doing great! Ready when you are."
    assert decision.emotion == "warm"
    assert decision.gaze == "user"
    assert decision.backchannel == "nod"
    assert decision.should_handoff is False


def test_turn_model_rejects_red_flagged_and_unknown_license_models() -> None:
    def fake_discover() -> tuple[list[str], str]:
        return [
            "meta-llama/Llama-3.2-3B-Instruct",
            "mystery-org/unlicensed-model-7b",
            "google/gemma-3-12b-it",
        ], "ok"

    tm = AvatarTurnModel(
        discover_fn=fake_discover,
        weight_license_checker=check_weight_fetch,
    )
    model_id, reason = tm.resolve_model()
    assert model_id == ""
    assert "license_blocked" in reason

    with pytest.raises(RuntimeError, match="avatar_turn_model_unavailable"):
        tm.plan_turn("hello")


def test_turn_model_skips_denied_model_and_picks_next_allowed_omlx_model() -> None:
    def fake_discover() -> tuple[list[str], str]:
        return [
            "mistralai/Ministral-8B-Instruct-2410",
            "mlx-community/Ministral-3-3B-Instruct-2512-4bit",
        ], "ok"

    tm = AvatarTurnModel(
        discover_fn=fake_discover,
        weight_license_checker=check_weight_fetch,
    )
    model_id, reason = tm.resolve_model()
    assert model_id == "mlx-community/Ministral-3-3B-Instruct-2512-4bit"
    assert reason == "omlx_resolved"
    assert infer_model_license("unknown-vendor/custom-model") == ""
