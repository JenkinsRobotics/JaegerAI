"""Parity C3: the default web search route must be free and keyless.

A paid key left in the environment (BRAVE_API_KEY / TAVILY_API_KEY) must never hijack
`provider="auto"`: the default has to resolve to SearXNG/DuckDuckGo and must never send
the paid credential to a free endpoint. Every test here mocks HTTP; none touch the network.
"""

import io
import json
import urllib.error
import urllib.request

import pytest

from jaeger_tools import web_search as ws

DDG_HTML = (
    '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs">'
    "Example Docs</a>"
    '<a class="result__snippet">Fast modular guide.</a>'
)

PAID_ENV = ("TAVILY_API_KEY", "BRAVE_API_KEY", "SEARXNG_URL")


def _clear_search_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in PAID_ENV:
        monkeypatch.delenv(key, raising=False)


def _no_ddgs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the HTML fallbacks so the exercised backend is the one under test."""
    monkeypatch.setattr(ws, "_search_ddgs", lambda *args, **kwargs: None)


def _serve(monkeypatch: pytest.MonkeyPatch, routes: dict[str, str]) -> list[str]:
    """Patch urlopen to answer per-host bodies and record every requested URL."""
    seen: list[str] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        url = getattr(req, "full_url", str(req))
        seen.append(url)
        for marker, body in routes.items():
            if marker in url:
                return io.BytesIO(body.encode("utf-8"))
        raise AssertionError(f"unexpected request to {url}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return seen


def test_default_search_works_without_brave_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_search_env(monkeypatch)
    _no_ddgs(monkeypatch)
    seen = _serve(monkeypatch, {"html.duckduckgo.com": DDG_HTML})

    res = ws.web_search("jaeger modular ai", limit=3)

    assert res["provider"] == "duckduckgo"
    assert res["results"][0]["url"] == "https://example.com/docs"
    assert "modular" in res["results"][0]["snippet"]
    assert not any("api.search.brave.com" in u or "api.tavily.com" in u for u in seen)


@pytest.mark.parametrize("paid_key", ["BRAVE_API_KEY", "TAVILY_API_KEY"])
def test_paid_key_in_env_does_not_hijack_default(
    monkeypatch: pytest.MonkeyPatch, paid_key: str
) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv(paid_key, "fixture-not-a-real-key")
    _no_ddgs(monkeypatch)
    seen = _serve(monkeypatch, {"html.duckduckgo.com": DDG_HTML})

    res = ws.web_search("jaeger modular ai", limit=2)

    assert res["provider"] == "duckduckgo"
    assert res["results"], "free fallback must still return results"
    assert not any("api.search.brave.com" in u or "api.tavily.com" in u for u in seen), (
        f"{paid_key} must not select a paid provider by default"
    )


def test_paid_key_is_never_sent_to_a_free_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("BRAVE_API_KEY", "fixture-not-a-real-key")
    _no_ddgs(monkeypatch)

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        headers = {k.lower(): v for k, v in req.headers.items()}
        assert "x-subscription-token" not in headers
        assert "authorization" not in headers
        assert not any("fixture-not-a-real-key" in str(v) for v in headers.values())
        return io.BytesIO(DDG_HTML.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert ws.web_search("jaeger modular ai", limit=2)["provider"] == "duckduckgo"


def test_default_degrades_to_empty_results_when_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("BRAVE_API_KEY", "fixture-not-a-real-key")
    _no_ddgs(monkeypatch)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(urllib.error.URLError("offline")),
    )

    res = ws.web_search("jaeger modular ai", limit=2)

    assert res == {"provider": "duckduckgo", "query": "jaeger modular ai", "results": []}


def test_auto_prefers_configured_searxng(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8888")
    _no_ddgs(monkeypatch)
    payload = json.dumps(
        {"results": [{"title": "SearXNG Hit", "url": "http://example.com/sx", "content": "local metasearch"}]}
    )
    seen = _serve(monkeypatch, {"127.0.0.1:8888/search": payload})

    res = ws.web_search("jaeger", limit=2)

    assert res["provider"] == "searxng"
    assert res["results"][0]["title"] == "SearXNG Hit"
    assert all("127.0.0.1:8888" in u for u in seen)


def test_auto_falls_back_when_searxng_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8888")
    _no_ddgs(monkeypatch)

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        if "127.0.0.1:8888" in req.full_url:
            raise urllib.error.URLError("searxng down")
        return io.BytesIO(DDG_HTML.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = ws.web_search("jaeger modular ai", limit=2)

    assert res["provider"] == "duckduckgo"
    assert res["results"][0]["url"] == "https://example.com/docs"


def test_explicit_brave_selection_is_still_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The paid provider is opt-in, not deleted: provider='brave' keeps working."""
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("BRAVE_API_KEY", "fixture-not-a-real-key")
    requested: list[tuple[str, dict[str, str]]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        requested.append((req.full_url, {k.lower(): v for k, v in req.headers.items()}))
        body = {
            "web": {
                "results": [
                    {"title": "Brave Hit", "url": "https://example.com/brave", "description": "paid route"}
                ]
            }
        }
        return io.BytesIO(json.dumps(body).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = ws.web_search("jaeger", limit=2, provider="brave")

    assert res["provider"] == "brave"
    assert res["results"][0]["title"] == "Brave Hit"
    url, headers = requested[0]
    assert "api.search.brave.com" in url
    assert headers["x-subscription-token"] == "fixture-not-a-real-key"


@pytest.mark.parametrize(
    ("provider", "key_name"),
    [("brave", "BRAVE_API_KEY"), ("tavily", "TAVILY_API_KEY")],
)
def test_explicit_paid_provider_without_key_falls_back_to_free(
    monkeypatch: pytest.MonkeyPatch, provider: str, key_name: str
) -> None:
    """Naming a paid provider with no key must not crash: use the free/local chain."""
    _clear_search_env(monkeypatch)
    _no_ddgs(monkeypatch)
    seen = _serve(monkeypatch, {"html.duckduckgo.com": DDG_HTML})

    res = ws.web_search("jaeger modular ai", limit=2, provider=provider)

    assert res["provider"] == "duckduckgo"
    assert res["results"][0]["url"] == "https://example.com/docs"
    assert res["fallback_from"] == provider
    assert res["fallback_reason"] == f"{key_name} is not configured"
    assert not any("api.search.brave.com" in u or "api.tavily.com" in u for u in seen)


@pytest.mark.parametrize("provider", ["brave", "tavily"])
def test_explicit_paid_provider_failure_falls_back_to_free(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    """A configured paid provider that errors degrades to free search instead of raising."""
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("BRAVE_API_KEY" if provider == "brave" else "TAVILY_API_KEY", "fixture-not-a-real-key")
    _no_ddgs(monkeypatch)

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        if "api.search.brave.com" in req.full_url or "api.tavily.com" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
        return io.BytesIO(DDG_HTML.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = ws.web_search("jaeger modular ai", limit=2, provider=provider)

    assert res["provider"] == "duckduckgo"
    assert res["results"]
    assert res["fallback_from"] == provider
    assert "HTTPError" in res["fallback_reason"]
    assert "fixture-not-a-real-key" not in json.dumps(res)


def test_explicit_paid_provider_without_key_offline_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_search_env(monkeypatch)
    _no_ddgs(monkeypatch)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(urllib.error.URLError("offline")),
    )

    res = ws.web_search("jaeger modular ai", limit=2, provider="brave")

    assert res["results"] == []
    assert res["fallback_from"] == "brave"


def test_auto_fallback_telemetry_records_failed_backend_and_dedupes_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_search_env(monkeypatch)
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8888")
    _no_ddgs(monkeypatch)

    dup_ddg_html = (
        '<a class="result__a" href="https://example.com/guide/?utm_source=test#top">Guide A</a>'
        '<a class="result__snippet">First snippet.</a>'
        '<a class="result__a" href="https://EXAMPLE.COM/guide">Guide B</a>'
        '<a class="result__snippet">Duplicate URL snippet.</a>'
        '<a class="result__a" href="javascript:void(0)">Bad Link</a>'
        '<a class="result__snippet">Should be skipped.</a>'
    )

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        if "127.0.0.1:8888" in req.full_url:
            raise urllib.error.URLError("searxng down")
        return io.BytesIO(dup_ddg_html.encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = ws.web_search("jaeger modular ai", limit=5, include_telemetry=True)

    assert res["provider"] == "duckduckgo"
    assert res["fallback_from"] == "searxng"
    assert "URLError" in res["fallback_reason"]
    assert len(res["results"]) == 1
    assert res["results"][0]["title"] == "Guide A"
    assert any(a["provider"] == "searxng" and a["status"] == "error" for a in res["attempts"])
    assert any(a["provider"] == "duckduckgo" and a["status"] == "ok" for a in res["attempts"])
    assert any(fb["from"] == "searxng" and fb["to"] == "duckduckgo" for fb in res["fallbacks"])


def test_duckduckgo_failure_falls_back_to_bing_rss_with_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_search_env(monkeypatch)
    _no_ddgs(monkeypatch)

    bing_rss = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<rss><channel><item>"
        "<title>Bing Fallback Result</title>"
        "<link>https://example.org/bing-hit</link>"
        "<description>Served by Bing RSS fallback.</description>"
        "</item></channel></rss>"
    )

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> io.BytesIO:
        if "html.duckduckgo.com" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        if "www.bing.com" in req.full_url:
            return io.BytesIO(bing_rss.encode("utf-8"))
        raise AssertionError(f"unexpected URL: {req.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    res = ws.web_search("python dataclasses", limit=3, include_telemetry=True)

    assert res["provider"] == "bing_rss"
    assert res["fallback_from"] == "duckduckgo"
    assert "HTTPError" in res["fallback_reason"]
    assert res["results"][0]["url"] == "https://example.org/bing-hit"
