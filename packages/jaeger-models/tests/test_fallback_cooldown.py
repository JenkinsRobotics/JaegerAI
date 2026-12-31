"""Tests for HTTP 402/429 classification, Retry-After cooldowns, and auto-recovery."""

from __future__ import annotations

import io
import time
import urllib.error
from email.message import Message

from jaeger_models.decide import DecisionRouter, ReplayScorer
from jaeger_models.fallback_chain import (
    FallbackReason,
    SharedProviderRestRegistry,
    classify_provider_error,
    extract_error_rest_info,
)
from jaeger_models.router import CallableModel, JevRoutedModel, StickyFallbackModel


def _http_err(code: int, msg: str, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    hdrs = Message()
    for k, v in (headers or {}).items():
        hdrs[k] = v
    return urllib.error.HTTPError("https://api.example.com/v1/chat", code, msg, hdrs, io.BytesIO(b""))


def test_classify_http_402_add_usage_credits():
    assert classify_provider_error("HTTP Error 402: Payment Required") == FallbackReason.OUT_OF_CREDITS
    assert classify_provider_error("Add usage credits to continue") == FallbackReason.OUT_OF_CREDITS
    assert classify_provider_error("some error", status_code=402) == FallbackReason.OUT_OF_CREDITS


def test_extract_error_rest_info_retry_after():
    err = _http_err(429, "Too Many Requests", {"Retry-After": "180"})
    now = 1000.0
    reason, reset_at = extract_error_rest_info(err, now=now)
    assert reason == FallbackReason.RATE_LIMITED
    assert reset_at == 1180.0


def test_sticky_fallback_cools_down_on_402_and_skips_resting_provider():
    rests = SharedProviderRestRegistry()
    cloud_calls = 0
    local_calls = 0

    def cloud_fn(_msgs, _kw):
        nonlocal cloud_calls
        cloud_calls += 1
        raise _http_err(402, "Add usage credits")

    def local_fn(_msgs, _kw):
        nonlocal local_calls
        local_calls += 1
        return {"content": "local ok", "tool_calls": []}

    cloud = CallableModel("ollama_cloud:deepseek-v4-pro:0813-cloud", cloud_fn)
    local = CallableModel("mimo-v2.6:9b", local_fn)
    router = StickyFallbackModel(primary=cloud, fallbacks=(local,), sticky=False, rests=rests)

    r1 = router.complete([{"role": "user", "content": "hi"}])
    assert r1["content"] == "local ok"
    assert cloud_calls == 1
    assert local_calls == 1
    assert rests.is_resting("ollama_cloud") is not None

    # Second call must skip resting cloud provider completely (zero cloud retry!)
    r2 = router.complete([{"role": "user", "content": "hi again"}])
    assert r2["content"] == "local ok"
    assert cloud_calls == 1
    assert local_calls == 2


def test_jev_routed_model_cools_down_on_429_and_recovers_after_reset():
    rests = SharedProviderRestRegistry()
    cloud_calls = 0
    cloud_healthy = False

    def cloud_fn(_msgs, _kw):
        nonlocal cloud_calls
        cloud_calls += 1
        if not cloud_healthy:
            raise _http_err(429, "Too Many Requests", {"Retry-After": "1"})
        return {"content": "cloud recovered", "tool_calls": []}

    def local_fn(_msgs, _kw):
        return {"content": "local fallback", "tool_calls": []}

    cloud = CallableModel("gemini:gemini-2.5-flash", cloud_fn)
    local = CallableModel("mimo-v2.6:9b", local_fn)
    decider = DecisionRouter(ReplayScorer([0.9, 0.9, 0.9]))
    routed = JevRoutedModel(local_model=local, cloud_model=cloud, router=decider, rests=rests)

    complex_prompt = [{"role": "user", "content": "Design a distributed consensus architecture and compare Raft vs Paxos in detail."}]

    # 1. Cloud hits 429 -> falls back to local and cools down
    r1 = routed.complete(complex_prompt)
    assert r1["content"] == "local fallback"
    assert cloud_calls == 1
    entry = rests.is_resting("gemini")
    assert entry is not None

    # 2. While resting, cloud is skipped immediately
    r2 = routed.complete(complex_prompt)
    assert r2["content"] == "local fallback"
    assert cloud_calls == 1

    # 3. After cooldown expires, cloud is probed once and rejoins the pool
    rests._rests["gemini"]["until"] = time.time() - 1.0
    cloud_healthy = True
    r3 = routed.complete(complex_prompt)
    assert r3["content"] == "cloud recovered"
    assert cloud_calls == 2
    assert rests.is_resting("gemini") is None
