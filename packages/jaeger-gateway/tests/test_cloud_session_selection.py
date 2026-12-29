"""Codex and Grok subscription selections must persist and route exactly.

A saved or pinned subscription model is not an adaptive route. Turns must not
silently build a local fallback or swap to a different provider.
"""

from types import SimpleNamespace

import pytest

from jaeger_gateway.compat.hermes.phone_protocol import phone_params, phone_result
from jaeger_gateway.runtime_modules import group_turn_runner as group
from jaeger_gateway.runtime_modules.turn_model_router import build_active_model
from jaeger_models import HybridRoutingConfig, StickyFallbackModel


def test_saved_cloud_selection_does_not_build_local_fallback(monkeypatch):
    built = []
    cfg = HybridRoutingConfig(primary="codex:gpt-6-sol", fallback="ollama:offline")
    rt = SimpleNamespace(routing=SimpleNamespace(load=lambda: cfg))

    def build(rt, *, model, **kwargs):
        built.append(model)
        return SimpleNamespace(model_id=model, name=model)

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.turn_model_router.build_runtime_model", build
    )
    sequence = ["codex:gpt-6-sol", "grok:grok-4.7", "codex:gpt-6-sol"]
    for selected in sequence:
        _, active = group._resolve_member_model(
            rt,
            SimpleNamespace(model_override=""),
            prompt="hello",
            client_controls=SimpleNamespace(model=""),
            session_model_override=selected,
            offline="",
        )
        assert active == selected
    assert built == sequence


def test_saved_cloud_selection_preflight_cannot_switch_to_local(monkeypatch):
    """Session selection must remain exact even when the preflight gate exists."""
    calls = []
    rt = SimpleNamespace(
        routing=SimpleNamespace(
            load=lambda: HybridRoutingConfig(
                primary="codex:gpt-6-sol", fallback="ollama:offline"
            )
        )
    )

    def resolve(_rt, selected, *, allow_fallback):
        calls.append(("resolve", selected, allow_fallback))
        return SimpleNamespace(model_id=selected, name=selected), "session_override"

    def preflight(_rt, model, *, is_autonomous, allow_local_fallback, allow_provider_failover=True):
        calls.append(("preflight", model.model_id, allow_local_fallback, allow_provider_failover))
        return model

    monkeypatch.setattr(group, "resolve_model_or_tier", resolve)
    monkeypatch.setattr(group, "guard_with_preflight", preflight)
    _, active = group._resolve_member_model(
        rt,
        SimpleNamespace(model_override=""),
        prompt="hello",
        client_controls=SimpleNamespace(model=""),
        session_model_override="grok:grok-4.7",
        offline="",
    )
    assert active == "grok:grok-4.7"
    assert calls == [
        ("resolve", "grok:grok-4.7", False),
        ("preflight", "grok:grok-4.7", False, False),
    ]


def test_pinned_subscription_primary_cannot_failover_provider(monkeypatch):
    calls = []
    cfg = HybridRoutingConfig(
        primary="codex:gpt-6-sol", fallback="ollama:offline", primary_pinned=True
    )
    rt = SimpleNamespace(routing=SimpleNamespace(load=lambda: cfg))

    def resolve_turn(_rt, _prompt, **kwargs):
        calls.append(("turn", kwargs))
        return SimpleNamespace(model_id=cfg.primary, name=cfg.primary), "default"

    def preflight(_rt, model, *, is_autonomous, allow_local_fallback, allow_provider_failover=True):
        calls.append(("preflight", model.model_id, allow_local_fallback, allow_provider_failover))
        return model

    monkeypatch.setattr(group, "resolve_turn_model", resolve_turn)
    monkeypatch.setattr(group, "guard_with_preflight", preflight)
    _, active = group._resolve_member_model(
        rt,
        SimpleNamespace(model_override=""),
        prompt="hello",
        client_controls=SimpleNamespace(model=""),
        session_model_override="",
        offline="",
    )
    assert active == "codex:gpt-6-sol"
    assert calls[-1] == ("preflight", "codex:gpt-6-sol", False, False)


def test_explicit_codex_or_grok_pin_does_not_attach_another_provider(monkeypatch):
    built = []

    def runtime_model(_rt, *, model, **kwargs):
        built.append(model)
        return SimpleNamespace(model_id=model, name=model)

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.turn_model_router.build_runtime_model", runtime_model
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.turn_model_router.subscription_bucket_fallbacks",
        lambda _model_id: ["grok:grok-4.7"],
    )
    rt = SimpleNamespace(
        routing=SimpleNamespace(
            load=lambda: HybridRoutingConfig(
                primary="codex:gpt-6-sol", fallback="ollama:offline", primary_pinned=True
            )
        ),
        plan_access=SimpleNamespace(
            manager=SimpleNamespace(get_policy=lambda: {"allow_subscription_failover": True})
        ),
        xai_access=SimpleNamespace(
            connected=lambda: True, list_models=lambda: [{"id": "xai-oauth:grok-4.7"}]
        ),
    )
    selected = build_active_model(rt, explicit_model_id="codex:gpt-6-sol")
    assert not isinstance(selected, StickyFallbackModel)
    assert selected.model_id == "codex:gpt-6-sol"
    rebuilt = build_active_model(rt)
    assert not isinstance(rebuilt, StickyFallbackModel)
    assert rebuilt.model_id == "codex:gpt-6-sol"
    assert built == ["codex:gpt-6-sol", "codex:gpt-6-sol"]

    built.clear()
    rt.routing = SimpleNamespace(
        load=lambda: HybridRoutingConfig(
            primary="grok:grok-4.7", fallback="ollama:offline", primary_pinned=False
        )
    )
    adaptive = build_active_model(rt)
    assert isinstance(adaptive, StickyFallbackModel)
    assert adaptive.primary.model_id == "grok:grok-4.7"
    assert "ollama:offline" in built


def test_resting_exact_subscription_does_not_failover_to_another_provider(monkeypatch):
    from jaeger_models import FallbackReason, PreflightGate, SharedProviderRestRegistry

    monkeypatch.setattr(
        "jaeger_models.cli_subscription.subscription_bucket_fallbacks",
        lambda _model_id: ["grok:grok-4.7"],
    )
    rests = SharedProviderRestRegistry()
    rests.mark_resting("codex", FallbackReason.OUT_OF_CREDITS, now=10.0)
    gate = PreflightGate(
        rests=rests,
        config=HybridRoutingConfig(primary="codex:gpt-6-sol", fallback="ollama:offline"),
    )
    decision = gate.evaluate(
        "codex:gpt-6-sol",
        allow_local_fallback=False,
        allow_provider_failover=False,
        now=11.0,
    )
    assert decision.action == "block"
    assert decision.effective_model != "grok:grok-4.7"
    assert "grok" not in decision.effective_model


def test_codex_alias_never_resolves_to_api_only_catalog():
    import pytest
    from jaeger_gateway.compat.hermes.phone_catalog import selectable_choice

    data = {"models": [{"id": "openai:gpt-6.3-astra", "is_cloud": True, "chat_capable": True}]}
    with pytest.raises(ValueError):
        selectable_choice(data, "openai-codex", "gpt-6.3-astra")


def test_phone_codex_alias_keeps_subscription_route():
    for model in ('gpt-6.3-astra', 'openai-codex:gpt-6.3-astra'):
        created = phone_params('session.create', {'model': model, 'provider': 'openai-codex'})
        assert created['model'] == 'codex:gpt-6.3-astra'


def test_phone_create_keeps_subscription_provider_on_the_session_model():
    created = phone_params(
        "session.create",
        {"title": "iOS", "model": "grok-4.7", "provider": "grok", "source": "mobile"},
    )
    assert created["model"] == "grok:grok-4.7"
    assert "provider" not in created

    codex = phone_params(
        "session.create",
        {"title": "iOS", "model": "gpt-6-sol", "provider": "codex"},
    )
    assert codex["model"] == "codex:gpt-6-sol"


def test_phone_prompt_forwards_subscription_model_override():
    submitted = phone_params(
        "prompt.submit",
        {
            "session_id": "sess_1",
            "text": "hello",
            "model_override": "grok:grok-4.7",
        },
    )
    assert submitted["model"] == "grok:grok-4.7"
    qualified = phone_params(
        "prompt.submit",
        {
            "session_id": "sess_1",
            "text": "hello",
            "model": "gpt-6-sol",
            "provider": "codex",
        },
    )
    assert qualified["model"] == "codex:gpt-6-sol"


def test_direct_chat_saved_subscription_does_not_allow_fallback(monkeypatch):
    from jaeger_gateway.runtime_modules import turn_runner as turn

    calls = []

    def resolve(_rt, selected, *, allow_fallback):
        calls.append(("resolve", selected, allow_fallback))
        return SimpleNamespace(model_id=selected, name=selected), "override"

    monkeypatch.setattr(turn, "resolve_model_or_tier", resolve)
    model, route, exact = turn.resolve_chat_turn_model(
        SimpleNamespace(),
        "hello",
        client_controls=SimpleNamespace(model="", capability_tier=""),
        session_model_override="grok:grok-4.7",
        bot_override="",
        direct_bot=None,
        sensitive_local_required=False,
        routing_cfg=HybridRoutingConfig(primary="codex:gpt-6-sol", primary_pinned=True),
    )
    assert exact is True
    assert route == "session_override"
    assert model.model_id == "grok:grok-4.7"
    assert calls == [("resolve", "grok:grok-4.7", False)]


def test_direct_chat_pinned_primary_is_exact(monkeypatch):
    from jaeger_gateway.runtime_modules import turn_runner as turn

    def resolve_turn(_rt, _prompt, **_kwargs):
        return SimpleNamespace(model_id="codex:gpt-6-sol", name="codex:gpt-6-sol"), "default"

    monkeypatch.setattr(turn, "resolve_turn_model", resolve_turn)
    _model, route, exact = turn.resolve_chat_turn_model(
        SimpleNamespace(),
        "hello",
        client_controls=SimpleNamespace(model="", capability_tier=""),
        session_model_override="",
        bot_override="",
        direct_bot=None,
        sensitive_local_required=False,
        routing_cfg=HybridRoutingConfig(primary="codex:gpt-6-sol", primary_pinned=True),
    )
    assert exact is True
    assert route == "default"


def test_capability_tier_stays_adaptive(monkeypatch):
    from jaeger_gateway.runtime_modules import turn_runner as turn

    def resolve_turn(_rt, _prompt, **kwargs):
        assert kwargs.get("capability_tier") == "local-routine"
        return SimpleNamespace(model_id="ollama:local", name="ollama:local"), "tier:local-routine"

    monkeypatch.setattr(turn, "resolve_turn_model", resolve_turn)
    _model, route, exact = turn.resolve_chat_turn_model(
        SimpleNamespace(),
        "hello",
        client_controls=SimpleNamespace(model="", capability_tier="local-routine"),
        session_model_override="grok:grok-4.7",
        bot_override="",
        direct_bot=None,
        sensitive_local_required=False,
        routing_cfg=HybridRoutingConfig(primary="codex:gpt-6-sol", primary_pinned=True),
    )
    assert exact is False
    assert route == "tier:local-routine"


def test_phone_resume_reports_saved_subscription_not_the_global_model():
    resumed = phone_result(
        "session.resume",
        {
            "handle": {
                "session_id": "sess_1",
                "execution_state": "idle",
                "title": "Chat",
                "model": "grok:grok-4.7",
                "revision": 2,
                "execution_generation": 0,
                "archived": False,
                "created_at": 1.0,
                "updated_at": 2.0,
                "message_count": 0,
            },
            "messages": [],
            "queued": [],
            "authority_epoch": 1,
            "last_sequence": 0,
        },
        model="codex:gpt-6-sol",
        hermes_wire=True,
    )
    assert resumed["info"]["provider"] == "grok"
    assert resumed["info"]["model"] == "grok-4.7"


@pytest.mark.asyncio
async def test_session_mutate_resume_keeps_codex_and_grok_ids(tmp_path):
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
    from jaeger_gateway.routes_canonical_ws import CanonicalRpcAuthority
    from jaeger_gateway.canonical_ws_helpers import CallerContext

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_args: {})
    authority = CanonicalRpcAuthority(store=store, coordinator=coord, hub=hub)
    caller = CallerContext("owner", frozenset({"chat"}), True, True)
    try:
        created = authority.dispatch("session.create", {"title": "iOS"}, lambda *_a: None, caller=caller)
        sid = created["handle"]["session_id"]
        for model_id in ("codex:gpt-6-sol", "grok:grok-4.7"):
            row = store.get_session(sid)
            revision = authority._revision(row)
            mutated = authority.dispatch(
                "session.mutate",
                {"session_id": sid, "model": model_id, "expected_revision": revision},
                lambda *_a: None,
                caller=caller,
            )
            assert mutated["model"] == model_id
            resumed = authority.dispatch(
                "session.resume",
                {"session_id": sid, "include_messages": False, "subscribe": False},
                lambda *_a: None,
                caller=caller,
            )
            assert resumed["handle"]["model"] == model_id
            phone = phone_result(
                "session.resume", resumed, model="ollama:offline", hermes_wire=True
            )
            provider, _, bare = model_id.partition(":")
            assert phone["info"]["provider"] == provider
            assert phone["info"]["model"] == bare
            assert store.get_session(sid)["metadata"]["model"] == model_id
    finally:
        coord.close()


@pytest.mark.parametrize("offline", ["", "private"])
def test_member_default_precedes_saved_room_model(monkeypatch, offline):
    selected = "gemini:gemini-2.5-pro"
    calls = []

    def resolve(rt, model, *, allow_fallback):
        calls.append((model, allow_fallback))
        return SimpleNamespace(model_id=model), "member"

    def guard(rt, model, **options):
        assert not options["allow_local_fallback"]
        assert not options["allow_provider_failover"]
        return model

    monkeypatch.setattr(group, "resolve_model_or_tier", resolve)
    monkeypatch.setattr(group, "guard_with_preflight", guard)
    _, active = group._resolve_member_model(
        SimpleNamespace(), SimpleNamespace(model_override=selected),
        prompt="hello", client_controls=SimpleNamespace(model=""),
        session_model_override="codex:gpt-6-sol", offline=offline,
    )
    assert calls == [(selected, False)]
    assert active == ("local_model_required" if offline else selected)
