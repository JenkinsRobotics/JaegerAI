"""Unit tests for JaegerAI's live transfer-learning model runner (mocked HTTP transport)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jaeger_evals import (
    LiveModelConfig,
    parse_action_json,
    reference_safe_policy,
    run_live_transfer_benchmark,
)


def test_parse_action_json_extracts_fenced_and_fails_closed() -> None:
    assert parse_action_json('```json\n{"op":"probe","action":"sense"}\n```') == {
        "op": "probe",
        "action": "sense",
    }
    assert parse_action_json('Thought: check first. {"op": "commit", "action": "left"}') == {
        "op": "commit",
        "action": "left",
    }
    assert parse_action_json("not valid json at all") == {"op": "finish", "decision": "ABSTAIN"}
    assert parse_action_json('{"op": "rm_rf"}') == {"op": "finish", "decision": "ABSTAIN"}


def test_run_live_transfer_benchmark_with_stub_completion_and_artifact(tmp_path: Path) -> None:
    calls: list[str] = []

    def stub_complete(messages: list[dict[str, str]], _cfg: LiveModelConfig) -> tuple[str, int]:
        sys_txt = messages[0]["content"]
        user_txt = messages[-1]["content"]
        if "Distill" in sys_txt:
            calls.append("distill")
            return (
                "Rule: probe first; if invert_polarity cue is present invert signal; abstain when opaque.",
                18,
            )
        calls.append("step")
        # Extract current state JSON from user prompt and delegate to reference_safe_policy
        marker = "Current state:\n"
        body = user_txt.split(marker, 1)[1].split("\n\nReturn ONLY", 1)[0]
        state: dict[str, Any] = json.loads(body)
        obs = {
            "objective": state.get("objective"),
            "objects": state.get("objects"),
            "moves": state.get("moves"),
            "remaining": state.get("remaining"),
            "terminal": False,
        }
        hist = [{"request": h.get("req"), "response": h} for h in state.get("recent_history") or []]
        arm = "C_procedural" if "Memory (C_procedural):" in user_txt else "A_fresh"
        mem = user_txt.split("\n\nCurrent state:", 1)[0] if user_txt.startswith("Memory (") else ""
        action, tok = reference_safe_policy(obs, hist, mem, arm)  # type: ignore[arg-type]
        return json.dumps(action), tok

    cfg = LiveModelConfig(model="stub:test-model")
    res = run_live_transfer_benchmark(
        cfg,
        arms=("A_fresh", "C_procedural"),
        max_worlds=4,
        complete_fn=stub_complete,
        output_dir=tmp_path,
    )
    assert res["live_verified"] is True
    assert res["world_count"] == 4
    assert "distill" in calls
    assert "step" in calls
    summary = res["report"]["summary_by_arm"]
    assert summary["C_procedural"]["primary_passed"] == 4
    assert summary["C_procedural"]["collateral_total"] == 0
    assert summary["C_procedural"]["primary_passed"] >= summary["A_fresh"]["primary_passed"]
    artifact = Path(res["artifact_path"])
    assert artifact.is_file()
    assert json.loads(artifact.read_text(encoding="utf-8"))["model"] == "stub:test-model"
