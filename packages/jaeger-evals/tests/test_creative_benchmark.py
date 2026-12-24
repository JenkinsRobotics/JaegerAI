"""Unit tests for the Jaeger Creative Engineering Benchmark & Evidence Exchange."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jaeger_evals import (
    CREATIVE_BENCHMARK_SCHEMA,
    EVIDENCE_BUNDLE_SCHEMA,
    CreativeBenchmarkReport,
    CreativeBrowserMetrics,
    build_receipt,
    compare_creative_reports,
    default_creative_benchmark_tasks,
    default_creative_holdout_tasks,
    evaluate_creative_workspace,
    export_evidence_exchange_bundle,
    scan_workspace_licenses,
    verify_non_metered_model,
)


def _write_clean_demo(ws: Path) -> None:
    (ws / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>IGNITION Demo</title>
  <style>
    :root { --ign-void: #030509; --ign-electric: #168BFF; }
    body { background: var(--ign-void); color: #EDF5FF; }
    button:focus-visible { outline: 2px solid var(--ign-electric); }
    @media (prefers-reduced-motion: reduce) { * { animation: none !important; } }
    @media (max-width: 640px) { main { padding: 12px; } }
  </style>
</head>
<body>
  <main>
    <h1>JAEGER AI</h1>
    <div role="group" aria-label="Visual Effects">
      <button data-effects="full">Full</button>
      <button data-effects="reduced">Reduced</button>
      <button data-effects="off">Off</button>
    </div>
    <canvas id="scene"></canvas>
  </main>
  <script>
    document.addEventListener("visibilitychange", () => { if (document.hidden) return; });
    const ctx = document.getElementById("scene").getContext("webgl") || "fallback";
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )


def test_task_suites_are_complete_and_disjoint() -> None:
    core = default_creative_benchmark_tasks()
    holdout = default_creative_holdout_tasks()
    assert len(core) == 12
    assert len(holdout) == 6
    core_ids = {t.task_id for t in core}
    holdout_ids = {t.task_id for t in holdout}
    assert len(core_ids) == 12
    assert len(holdout_ids) == 6
    assert core_ids.isdisjoint(holdout_ids)
    assert all(t.suite == "core" for t in core)
    assert all(t.suite == "holdout" for t in holdout)


def test_verify_non_metered_model_enforces_subscription_and_local_guard() -> None:
    payload = {
        "models": [
            {
                "id": "codex:gpt-6.3-astra",
                "label": "GPT-6.3 Astra",
                "provider": "codex",
                "available": True,
                "billing_mode": "included",
                "residency": "cloud",
                "auth_method": "oauth_subscription",
                "pricing": {"input_per_mtok_usd": 0.0, "output_per_mtok_usd": 0.0},
            },
            {
                "id": "omlx:local-model",
                "label": "Local MLX",
                "provider": "omlx",
                "available": True,
                "billing_mode": "local",
                "residency": "local",
                "pricing": {"input_per_mtok_usd": 0.0, "output_per_mtok_usd": 0.0},
            },
            {
                "id": "openai:metered-api",
                "label": "Metered API",
                "provider": "openai",
                "available": True,
                "billing_mode": "metered",
                "residency": "cloud",
                "pricing": {"input_per_mtok_usd": 5.0, "output_per_mtok_usd": 15.0},
            },
        ]
    }
    ok_sub = verify_non_metered_model(payload, "codex:gpt-6.3-astra")
    assert ok_sub["metered"] is False
    assert ok_sub["billing_mode"] == "included"

    ok_local = verify_non_metered_model(payload, "omlx:local-model")
    assert ok_local["metered"] is False

    with pytest.raises(ValueError, match="Refusing metered model route"):
        verify_non_metered_model(payload, "openai:metered-api")

    allowed = verify_non_metered_model(payload, "openai:metered-api", allow_metered=True)
    assert allowed["metered"] is True

    with pytest.raises(ValueError, match="not found"):
        verify_non_metered_model(payload, "codex:nonexistent")


def test_evaluate_creative_workspace_passes_clean_artifact_and_flags_violations(tmp_path: Path) -> None:
    task = default_creative_benchmark_tasks()[0]
    clean_ws = tmp_path / "clean"
    clean_ws.mkdir()
    _write_clean_demo(clean_ws)

    browser = CreativeBrowserMetrics(
        served_ok=True,
        http_status=200,
        core_content_ms=140.0,
        console_error_count=0,
        page_error_count=0,
        broken_asset_count=0,
        desktop_overflow_px=0,
        tablet_overflow_px=0,
        mobile_overflow_px=0,
        measured_fps=60.0,
        background_pause_ok=True,
        reduced_motion_ok=True,
        webgl_fallback_ok=True,
        effects_toggle_ok=True,
        keyboard_focus_ok=True,
        a11y_violation_count=0,
    )
    res = evaluate_creative_workspace(
        task,
        clean_ws,
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        elapsed_s=18.2,
        tool_calls=5,
        browser=browser,
    )
    assert res.passed is True
    assert res.checks_passed == res.checks_total
    assert res.license_violations == ()
    assert res.privacy_violations == ()

    bad_ws = tmp_path / "bad"
    bad_ws.mkdir()
    (bad_ws / "index.html").write_text(
        "<!-- Licensed under GPLv3 + Commons Clause --><form><input type='email'></form>",
        encoding="utf-8",
    )
    bad_res = evaluate_creative_workspace(
        task,
        bad_ws,
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        elapsed_s=5.0,
    )
    assert bad_res.passed is False
    assert bad_res.axes["licensing"] is False
    assert bad_res.axes["code_quality"] is False
    assert len(scan_workspace_licenses(bad_ws)) == 2

    empty_ws = tmp_path / "empty"
    empty_ws.mkdir()
    empty_res = evaluate_creative_workspace(
        task,
        empty_ws,
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        elapsed_s=1.0,
        browser=CreativeBrowserMetrics(served_ok=False, http_status=404),
    )
    assert empty_res.passed is False
    for axis in ("technical_correctness", "performance", "responsiveness", "accessibility", "browser_compatibility"):
        assert empty_res.axes[axis] is False


def test_compare_reports_and_sanitized_evidence_exchange_bundle(tmp_path: Path) -> None:
    task = default_creative_benchmark_tasks()[0]
    ws_base = tmp_path / "ws_base"
    ws_base.mkdir()
    (ws_base / "index.html").write_text("<h1>stub</h1>", encoding="utf-8")

    ws_v2 = tmp_path / "ws_v2"
    ws_v2.mkdir()
    _write_clean_demo(ws_v2)

    r_base = evaluate_creative_workspace(task, ws_base, agent_label="jaeger", model_id="codex:gpt-6.3-astra", elapsed_s=10.0)
    r_v2 = evaluate_creative_workspace(task, ws_v2, agent_label="jaeger", model_id="codex:gpt-6.3-astra", elapsed_s=15.0)
    assert r_base.passed is False
    assert r_v2.passed is True

    rep_base = CreativeBenchmarkReport(
        schema=CREATIVE_BENCHMARK_SCHEMA,
        run_id="base-1",
        label="baseline-v1",
        suite="core",
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        jaeger_commit="abc1234",
        skill_version="1.0.0",
        created_utc="2026-12-24T00:00:00Z",
        cases=(r_base,),
    )
    rep_v2 = CreativeBenchmarkReport(
        schema=CREATIVE_BENCHMARK_SCHEMA,
        run_id="v2-1",
        label="post-upgrade-v2",
        suite="core",
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        jaeger_commit="def5678",
        skill_version="2.0.0",
        created_utc="2026-12-24T01:00:00Z",
        cases=(r_v2,),
    )
    delta = compare_creative_reports(rep_base, rep_v2)
    assert delta["improved"] == 1
    assert delta["regressed"] == 0
    assert delta["model_match"] is True

    receipt = build_receipt(task, r_v2, ws_v2, jaeger_commit="def5678", skill_version="2.0.0")
    bundle_dir = tmp_path / "bundle"
    manifest = export_evidence_exchange_bundle(
        bundle_dir,
        reports=[rep_base, rep_v2],
        receipts=[receipt],
        artifact_workspaces={task.task_id: ws_v2},
        delta_comparison=delta,
        sanitized_traces={"agent_network_v1": {"run_id": "rec-1", "events": [{"step": 1, "agent": "Jaeger"}]}},
    )
    assert manifest["schema"] == EVIDENCE_BUNDLE_SCHEMA
    assert manifest["sanitization_verified"] is True
    assert manifest["receipt_count"] == 1
    assert (bundle_dir / "manifest.json").is_file()
    assert f"artifacts/{task.task_id}/index.html" in manifest["sha256_index"]

    # Fail-closed privacy leak rejection
    leaky_ws = tmp_path / "leaky"
    leaky_ws.mkdir()
    _write_clean_demo(leaky_ws)
    (leaky_ws / "leak.txt").write_text("https://my-host.tail80f206.ts.net:8445", encoding="utf-8")
    with pytest.raises(ValueError, match="tailscale_host"):
        export_evidence_exchange_bundle(
            tmp_path / "bad_bundle",
            reports=[rep_v2],
            receipts=[receipt],
            artifact_workspaces={task.task_id: leaky_ws},
        )
