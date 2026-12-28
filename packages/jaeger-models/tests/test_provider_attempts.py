from contextvars import copy_context
from io import BytesIO
from urllib.error import HTTPError

import pytest
from jaeger_models import providers
from jaeger_models.decide import DecisionRouter
from jaeger_models.providers import (
    PartialModelStreamError,
    _emit_delta,
    bind_stream_sink,
    build_default_model,
)
from jaeger_models.route_readiness import check_model_route
from jaeger_models.router import CallableModel, JevRoutedModel, StickyFallbackModel


def test_fallback_drops_late_chunks_from_the_old_writer():
    captured = []
    published = []

    def primary(*_):
        captured.append(copy_context())
        raise TimeoutError("timed out before answering")

    def fallback(*_):
        for kind in ("text", "thinking", "tool"):
            captured[0].run(_emit_delta, kind, "stale")
        _emit_delta("text", "current")
        return {"content": "current"}

    model = StickyFallbackModel(CallableModel("primary", primary), (CallableModel("fallback", fallback),))
    with bind_stream_sink(lambda kind, text: published.append((kind, text))):
        assert model.complete([])["content"] == "current"
    assert published == [("text", "current")]


def test_fallback_does_not_splice_an_answer_after_a_partial_stream():
    def primary(*_):
        _emit_delta("text", "partial")
        raise TimeoutError("timed out after answering")

    def fallback(*_):
        pytest.fail("Fallback would append a second answer to the same stream")

    model = StickyFallbackModel(CallableModel("primary", primary), (CallableModel("fallback", fallback),))
    with bind_stream_sink(lambda *_: None), pytest.raises(PartialModelStreamError):
        model.complete([])


def test_route_readiness_distinguishes_setup_from_wire_evidence(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert check_model_route("openai:requested")["status"] == "missing_credentials"
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    assert check_model_route("openai:requested")["verified"] is False
    assert check_model_route("openai:requested", live_probe=lambda _: {"model": "requested", "content": "OK"})[
        "status"
    ] == "served_model_unreported"
    assert check_model_route("openai:requested", live_probe=lambda _: {"served_model": "other", "content": "OK"})[
        "status"
    ] == "served_model_mismatch"
    assert check_model_route("openai:requested", live_probe=lambda _: {"served_model": "requested", "content": "OK"})[
        "verified"
    ] is True


@pytest.mark.parametrize(("provider", "code"), [("omlx", 507), ("omlx", 503), ("ollama", 507)])
def test_only_omlx_load_failure_reports_insufficient_memory(monkeypatch, provider, code):
    def reject(req, *, timeout):
        body = BytesIO(b"private server details and fixture-key")
        raise HTTPError(req.full_url, code, "Unable to load model", None, body)

    monkeypatch.setattr(providers, "_open_http", reject)

    def probe(model_id):
        return providers._post_json("http://localhost/private", {"model": model_id})

    result = check_model_route(f"{provider}:fixture", live_probe=probe)
    assert result["status"] == "probe_failed"
    assert result["verified"] is False
    assert (result["reason"] == "insufficient_memory") == (provider == "omlx" and code == 507)
    assert "private" not in str(result)
    assert "fixture-key" not in str(result)


@pytest.mark.parametrize("prefix", ["", "ollama:", "ollama_cloud:"])
@pytest.mark.parametrize("hosted", [False, True])
def test_readiness_checks_dated_cloud_tags_without_the_gateway_prefix(prefix, hosted, monkeypatch):
    # Local proxy retains the cloud marker; the hosted API requires the bare tag.
    monkeypatch.setattr(providers, "resolve_ollama_cloud_key", lambda: "fixture-key" if hosted else "")
    wire_id = "example:0731-cloud"
    model_id = prefix + wire_id
    assert build_default_model(model=model_id).model_id == ("example:0731" if hosted else wire_id)
    result = check_model_route(model_id, live_probe=lambda _: {"served_model": wire_id, "content": "OK"})
    assert result["provider"] == "ollama_cloud"
    assert result["verified"] is True
    assert check_model_route(model_id, live_probe=lambda _: {"served_model": "example:0731", "content": "OK"})["verified"]
    assert check_model_route(model_id, live_probe=lambda _: {"served_model": "example", "content": "OK"})[
        "status"
    ] == "served_model_mismatch"

    def retired(_):
        raise HTTPError("http://localhost:11434/api/chat", 410, "Retired", None, None)

    result = check_model_route(model_id, live_probe=retired)
    assert result["reason"] == "model_retired"
    assert result["verified"] is False


@pytest.mark.parametrize("controls", [{"force_local": True}, {"sensitive": True, "force_cloud": True}])
def test_local_only_routing_never_falls_through_to_cloud(controls):
    def local(*_):
        raise TimeoutError("local model timed out")

    def cloud(*_):
        pytest.fail("A local-only request reached the cloud candidate")

    model = JevRoutedModel(local_model=CallableModel("local", local), cloud_model=CallableModel("cloud", cloud),
                           router=DecisionRouter(None))
    with pytest.raises(TimeoutError):
        model.complete([], **controls)
