"""Autonomous multi-step Deep Research engine & visual report builder.

Clean-room Apache-2.0 implementation (informed by Tongyi DeepResearch Apache-2.0
multi-round search/read/synthesize loops) using pure Python stdlib:
1. Decomposes a topic into focused sub-queries (via ModelPort or deterministic fallback).
2. Runs bounded web searches through an injected ``search_fn``.
3. Reads top source pages through an SSRF-hardened ``safe_fetch_text`` (blocks
   private/loopback/link-local/reserved IPs and redirects).
4. Synthesizes a cited Markdown + standalone Visual HTML report with TOC and
   a ready-to-use ``spinoff_prompt`` for grounded follow-up conversation.
"""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import re
import socket
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CITATION_RE = re.compile(r"\[(\d+)\]")
_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref_src",
})


def _canonicalize_url(url: str) -> str:
    """Normalize a URL for deduplication across sub-queries."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return raw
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


_CODE_BLOCK_RE = re.compile(r"`{3}.*?`{3}|~~~.*?~~~", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


def _citation_matches(markdown: str) -> list[int]:
    """Return [n] citations, ignoring code, index expressions, and markdown links."""
    text = _CODE_BLOCK_RE.sub(" ", str(markdown or ""))
    text = _INLINE_CODE_RE.sub(" ", text)
    out: list[int] = []
    for m in _CITATION_RE.finditer(text):
        prev = text[m.start() - 1] if m.start() > 0 else ""
        if prev and (prev.isalnum() or prev in "_])"):
            continue
        nxt = text[m.end()] if m.end() < len(text) else ""
        if nxt == "(":
            continue
        out.append(int(m.group(1)))
    return out


def extract_citations(markdown: str, source_count: int) -> dict[str, Any]:
    """Extract and validate inline [N] citations against available source indices."""
    matches = _citation_matches(markdown)
    valid: list[int] = sorted({n for n in matches if 1 <= n <= source_count})
    invalid: list[int] = sorted({n for n in matches if n < 1 or n > source_count})
    coverage = round(len(valid) / source_count, 3) if source_count > 0 else 0.0
    return {
        "cited_indices": valid,
        "invalid_citations": invalid,
        "citation_count": len(matches),
        "source_coverage": coverage,
    }



class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def _is_public_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith((".local", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return False
    return True


def safe_fetch_text(url: str, *, timeout_s: float = 10.0, max_chars: int = 4000) -> str:
    """Fetch a public HTTP/HTTPS page with SSRF protection and clean HTML stripping."""
    if not _is_public_url(url):
        raise ValueError(f"blocked non-public URL: {url}")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "JaegerAI-DeepResearch/1.0",
            "Accept": "text/html, text/plain, application/xhtml+xml;q=0.9",
        },
        method="GET",
    )
    with opener.open(req, timeout=max(2.0, min(float(timeout_s), 20.0))) as resp:
        raw = resp.read(120_000).decode("utf-8", errors="replace")
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw)
    cleaned = html.unescape(_TAG_RE.sub(" ", cleaned))
    normalized = " ".join(cleaned.split()).strip()
    return normalized[: max(200, min(int(max_chars), 12_000))]


@dataclass(frozen=True)
class ResearchSource:
    index: int
    title: str
    url: str
    snippet: str
    excerpt: str = ""
    fetched: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResearchReport:
    report_id: str
    topic: str
    sub_queries: list[str]
    sources: list[ResearchSource]
    markdown: str
    html_report: str
    spinoff_prompt: str
    created_at: float = field(default_factory=time.time)
    elapsed_ms: int = 0
    saved_dir: str = ""
    backend_telemetry: dict[str, Any] = field(default_factory=dict)
    citations: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, include_html: bool = False) -> dict[str, Any]:
        d = {
            "ok": True,
            "report_id": self.report_id,
            "topic": self.topic,
            "sub_queries": list(self.sub_queries),
            "source_count": len(self.sources),
            "sources": [s.to_dict() for s in self.sources],
            "markdown": self.markdown,
            "spinoff_prompt": self.spinoff_prompt,
            "created_at": self.created_at,
            "elapsed_ms": self.elapsed_ms,
            "saved_dir": self.saved_dir,
            "backend_telemetry": dict(self.backend_telemetry),
            "citations": dict(self.citations),
        }
        if include_html:
            d["html_report"] = self.html_report
        return d


def _render_visual_html(
    *,
    topic: str,
    sub_queries: list[str],
    markdown_body: str,
    sources: list[ResearchSource],
) -> str:
    esc_topic = html.escape(topic)
    toc_items: list[str] = []
    body_html_lines: list[str] = []
    sec_idx = 0
    for raw_line in markdown_body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("## "):
            sec_idx += 1
            heading = line[3:].strip()
            anchor = f"sec-{sec_idx}"
            toc_items.append(f'<li><a href="#{anchor}">{html.escape(heading)}</a></li>')
            body_html_lines.append(f'<h2 id="{anchor}">{html.escape(heading)}</h2>')
        elif line.startswith("### "):
            body_html_lines.append(f"<h3>{html.escape(line[4:].strip())}</h3>")
        elif line.startswith("- ") or line.startswith("* "):
            body_html_lines.append(f"<li>{html.escape(line[2:].strip())}</li>")
        elif line.startswith("# "):
            continue
        else:
            body_html_lines.append(f"<p>{html.escape(line)}</p>")

    source_cards = "\n".join(
        f'<div class="src"><strong>[{s.index}]</strong> '
        f'<a href="{html.escape(s.url)}" target="_blank" rel="noopener noreferrer">{html.escape(s.title or s.url)}</a>'
        f'<p>{html.escape((s.excerpt or s.snippet)[:280])}</p></div>'
        for s in sources
    )
    query_chips = " ".join(f'<span class="chip">{html.escape(q)}</span>' for q in sub_queries)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{esc_topic} — JaegerAI Deep Research</title>
  <style>
    :root {{ color-scheme: dark light; --bg:#0d1117; --fg:#e6edf3; --card:#161b22; --accent:#58a6ff; --muted:#8b949e; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Inter", sans-serif; background:var(--bg); color:var(--fg); max-width:860px; margin:2rem auto; padding:0 1.25rem; line-height:1.6; }}
    h1 {{ font-size:1.9rem; margin-bottom:0.4rem; }}
    h2 {{ border-bottom:1px solid #30363d; padding-bottom:0.3rem; margin-top:1.8rem; }}
    a {{ color:var(--accent); text-decoration:none; }}
    .chips {{ display:flex; flex-wrap:wrap; gap:0.4rem; margin:0.75rem 0 1.25rem; }}
    .chip {{ background:var(--card); border:1px solid #30363d; border-radius:999px; padding:0.2rem 0.65rem; font-size:0.8rem; color:var(--muted); }}
    .toc {{ background:var(--card); border:1px solid #30363d; border-radius:10px; padding:0.9rem 1.2rem; margin:1.2rem 0; }}
    .src {{ background:var(--card); border:1px solid #30363d; border-radius:8px; padding:0.75rem 1rem; margin:0.6rem 0; }}
    .src p {{ margin:0.35rem 0 0; font-size:0.9rem; color:var(--muted); }}
  </style>
</head>
<body>
  <h1>{esc_topic}</h1>
  <div class="chips">{query_chips}</div>
  <nav class="toc"><strong>Contents</strong><ul>{"".join(toc_items) or "<li><a href='#sources'>Sources</a></li>"}</ul></nav>
  <main>{"".join(body_html_lines)}</main>
  <section id="sources"><h2>Sources ({len(sources)})</h2>{source_cards}</section>
</body>
</html>"""


class DeepResearchEngine:
    """Orchestrates multi-query search, safe source extraction, synthesis, and report storage."""

    def __init__(
        self,
        *,
        search_fn: Callable[[str, int], dict[str, Any]],
        fetch_fn: Callable[[str], str] | None = None,
        model: Any | None = None,
        reports_dir: Path | None = None,
    ) -> None:
        self._search_fn = search_fn
        self._fetch_fn = fetch_fn or safe_fetch_text
        self._model = model
        self._reports_dir = Path(reports_dir).expanduser().resolve() if reports_dir is not None else None

    def _plan_queries(self, topic: str, max_queries: int) -> list[str]:
        cap = max(1, min(int(max_queries or 3), 5))
        if self._model is not None:
            try:
                res = self._model.complete([
                    {
                        "role": "user",
                        "content": (
                            f"Generate {cap} concise, distinct web search queries (one per line, no numbering) "
                            f"to thoroughly research: {topic}"
                        ),
                    }
                ])
                lines = [
                    re.sub(r"^[\d\-\*\.\)\s]+", "", ln).strip()
                    for ln in str(res.get("content") or "").splitlines()
                    if ln.strip()
                ]
                uniq: list[str] = []
                for q in lines:
                    if q and q.lower() not in {u.lower() for u in uniq}:
                        uniq.append(q[:180])
                if uniq:
                    return uniq[:cap]
            except (RuntimeError, ValueError, TypeError, KeyError, OSError) as exc:
                logger.warning("Research query planner failed; using fallback: %s", exc)
        base = topic.strip()
        defaults = [base, f"{base} architecture comparison", f"{base} benchmarks limitations"]
        return defaults[:cap]

    def _synthesize_markdown(
        self,
        topic: str,
        sub_queries: list[str],
        sources: list[ResearchSource],
    ) -> str:
        if self._model is not None and sources:
            evidence = "\n\n".join(
                f"[{s.index}] {s.title} ({s.url})\n{(s.excerpt or s.snippet)[:1500]}"
                for s in sources
            )
            prompt = (
                f"Write a structured, deeply factual research report in Markdown on: {topic}\n\n"
                "Use ## section headings (Executive Summary, Key Findings, Tradeoffs & Risks, Recommended Next Steps). "
                "Cite claims inline with [1], [2], etc. using ONLY the provided sources:\n\n"
                f"{evidence}"
            )
            try:
                res = self._model.complete([{"role": "user", "content": prompt}])
                body = str(res.get("content") or "").strip()
                if body:
                    return body
            except (RuntimeError, ValueError, TypeError, KeyError, OSError) as exc:
                logger.warning("Research synthesis failed; using offline fallback: %s", exc)

        # Deterministic offline/fallback structured report
        lines = [
            f"# {topic}",
            "",
            "## Executive Summary",
            f"Compiled {len(sources)} source(s) across {len(sub_queries)} research queries for **{topic}**.",
            "",
            "## Key Findings",
        ]
        if not sources:
            lines.append("- No external search results were returned for this query.")
        for s in sources:
            text = (s.excerpt or s.snippet or "No excerpt available.").strip()[:360]
            lines.append(f"- **[{s.index}] {s.title or s.url}**: {text}")
        lines.extend([
            "",
            "## Sources",
            *[f"- [{s.index}] [{s.title or s.url}]({s.url})" for s in sources],
        ])
        return "\n".join(lines).strip()

    def run(
        self,
        topic: str,
        *,
        max_queries: int = 3,
        results_per_query: int = 4,
        max_sources: int = 6,
        fetch_pages: bool = True,
        save: bool = True,
    ) -> ResearchReport:
        clean_topic = (topic or "").strip()
        if not clean_topic or len(clean_topic) > 300:
            raise ValueError("topic must be 1-300 characters")
        t0 = time.monotonic()
        queries = self._plan_queries(clean_topic, max_queries)

        seen_urls: set[str] = set()
        raw_hits: list[dict[str, str]] = []
        per_q = max(1, min(int(results_per_query or 4), 8))
        cap_sources = max(1, min(int(max_sources or 6), 12))
        providers_used: list[str] = []
        fallbacks: list[dict[str, str]] = []
        query_errors: list[dict[str, str]] = []
        queries_succeeded = 0

        for q in queries:
            try:
                res = self._search_fn(q, per_q)
            except Exception as exc:  # noqa: BLE001
                query_errors.append({"query": q, "error": f"{type(exc).__name__}: {exc}"[:200]})
                continue
            if not isinstance(res, dict):
                query_errors.append({"query": q, "error": "invalid search response type"})
                continue
            queries_succeeded += 1
            prov = str(res.get("provider") or "").strip()
            if prov and prov not in providers_used:
                providers_used.append(prov)
            if res.get("fallback_from"):
                fallbacks.append({
                    "query": q,
                    "from": str(res.get("fallback_from") or ""),
                    "to": prov,
                    "reason": str(res.get("fallback_reason") or "")[:200],
                })
            elif isinstance(res.get("fallbacks"), list):
                for fb in res["fallbacks"]:
                    if isinstance(fb, dict):
                        fallbacks.append({
                            "query": q,
                            "from": str(fb.get("from") or ""),
                            "to": str(fb.get("to") or prov),
                            "reason": str(fb.get("reason") or "")[:200],
                        })
            for item in (res.get("results") or []):
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                norm_url = _canonicalize_url(url)
                if not url or not norm_url or norm_url in seen_urls:
                    continue
                seen_urls.add(norm_url)
                raw_hits.append({
                    "title": str(item.get("title") or url)[:200],
                    "url": url[:500],
                    "snippet": str(item.get("snippet") or "")[:500],
                })
                if len(raw_hits) >= cap_sources:
                    break
            if len(raw_hits) >= cap_sources:
                break

        sources: list[ResearchSource] = []
        for idx, hit in enumerate(raw_hits, start=1):
            excerpt = ""
            fetched = False
            if fetch_pages:
                try:
                    excerpt = self._fetch_fn(hit["url"])
                    fetched = bool(excerpt)
                except (RuntimeError, ValueError, TypeError, OSError) as exc:
                    logger.debug("Research page fetch failed for %s: %s", hit.get("url"), exc)
                    excerpt = ""
                    fetched = False
            sources.append(
                ResearchSource(
                    index=idx,
                    title=hit["title"],
                    url=hit["url"],
                    snippet=hit["snippet"],
                    excerpt=excerpt,
                    fetched=fetched,
                )
            )

        md = self._synthesize_markdown(clean_topic, queries, sources)
        citations = extract_citations(md, len(sources))
        backend_telemetry: dict[str, Any] = {
            "providers_used": providers_used,
            "fallbacks": fallbacks,
            "fallback_count": len(fallbacks),
            "query_errors": query_errors,
            "queries_succeeded": queries_succeeded,
            "queries_total": len(queries),
            "fetched_sources": sum(1 for src in sources if src.fetched),
        }
        visual_html = _render_visual_html(
            topic=clean_topic,
            sub_queries=queries,
            markdown_body=md,
            sources=sources,
        )
        report_id = f"res_{uuid.uuid4().hex[:10]}"
        spinoff = (
            f"Let's discuss the Deep Research report on '{clean_topic}' ({report_id}). "
            f"Key sources: {', '.join(f'[{s.index}] {s.title}' for s in sources[:5])}."
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)

        saved_dir = ""
        if save and self._reports_dir is not None:
            slug = _SLUG_RE.sub("-", clean_topic.lower()).strip("-")[:48] or "research"
            out_dir = self._reports_dir / f"{slug}-{report_id}"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "report.md").write_text(md, encoding="utf-8")
            (out_dir / "report.html").write_text(visual_html, encoding="utf-8")
            meta = {
                "report_id": report_id,
                "topic": clean_topic,
                "sub_queries": queries,
                "source_count": len(sources),
                "sources": [s.to_dict() for s in sources],
                "spinoff_prompt": spinoff,
                "created_at": time.time(),
                "elapsed_ms": elapsed_ms,
                "html_path": str(out_dir / "report.html"),
                "markdown_path": str(out_dir / "report.md"),
                "backend_telemetry": backend_telemetry,
                "citations": citations,
            }
            (out_dir / "report.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            saved_dir = str(out_dir)

        return ResearchReport(
            report_id=report_id,
            topic=clean_topic,
            sub_queries=queries,
            sources=sources,
            markdown=md,
            html_report=visual_html,
            spinoff_prompt=spinoff,
            elapsed_ms=elapsed_ms,
            saved_dir=saved_dir,
            backend_telemetry=backend_telemetry,
            citations=citations,
        )


def list_research_reports(reports_dir: Path, *, limit: int = 25) -> list[dict[str, Any]]:
    """List saved Deep Research report metadata newest-first."""
    root = Path(reports_dir).expanduser().resolve()
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for meta_file in root.glob("*/report.json"):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                rows.append(data)
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Skipping unreadable research metadata %s: %s", meta_file, exc)
            continue
    rows.sort(key=lambda r: float(r.get("created_at") or 0.0), reverse=True)
    return rows[: max(1, min(int(limit or 25), 100))]




@dataclass(frozen=True)
class ResearchBatteryTaskResult:
    topic: str
    ok: bool
    source_count: int
    fetched_count: int
    providers_used: tuple[str, ...]
    fallbacks: tuple[dict[str, str], ...]
    cited_indices: tuple[int, ...]
    invalid_citations: tuple[int, ...]
    source_coverage: float
    elapsed_ms: int
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "ok": self.ok,
            "source_count": self.source_count,
            "fetched_count": self.fetched_count,
            "providers_used": list(self.providers_used),
            "fallbacks": [dict(fb) for fb in self.fallbacks],
            "cited_indices": list(self.cited_indices),
            "invalid_citations": list(self.invalid_citations),
            "source_coverage": self.source_coverage,
            "elapsed_ms": self.elapsed_ms,
            "error": self.error,
        }


@dataclass(frozen=True)
class ResearchBatteryReport:
    total_tasks: int
    succeeded_tasks: int
    success_rate: float
    providers_used: tuple[str, ...]
    fallback_count: int
    backend_fallbacks: tuple[dict[str, str], ...]
    total_sources: int
    fetched_sources: int
    fetch_rate: float
    total_citations: int
    valid_citation_tasks: int
    invalid_citations: int
    avg_source_coverage: float
    elapsed_ms: int
    results: tuple[ResearchBatteryTaskResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_tasks": self.total_tasks,
            "succeeded_tasks": self.succeeded_tasks,
            "success_rate": self.success_rate,
            "providers_used": list(self.providers_used),
            "fallback_count": self.fallback_count,
            "backend_fallbacks": [dict(fb) for fb in self.backend_fallbacks],
            "total_sources": self.total_sources,
            "fetched_sources": self.fetched_sources,
            "fetch_rate": self.fetch_rate,
            "total_citations": self.total_citations,
            "valid_citation_tasks": self.valid_citation_tasks,
            "invalid_citations": self.invalid_citations,
            "avg_source_coverage": self.avg_source_coverage,
            "elapsed_ms": self.elapsed_ms,
            "results": [r.to_dict() for r in self.results],
        }


def run_research_battery(
    engine: DeepResearchEngine,
    topics: list[str],
    *,
    max_queries: int = 2,
    results_per_query: int = 3,
    max_sources: int = 4,
    fetch_pages: bool = True,
    save: bool = False,
    output_path: Path | None = None,
) -> ResearchBatteryReport:
    """Run a battery of research tasks and record success rate, backend fallbacks, and citations."""
    t0 = time.monotonic()
    task_results: list[ResearchBatteryTaskResult] = []
    all_providers: list[str] = []
    all_fallbacks: list[dict[str, str]] = []
    total_sources = 0
    fetched_sources = 0
    total_citations = 0
    valid_citation_tasks = 0
    invalid_citations = 0
    coverages: list[float] = []

    for topic in topics:
        t_task = time.monotonic()
        try:
            rep = engine.run(
                topic,
                max_queries=max_queries,
                results_per_query=results_per_query,
                max_sources=max_sources,
                fetch_pages=fetch_pages,
                save=save,
            )
            telem = rep.backend_telemetry or {}
            cites = rep.citations or extract_citations(rep.markdown, len(rep.sources))
            provs = tuple(str(p) for p in (telem.get("providers_used") or []) if p)
            fbs = tuple(
                {"topic": topic, **fb}
                for fb in (telem.get("fallbacks") or [])
                if isinstance(fb, dict)
            )
            for p in provs:
                if p not in all_providers:
                    all_providers.append(p)
            all_fallbacks.extend(fbs)

            src_n = len(rep.sources)
            fetched_n = sum(1 for src in rep.sources if src.fetched)
            cited = tuple(int(i) for i in (cites.get("cited_indices") or []))
            invalid = tuple(int(i) for i in (cites.get("invalid_citations") or []))
            cov = float(cites.get("source_coverage") or 0.0)
            ok = src_n > 0 and len(cited) > 0 and len(invalid) == 0

            total_sources += src_n
            fetched_sources += fetched_n
            total_citations += int(cites.get("citation_count") or len(cited))
            invalid_citations += len(invalid)
            if len(cited) > 0 and len(invalid) == 0:
                valid_citation_tasks += 1
            coverages.append(cov)

            task_results.append(
                ResearchBatteryTaskResult(
                    topic=topic,
                    ok=ok,
                    source_count=src_n,
                    fetched_count=fetched_n,
                    providers_used=provs,
                    fallbacks=fbs,
                    cited_indices=cited,
                    invalid_citations=invalid,
                    source_coverage=cov,
                    elapsed_ms=rep.elapsed_ms,
                )
            )
        except Exception as exc:
            logger.debug("Research battery task failed for %s", topic, exc_info=True)
            task_results.append(
                ResearchBatteryTaskResult(
                    topic=topic,
                    ok=False,
                    source_count=0,
                    fetched_count=0,
                    providers_used=(),
                    fallbacks=(),
                    cited_indices=(),
                    invalid_citations=(),
                    source_coverage=0.0,
                    elapsed_ms=int((time.monotonic() - t_task) * 1000),
                    error=f"{type(exc).__name__}: {exc}"[:200],
                )
            )

    total = len(task_results)
    succeeded = sum(1 for r in task_results if r.ok)
    report = ResearchBatteryReport(
        total_tasks=total,
        succeeded_tasks=succeeded,
        success_rate=round(succeeded / total, 3) if total else 0.0,
        providers_used=tuple(all_providers),
        fallback_count=len(all_fallbacks),
        backend_fallbacks=tuple(all_fallbacks),
        total_sources=total_sources,
        fetched_sources=fetched_sources,
        fetch_rate=round(fetched_sources / total_sources, 3) if total_sources else 0.0,
        total_citations=total_citations,
        valid_citation_tasks=valid_citation_tasks,
        invalid_citations=invalid_citations,
        avg_source_coverage=round(sum(coverages) / len(coverages), 3) if coverages else 0.0,
        elapsed_ms=int((time.monotonic() - t0) * 1000),
        results=tuple(task_results),
    )
    if output_path is not None:
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return report


__all__ = [
    "DeepResearchEngine",
    "ResearchBatteryReport",
    "ResearchBatteryTaskResult",
    "ResearchReport",
    "ResearchSource",
    "extract_citations",
    "list_research_reports",
    "run_research_battery",
    "safe_fetch_text",
]
