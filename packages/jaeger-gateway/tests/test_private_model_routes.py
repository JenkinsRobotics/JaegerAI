"""Real Gateway selection and turn loop, with no external inference or embedding traffic."""

import json
import socket

import pytest
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import model_catalog_service as catalog
from jaeger_gateway.runtime_modules import turn_model_router as router
from jaeger_models import (
    HybridRoutingStore,
    ReplayModel,
    StickyFallbackModel,
    model_overlay,
)

LOCAL = "qwen3.5:9b"
CLOUD = "openai:forbidden"
SECRET = "synthetic_private_project_87"


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    for key in (
        "JAEGER_GATEWAY_OLLAMA_MODEL",
        "JAEGER_MODEL",
        "JAEGER_FALLBACK_MODEL",
        "JAEGER_CODING_MODEL",
        "JAEGER_RESEARCH_MODEL",
        "JAEGER_ROUTING_MODE",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_AUTO_RECOVERY_CYCLES", "0")
    monkeypatch.setenv("JAEGER_ALL_TOOLS", "1")
    workspace = tmp_path / "work"
    workspace.mkdir()
    rt = ModularGatewayRuntime(
        state_dir=tmp_path / "state", workspace=workspace, portable_core=True
    )
    monkeypatch.setattr(rt.reflector, "schedule_reflection", lambda **kw: None)
    try:
        yield rt
    finally:
        rt.close()


def dispatch(rt, prompt, **options):
    sid = rt.store.create_session(workspace=str(rt.workspace))["session_id"]
    rid, future = rt.coordinator.submit(sid, prompt, **options)
    answer = future.result(timeout=10)
    assert rt.governor.snapshot()["active_owner_runs"] == 0
    stored = rt.store.get_request(rid)
    assert stored["status"] == ("failed" if answer.get("ok") is False else "completed")
    return answer, [stored, rt.hub.replay_after(sid), rt.store.list_messages(sid)]


@pytest.mark.parametrize(
    "failure,category,retryable",
    [
        (RuntimeError("HTTP 401 from provider " + SECRET), "credentials", False),
        (RuntimeError("HTTP 403 forbidden " + SECRET), "credentials", False),
        (
            RuntimeError("HTTP 404 model not found " + SECRET),
            "model_unavailable",
            False,
        ),
        (RuntimeError("HTTP 429 Too Many Requests " + SECRET), "rate_limit", True),
        (
            ConnectionRefusedError("Connection refused " + SECRET),
            "provider_offline",
            True,
        ),
        (TimeoutError("timed out " + SECRET), "provider_timeout", True),
    ],
)
def test_failed_pin_never_routes_to_cloud_or_echoes_provider_body(
    runtime, failure, category, retryable
):
    rt = runtime
    rt.routing.update(
        primary=CLOUD, fallback=CLOUD, coding_model=CLOUD, research_model=CLOUD
    )
    local = ReplayModel([failure], model_id=LOCAL)
    denied = ReplayModel([AssertionError("unpermitted provider call")], model_id=CLOUD)
    with model_overlay({LOCAL: local, CLOUD: denied}):
        catalog.select_model(rt, LOCAL)
        # Exercise a fresh instance of the persisted store and model assembly.
        rt.routing = HybridRoutingStore(rt.state_dir)
        rt.model = rt._build_active_model()
        assert rt.routing.load().primary_pinned
        assert rt.model is local
        result, traces = dispatch(rt, "Summarize this private report.")
    assert len(local.calls) == 1 and not denied.calls
    assert result["ok"] is False and result["verdict"] == "error"
    assert result["error_code"] == category and result["retryable"] is retryable
    assert result["content"] == result["error"] and result["content"]
    assert SECRET not in str([traces, result])


def test_missing_specialist_never_runs_default_and_client_pin_wins(
    runtime, monkeypatch
):
    rt = runtime
    rt.routing.update(primary=CLOUD, coding_model="gguf:missing")
    rt.model = ReplayModel(
        [AssertionError("unpermitted cloud default")], model_id=CLOUD
    )
    chosen = ReplayModel([{"content": "Local."}], model_id=LOCAL)
    attempts = []

    def build(*, model):
        attempts.append(model)
        if model == "gguf:missing":
            raise FileNotFoundError("Local GGUF model not found: " + SECRET)
        assert model == LOCAL
        return chosen

    monkeypatch.setattr(router, "build_default_model", build)
    answer, traces = dispatch(rt, "Explain the Python function.")
    assert not rt.model.calls and attempts == ["gguf:missing"]
    assert answer["error_code"] == "model_unavailable" and SECRET not in str(traces)
    attempts.clear()
    answer, _ = dispatch(
        rt, "Explain the Python function.", client_controls={"model": LOCAL}
    )
    assert answer["content"] == "Local." and attempts == [LOCAL]


def test_legacy_policy_upgrade_preserves_intentional_fallback_and_never_promotes_private_work(
    runtime,
):
    rt = runtime
    rt.routing.path.write_text(json.dumps({"primary": CLOUD, "fallback": LOCAL}))
    old = rt.routing.load()
    assert not old.primary_pinned
    local = ReplayModel([{"content": "fallback"}], model_id=LOCAL)
    remote = ReplayModel([ConnectionError("offline")], model_id=CLOUD)
    with model_overlay({LOCAL: local, CLOUD: remote}):
        model = rt._build_active_model()
        assert isinstance(model, StickyFallbackModel)
        assert model.complete([])["content"] == "fallback"
        rt.routing.update(primary=LOCAL, fallback=CLOUD)
        assert rt._build_active_model() is local
        assert rt._build_active_model(explicit_model_id=CLOUD) is remote
        catalog.select_model(rt, LOCAL)
        assert catalog.update_routing(rt, {"reasoning_effort": "low"})["routing"][
            "primary_pinned"
        ]
        assert not catalog.update_routing(
            rt,
            {"routing_mode": "primary_fallback", "primary": CLOUD, "fallback": LOCAL},
        )["routing"]["primary_pinned"]
        assert isinstance(rt.model, StickyFallbackModel)


def test_no_model_selection_blocks_implicit_cloud(runtime, monkeypatch):
    rt = runtime
    calls = []

    def unexpected(*args, **kwargs):
        calls.append("implicit cloud")
        raise AssertionError("unexpected request")

    monkeypatch.setattr(router.OllamaModel, "complete", unexpected)
    result, _ = dispatch(rt, "Hello")
    assert not calls and result["error_code"] == "setup_required"


def test_offline_project_reads_and_writes_locally_and_recalls_without_network(
    runtime, monkeypatch
):
    rt = runtime
    rt.routing.update(primary=CLOUD, fallback=CLOUD, coding_model=CLOUD)
    rt.memory.remember("fixture", SECRET, subject="user")
    (rt.workspace / "input.txt").write_text("sample-local-value")
    local = ReplayModel(
        [
            {
                "tool_calls": [
                    {
                        "id": "read",
                        "name": "read_file",
                        "arguments": {"path": "input.txt"},
                    }
                ]
            },
            {
                "tool_calls": [
                    {
                        "id": "write",
                        "name": "write_file",
                        "arguments": {
                            "path": "output.txt",
                            "content": "sample-local-value",
                        },
                    }
                ]
            },
            {"content": "Saved output.txt."},
        ],
        model_id=LOCAL,
    )
    cloud = ReplayModel([AssertionError("remote model contacted")], model_id=CLOUD)
    traffic = []

    def block(*args):
        traffic.append(str(args[1:]))
        raise AssertionError("network disabled")

    monkeypatch.setattr(socket.socket, "connect", block)
    monkeypatch.setattr(socket, "getaddrinfo", block)
    with model_overlay({LOCAL: local, CLOUD: cloud}):
        catalog.select_model(rt, LOCAL)
        result, _ = dispatch(
            rt, "Work offline. Read input.txt and copy it to output.txt in this repo."
        )
    assert not cloud.calls and not traffic, traffic
    assert SECRET in str(local.calls[0]["messages"])
    assert "sample-local-value" in str(local.calls[1]["messages"])
    assert (rt.workspace / "output.txt").read_text() == "sample-local-value"
    assert result["verdict"] == "complete"


def test_missing_credentials_block_before_transmission(runtime, monkeypatch):
    from jaeger_models import providers

    outbound = []

    def denied(*args, **kwargs):
        outbound.append("provider")
        raise AssertionError("unauthenticated provider received prompt")

    monkeypatch.setattr(providers, "_post_stream_lines", denied)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.invalid/v1")
    catalog.select_model(runtime, CLOUD)
    answer, _ = dispatch(runtime, "Test local authorization.")
    assert not outbound and answer["error_code"] == "credentials"


def test_hybrid_route_retained_after_pin_and_explicit_return_to_policy(
    runtime, monkeypatch
):
    from jaeger_models import JevRoutedModel

    rt = runtime
    monkeypatch.setattr(router, "resolve_jev_scorer", lambda *a, **kw: (None, "manual"))
    rt.routing.update(
        primary=CLOUD, jev_local_model=LOCAL, jev_cloud_model=CLOUD, routing_mode="jev"
    )
    assert isinstance(rt._build_active_model(), JevRoutedModel)
    catalog.select_model(rt, LOCAL)
    persisted = rt.routing.load()
    assert persisted.jev_cloud_model == CLOUD and persisted.routing_mode == "jev"
    assert rt._build_active_model().model_id == LOCAL
    assert catalog.update_routing(rt, {"primary_pinned": False})["jev_active"]


@pytest.mark.asyncio
async def test_gateway_wire_rate_limit_and_pin_failure_do_not_use_another_provider(
    runtime, monkeypatch
):
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    rt = runtime
    requests = []

    async def limited(request):
        data = await request.json()
        requests.append(data["model"])
        return web.json_response({"error": SECRET}, status=429)

    stub = web.Application()
    stub.router.add_post("/v1/chat/completions", limited)
    async with (
        TestServer(stub) as endpoint,
        TestClient(TestServer(rt.build_app())) as client,
    ):
        monkeypatch.setenv("OPENAI_BASE_URL", str(endpoint.make_url("/v1")))
        path = "/v1/models/select"
        assert (await client.post(path, json={"model": []})).status == 400
        response = await client.post(path, json={"model": "openai:gpt-test"})
        assert (
            response.status == 200
            and (await response.json())["routing"]["primary_pinned"]
        )
        before = rt.model
        with monkeypatch.context() as missing:

            def build(*args, **kwargs):
                raise FileNotFoundError(SECRET)

            missing.setattr(rt, "_build_active_model", build)
            denied = await client.post(path, json={"model": "gguf:missing"})
            assert denied.status == 422 and SECRET not in await denied.text()
            assert rt.model is before and rt.routing.load().primary == "openai:gpt-test"
        result, traces = await asyncio.to_thread(dispatch, rt, "Hello")
        assert result["error_code"] == "rate_limit" and result["retryable"]
        assert requests == ["gpt-test"] and SECRET not in str(traces)


@pytest.mark.parametrize("provider", ["openai", "anthropic", "openrouter", "gemini"])
def test_provider_factory_rejects_empty_keys_before_either_transport(
    monkeypatch, provider
):
    from jaeger_models import providers

    for key in (
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(f"{provider.upper()}_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(
        providers, "_open_http", lambda *_a, **_kw: pytest.fail("unexpected transport")
    )
    model = providers.build_default_model(model=provider + ":fixture")
    for sink in (None, lambda *_: None):
        with (
            providers.bind_stream_sink(sink),
            pytest.raises(RuntimeError, match="credentials"),
        ):
            model.complete([{"role": "user", "content": SECRET}])


def test_local_compatible_endpoint_without_key_remains_supported(monkeypatch):
    from jaeger_models import providers

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://[::1]:8088/v1")
    calls = []

    def response(url, body, **kwargs):
        calls.append((url, kwargs["headers"]))
        return {
            "model": "fixture",
            "choices": [{"message": {"content": "Local reply."}}],
        }

    monkeypatch.setattr(providers, "_post_json", response)
    model = providers.build_default_model(model="openai:fixture")
    assert model.complete([])["content"] == "Local reply."
    assert calls == [("http://[::1]:8088/v1/chat/completions", {})]


def test_clearing_credentials_invalidates_both_default_and_specialist_adapters(
    runtime, monkeypatch
):
    from jaeger_models import providers

    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key-only")
    monkeypatch.setattr(providers.OllamaModel, "list_models", lambda _: [])
    monkeypatch.setattr(
        providers, "_open_http", lambda *_a, **_kw: pytest.fail("unexpected transport")
    )
    rt = runtime
    catalog.update_routing(
        rt, {"primary": CLOUD, "coding_model": "openai:code-fixture"}
    )
    old = rt.model
    old_code, _ = router.resolve_turn_model(rt, "Review this Python function")
    catalog.configure_provider(rt, "openai", {"clear_api_key": True})
    assert old is not rt.model
    new_code, _ = router.resolve_turn_model(rt, "Review this Python function")
    assert new_code is not old_code
    for prompt in ("Hello", "Review this Python function"):
        answer, _ = dispatch(rt, prompt)
        assert answer["error_code"] == "credentials"


def test_failed_routing_rebuild_cannot_continue_sending_to_previous_provider(
    runtime, monkeypatch
):
    catalog.select_model(runtime, CLOUD)

    def failed(**_kwargs):
        raise FileNotFoundError("selected model not installed")

    monkeypatch.setattr(runtime, "_build_active_model", failed)
    with pytest.raises(FileNotFoundError):
        catalog.update_routing(runtime, {"primary": LOCAL, "primary_pinned": True})
    assert runtime.routing.load().primary == LOCAL
    assert isinstance(runtime.model, router.UnconfiguredModel)
    result, _ = dispatch(runtime, "Do not call the previous provider")
    assert result["error_code"] in {"model_unavailable", "setup_required"}
