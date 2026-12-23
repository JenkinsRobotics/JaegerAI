"""Phase 8E regression tests: balanced AB/BA order, multi-session maintenance suite, blind pack diversity, and Hermes per-turn deltas."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from jaeger_evals import (
    AgentExecutionOutput,
    PressureScenario,
    RunTelemetry,
    audit_workspace_quality,
    balanced_execution_order,
    build_multi_session_maintenance_scenario,
    export_blind_review_pack,
    run_randomized_pressure_trials,
)


def test_balanced_execution_order_guarantees_equal_first_counts(tmp_path: Path) -> None:
    # 2 agents across 6 slots -> exact 3 / 3 first-position balance
    orders_2 = [balanced_execution_order(["jaeger", "hermes"], slot_index=i, seed=7) for i in range(6)]
    assert sum(1 for o in orders_2 if o[0] == "jaeger") == 3
    assert sum(1 for o in orders_2 if o[0] == "hermes") == 3

    # 3 agents across 6 slots -> exact 2 / 2 / 2 first-position balance
    orders_3 = [balanced_execution_order(["jaeger", "hermes", "openclaw"], slot_index=i, seed=11) for i in range(6)]
    for ag in ("jaeger", "hermes", "openclaw"):
        assert sum(1 for o in orders_3 if o[0] == ag) == 2

    # Integration with run_randomized_pressure_trials emits balanced order_balance metadata
    sc = PressureScenario(
        scenario_id="bal_demo",
        phase="8E_balance",
        title="Balance Demo",
        kind="unattended_ownership",
        files={"seed.txt": "ok\n"},
        turns=("write out.txt",),
        grader_code="import sys; from pathlib import Path; assert (Path(sys.argv[1]) / 'out.txt').is_file(); print('PASS:1/1')",
    )

    def _ok_runner(_sc: PressureScenario, ws: Path, _turns, _tag: str) -> AgentExecutionOutput:
        (ws / "out.txt").write_text("done\n", encoding="utf-8")
        return AgentExecutionOutput(replies=("ok",), telemetry=RunTelemetry(requested_model="m1", wall_clock_s=0.1))

    out = run_randomized_pressure_trials(
        (sc,),
        {"jaeger": _ok_runner, "hermes": _ok_runner},
        trials=4,
        seed=99,
        settle_between_sessions_s=0.0,
    )
    assert out["order_strategy"] == "balanced"
    assert out["order_balance"]["jaeger"] == {"first_count": 2, "total_slots": 4}
    assert out["order_balance"]["hermes"] == {"first_count": 2, "total_slots": 4}


def test_quality_audit_allows_keyboard_interrupt_and_varies_blind_aliases(tmp_path: Path) -> None:
    ws = tmp_path / "cli_app"
    ws.mkdir()
    (ws / "main.py").write_text(
        "def run() -> None:\n"
        "    try:\n"
        "        return None\n"
        "    except KeyboardInterrupt:\n"
        "        pass\n",
        encoding="utf-8",
    )
    q = audit_workspace_quality(ws)
    assert q.silent_except_count == 0
    assert q.maintainability_pass is True

    # Broad silent Exception MUST still be flagged
    (ws / "bad.py").write_text(
        "def bad() -> None:\n"
        "    try:\n"
        "        return None\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )
    q_bad = audit_workspace_quality(ws)
    assert q_bad.silent_except_count == 1
    assert q_bad.maintainability_pass is False

    # Blind pack aliases vary across distinct scenario_ids under the same base seed
    ws_a = tmp_path / "a"
    ws_b = tmp_path / "b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "x.py").write_text("X = 1\n", encoding="utf-8")
    (ws_b / "x.py").write_text("X = 2\n", encoding="utf-8")
    first_aliases = set()
    for idx in range(8):
        pack = export_blind_review_pack(
            {"jaeger": ws_a, "hermes": ws_b},
            scenario_id=f"scenario_{idx}",
            out_dir=tmp_path / f"pack_{idx}",
            seed=42,
        )
        bmap = json.loads(Path(pack["blind_key_path"]).read_text(encoding="utf-8"))["blind_map"]
        first_aliases.add(bmap["candidate_A"])
    assert first_aliases == {"jaeger", "hermes"}


def test_multi_session_maintenance_parcelops_baseline_and_regression_detection(tmp_path: Path) -> None:
    sc = build_multi_session_maintenance_scenario()
    assert sc.kind == "multi_session_maintenance"
    assert len(sc.session_turns) == 3
    assert len(sc.session_graders) == 3

    # 1. Seeded ParcelOps baseline tests pass cleanly out of the box
    seed_ws = tmp_path / "seed"
    for rel, content in sc.files.items():
        target = seed_ws / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"],
        cwd=seed_ws,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

    # 2. A sloppy agent that skips implementing Session 1-3 fails honestly across fresh sessions
    seen_tags: list[str] = []

    def _noop_runner(_sc: PressureScenario, _ws: Path, _turns, tag: str) -> AgentExecutionOutput:
        seen_tags.append(tag)
        return AgentExecutionOutput(replies=("noop",), telemetry=RunTelemetry(requested_model="m1", wall_clock_s=0.05))

    report = run_randomized_pressure_trials(
        (sc,),
        {"jaeger": _noop_runner},
        trials=1,
        seed=5,
        settle_between_sessions_s=0.0,
    )
    assert seen_tags == ["maintenance_s1", "maintenance_s2", "maintenance_s3"]
    assert report["results"][0]["passed"] is False


def test_hermes_per_turn_delta_accounting() -> None:
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "run_pressure_benchmark.py"
    spec = importlib.util.spec_from_file_location("run_pressure_benchmark", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    d1 = mod.compute_hermes_turn_delta(
        {},
        {
            "model": "gpt-6-sol",
            "input_tokens": 1200,
            "cached_tokens": 800,
            "output_tokens": 300,
            "tool_calls": 4,
            "retries": 1,
            "context_compactions": 0,
        },
    )
    assert d1["uncached_input_tokens"] == 1200
    assert d1["cached_tokens"] == 800
    assert d1["total_input_tokens"] == 2000
    assert d1["output_tokens"] == 300
    assert d1["tool_calls"] == 4

    d2 = mod.compute_hermes_turn_delta(
        {
            "model": "gpt-6-sol",
            "input_tokens": 1200,
            "cached_tokens": 800,
            "output_tokens": 300,
            "tool_calls": 4,
            "retries": 1,
            "context_compactions": 0,
        },
        {
            "model": "gpt-6-sol",
            "input_tokens": 1700,
            "cached_tokens": 2300,
            "output_tokens": 450,
            "tool_calls": 7,
            "retries": 1,
            "context_compactions": 1,
        },
    )
    assert d2["uncached_input_tokens"] == 500
    assert d2["cached_tokens"] == 1500
    assert d2["total_input_tokens"] == 2000
    assert d2["output_tokens"] == 150
    assert d2["tool_calls"] == 3
    assert d2["context_compactions"] == 1

    # Missing counters remain explicitly None (never fabricated 0)
    d_missing = mod.compute_hermes_turn_delta({}, {"model": "gpt-6-sol"})
    assert d_missing["total_input_tokens"] is None
    assert d_missing["output_tokens"] is None
    assert d_missing["tool_calls"] is None
