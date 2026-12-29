"""Multi-backend web search tool for jaeger-tools (stdlib-only, zero API key required by default).

Default (`provider="auto"`) resolution order — free/local backends only:
1. Self-hosted SearXNG (`SEARXNG_URL`) — private local/LAN metasearch, when configured
2. `ddgs`/`duckduckgo_search` package, when installed (zero-config, no key)
3. DuckDuckGo HTML (`https://html.duckduckgo.com/html/`)
4. Bing RSS (`https://www.bing.com/search?format=rss`)

Paid/hosted API providers are opt-in and are NEVER selected by `auto`, even when their
key is present in the environment (a leftover `BRAVE_API_KEY`/`TAVILY_API_KEY` must not
hijack the default route). Select them explicitly with `provider="brave"` or
`provider="tavily"`.
When such a provider is named but its key is unset, or the paid
call fails, the search falls back to the free/local chain instead of raising, and the
result carries ``fallback_from`` / ``fallback_reason`` so the caller can see it.

All network calls use bounded timeouts, refuse ambient secret leaks, and never retry
deterministic 401/403/429 responses.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["_parse_bing_rss", "_parse_ddg_html", "web_search"]

_DDG_LINK_RE = re.compile(
    r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_DDG_SNIP_RE = re.compile(
    r'<(?:a|div)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(?P<snip>.*?)</(?:a|div)>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(raw: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", raw or "")).split())


def _unwrap_ddg_href(href: str) -> str:
    raw = html.unescape(href or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlsplit(raw)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return target
    return raw



_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref_src",
})


def _normalize_result_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    kept_q = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        path,
        urllib.parse.urlencode(kept_q),
        "",
    ))


def _clean_results(rows: list[dict[str, str]], limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()[:500]
        norm = _normalize_result_url(url)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append({
            "title": str(row.get("title") or "")[:200],
            "url": url,
            "snippet": str(row.get("snippet") or "")[:400],
        })
        if len(out) >= limit:
            break
    return out


def _search_tavily(query: str, limit: int, api_key: str, timeout_s: float) -> dict[str, Any]:
    payload = json.dumps({
        "api_key": api_key,
        "query": query,
        "max_results": limit,
        "include_answer": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read(250_000).decode("utf-8", errors="replace"))
    results = [
        {
            "title": str(r.get("title") or "")[:200],
            "url": str(r.get("url") or "")[:500],
            "snippet": str(r.get("content") or "")[:400],
        }
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict)
    ]
    return {"provider": "tavily", "query": query, "results": results}


def _search_brave(query: str, limit: int, api_key: str, timeout_s: float) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"q": query, "count": limit})
    req = urllib.request.Request(
        f"https://api.search.brave.com/res/v1/web/search?{qs}",
        headers={"Accept": "application/json", "X-Subscription-Token": api_key},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read(250_000).decode("utf-8", errors="replace"))
    web_rows = ((data.get("web") or {}).get("results") or [])[:limit]
    results = [
        {
            "title": str(r.get("title") or "")[:200],
            "url": str(r.get("url") or "")[:500],
            "snippet": str(r.get("description") or "")[:400],
        }
        for r in web_rows
        if isinstance(r, dict)
    ]
    return {"provider": "brave", "query": query, "results": results}


def _search_searxng(query: str, limit: int, base_url: str, timeout_s: float) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"q": query, "format": "json"})
    url = f"{base_url.rstrip('/')}/search?{qs}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "JaegerAI/1.0"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read(250_000).decode("utf-8", errors="replace"))
    results = [
        {
            "title": str(r.get("title") or "")[:200],
            "url": str(r.get("url") or "")[:500],
            "snippet": str(r.get("content") or "")[:400],
        }
        for r in (data.get("results") or [])[:limit]
        if isinstance(r, dict)
    ]
    return {"provider": "searxng", "query": query, "results": results}


def _parse_ddg_html(body: str, limit: int) -> list[dict[str, str]]:
    links = list(_DDG_LINK_RE.finditer(body))
    snips = list(_DDG_SNIP_RE.finditer(body))
    results: list[dict[str, str]] = []
    for idx, m in enumerate(links[:limit]):
        url = _unwrap_ddg_href(m.group("href"))
        title = _clean_html(m.group("title"))[:200]
        snippet = _clean_html(snips[idx].group("snip"))[:400] if idx < len(snips) else ""
        if url and title:
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


def _parse_bing_rss(body: str, limit: int) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        logger.debug("_parse_bing_rss: suppressed %s: %s", type(exc).__name__, exc)
        return []
    results: list[dict[str, str]] = []
    for item in root.findall("./channel/item")[:limit]:
        title = _clean_html(item.findtext("title") or "")[:200]
        url = (item.findtext("link") or "").strip()[:500]
        snippet = _clean_html(item.findtext("description") or "")[:400]
        if url and title:
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


def _search_bing_rss(query: str, limit: int, timeout_s: float) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"format": "rss", "q": query})
    req = urllib.request.Request(
        f"https://www.bing.com/search?{qs}",
        headers={
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(300_000).decode("utf-8", errors="replace")
    return {"provider": "bing_rss", "query": query, "results": _parse_bing_rss(raw, limit)}


def _search_duckduckgo(query: str, limit: int, timeout_s: float) -> dict[str, Any]:
    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        "https://html.duckduckgo.com/html/",
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) JaegerAI/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read(300_000).decode("utf-8", errors="replace")
    return {"provider": "duckduckgo", "query": query, "results": _parse_ddg_html(raw, limit)}


def _search_ddgs(query: str, limit: int, timeout_s: float) -> dict[str, Any] | None:
    """Optional high-relevance zero-config backend using ddgs/duckduckgo_search (Hermes pattern)."""
    ddgs_cls = None
    try:
        from ddgs import DDGS as ddgs_cls  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        logger.debug("_search_ddgs: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        try:
            from duckduckgo_search import DDGS as ddgs_cls  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            logger.debug("_search_ddgs: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
            return None
    if ddgs_cls is None:
        return None
    try:
        rows = list(ddgs_cls(timeout=int(max(3, min(timeout_s, 20)))).text(query, max_results=limit) or [])
    except Exception as exc:  # noqa: BLE001
        logger.debug("_search_ddgs: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
        return None
    results = [
        {
            "title": str(r.get("title") or "")[:200],
            "url": str(r.get("href") or r.get("url") or "")[:500],
            "snippet": str(r.get("body") or r.get("snippet") or "")[:400],
        }
        for r in rows[:limit]
        if isinstance(r, dict) and (r.get("href") or r.get("url"))
    ]
    return {"provider": "ddgs", "query": query, "results": results} if results else None


def web_search(
    query: str,
    *,
    limit: int = 5,
    provider: str = "auto",
    timeout_s: float = 12.0,
    include_telemetry: bool = False,
) -> dict[str, Any]:
    """Run a bounded web search: free backends by default, a paid provider only when named."""
    cleaned = (query or "").strip()
    if not cleaned or len(cleaned) > 400:
        raise ValueError("query must be 1-400 characters")
    cap = max(1, min(int(limit or 5), 10))
    timeout = max(2.0, min(float(timeout_s or 12.0), 30.0))
    pref = (provider or "auto").strip().lower()

    tavily_key = (os.environ.get("TAVILY_API_KEY") or "").strip()
    brave_key = (os.environ.get("BRAVE_API_KEY") or "").strip()
    searx_url = (os.environ.get("SEARXNG_URL") or "").strip()

    attempts: list[dict[str, Any]] = []

    def _record_attempt(
        name: str,
        status: str,
        *,
        count: int = 0,
        reason: str = "",
        elapsed_ms: int = 0,
    ) -> None:
        entry: dict[str, Any] = {
            "provider": name,
            "status": status,
            "count": count,
            "elapsed_ms": elapsed_ms,
        }
        if reason:
            entry["reason"] = reason[:200]
        attempts.append(entry)

    def _finalize(
        res: dict[str, Any],
        *,
        paid_fallback: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        out = dict(res)
        out["results"] = _clean_results(list(out.get("results") or []), cap)
        if paid_fallback is not None:
            out["fallback_from"], out["fallback_reason"] = paid_fallback
        elif out["results"]:
            # If an earlier backend errored before the winning backend, record the fallback.
            winner = str(out.get("provider") or "")
            failed_earlier = [
                a for a in attempts
                if a["provider"] != winner and a["status"] == "error"
            ]
            if failed_earlier and "fallback_from" not in out:
                first_fail = failed_earlier[0]
                out["fallback_from"] = first_fail["provider"]
                out["fallback_reason"] = first_fail.get("reason") or f"{first_fail['provider']} failed"
        if include_telemetry:
            out["attempts"] = list(attempts)
            out["fallbacks"] = [
                {
                    "from": a["provider"],
                    "to": str(out.get("provider") or ""),
                    "status": a["status"],
                    "reason": a.get("reason", ""),
                }
                for a in attempts
                if a["provider"] != str(out.get("provider") or "")
                and a["status"] in ("error", "empty")
            ]
        return out

    try:
        # Paid providers are explicit opt-in only (parity C3): auto never reads a key.
        paid_fallback: tuple[str, str] | None = None
        if pref in ("tavily", "brave"):
            key_name, key, paid_fn = (
                ("TAVILY_API_KEY", tavily_key, _search_tavily)
                if pref == "tavily"
                else ("BRAVE_API_KEY", brave_key, _search_brave)
            )
            if not key:
                reason = f"{key_name} is not configured"
                paid_fallback = (pref, reason)
                _record_attempt(pref, "unavailable", reason=reason)
            else:
                t0 = time.monotonic()
                try:
                    paid_res = paid_fn(cleaned, cap, key, timeout)
                    _record_attempt(
                        pref,
                        "ok" if paid_res.get("results") else "empty",
                        count=len(paid_res.get("results") or []),
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    )
                    return _finalize(paid_res)
                except Exception as exc:  # noqa: BLE001 - degrade to the free chain  # health: allow JH003 -- boundary handler returns structured error without crashing caller
                    reason = f"{pref} request failed ({type(exc).__name__})"
                    paid_fallback = (pref, reason)
                    _record_attempt(
                        pref,
                        "error",
                        reason=reason,
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    )
        if pref == "searxng":
            if not searx_url:
                raise ValueError("SEARXNG_URL is not configured")
            t0 = time.monotonic()
            sx_res = _search_searxng(cleaned, cap, searx_url, timeout)
            _record_attempt("searxng", "ok" if sx_res.get("results") else "empty", count=len(sx_res.get("results") or []), elapsed_ms=int((time.monotonic() - t0) * 1000))
            return _finalize(sx_res)
        if pref == "ddgs":
            t0 = time.monotonic()
            res = _search_ddgs(cleaned, cap, timeout)
            if res is not None:
                _record_attempt("ddgs", "ok", count=len(res.get("results") or []), elapsed_ms=int((time.monotonic() - t0) * 1000))
                return _finalize(res)
            _record_attempt("ddgs", "unavailable", reason="ddgs unavailable or returned no results", elapsed_ms=int((time.monotonic() - t0) * 1000))
            t1 = time.monotonic()
            ddg_res = _search_duckduckgo(cleaned, cap, timeout)
            _record_attempt("duckduckgo", "ok" if ddg_res.get("results") else "empty", count=len(ddg_res.get("results") or []), elapsed_ms=int((time.monotonic() - t1) * 1000))
            return _finalize(ddg_res)
        if pref == "duckduckgo":
            t0 = time.monotonic()
            ddg_res = _search_duckduckgo(cleaned, cap, timeout)
            _record_attempt("duckduckgo", "ok" if ddg_res.get("results") else "empty", count=len(ddg_res.get("results") or []), elapsed_ms=int((time.monotonic() - t0) * 1000))
            return _finalize(ddg_res)
        if pref in ("bing", "bing_rss"):
            t0 = time.monotonic()
            bing_res = _search_bing_rss(cleaned, cap, timeout)
            _record_attempt("bing_rss", "ok" if bing_res.get("results") else "empty", count=len(bing_res.get("results") or []), elapsed_ms=int((time.monotonic() - t0) * 1000))
            return _finalize(bing_res)

        # Free-first auto: SearXNG (self-hosted, when configured), then ddgs,
        # then DuckDuckGo HTML (higher relevance for acronyms/technical terms), then Bing RSS.
        def _auto_search(q: str) -> dict[str, Any]:
            if searx_url:
                t0 = time.monotonic()
                try:
                    sx_res = _search_searxng(q, cap, searx_url, timeout)
                    cnt = len(sx_res.get("results") or [])
                    _record_attempt("searxng", "ok" if cnt else "empty", count=cnt, elapsed_ms=int((time.monotonic() - t0) * 1000))
                    if cnt:
                        return sx_res
                except Exception as exc:  # noqa: BLE001
                    _record_attempt("searxng", "error", reason=f"{type(exc).__name__}: {exc}", elapsed_ms=int((time.monotonic() - t0) * 1000))
                    logger.debug("Suppressed exception", exc_info=True)
            t0 = time.monotonic()
            ddgs_res = _search_ddgs(q, cap, timeout)
            if ddgs_res is not None and ddgs_res.get("results"):
                _record_attempt("ddgs", "ok", count=len(ddgs_res.get("results") or []), elapsed_ms=int((time.monotonic() - t0) * 1000))
                return ddgs_res
            _record_attempt("ddgs", "unavailable", reason="ddgs unavailable or empty", elapsed_ms=int((time.monotonic() - t0) * 1000))
            t0 = time.monotonic()
            try:
                ddg_res = _search_duckduckgo(q, cap, timeout)
                cnt = len(ddg_res.get("results") or [])
                _record_attempt("duckduckgo", "ok" if cnt else "empty", count=cnt, elapsed_ms=int((time.monotonic() - t0) * 1000))
                if cnt:
                    return ddg_res
            except Exception as exc:  # noqa: BLE001
                _record_attempt("duckduckgo", "error", reason=f"{type(exc).__name__}: {exc}", elapsed_ms=int((time.monotonic() - t0) * 1000))
                logger.debug("Suppressed exception", exc_info=True)
            t0 = time.monotonic()
            try:
                bing_res = _search_bing_rss(q, cap, timeout)
                cnt = len(bing_res.get("results") or [])
                _record_attempt("bing_rss", "ok" if cnt else "empty", count=cnt, elapsed_ms=int((time.monotonic() - t0) * 1000))
                if cnt:
                    return bing_res
            except Exception as exc:  # noqa: BLE001
                _record_attempt("bing_rss", "error", reason=f"{type(exc).__name__}: {exc}", elapsed_ms=int((time.monotonic() - t0) * 1000))
                logger.debug("handled exception in web_search", exc_info=True)
            return {"provider": "duckduckgo", "query": q, "results": []}

        res = _auto_search(cleaned)
        # If strict quotes around an uncertain or voice-transcribed term yielded sparse results, retry unquoted once.
        if '"' in cleaned and len(res.get("results") or []) < 2:
            unquoted = " ".join(cleaned.replace('"', " ").split())
            if unquoted and unquoted != cleaned:
                broad = _auto_search(unquoted)
                if len(broad.get("results") or []) > len(res.get("results") or []):
                    res = broad
        return _finalize(res, paid_fallback=paid_fallback)
    except urllib.error.HTTPError as exc:
        hint = " Do not retry immediately." if exc.code in (401, 403, 429) else ""
        raise RuntimeError(f"Web search HTTP {exc.code}: {exc.reason}.{hint}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Web search network error: {exc}") from exc
