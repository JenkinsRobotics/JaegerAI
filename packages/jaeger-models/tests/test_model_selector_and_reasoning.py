"""Regression tests for reasoning effort ladder, Codex live model parsing, Grok filtering, and Antigravity sorting."""
from __future__ import annotations

import pytest

from jaeger_models.antigravity_cli import (
    _agy_model_sort_key,
    collapse_agy_model_families,
    resolve_agy_effort_slug,
)
from jaeger_models.codex_oauth import build_codex_responses_body, parse_codex_models_payload
from jaeger_models.grok_cli import filter_and_sort_grok_models, parse_grok_models_output
from jaeger_models.hybrid_routing import HybridRoutingStore
from jaeger_models.reasoning_effort import (
    EFFORT_LADDER,
    clamp_reasoning_effort,
    model_capabilities,
    normalize_reasoning_effort,
)


def test_reasoning_effort_ladder_and_clamping() -> None:
    assert EFFORT_LADDER == ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
    assert normalize_reasoning_effort("off") == "none"
    assert normalize_reasoning_effort("min") == "minimal"
    assert normalize_reasoning_effort("Med") == "medium"
    assert normalize_reasoning_effort("XHigh") == "xhigh"
    assert normalize_reasoning_effort("ultra") == "ultra"
    assert normalize_reasoning_effort("bogus", default="medium") == "medium"

    # Codex GPT-6.3 Astra: supports low..max (no disable, clamps minimal->low, ultra->max).
    assert clamp_reasoning_effort("none", provider="codex", model="gpt-6.3-astra") == "low"
    assert clamp_reasoning_effort("minimal", provider="codex", model="gpt-6.3-astra") == "low"
    assert clamp_reasoning_effort("ultra", provider="codex", model="gpt-6.3-astra") == "max"
    assert clamp_reasoning_effort("max", provider="codex", model="gpt-6.3-astra") == "max"

    # Codex GPT-6 Sol: supports none + low..max.
    assert clamp_reasoning_effort("none", provider="codex", model="gpt-6-sol") == "none"
    assert clamp_reasoning_effort("xhigh", provider="codex", model="gpt-6-sol") == "xhigh"

    # Grok 4.7 supports low..xhigh; older Grok tops out at high.
    assert clamp_reasoning_effort("xhigh", provider="grok", model="grok-4.7") == "xhigh"
    assert clamp_reasoning_effort("ultra", provider="grok", model="grok-4.7") == "xhigh"
    assert clamp_reasoning_effort("xhigh", provider="grok", model="grok-4.3") == "high"


def test_codex_responses_body_clamps_ultra_and_max() -> None:
    body_max = build_codex_responses_body("gpt-6.3-astra", [{"role": "user", "content": "hi"}], reasoning_effort="ultra")
    assert body_max["reasoning"]["effort"] == "max"

    body_min = build_codex_responses_body("gpt-6.3-astra", [{"role": "user", "content": "hi"}], reasoning_effort="minimal")
    assert body_min["reasoning"]["effort"] == "low"


def test_parse_codex_models_payload_newest_priority_and_hides_hidden() -> None:
    payload = {
        "models": [
            {"slug": "gpt-6-sol", "priority": 8, "visibility": "list", "display_name": "GPT-6-Sol", "context_window": 272000},
            {"slug": "gpt-5.6-sol", "priority": 10, "visibility": "hide", "display_name": "GPT-5.6-Sol"},
            {
                "slug": "gpt-6.3-astra",
                "priority": 1,
                "visibility": "list",
                "display_name": "GPT-6.3-Astra",
                "context_window": 272000,
                "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}, {"effort": "xhigh"}, {"effort": "max"}],
            },
            {"slug": "gpt-6.1-terra", "priority": 5, "visibility": "list", "display_name": "GPT-6.1 Terra", "context_window": 500000},
        ]
    }
    parsed = parse_codex_models_payload(payload)
    assert [m["slug"] for m in parsed] == ["gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-sol"]
    assert parsed[0]["label"] == "GPT-6.3 Astra"
    assert parsed[0]["supported_efforts"] == ["low", "medium", "high", "xhigh", "max"]
    assert parsed[1]["label"] == "GPT-6.1 Terra"
    assert parsed[2]["label"] == "GPT-6 Sol"


def test_filter_and_sort_grok_models_strips_cursor_clutter() -> None:
    raw = (
        "You are logged in with cursor.com.\n"
        "Available models:\n"
        "  - default\n"
        "  - aws-bedrock-ergo-1-0\n"
        "  - claude-opus-5-6\n"
        "  - gpt-6.2-sol\n"
        "  - grok-4.20-0309-non-reasoning\n"
        "  - grok-4.3\n"
        "  - grok-4.5\n"
        "  - grok-4.6\n"
        "  * grok-4.7 (default)\n"
        "  - grok-4.20-0309-reasoning\n"
    )
    filtered = filter_and_sort_grok_models(parse_grok_models_output(raw))
    assert [slug for slug, _ in filtered] == [
        "grok-4.7",
        "grok-4.6",
        "grok-4.5",
        "grok-4.3",
        "grok-4.20-0309-reasoning",
        "grok-4.20-0309-non-reasoning",
    ]
    assert filtered[0][1] == "Grok 4.7"


def test_agy_models_sort_best_family_and_tier_first() -> None:
    items = [
        ("gemini-4-helium-low", "Gemini Helium (Low)"),
        ("gemini-4-carbon-high", "Gemini Carbon (High)"),
        ("gemini-4-neon-low", "Gemini Neon (Low)"),
        ("gemini-4-neon-xhigh", "Gemini Neon (XHigh)"),
        ("gemini-4-neon-high", "Gemini Neon (High)"),
    ]
    ordered = sorted(items, key=_agy_model_sort_key)
    assert [s for s, _ in ordered] == [
        "gemini-4-neon-xhigh",
        "gemini-4-neon-high",
        "gemini-4-neon-low",
        "gemini-4-carbon-high",
        "gemini-4-helium-low",
    ]


def test_hybrid_routing_store_persists_full_effort_ladder(tmp_path) -> None:
    store = HybridRoutingStore(tmp_path)
    for raw, expected in (("off", "none"), ("min", "minimal"), ("xhigh", "xhigh"), ("max", "max"), ("ultra", "ultra")):
        cfg = store.update(reasoning_effort=raw)
        assert cfg.reasoning_effort == expected
        assert store.load().reasoning_effort == expected
    with pytest.raises(ValueError):
        store.update(reasoning_effort="invalid-effort")


def test_model_capabilities_exposes_reasoning_controls() -> None:
    caps_astra = model_capabilities("codex:gpt-6.3-astra")
    assert caps_astra["reasoning"] is True
    assert caps_astra["can_disable_reasoning"] is True
    assert "xhigh" in caps_astra["reasoning_efforts"]
    assert "max" in caps_astra["reasoning_efforts"]

    caps_non_r = model_capabilities("grok:grok-4.20-0309-non-reasoning")
    assert caps_non_r["reasoning"] is False
    assert caps_non_r["can_disable_reasoning"] is False


def test_collapse_agy_model_families_deduplicates_efforts_and_rewrites_slug() -> None:
    parsed = [
        ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
        ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
        ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
        ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
        ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
        ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
        ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
        ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
        ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
        ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ]
    families = collapse_agy_model_families(parsed)
    assert [f["slug"] for f in families] == [
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-pro-orchestrator-neon",
        "claude-opus-5-5",
    ]
    assert families[0]["label"] == "Gemini 4 Neon"
    assert families[0]["supported_efforts"] == ["low", "medium", "high", "xhigh"]
    assert families[1]["supported_efforts"] == ["low", "medium", "high"]
    assert families[3]["label"] == "Claude Opus 5.5"
    assert families[3]["supported_efforts"] == ["low", "medium", "high"]

    # Clean base slugs resolve cleanly for every thinking level (and default to high when omitted).
    assert resolve_agy_effort_slug("gemini-4-neon", "xhigh") == "gemini-4-neon-xhigh"
    assert resolve_agy_effort_slug("gemini-4-neon", "medium") == "gemini-4-neon-medium"
    assert resolve_agy_effort_slug("gemini-4-neon", "low") == "gemini-4-neon-low"
    assert resolve_agy_effort_slug("gemini-4-neon", None) == "gemini-4-neon-high"
    assert resolve_agy_effort_slug("gemini-4-carbon", "xhigh") == "gemini-4-carbon-high"
    assert resolve_agy_effort_slug("claude-opus-5-5", "xhigh") == "claude-opus-5-5-high"
    assert resolve_agy_effort_slug("claude-opus-5-5", "medium") == "claude-opus-5-5-medium"
    # Legacy effort-suffixed slugs still rewrite cleanly.
    assert resolve_agy_effort_slug("gemini-4-neon-high", "xhigh") == "gemini-4-neon-xhigh"
    assert resolve_agy_effort_slug("gemini-4-neon-high", "low") == "gemini-4-neon-low"
    assert resolve_agy_effort_slug("claude-opus-5-5-high", "xhigh") == "claude-opus-5-5-high"
    assert resolve_agy_effort_slug("claude-opus-5-5-high", "medium") == "claude-opus-5-5-medium"
    # Non-effort orchestrator models remain untouched.
    assert resolve_agy_effort_slug("gemini-pro-orchestrator-neon", "high") == "gemini-pro-orchestrator-neon"


def test_antigravity_acp_model_applies_reasoning_effort_slug() -> None:
    from jaeger_models.antigravity_acp import AntigravityAcpModel

    captured: list[str | None] = []

    class _FakeAcp:
        _warm_sessions: dict = {}

        def prompt(self, _text, *, model_slug=None, **_kw):
            captured.append(model_slug)
            return "ok", {"prompt_tokens": 1, "completion_tokens": 1}

    mdl = AntigravityAcpModel("agy-acp:gemini-4-neon", client=_FakeAcp(), reasoning_effort="low")
    res = mdl.complete([{"role": "user", "content": "hi"}])
    assert captured == ["gemini-4-neon-low"]
    assert res["served_model"] == "gemini-4-neon-low"

    res2 = mdl.complete([{"role": "user", "content": "hi"}], reasoning_effort="xhigh")
    assert captured[-1] == "gemini-4-neon-xhigh"
    assert res2["served_model"] == "gemini-4-neon-xhigh"


def test_cli_effort_is_forwarded_with_transport_limits(monkeypatch):
    from jaeger_models import CliSubscriptionModel

    monkeypatch.setattr("jaeger_models.cli_subscription._find_binary", lambda name: name)
    grok = CliSubscriptionModel("grok:grok-4.7")._build_command("test", effort="low")
    assert grok[grok.index("--reasoning-effort") + 1] == "low"
    codex = CliSubscriptionModel("codex:gpt-6.3-astra")._build_command("test", effort="ultra")
    assert 'model_reasoning_effort="max"' in codex
