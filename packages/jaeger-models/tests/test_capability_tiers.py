"""Unit tests for 4-tier capability routing (local-routine, standard, deep-coding, private-only)."""

from __future__ import annotations

import pytest

from jaeger_models import (
    CAPABILITY_TIERS,
    HybridRoutingConfig,
    infer_capability_tier,
    is_capability_tier,
    normalize_capability_tier,
    resolve_capability_tier,
)


def test_normalize_and_aliases() -> None:
    assert CAPABILITY_TIERS == ("local-routine", "standard", "deep-coding", "private-only")
    assert normalize_capability_tier("local-routine") == "local-routine"
    assert normalize_capability_tier("local_routine") == "local-routine"
    assert normalize_capability_tier("  DEEP_CODING ") == "deep-coding"
    assert normalize_capability_tier("private_only") == "private-only"
    assert normalize_capability_tier("Standard") == "standard"
    assert normalize_capability_tier("gpt-5") is None
    assert normalize_capability_tier("") is None
    assert is_capability_tier("deep_coding") is True
    assert is_capability_tier("jaeger") is False


def test_resolve_all_four_tiers_from_hybrid_config() -> None:
    cfg = HybridRoutingConfig(
        primary="anthropic:claude-sonnet-4-5",
        background="ollama:qwen3:8b",
        coding_model="openai:gpt-5-codex",
        fallback="ollama:qwen3:14b",
        jev_local_model="ollama:qwen3:8b",
    )

    lr = resolve_capability_tier("local_routine", cfg)
    assert lr.tier == "local-routine"
    assert lr.model_id == "ollama:qwen3:8b"
    assert lr.local_only is True
    assert lr.source == "background"

    st = resolve_capability_tier("standard", cfg)
    assert st.tier == "standard"
    assert st.model_id == "anthropic:claude-sonnet-4-5"
    assert st.local_only is False

    dc = resolve_capability_tier("deep-coding", cfg)
    assert dc.tier == "deep-coding"
    assert dc.model_id == "openai:gpt-5-codex"
    assert dc.source == "coding_model"

    po = resolve_capability_tier("private_only", cfg)
    assert po.tier == "private-only"
    assert po.model_id == "ollama:qwen3:8b"
    assert po.local_only is True


def test_deep_coding_falls_back_to_primary_when_unset() -> None:
    cfg = HybridRoutingConfig(primary="anthropic:claude-sonnet-4-5", coding_model="")
    dc = resolve_capability_tier("deep-coding", cfg)
    assert dc.model_id == "anthropic:claude-sonnet-4-5"
    assert dc.source == "primary"


def test_local_routine_skips_cloud_background_and_uses_local_fallback() -> None:
    cfg = HybridRoutingConfig(
        primary="openai:gpt-5",
        background="openrouter:qwen/qwen3-coder",
        fallback="ollama:qwen3:8b",
    )
    lr = resolve_capability_tier("local-routine", cfg)
    assert lr.model_id == "ollama:qwen3:8b"
    assert lr.local_only is True
    assert lr.source == "fallback"


def test_private_only_and_local_routine_fail_closed_without_local_model() -> None:
    cloud_only = HybridRoutingConfig(
        primary="openai:gpt-5",
        background="anthropic:claude-haiku-4-5",
        coding_model="openai:gpt-5-codex",
        fallback="openrouter:meta/llama-3",
        jev_local_model="",
    )
    with pytest.raises(PermissionError, match="private-only"):
        resolve_capability_tier("private-only", cloud_only)
    with pytest.raises(PermissionError, match="local-routine"):
        resolve_capability_tier("local-routine", cloud_only)


def test_private_only_can_use_available_local_models() -> None:
    cloud_only = HybridRoutingConfig(primary="openai:gpt-5")
    po = resolve_capability_tier(
        "private-only", cloud_only, available_local_models=("ollama:llama3.2:3b",),
    )
    assert po.model_id == "ollama:llama3.2:3b"
    assert po.local_only is True


def test_unknown_tier_raises_value_error() -> None:
    cfg = HybridRoutingConfig(primary="ollama:qwen3:8b")
    with pytest.raises(ValueError, match="Unknown capability tier"):
        resolve_capability_tier("ultra-max", cfg)


def test_infer_capability_tier() -> None:
    assert infer_capability_tier("hello there") == "standard"
    assert infer_capability_tier("please debug this python traceback") == "deep-coding"
    assert infer_capability_tier("background check", is_autonomous=True) == "local-routine"
    assert infer_capability_tier("secret bank tax info", sensitive=True) == "private-only"
    assert infer_capability_tier("hello", explicit_tier="deep_coding") == "deep-coding"
