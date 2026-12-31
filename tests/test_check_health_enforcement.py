"""Regression tests for Score-Raise Wave Lane B check_health enforcement (JH010 + JH001 ratchet)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_check_health():
    spec = importlib.util.spec_from_file_location("check_health", REPO_ROOT / "scripts" / "check_health.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_health"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_jh010_blocks_new_jh009_waiver_even_if_baselined() -> None:
    ch = _load_check_health()
    src = "# health: allow JH009 -- trying to bypass size limit\nx = 1\n"
    rel = "packages/jaeger-tools/src/jaeger_tools/new_big.py"
    findings = ch.analyze_source(src, rel)
    assert any(f.rule == "JH010" for f in findings), findings
    counts = {rel: {"JH010": 1}}
    regressions = ch.compare_against_baseline(findings, counts, baseline={rel: {"JH010": 99}})
    assert any(r.rule == "JH010" for r in regressions)


def test_jh010_allows_only_legacy_other_lane_paths() -> None:
    ch = _load_check_health()
    assert len(ch.LEGACY_JH009_WAIVER_ALLOWLIST) == 7
    # routines.py was split behind a facade (Workstream C); its waiver entry is gone.
    assert "packages/jaeger-orchestration/src/jaeger_orchestration/routines.py" not in ch.LEGACY_JH009_WAIVER_ALLOWLIST
    # provider_telemetry.py was split (backend audit F-1); its waiver entry is gone.
    assert "packages/jaeger-models/src/jaeger_models/provider_telemetry.py" not in ch.LEGACY_JH009_WAIVER_ALLOWLIST
    for rel in ch.LEGACY_JH009_WAIVER_ALLOWLIST:
        assert rel.startswith((
            "packages/jaeger-gateway/",
            "packages/jaeger-orchestration/",
            "packages/jaeger-models/",
        )), f"unexpected owned path in LEGACY_JH009_WAIVER_ALLOWLIST: {rel}"
    sample = next(iter(ch.LEGACY_JH009_WAIVER_ALLOWLIST))
    findings = ch.analyze_source("# health: allow JH009 -- legacy\nx = 1\n", sample)
    assert not any(f.rule == "JH010" for f in findings)


def test_jh001_ratchet_enforces_zero_on_cleaned_paths_even_with_stale_baseline() -> None:
    ch = _load_check_health()
    src = "def f():\n    try:\n        return 1\n    except ValueError:\n        pass\n"
    rel = "packages/jaeger-tools/src/jaeger_tools/builtins.py"
    findings = ch.analyze_source(src, rel)
    assert any(f.rule == "JH001" for f in findings)
    counts = {rel: {"JH001": 1}}
    regressions = ch.compare_against_baseline(findings, counts, baseline={rel: {"JH001": 5}})
    assert len(regressions) == 1 and regressions[0].rule == "JH001"


def test_legacy_jh001_allowlist_contains_zero_owned_paths() -> None:
    ch = _load_check_health()
    other_prefixes = (
        "packages/jaeger-gateway/",
        "packages/jaeger-orchestration/",
        "packages/jaeger-realtime/",
        "packages/jaeger-whisper-stt/",
        "packages/jaeger-kokoro-tts/",
        "packages/jaeger-wake/",
        "packages/jaeger-acp/",
        "packages/jaeger-skills/",
        "packages/jaeger-models/",
    )
    for rel, cap in ch.LEGACY_JH001_ALLOWLIST.items():
        assert cap > 0
        assert rel.startswith(other_prefixes), f"owned path leaked into LEGACY_JH001_ALLOWLIST: {rel}"
