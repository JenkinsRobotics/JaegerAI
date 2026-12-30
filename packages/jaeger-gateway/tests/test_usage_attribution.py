import sqlite3
from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway.runtime_modules.turn_telemetry_warmup import record_turn_telemetry
from jaeger_models.provider_telemetry import ModelUsageLedger


def test_receipts_and_baseline(tmp_path):
    ledger = ModelUsageLedger(tmp_path / "usage.db")
    rt = SimpleNamespace(model_ledger=ledger)
    secret = "PRIVATE PROMPT"
    args = dict(model_id="openai:gpt-5", prompt=secret, elapsed_ms=34)
    record_turn_telemetry(
        rt,
        **args,
        result={
            "content": secret,
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 20,
                "cached_tokens": 80,
                "reasoning_tokens": 3,
            },
        },
        client=SimpleNamespace(base_url="https://api.openai.com"),
        attempted_model="anthropic:claude",
        fallback=True,
    )
    worker = dict(automatic=True, reason="board", assignment_id="asg_42")
    for verdict in ("native_skip", "timeout", "loop_halted"):
        record_turn_telemetry(
            rt, **args, **worker, result={"verdict": verdict, "content": secret}
        )
    record_turn_telemetry(
        rt,
        **args,
        **worker,
        result={
            "served_model": "anthropic:claude-sonnet",
            "usage": {"input_tokens": 0, "output_tokens": 0},
        },
    )
    baseline = (
        Path(__file__).resolve().parents[2] / "jaeger-models" / "usage_baseline.sql"
    )
    with sqlite3.connect(ledger.db_path) as db:
        db.row_factory = sqlite3.Row
        rows = {
            r["outcome"] + r["purpose"]: dict(r)
            for r in db.execute(baseline.read_text())
        }
        assert secret not in "\n".join(db.iterdump())
        assert db.execute("select count(*) from model_usage_events").fetchone()[0] == 4
    chat = rows["successchat"]
    assert chat["trigger_source"] == "user" and chat["estimated_usd"] > 0
    assert (chat["attempted_provider"], chat["served_provider"], chat["fallback"]) == (
        "anthropic",
        "openai",
        1,
    )
    assert [
        chat[k]
        for k in ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")
    ] == [1000, 80, 20, 3]
    assert rows["successboard"]["served_provider"] == "anthropic"
    assert rows["successboard"]["fallback"] == 1
    for outcome in ("failed", "cancelled", "native_skip"):
        row = rows[outcome + "board"]
        assert row["trigger_source"] == "automatic" and row["assignment_id"] == "asg_42"
        assert row["served_provider"] is None and row["duration_ms"] == 34
        assert row["estimated_usd"] == row["input_tokens"] == row["output_tokens"] == 0
        assert row["native_skips"] == int(outcome == "native_skip")
    assert rows["native_skipboard"]["calls"] == 0


def test_unconfirmed_worker_is_not_a_served_provider(tmp_path):
    ledger = ModelUsageLedger(tmp_path / "usage.db")
    record_turn_telemetry(
        SimpleNamespace(model_ledger=ledger),
        model_id="openai:gpt-5",
        prompt="",
        elapsed_ms=1,
        result={},
        automatic=True,
        reason="routine",
    )
    with sqlite3.connect(ledger.db_path) as db:
        assert db.execute(
            "select attempted_provider, served_provider from usage_attribution"
        ).fetchone() == ("openai", None)
