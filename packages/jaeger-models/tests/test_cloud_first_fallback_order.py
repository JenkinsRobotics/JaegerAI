from jaeger_models.fallback_chain import cloud_first_fallback_ids
from jaeger_models.providers import is_cloud_model_id


def test_cloud_routes_come_before_local_and_nothing_is_hardcoded():
    order = cloud_first_fallback_ids(
        "codex:primary",
        configured_ids=("codex:research", "omlx:small", ""),
        bucket_ids=("grok:a", "codex:research", "codex:primary"),
        local_ids=("omlx:small",),
        is_cloud=is_cloud_model_id,
    )
    assert order == ["codex:research", "grok:a", "omlx:small"]


def test_external_acp_route_skipped_unless_primary_is_acp():
    kw = dict(configured_ids=("agy-acp:coder", "grok:a"), is_cloud=is_cloud_model_id)
    assert cloud_first_fallback_ids("codex:primary", **kw) == ["grok:a"]
    assert cloud_first_fallback_ids("agy-acp:other", **kw) == ["agy-acp:coder", "grok:a"]


def test_local_primary_gets_no_cloud_legs_from_local_list():
    order = cloud_first_fallback_ids(
        "codex:primary", local_ids=("grok:a", "omlx:small"), is_cloud=is_cloud_model_id,
    )
    assert order == ["omlx:small"]
