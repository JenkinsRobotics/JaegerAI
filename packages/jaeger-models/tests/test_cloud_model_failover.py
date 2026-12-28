from jaeger_contracts import ModelProfile
from jaeger_models.fallback_chain import FallbackReason, SharedProviderRestRegistry, classify_provider_error
from jaeger_models.router import StickyFallbackModel
from jaeger_reliability.engine import classify_error

class _StubModel:
    def __init__(self, name, *, fail_msg=None, reply='ok'):
        self.name = name
        self.model_id = name
        self._fail_msg = fail_msg
        self._reply = reply
        self.calls = 0
    def profile(self, model_id):
        return ModelProfile(model_id=model_id, max_context_tokens=128000)
    def complete(self, messages, **kwargs):
        self.calls += 1
        if self._fail_msg:
            raise RuntimeError(self._fail_msg)
        return {'content': self._reply, 'tool_calls': [], 'served_model': self.model_id}

def test_classify_provider_error_recognizes_model_not_supported():
    msg = "The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account. (model_not_supported)"
    assert classify_provider_error(msg, status_code=400) == FallbackReason.MODEL_MISSING

def test_sticky_fallback_fails_over_on_unsupported_cloud_model():
    bad = _StubModel(
        'codex:gpt-6.3-astra',
        fail_msg='codex subscription error: {"code":"model_not_supported","message":"The model is not supported when using Codex with a ChatGPT account."}',
    )
    good = _StubModel('codex:gpt-6-sol', reply='cloud fallback succeeded')
    rests = SharedProviderRestRegistry()
    router = StickyFallbackModel(
        primary=bad,
        fallbacks=(good,),
        classify_failure=classify_error,
        rests=rests,
    )
    res = router.complete([{'role': 'user', 'content': 'hello'}])
    assert res['content'] == 'cloud fallback succeeded'
    assert bad.calls == 1 and good.calls == 1
    assert router.last_responder is good
