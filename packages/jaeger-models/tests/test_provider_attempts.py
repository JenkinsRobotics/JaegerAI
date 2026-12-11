from contextvars import copy_context

import pytest

from jaeger_models.providers import PartialModelStreamError, _emit_delta, bind_stream_sink
from jaeger_models.route_readiness import check_model_route
from jaeger_models.decide import DecisionRouter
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
