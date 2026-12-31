from jaeger_gateway.runtime_modules.subagent_loop_builder import _GovernorGuardedModel

class _DeniedGovernor:
    def acquire_heavy_model(self, *args, **kwargs):
        return False, 'eviction_failed:omlx:pinned'
    def release_heavy_model(self, *args, **kwargs):
        pass

class _CloudLeg:
    name = 'codex:gpt-6-sol'
    model_id = 'codex:gpt-6-sol'
    def complete(self, messages, **kwargs):
        return {'content': 'cloud leg answered', 'tool_calls': []}

class _LocalWithCloudFallback:
    name = 'omlx:Ministral-3-3B-Instruct-2512-4bit'
    model_id = 'omlx:Ministral-3-3B-Instruct-2512-4bit'
    fallbacks = (_CloudLeg(),)
    def complete(self, messages, **kwargs):
        raise AssertionError('local leg should not run when governor denies slot')

def test_governor_eviction_failure_uses_inner_cloud_fallback():
    guarded = _GovernorGuardedModel(
        _LocalWithCloudFallback(),
        governor=_DeniedGovernor(),
        owner_tag='test-worker',
        is_autonomous=True,
        fallback_factory=None,
    )
    res = guarded.complete([{'role': 'user', 'content': 'ping'}])
    assert res['content'] == 'cloud leg answered'
