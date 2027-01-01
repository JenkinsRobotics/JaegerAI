"""Unit tests for the Jaeger Creative Engineering Benchmark & Evidence Exchange."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from jaeger_evals import (
    CREATIVE_BENCHMARK_SCHEMA,
    EVIDENCE_BUNDLE_SCHEMA,
    VALID_EXECUTION_STATUSES,
    CreativeBenchmarkReport,
    CreativeBrowserMetrics,
    build_receipt,
    check_skill_in_catalog,
    classify_execution_status,
    compare_creative_reports,
    default_creative_benchmark_tasks,
    default_creative_holdout_tasks,
    evaluate_creative_workspace,
    export_evidence_exchange_bundle,
    extract_tool_call_count,
    scan_workspace_licenses,
    verify_non_metered_model,
)


def _load_runner_module() -> Any:
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "run_creative_benchmark.py"
    spec = importlib.util.spec_from_file_location("run_creative_benchmark_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    assert len(holdout) == 8
    core_ids = {t.task_id for t in core}
    holdout_ids = {t.task_id for t in holdout}
    assert len(core_ids) == 12
    assert len(holdout_ids) == 8
    assert {"H07_kinetic_editorial_story", "H08_isometric_factory_sim"}.issubset(holdout_ids)
    assert core_ids.isdisjoint(holdout_ids)
    assert all(t.suite == "core" for t in core)
    assert all(t.suite == "holdout" for t in holdout)
    assert [t.number for t in holdout] == [101, 102, 103, 104, 105, 106, 107, 108]
    assert all(t.title and t.prompt and t.required_features for t in holdout)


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


def test_execution_status_classification_and_partial_tool_call_extraction() -> None:
    assert VALID_EXECUTION_STATUSES == frozenset({"completed", "incomplete", "timed_out", "failed"})
    assert classify_execution_status("completed") == "completed"
    assert classify_execution_status("done") == "completed"
    assert classify_execution_status("incomplete") == "incomplete"
    assert classify_execution_status("loop_halted") == "incomplete"
    assert classify_execution_status("cancelled") == "incomplete"
    assert classify_execution_status("running", timed_out=True) == "timed_out"
    assert classify_execution_status("timeout") == "timed_out"
    assert classify_execution_status("error") == "failed"
    assert classify_execution_status("failed") == "failed"

    # Extract partial tool calls from progress/result/session messages without dropping to 0
    assert extract_tool_call_count({"status": "running", "progress": {"tool_calls": 4}}) == 4
    assert extract_tool_call_count({"status": "running", "result": {"tool_events": [{}, {}, {}]}}) == 3
    msgs = [
        {"role": "assistant", "tool_calls": [{"name": "write_file"}, {"name": "run_command"}]},
        {"role": "tool", "name": "write_file"},
        {"role": "tool", "name": "run_command"},
        {"role": "tool", "name": "read_file"},
    ]
    assert extract_tool_call_count({"status": "running"}, msgs) == 3
    assert extract_tool_call_count({"status": "running", "metrics": {"tool_calls": 5}}, msgs) == 5


def test_dispatch_jaeger_task_preserves_partial_timeout_telemetry_and_statuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = _load_runner_module()
    task = default_creative_benchmark_tasks()[0]

    # Case 1: Timeout mid-run preserves partial tool calls from last_row & /messages
    cancellations = []
    clock = {"t": 0.0}

    def fake_monotonic() -> float:
        return clock["t"]

    def fake_sleep(dt: float) -> None:
        clock["t"] += dt

    def fake_http_timeout(url: str, *, method: str = "GET", headers: Any = None, payload: Any = None, timeout_s: float = 20.0) -> dict[str, Any]:
        if url.endswith("/v1/sessions") and method == "POST":
            return {"session": {"session_id": "sess-timeout-1"}}
        if url.endswith("/v1/sessions/sess-timeout-1/runs") and method == "POST":
            prompt = payload["prompt"]
            assert "unattended" in prompt and "browser_verify_local" in prompt
            assert "do not delete" in prompt and prompt.endswith(task.prompt)
            return {"request_id": "req-timeout-1"}
        if url.endswith("/v1/sessions/sess-timeout-1/runs/req-timeout-1"):
            clock["t"] += 2.0
            return {"status": "running", "progress": {"tool_calls": 2}}
        if url.endswith("/v1/sessions/sess-timeout-1/cancel") and method == "POST":
            cancellations.append(payload["reason"])
            return {"ok": True}
        if url.endswith("/v1/sessions/sess-timeout-1/messages"):
            return {
                "messages": [
                    {"role": "assistant", "tool_calls": [{"id": "1"}, {"id": "2"}, {"id": "3"}, {"id": "4"}]},
                    {"role": "tool", "name": "write_file"},
                ]
            }
        if url.endswith("/v1/sessions/sess-timeout-1") and method == "DELETE":
            return {"ok": True}
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    monkeypatch.setattr(runner.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(runner.time, "sleep", fake_sleep)
    monkeypatch.setattr(runner, "_http_json", fake_http_timeout)

    outcome = runner._dispatch_jaeger_task(
        task,
        tmp_path,
        gateway="http://127.0.0.1:33418",
        headers={},
        model="codex:gpt-6.3-astra",
        timeout_s=3.0,
    )
    assert outcome.ok is False
    assert outcome.execution_status == "timed_out"
    assert outcome.tool_calls == 4
    assert "partial_tool_calls=4" in outcome.summary
    assert cancellations == ["benchmark_timeout"]

    # Case 2: Distinguish incomplete vs failed vs completed terminal states
    for raw_status, expected_exec, expected_ok in (
        ("completed", "completed", True),
        ("incomplete", "incomplete", False),
        ("loop_halted", "incomplete", False),
        ("failed", "failed", False),
    ):
        clock["t"] = 0.0

        def fake_http_terminal(
            url: str,
            *,
            method: str = "GET",
            headers: Any = None,
            payload: Any = None,
            timeout_s: float = 20.0,
            _st: str = raw_status,
        ) -> dict[str, Any]:
            if url.endswith("/v1/sessions") and method == "POST":
                return {"session": {"session_id": f"sess-{_st}"}}
            if url.endswith(f"/v1/sessions/sess-{_st}/runs") and method == "POST":
                return {"request_id": f"req-{_st}"}
            if url.endswith(f"/v1/sessions/sess-{_st}/runs/req-{_st}"):
                return {"status": _st, "result": {"content": f"state={_st}", "tool_calls": 3}}
            if url.endswith(f"/v1/sessions/sess-{_st}") and method == "DELETE":
                return {"ok": True}
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        monkeypatch.setattr(runner, "_http_json", fake_http_terminal)
        res = runner._dispatch_jaeger_task(
            task,
            tmp_path,
            gateway="http://127.0.0.1:33418",
            headers={},
            model="codex:gpt-6.3-astra",
            timeout_s=10.0,
        )
        assert res.execution_status == expected_exec
        assert res.ok is expected_ok
        assert res.tool_calls == 3


def test_extended_duration_suite_mode_and_skill_context_verification(tmp_path: Path) -> None:
    runner = _load_runner_module()
    assert runner.resolve_suite_config(argparse.Namespace(extended_duration=False, timeout=None)) == ("default", 210.0)
    assert runner.resolve_suite_config(argparse.Namespace(extended_duration=True, timeout=None)) == ("extended", 360.0)
    assert runner.resolve_suite_config(argparse.Namespace(extended_duration=True, timeout=420.0)) == ("extended", 420.0)

    present = check_skill_in_catalog({"skills": [{"name": "jaeger-ui-craft", "version": "2.0.0", "enabled": True}]})
    assert present["verified"] is True
    assert present["found"] is True
    assert present["version"] == "2.0.0"

    disabled = check_skill_in_catalog({"skills": [{"name": "jaeger-ui-craft", "enabled": False}]})
    assert disabled["verified"] is False
    assert disabled["found"] is True

    missing = check_skill_in_catalog({"skills": [{"name": "other-skill"}]})
    assert missing["verified"] is False
    assert missing["found"] is False

    task = default_creative_benchmark_tasks()[0]
    ws = tmp_path / "ext_ws"
    ws.mkdir()
    _write_clean_demo(ws)
    case = evaluate_creative_workspace(
        task,
        ws,
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        elapsed_s=265.0,
        tool_calls=6,
        autonomous_completed=False,
        execution_status="timed_out",
    )
    assert case.execution_status == "timed_out"
    assert case.to_dict()["execution_status"] == "timed_out"

    report = CreativeBenchmarkReport(
        schema=CREATIVE_BENCHMARK_SCHEMA,
        run_id="ext-1",
        label="core-extended-test",
        suite="core",
        agent_label="jaeger",
        model_id="codex:gpt-6.3-astra",
        jaeger_commit="abc1234",
        skill_version="2.0.0",
        created_utc="2026-12-24T22:00:00Z",
        cases=(case,),
        suite_mode="extended",
        timeout_s=360.0,
        skill_context_verified=True,
        skill_context_details=present,
    )
    serialized = report.to_dict()
    assert serialized["suite_mode"] == "extended"
    assert serialized["timeout_s"] == 360.0
    assert serialized["skill_context_verified"] is True

    md = runner._render_markdown_report(report)
    assert "`extended`" in md
    assert "`timed_out`" in md
    assert "**Skill Context Verified:** `True`" in md


def test_isolated_gateway_token_and_sse_skill_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _load_runner_module()
    monkeypatch.setenv("JAEGER_GATEWAY_TOKEN", "ephemeral-env-tok")
    assert runner._load_local_key() == "ephemeral-env-tok"
    assert runner._load_local_key("explicit-cli-tok") == "explicit-cli-tok"

    raw_sse = "\n".join([
        "id: 1",
        "event: tool.started",
        'data: {"tool":"search_workspace_skills","arguments":{"query":"webgl"}}',
        "",
        "id: 2",
        "event: tool.started",
        'data: {"tool":"load_workspace_skill","call_id":"tc_1","arguments":{"name":"jaeger-ui-craft"}}',
        "",
        "event: tool.completed",
        'data: {"tool":"load_workspace_skill","call_id":"tc_1","ok":true}',
        "",
        "id: 3",
        "event: tool.started",
        'data: {"tool":"write_file","arguments":{"path":"index.html"}}',
        "",
    ])
    parsed = runner.parse_sse_tool_telemetry(raw_sse)
    assert parsed["sse_tool_calls"] == 3
    assert parsed["loaded_skills"] == ["jaeger-ui-craft"]
    assert parsed["skill_search_calls"] == 1
    assert parsed["tool_counts"] == {
        "search_workspace_skills": 1,
        "load_workspace_skill": 1,
        "write_file": 1,
    }


@pytest.mark.parametrize("end", [
    "",
    'event: tool.failed\ndata: {"tool":"load_workspace_skill","call_id":"x","ok":false}',
    'event: tool.completed\ndata: {"tool":"load_workspace_skill","call_id":"y","ok":true}',
    'event: tool.completed\ndata: {"tool":"load_workspace_skill","call_id":"x","ok":false}',
    'event: tool.completed\ndata: {"tool":"load_workspace_skill","call_id":"x","ok":true,"unconfirmed":true}',
    'event: tool.completed\ndata: {"tool":"write_file","call_id":"x","ok":true}',
])
def test_skill_activation_requires_confirmed_matching_completion(end: str) -> None:
    runner = _load_runner_module()
    start = 'event: tool.started\ndata: {"tool":"load_workspace_skill","call_id":"x","arguments":{"name":"craft"}}\n\n'
    parsed = runner.parse_sse_tool_telemetry(start + end)
    assert parsed["loaded_skills"] == []
    assert parsed["sse_tool_calls"] == 1
