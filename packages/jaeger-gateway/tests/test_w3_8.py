"""Offline gateway routing contracts. Only replay adapters may be constructed."""

from functools import partial
from types import SimpleNamespace

import pytest
from jaeger_gateway.runtime_modules import turn_model_router as routes
from jaeger_models import HybridRoutingConfig, ReplayModel

CLOUD = "openai:primary"
LOCAL = "qwen3.5:9b"
CODE = "qwen2.5-coder:7b"
RESEARCH = "openai:research"


@pytest.fixture
def gateway(monkeypatch):
    def make(responses, **settings):
        cfg = HybridRoutingConfig(**settings)
        adapters = {key: ReplayModel(queue, model_id=key) for key, queue in responses.items()}
        built = []

        def build(*, model):
            built.append(model)
            return adapters[model]

        monkeypatch.setattr(routes, "build_default_model", build)
        rt = SimpleNamespace(routing=SimpleNamespace(load=lambda: cfg), _task_model_cache={})
        rt._build_active_model = partial(routes.build_active_model, rt)
        rt.model = rt._build_active_model()
        return rt, adapters, built

    return make


@pytest.mark.parametrize("prompt,kind,target", [
    ("Debug the Python function", "coding", CODE),
    ("Compare benchmarks", "research", RESEARCH),
    ("Hello", "default", CLOUD),
])
def test_turn_role_selects_only_requested_adapter(gateway, prompt, kind, target):
    rt, models, _ = gateway(
        {key: [{"content": key}] for key in (CLOUD, CODE, RESEARCH)},
        primary=CLOUD, coding_model=CODE, research_model=RESEARCH,
    )
    selected, role = routes.resolve_turn_model(rt, prompt)
    assert role == kind
    assert selected.complete([{"role": "user", "content": prompt}])["content"] == target
    assert [key for key, model in models.items() if model.calls] == [target]
    assert rt.model is models[CLOUD]


def test_saved_pin_blocks_specialist_and_fallback_on_failure(gateway):
    rt, _, built = gateway(
        {CLOUD: [ConnectionError("pinned offline")]}, primary=CLOUD,
        primary_pinned=True, coding_model=CODE, fallback=LOCAL,
    )
    selected, role = routes.resolve_turn_model(rt, "Debug Python")
    assert role == "default"
    with pytest.raises(ConnectionError, match="pinned offline"):
        selected.complete([])
    assert built == [CLOUD]


def test_explicit_pin_does_not_inherit_policy_failover(gateway):
    rt, models, _ = gateway(
        {CLOUD: [], LOCAL: [{"content": "backup"}], CODE: [ConnectionError("offline")]},
        primary=CLOUD, fallback=LOCAL,
    )
    with pytest.raises(ConnectionError, match="offline"):
        rt._build_active_model(explicit_model_id=CODE).complete([])
    assert len(models[CODE].calls) == 1
    assert not models[CLOUD].calls and not models[LOCAL].calls


def test_unpinned_failover_sticks_until_reset(gateway):
    rt, models, _ = gateway(
        {CLOUD: [ConnectionError("offline"), {"content": "recovered"}],
         LOCAL: [{"content": "backup"}, {"content": "sticky"}]},
        primary=CLOUD, fallback=LOCAL,
    )
    route = rt.model
    assert route.complete([])["content"] == "backup"
    assert [(a.model_name, a.ok) for a in route.last_attempts] == [
        (models[CLOUD].name, False), (models[LOCAL].name, True),
    ]
    assert route.complete([])["content"] == "sticky"
    assert len(models[CLOUD].calls) == 1
    route.reset_sticky()
    assert route.complete([])["content"] == "recovered"


def test_unpinned_local_failure_never_builds_cloud_backup(gateway):
    rt, _, built = gateway(
        {LOCAL: [ConnectionError("local offline")]}, primary=LOCAL, fallback=CLOUD,
    )
    with pytest.raises(ConnectionError, match="local offline"):
        rt.model.complete([])
    assert built == [LOCAL]


def test_strict_sensitive_turn_rejects_cloud_override_and_backup(gateway, monkeypatch):
    monkeypatch.setattr(routes, "resolve_jev_scorer", lambda *a, **kw: (None, "offline"))
    monkeypatch.setattr(routes, "evaluate_resource_route", lambda *a: {"target": "cloud"})
    rt, models, _ = gateway(
        {LOCAL: [{"content": "local"}, ConnectionError("local offline")],
         CLOUD: [{"content": "forbidden"}]},
        routing_mode="jev", jev_sensitive_local_only=True,
        jev_local_model=LOCAL, jev_cloud_model=CLOUD,
    )
    messages = [{"role": "user", "content": "Summarize the fixture"}]
    assert rt.model.complete(messages, sensitive=True, force_cloud=True)["content"] == "local"
    with pytest.raises(ConnectionError, match="local offline"):
        rt.model.complete(messages, sensitive=True)
    assert len(models[LOCAL].calls) == 2
    assert not models[CLOUD].calls
