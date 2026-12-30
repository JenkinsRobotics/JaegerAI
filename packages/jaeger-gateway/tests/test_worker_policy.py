from types import SimpleNamespace as NS

import pytest
from jaeger_gateway.runtime_modules import turn_model_router as router
from jaeger_models.hybrid_routing import HybridRoutingStore


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("cloud_only", ["openai:a"]),
        ("local_only", ["omlx:b"]),
        ("cloud_preferred", ["openai:a", "omlx:b"]),
        ("local_preferred", ["omlx:b", "openai:a"]),
    ],
)
def test_policy(tmp_path, monkeypatch, policy, expected):
    store = HybridRoutingStore(tmp_path)
    store.update(
        worker_policy=policy,
        background="omlx:b",
        primary="openai:a",
        fallback="anthropic:c",
    )
    seen = []

    def build(*, model):
        seen.append(model)
        return NS(model_id=model, name=model)

    monkeypatch.setattr(router, "build_default_model", build)
    monkeypatch.setattr(
        router,
        "_served_omlx_ids",
        lambda: pytest.fail("local lookup") if policy == "cloud_only" else (),
    )
    rt = NS(routing=store, model=NS(model_id="omlx:b"))
    router.background_model(rt, is_autonomous=True)
    assert seen == expected


def test_consent_and_pins(tmp_path, monkeypatch):
    from jaeger_gateway.runtime_modules.subagent_loop_builder import _worker_model
    from jaeger_models.fallback_chain import FallbackReason
    from jaeger_models.preflight import PreflightBlockedError, PreflightGate

    store = HybridRoutingStore(tmp_path)
    store.update(
        worker_policy="cloud_only",
        primary="codex:a",
        fallback="anthropic:b",
        jev_local_model="omlx:c",
    )
    gate = PreflightGate(
        config_provider=store.load,
        local_fallback_resolver=lambda _: pytest.fail("local lookup"),
    )
    gate.rests.mark_resting("codex", FallbackReason.RATE_LIMITED)
    rt = NS(
        routing=store,
        preflight_gate=gate,
        _subagent_meta={"child": {}},
        model=NS(model_id="omlx:c"),
    )
    calls = []

    def build(*, model):
        assert model in ("codex:a", "anthropic:b")

        def complete(messages, **kwargs):
            calls.append(model)
            return {"content": "ok"}

        return NS(model_id=model.split(":")[1], name=model, complete=complete)

    monkeypatch.setattr(router, "build_default_model", build)
    monkeypatch.setattr(
        "jaeger_models.cli_subscription.subscription_bucket_fallbacks",
        lambda _: pytest.fail("unapproved provider lookup"),
    )

    def worker(override=""):
        return _worker_model(
            rt,
            "child",
            NS(model_override=override),
            None,
            admitted=False,
            is_autonomous=False,
        )

    with pytest.raises(PreflightBlockedError):
        worker().complete([])
    assert not calls
    with pytest.raises(ValueError):
        store.update(allow_cross_provider="false")
    with pytest.raises(ValueError):
        store.update(worker_policy="unknown")
    store.update(allow_cross_provider=True)
    chain = worker()
    chain.complete([])
    assert calls == ["anthropic:b"]
    with pytest.raises(PreflightBlockedError):
        worker("codex:a").complete([])
    with pytest.raises(RuntimeError, match="pin"):
        worker("omlx:c")
    store.update(primary_pinned=True)
    with pytest.raises(PreflightBlockedError):
        worker().complete([])
    with pytest.raises(ValueError, match="policy changed"):
        chain.complete([])
    assert calls == ["anthropic:b"]
