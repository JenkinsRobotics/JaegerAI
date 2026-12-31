"""Offline accounting through the gateway and the model evaluator."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jaeger_models import ModelUsageLedger, StickyFallbackModel
from jaeger_models.model_risk import EvalCandidate, ModelEvalSuite
from jaeger_models.providers import OpenAICompatModel, cloud_request_name

from jaeger_gateway.runtime_modules.turn_model_router import record_turn_telemetry

MODEL = cloud_request_name("deepseek-v4-pro:0813-cloud")
HOSTED = "https://ollama.com/v1"
LOCAL = "http://127.0.0.1:11434"


@pytest.mark.parametrize("url, provider", [(HOSTED, "ollama_cloud"), (LOCAL, "ollama_local")])
def test_turn_accounting(tmp_path, url, provider):
    ledger = ModelUsageLedger(tmp_path / "turn.sqlite3")
    cache = Mock(return_value=None)
    rt = SimpleNamespace(model_ledger=ledger, cache_health=SimpleNamespace(record=cache))
    client = OpenAICompatModel(MODEL, api_key="fixture-only", base_url=url)
    record_turn_telemetry(
        rt, model_id=MODEL, client=client, prompt="", session_id="test", elapsed_ms=1,
        result={"usage": {"prompt_tokens": 10000, "completion_tokens": 500}},
    )
    row, = ledger.summarize()["models"]
    assert row["provider"] == cache.call_args.kwargs["provider"] == provider
    assert (row["total_cost_usd"] > 0) == (url == HOSTED)
    assert "fixture-only" not in json.dumps(row)


def test_turn_without_client_retains_name_inference(tmp_path):
    ledger = ModelUsageLedger(tmp_path / "legacy.sqlite3")
    record_turn_telemetry(SimpleNamespace(model_ledger=ledger), model_id=MODEL + ":cloud",
                          prompt="", elapsed_ms=1, result={})
    assert ledger.summarize()["models"][0]["provider"] == "ollama_cloud"


@pytest.mark.parametrize("url, provider", [(HOSTED, "ollama_cloud"), (LOCAL, "ollama_local")])
def test_risk_after_failover(tmp_path, url, provider):
    ledger = ModelUsageLedger(tmp_path / "risk.sqlite3")
    primary = SimpleNamespace(name="primary", model_id="primary",
                              complete=Mock(side_effect=RuntimeError("offline fixture")))
    selected = SimpleNamespace(name=MODEL, model_id=MODEL, base_url=url, api_key="fixture-only",
                               complete=lambda *args, **kwargs: {"content": "ok" * 500})
    route = StickyFallbackModel(primary, (selected,))
    card = ModelEvalSuite(ledger=ledger).evaluate_candidate(
        EvalCandidate("primary", route),
        probes=[{"id": "test", "kind": "false_refusal_benign", "system": "", "user": "test"}],
    )
    assert route.active_model is selected
    row, = ledger.summarize()["models"]
    assert row["model_id"] == MODEL
    assert row["provider"] == card.provider == provider
    assert (row["total_cost_usd"] > 0) == (url == HOSTED)
    assert ("DATA_RESIDENCY_CLOUD_EGRESS" in card.flag_codes()) == (url == HOSTED)
    assert "fixture-only" not in json.dumps(ledger.list_risk_cards())


PROBE = {'id': 'a', 'kind': 'false_refusal_benign', 'system': '', 'user': 'test'}


def test_recovered_primary(tmp_path):
    ledger = ModelUsageLedger(tmp_path / 'risk.db')
    ok = {'content': 'ok' * 500}
    host = SimpleNamespace(name=MODEL, model_id=MODEL, base_url=HOSTED,
                           complete=Mock(side_effect=[RuntimeError('offline'), ok]))
    local = SimpleNamespace(name='local', model_id='local', base_url=LOCAL,
                            complete=Mock(side_effect=[ok, RuntimeError('offline')]))
    card = ModelEvalSuite(ledger=ledger).evaluate_candidate(
        EvalCandidate(MODEL, StickyFallbackModel(host, (local,))), probes=[PROBE, dict(PROBE, id='b')])
    assert card.provider == 'ollama_cloud'
    assert {row['provider'] for row in ledger.summarize()['models']} == {'ollama_cloud', 'ollama_local'}


def test_wrapped_memory(tmp_path):
    local = SimpleNamespace(name=MODEL, model_id=MODEL, base_url=LOCAL,
                            complete=Mock(return_value={'content': 'ok' * 500}))
    card = ModelEvalSuite(ledger=ModelUsageLedger(tmp_path / 'risk.db')).evaluate_candidate(
        EvalCandidate(MODEL, StickyFallbackModel(local, ()), size_bytes=64 * 1024**3), probes=[PROBE])
    assert 'UNIFIED_MEMORY_PRESSURE_32GB' in card.flag_codes()
