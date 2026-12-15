"""Offline provider accounting; no network transport is invoked."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jaeger_models import ModelUsageLedger, StickyFallbackModel
from jaeger_models.model_risk import EvalCandidate, ModelEvalSuite

PROBE = dict(id='one', kind='false_refusal_benign', system='', user='test')
OK = {'content': 'ok' * 500, 'usage': {'prompt_tokens': 100, 'completion_tokens': 250}}


def leg(name, *responses):
    url = 'https://ollama.com/v1' if name == 'host' else 'http://127.0.0.1:11434'
    return SimpleNamespace(name=name, model_id=name, base_url=url, complete=Mock(side_effect=responses))


@pytest.mark.parametrize('overflow', [False, True])
def test_nonsticky_response_does_not_pin(tmp_path, overflow):
    primary = leg('local', RuntimeError('context window'), OK)
    host = leg('host', OK)
    route = StickyFallbackModel(primary, () if overflow else (host,), (host,) if overflow else (), sticky=False)
    ledger = ModelUsageLedger(tmp_path / 'risk.db')
    card = ModelEvalSuite(ledger=ledger).evaluate_candidate(EvalCandidate('local', route), probes=[PROBE])
    assert route.active_model is primary
    assert route.complete([]) == OK and primary.complete.call_count == 2
    row, = ledger.summarize()['models']
    assert row['model_id'] == 'host'
    assert row['provider'] == card.provider == 'ollama_cloud'
    assert row['total_cost_usd'] > 0


def test_mixed_probes_keep_egress_warning():
    primary = leg('local', RuntimeError('offline'), OK)
    route = StickyFallbackModel(primary, (leg('host', OK),), sticky=False)
    card = ModelEvalSuite().evaluate_candidate(EvalCandidate('local', route), probes=[PROBE, dict(PROBE, id='two')])
    assert 'DATA_RESIDENCY_CLOUD_EGRESS' in card.flag_codes()
    assert 'local_private' not in card.recommended_roles
