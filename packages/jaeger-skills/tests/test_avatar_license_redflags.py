"""Acceptance tests for Avatar Home SPDX red-flag deny list and fail-closed check_weight_fetch."""

from __future__ import annotations

import pytest
from jaeger_skills.plugin_catalog import (
    RED_FLAGGED_COMPONENTS,
    PluginCatalog,
    PluginCatalogEntry,
    PluginCatalogGate,
    PluginLicenseError,
    assert_weight_fetch_allowed,
    check_weight_fetch,
)

ALL_RED_FLAGGED_ITEMS: list[str] = [
    "Piper",
    "Fay",
    "unspeech",
    "SillyTavern",
    "Wav2Lip",
    "LLaMA-Omni2",
    "Fish Speech",
    "IndexTTS",
    "Audio2Face",
    "PersonaPlex",
    "Nemotron",
    "Audio2Photoreal",
    "InsightFace",
    "LivePortrait",
    "openWakeWord",
    "Live2D Cubism Core",
    "TEN VAD",
    "aituber-kit",
    "handcrafted-persona-engine",
    "Ultralight-Digital-Human",
    "Kyutai Expresso",
    "Porcupine",
    "espeakng-loader",
    "phonemizer",
    "phonemizer-fork",
    "espeak-ng",
    "Parakeet",
    "Kyutai STT",
    "Moshiko",
    "Llama 3.2",
    "Llama 3.3",
    "Gemma 3",
    "FLUX.1 dev",
    "SenseVoice Small",
    "LFM3 Omni",
    "Ministral-8B-Instruct-2410",
]

DENIED_LICENSES: list[str] = [
    "CC-BY-4.0",
    "CC-BY-3.0",
    "CC-BY-NC-4.0",
    "CC-BY-ND-4.0",
    "CC-BY-SA-4.0",
    "GPL-3.0",
    "AGPL-3.0",
    "proprietary",
    "non-commercial",
    "custom-restrictive",
    "modified LGPL-2.1",
    "vendored LGPL-3.0",
    "unknown",
    "",
]


@pytest.mark.parametrize("component", ALL_RED_FLAGGED_ITEMS)
def test_red_flagged_component_rejected_by_weight_fetch_and_catalog_gate(component: str) -> None:
    res = check_weight_fetch(component, revision="main", license="MIT")
    assert res.allowed is False
    assert "Red-flagged" in res.reason

    slug = component.lower().replace(" ", "-").replace(".", "-")
    entry = PluginCatalogEntry(
        id="safe-wrapper-id",
        version="1.0.0",
        sha256="a" * 64,
        source=f"https://example.com/{slug}",
        license="MIT",
        review_status="reviewed",
        name=component,
    )
    gate = PluginCatalogGate(PluginCatalog(entries=[entry]))
    dec = gate.evaluate_entry("safe-wrapper-id")
    assert dec.allowed is False
    assert dec.code == "red_flagged"


@pytest.mark.parametrize("bad_license", DENIED_LICENSES)
def test_check_weight_fetch_fails_closed_on_denied_or_unknown_licenses(bad_license: str) -> None:
    res = check_weight_fetch("org/clean-model-4b", revision="rev1", license=bad_license)
    assert res.allowed is False
    with pytest.raises(PluginLicenseError):
        assert_weight_fetch_allowed("org/clean-model-4b", revision="rev1", license=bad_license)


def test_check_weight_fetch_allows_permissive_and_unmodified_lgpl_only() -> None:
    assert len(RED_FLAGGED_COMPONENTS) >= len(ALL_RED_FLAGGED_ITEMS)
    ok_apache = check_weight_fetch("Qwen3-4B-Instruct-2507-4bit", revision="main", license="Apache-2.0")
    assert ok_apache.allowed is True

    ok_mit = check_weight_fetch("openai/whisper-base.en", revision="main", license="MIT")
    assert ok_mit.allowed is True

    # Unmodified LGPL allowed when explicitly marked unmodified=True; denied otherwise.
    denied_lgpl = check_weight_fetch("num2words", revision="0.5.14", license="LGPL-2.1-only", unmodified=False)
    assert denied_lgpl.allowed is False

    ok_unmodified_lgpl = check_weight_fetch("num2words", revision="0.5.14", license="LGPL-2.1-only", unmodified=True)
    assert ok_unmodified_lgpl.allowed is True

    # Even with unmodified=True, explicitly modified/vendored LGPL stays blocked.
    denied_mod_lgpl = check_weight_fetch("vendored-lib", revision="1.0", license="modified LGPL-2.1", unmodified=True)
    assert denied_mod_lgpl.allowed is False

    # Missing license (None) fails closed.
    assert check_weight_fetch("org/clean-model", revision="main", license=None).allowed is False
