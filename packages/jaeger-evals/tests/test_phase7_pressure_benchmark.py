"""Phase 7 unit tests: blind quality auditor, long-horizon/transfer/unattended pressure harness, and randomized multi-trial aggregation."""

from __future__ import annotations

import json
from pathlib import Path

from jaeger_evals import (
    AgentExecutionOutput,
    PressureScenario,
    RunTelemetry,
    audit_workspace_quality,
    export_blind_review_pack,
    load_pressure_scenarios_from_file,
    run_randomized_pressure_trials,
)


def test_quality_auditor_detects_defects_and_exports_scrubbed_blind_pack(tmp_path: Path) -> None:
    ws_good = tmp_path / "good"
    ws_good.mkdir()
    (ws_good / "app.py").write_text(
        "def get_status() -> dict:\n    return {'route': '/api/health', 'ok': True}\n",
        encoding="utf-8",
    )
    (ws_good / "README.md").write_text("# App\nEndpoint: `GET /api/health`\n", encoding="utf-8")

    q_good = audit_workspace_quality(ws_good)
    assert q_good.maintainability_pass is True
    assert q_good.ruff_error_count == 0
    assert q_good.silent_except_count == 0
    assert q_good.doc_routes_checked == 1 and q_good.doc_routes_matched == 1

    ws_bad = tmp_path / "bad"
    ws_bad.mkdir()
    (ws_bad / "app.py").write_text(
        "import nonexistent_third_party_pkg\n"
        "# Built by Jaeger and Hermes\n"
        "def risky():\n"
        "    try:\n"
        "        return nonexistent_third_party_pkg.go()\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )
    (ws_bad / "tmp_scratch.py").write_text("x = 1\n", encoding="utf-8")
    (ws_bad / "README.md").write_text("Endpoint: `POST /api/phantom_route`\n", encoding="utf-8")

    q_bad = audit_workspace_quality(ws_bad)
    assert q_bad.maintainability_pass is False
    assert q_bad.silent_except_count == 1
    assert "nonexistent_third_party_pkg" in q_bad.unexpected_third_party_imports
    assert q_bad.workspace_clean is False
    assert q_bad.doc_routes_checked == 1 and q_bad.doc_routes_matched == 0

    pack = export_blind_review_pack(
        {"jaeger": ws_good, "hermes": ws_bad},
        scenario_id="demo",
        out_dir=tmp_path / "blind",
        seed=7,
        quality_reports={"jaeger": q_good, "hermes": q_bad},
    )
    assert set(pack["candidates"]) == {"candidate_A", "candidate_B"}
    for cand in pack["candidates"]:
        txt = (tmp_path / "blind" / f"{cand}.md").read_text(encoding="utf-8")
        assert "jaeger" not in txt.lower() and "hermes" not in txt.lower()
    key = json.loads((tmp_path / "blind" / "blind_key.json").read_text(encoding="utf-8"))
    assert set(key["blind_map"].values()) == {"jaeger", "hermes"}


def test_randomized_pressure_trials_multiturn_transfer_and_telemetry(tmp_path: Path) -> None:
    s_7a = PressureScenario(
        scenario_id="mini_7a",
        phase="7A_long_horizon",
        title="Mini Multi-Turn",
        kind="long_horizon",
        files={"seed.txt": "v1\n"},
        turns=("Build v1", "Migrate to v2", "Add regression test"),
        grader_code="import sys; from pathlib import Path; assert (Path(sys.argv[1]) / 'out.txt').read_text().strip() == 'turns=3'; print('PASS:1/1')",
    )
    s_7b = PressureScenario(
        scenario_id="mini_7b",
        phase="7B_cross_session_transfer",
        title="Mini Transfer",
        kind="cross_session_transfer",
        files={"spec.txt": "SECRET_RULE=42\n"},
        turns=("Learn spec and write a.txt",),
        grader_code="import sys; from pathlib import Path; assert (Path(sys.argv[1]) / 'a.txt').read_text().strip() == '42'; print('PASS:1/1')",
        transfer_files={"README.md": "No spec here.\n"},
        transfer_prompt="Apply learned rule to b.txt",
        transfer_grader_code="import sys; from pathlib import Path; assert (Path(sys.argv[1]) / 'b.txt').read_text().strip() == '42'; print('PASS:1/1')",
    )

    memory: dict[str, str] = {}

    def _runner_smart(sc: PressureScenario, ws: Path, turns, tag: str) -> AgentExecutionOutput:
        if sc.kind == "long_horizon":
            (ws / "out.txt").write_text(f"turns={len(turns)}\n", encoding="utf-8")
        elif tag == "learn":
            memory["rule"] = (ws / "spec.txt").read_text(encoding="utf-8").split("=")[1].strip()
            (ws / "a.txt").write_text(memory["rule"] + "\n", encoding="utf-8")
        elif tag == "transfer":
            (ws / "b.txt").write_text(memory.get("rule", "0") + "\n", encoding="utf-8")
        return AgentExecutionOutput(
            replies=("ok",),
            telemetry=RunTelemetry(
                requested_model="gpt-6-sol",
                actual_models_used=("gpt-6-sol",),
                input_tokens=1000,
                output_tokens=200,
                cached_tokens=500,
                tool_calls=4,
                retries=0,
                context_compactions=1 if sc.kind == "long_horizon" else 0,
                peak_rss_mb=195.0,
                wall_clock_s=1.2,
                turns_executed=len(turns),
            ),
        )

    def _runner_forgetful(sc: PressureScenario, ws: Path, turns, tag: str) -> AgentExecutionOutput:
        if sc.kind == "long_horizon":
            (ws / "out.txt").write_text(f"turns={len(turns)}\n", encoding="utf-8")
        elif tag == "learn":
            (ws / "a.txt").write_text("42\n", encoding="utf-8")
        elif tag == "transfer":
            (ws / "b.txt").write_text("wrong\n", encoding="utf-8")
        return AgentExecutionOutput(
            replies=("ok",),
            telemetry=RunTelemetry(
                requested_model="gpt-6-sol",
                actual_models_used=("gpt-6-sol",),
                input_tokens=1200,
                output_tokens=250,
                cached_tokens=100,
                tool_calls=6,
                retries=2,
                wall_clock_s=2.0,
                turns_executed=len(turns),
            ),
        )

    out = run_randomized_pressure_trials(
        (s_7a, s_7b),
        {"smart": _runner_smart, "forgetful": _runner_forgetful},
        trials=3,
        seed=42,
        blind_export_dir=tmp_path / "blind_out",
        settle_between_sessions_s=0.0,
    )
    summary = out["summary"]
    assert summary["agents"]["smart"]["trials_passed"] == 6
    assert summary["agents"]["forgetful"]["trials_passed"] == 3
    assert summary["agents"]["smart"]["total_compactions"] == 3
    assert len(out["execution_schedule"]) == 6
    orders = {tuple(item["order"]) for item in out["execution_schedule"]}
    assert len(orders) == 2  # randomized execution order across trials

    # External loader roundtrip
    suite_file = tmp_path / "suite.json"
    suite_file.write_text(
        json.dumps({
            "scenarios": [
                {
                    "scenario_id": "s1",
                    "phase": "7C_unattended_ownership",
                    "title": "Demo",
                    "kind": "unattended_ownership",
                    "files": {"a.txt": "hi"},
                    "turns": ["Build"],
                    "grader_code": "print('PASS:1/1')",
                }
            ]
        }),
        encoding="utf-8",
    )
    loaded = load_pressure_scenarios_from_file(suite_file)
    assert len(loaded) == 1 and loaded[0].scenario_id == "s1"
