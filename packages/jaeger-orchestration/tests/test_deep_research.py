"""Tests for DeepResearchEngine reliability, citations, fallback telemetry, and research battery (F-024)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jaeger_orchestration.deep_research import (
    DeepResearchEngine,
    extract_citations,
    run_research_battery,
)


def test_extract_citations_detects_valid_and_invalid_indices() -> None:
    md = "Claim one [1] and claim two [2], plus hallucinated [9] and [0] and repeat [1]."
    cites = extract_citations(md, source_count=3)
    assert cites["cited_indices"] == [1, 2]
    assert cites["invalid_citations"] == [0, 9]
    assert cites["citation_count"] == 5
    assert cites["source_coverage"] == round(2 / 3, 3)


def test_deep_research_dedupes_urls_records_fallbacks_and_citations(tmp_path: Path) -> None:
    calls: list[str] = []

    def fake_search(query: str, limit: int) -> dict[str, Any]:
        calls.append(query)
        if len(calls) == 1:
            return {
                "provider": "duckduckgo",
                "fallback_from": "searxng",
                "fallback_reason": "URLError: down",
                "results": [
                    {
                        "title": "Alpha Doc",
                        "url": "https://docs.example.com/alpha/?utm_source=feed#intro",
                        "snippet": "Alpha snippet.",
                    },
                    {
                        "title": "Alpha Duplicate",
                        "url": "https://DOCS.EXAMPLE.COM/alpha",
                        "snippet": "Duplicate.",
                    },
                ],
            }
        return {
            "provider": "bing_rss",
            "fallback_from": "duckduckgo",
            "fallback_reason": "HTTPError: 403",
            "results": [
                {
                    "title": "Beta Doc",
                    "url": "https://docs.example.com/beta",
                    "snippet": "Beta snippet.",
                },
            ],
        }

    def fake_fetch(url: str) -> str:
        if "alpha" in url:
            return "Full fetched excerpt for alpha."
        raise RuntimeError("timeout")

    engine = DeepResearchEngine(
        search_fn=fake_search,
        fetch_fn=fake_fetch,
        reports_dir=tmp_path / "reports",
    )
    rep = engine.run("Modular AI agents", max_queries=2, max_sources=4, fetch_pages=True, save=True)

    assert len(rep.sources) == 2
    assert rep.sources[0].fetched is True
    assert rep.sources[1].fetched is False
    assert rep.backend_telemetry["providers_used"] == ["duckduckgo", "bing_rss"]
    assert rep.backend_telemetry["fallback_count"] == 2
    assert rep.backend_telemetry["fetched_sources"] == 1
    assert rep.citations["cited_indices"] == [1, 2]
    assert rep.citations["invalid_citations"] == []
    assert rep.citations["source_coverage"] == 1.0

    saved_meta = json.loads((Path(rep.saved_dir) / "report.json").read_text(encoding="utf-8"))
    assert saved_meta["backend_telemetry"]["fallback_count"] == 2
    assert saved_meta["citations"]["cited_indices"] == [1, 2]


def test_run_research_battery_records_success_rate_fallbacks_and_citations(tmp_path: Path) -> None:
    def fake_search(query: str, limit: int) -> dict[str, Any]:
        if "broken-topic" in query:
            raise RuntimeError("network unreachable")
        if "fallback-topic" in query:
            return {
                "provider": "bing_rss",
                "fallback_from": "duckduckgo",
                "fallback_reason": "HTTPError: 403",
                "results": [
                    {
                        "title": "Fallback Source",
                        "url": "https://example.org/fallback",
                        "snippet": "Recovered via bing_rss.",
                    }
                ],
            }
        return {
            "provider": "ddgs",
            "results": [
                {
                    "title": "Primary Source",
                    "url": "https://example.org/primary",
                    "snippet": "Served by ddgs.",
                }
            ],
        }

    engine = DeepResearchEngine(
        search_fn=fake_search,
        fetch_fn=lambda url: f"Fetched content from {url}",
    )
    out_json = tmp_path / "battery.json"
    battery = run_research_battery(
        engine,
        ["primary-topic", "fallback-topic", "broken-topic"],
        max_queries=1,
        max_sources=2,
        fetch_pages=True,
        save=False,
        output_path=out_json,
    )

    assert battery.total_tasks == 3
    assert battery.succeeded_tasks == 2
    assert battery.success_rate == round(2 / 3, 3)
    assert set(battery.providers_used) == {"ddgs", "bing_rss"}
    assert battery.fallback_count == 1
    assert battery.backend_fallbacks[0]["from"] == "duckduckgo"
    assert battery.backend_fallbacks[0]["to"] == "bing_rss"
    assert battery.total_sources == 2
    assert battery.fetched_sources == 2
    assert battery.fetch_rate == 1.0
    assert battery.valid_citation_tasks == 2
    assert battery.invalid_citations == 0
    assert out_json.is_file()
    persisted = json.loads(out_json.read_text(encoding="utf-8"))
    assert persisted["success_rate"] == round(2 / 3, 3)
    assert persisted["fallback_count"] == 1
