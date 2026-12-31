"""Regression tests ensuring cloud & subscription models never acquire local heavy-model RAM slots."""

from __future__ import annotations

import pytest

from jaeger_models import infer_local_model_backend, is_cloud_model_id, is_local_heavy_model


@pytest.mark.parametrize(
    "model_id",
    [
        "codex:gpt-6-sol",
        "codex:gpt-6.3-astra",
        "chatgpt:gpt-6-sol",
        "agy-acp:gemini-4-neon-high",
        "agy-gemini:gemini-4-neon-high",
        "agy-claude:claude-opus-5-5-high",
        "agy:gemini-4-neon-high",
        "grok:grok-4.7",
        "xai-oauth:grok-4.7",
        "claude:default",
        "gemini-cli:default",
        "nous:hermes-4",
        "google-ai-ultra:gemini-4-neon",
        "openai:gpt-6.3-astra",
        "anthropic:claude-opus-5-5",
        "deepseek-v4-pro:0813-cloud",
        "openrouter:anthropic/claude-3.7-sonnet",
    ],
)
def test_cloud_and_subscription_models_never_claim_local_heavy_slot(model_id: str) -> None:
    assert is_cloud_model_id(model_id) is True
    assert infer_local_model_backend(model_id) is None
    assert is_local_heavy_model(model_id) is False


def test_bare_openrouter_slug_also_never_claims_local_slot() -> None:
    assert infer_local_model_backend("anthropic/claude-3.7-sonnet") is None
    assert is_local_heavy_model("anthropic/claude-3.7-sonnet") is False


@pytest.mark.parametrize(
    ("model_id", "expected_backend"),
    [
        ("omlx:Qwen3-4B-Instruct-2507-4bit", "omlx"),
        ("mlx:mlx-community/Qwen3-8B-4bit", "local_engine"),
        ("gguf:gemma-4-E4B-it-Q4_K_M", "local_engine"),
        ("ollama:qwen3:8b", "ollama"),
        ("qwen3.5:9b", "ollama"),
    ],
)
def test_true_local_models_still_resolve_local_backend(model_id: str, expected_backend: str) -> None:
    assert infer_local_model_backend(model_id) == expected_backend
    assert is_local_heavy_model(model_id) is True
