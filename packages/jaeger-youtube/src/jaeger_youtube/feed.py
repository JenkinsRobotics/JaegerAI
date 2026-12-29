"""Local-first Calm Personal Feed store (BYOS: YouTube RSS, Atom/RSS blogs, Substacks, Podcasts, Reddit).

Zero external infrastructure daemons, zero mandatory API keys, zero algorithmic doomscrolling.
Persists sources and chronological items in SQLite WAL under ~/.jaeger/personal_feed.sqlite3.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "FeedItem",
    "FeedSource",
    "FeedStore",
    "parse_feed_xml",
    "resolve_feed_url",
]

_USER_AGENT = "JaegerAI-CalmFeed/1.0 (+local-first)"
_CHANNEL_ID_RE = re.compile(r"(UC[A-Za-z0-9_-]{20,})")
_RSS_LINK_RE = re.compile(
    r'<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]+href=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_RSS_LINK_ALT_RE = re.compile(
    r'<link[^>]+href=["\']([^"\']+)["\'][^>]+type=["\']application/(?:rss|atom)\+xml["\']',
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


@dataclass(slots=True)
class FeedSource:
    source_id: str
    kind: str
    title: str
    url: str
    feed_url: str
    filter_shorts: bool = True
    enabled: bool = True
    last_fetched_at: float = 0.0
    last_error: str = ""
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class FeedItem:
    item_id: str
    source_id: str
    source_title: str
    kind: str
    title: str
    url: str
    author: str = ""
    thumbnail_url: str = ""
    summary: str = ""
    published_at: float = 0.0
    seen: bool = False
    saved: bool = False
    ai_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_DEFAULT_URLOPEN = urllib.request.urlopen


def _is_non_public_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip("[]"))
    except ValueError as exc:
        logger.debug("_is_non_public_ip: suppressed %s: %s", type(exc).__name__, exc)
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _validate_public_http_url(url: str) -> str:
    clean = str(url or "").strip()
    parsed = urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Only public http:// and https:// URLs are permitted.")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not supported.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "0.0.0.0", "metadata.google.internal") or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError(f"Blocked local or internal host: {host or clean}")
    if _is_non_public_ip(host):
        raise ValueError(f"Blocked non-public IP address: {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        infos = []
    for _fam, _type, _proto, _canon, sockaddr in infos:
        if sockaddr and _is_non_public_ip(str(sockaddr[0])):
            raise ValueError(f"Blocked host resolving to non-public IP: {host}")
    return clean


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        _validate_public_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_SAFE_OPENER = urllib.request.build_opener(_SafeRedirectHandler())


def _fetch_text(url: str, timeout: float = 8.0, max_bytes: int = 1_500_000) -> str:
    safe_url = _validate_public_http_url(url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": _USER_AGENT, "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml, text/html;q=0.8"})
    open_fn = _SAFE_OPENER.open if urllib.request.urlopen is _DEFAULT_URLOPEN else urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:  # noqa: S310
        final_url = resp.geturl() if hasattr(resp, "geturl") else safe_url
        if final_url:
            _validate_public_http_url(final_url)
        raw = resp.read(max_bytes)
    return raw.decode("utf-8", errors="replace")


def _parse_timestamp(raw: str | None) -> float:
    text = (raw or "").strip()
    if not text:
        return time.time()
    try:
        iso = text.replace("Z", "+00:00")
        return datetime.fromisoformat(iso).timestamp()
    except ValueError as exc:
        logger.debug("_parse_timestamp: suppressed %s: %s", type(exc).__name__, exc)
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception as exc:  # noqa: BLE001
        logger.debug("_parse_timestamp: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        return time.time()


def _clean_text(raw: str | None, limit: int = 320) -> str:
    if not raw:
        return ""
    stripped = _TAG_STRIP_RE.sub(" ", raw)
    collapsed = " ".join(stripped.split())
    if len(collapsed) > limit:
        return collapsed[: limit - 1].rstrip() + "…"
    return collapsed


def resolve_feed_url(raw_input: str, *, fetch_html: bool = True) -> dict[str, str]:
    """Resolve a YouTube @handle/channel URL, Substack, Reddit r/sub, or RSS URL into a direct XML feed URL."""
    raw = (raw_input or "").strip()
    if not raw:
        raise ValueError("Enter a YouTube @handle, channel URL, Substack, Reddit community, or RSS link.")

    # Direct YouTube channel ID or @handle shorthand
    if raw.startswith("@") and " " not in raw:
        raw = f"https://www.youtube.com/{raw}"
    elif re.fullmatch(r"UC[A-Za-z0-9_-]{20,}", raw):
        return {
            "kind": "youtube",
            "title": raw,
            "url": f"https://www.youtube.com/channel/{raw}",
            "feed_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={raw}",
        }
    elif raw.startswith("r/") and " " not in raw:
        sub = raw[2:].strip("/")
        return {
            "kind": "rss",
            "title": f"r/{sub}",
            "url": f"https://www.reddit.com/r/{sub}/",
            "feed_url": f"https://www.reddit.com/r/{sub}/.rss",
        }
    elif "://" not in raw:
        raw = "https://" + raw

    parsed = urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Enter a valid HTTP/HTTPS URL, YouTube @handle, or r/community.")
    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not supported.")
    _validate_public_http_url(raw)

    host = parsed.hostname.lower().removeprefix("www.") if parsed.hostname else ""
    path = parsed.path or ""

    # YouTube direct XML feed
    if host in ("youtube.com", "m.youtube.com") and path.startswith("/feeds/videos.xml"):
        return {"kind": "youtube", "title": "YouTube Channel", "url": raw, "feed_url": raw}

    # YouTube channel URL
    if host in ("youtube.com", "m.youtube.com"):
        m_cid = re.search(r"/channel/(UC[A-Za-z0-9_-]{20,})", path)
        if m_cid:
            cid = m_cid.group(1)
            return {
                "kind": "youtube",
                "title": cid,
                "url": f"https://www.youtube.com/channel/{cid}",
                "feed_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
            }
        # Resolve @handle or /c/ or /user/ by reading page HTML once
        if fetch_html:
            try:
                html = _fetch_text(raw, timeout=8.0, max_bytes=600_000)
                m_rss = re.search(r"https://www\.youtube\.com/feeds/videos\.xml\?channel_id=(UC[A-Za-z0-9_-]{20,})", html)
                cid = m_rss.group(1) if m_rss else ""
                if not cid:
                    m_ext = re.search(r'"externalId"\s*:\s*"(UC[A-Za-z0-9_-]{20,})"', html)
                    if m_ext:
                        cid = m_ext.group(1)
                if not cid:
                    m_any = _CHANNEL_ID_RE.search(html)
                    if m_any:
                        cid = m_any.group(1)
                title = path.strip("/") or "YouTube Channel"
                m_t = _TITLE_RE.search(html)
                if m_t:
                    title = _clean_text(m_t.group(1).replace(" - YouTube", ""), 80) or title
                if cid:
                    return {
                        "kind": "youtube",
                        "title": title,
                        "url": f"https://www.youtube.com/channel/{cid}",
                        "feed_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                    }
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"Could not resolve YouTube channel feed for {raw}: {exc}") from exc
        raise ValueError("Could not find a YouTube channel ID for that URL. Try pasting the channel page URL or UC... channel ID.")

    # Reddit community
    if host in ("reddit.com", "old.reddit.com"):
        if path.endswith(".rss"):
            return {"kind": "rss", "title": path.strip("/").removesuffix("/.rss") or "Reddit", "url": raw, "feed_url": raw}
        clean_path = path.rstrip("/")
        if clean_path.startswith("/r/"):
            return {
                "kind": "rss",
                "title": clean_path.lstrip("/"),
                "url": f"https://www.reddit.com{clean_path}/",
                "feed_url": f"https://www.reddit.com{clean_path}/.rss",
            }

    # Substack newsletter
    if host.endswith(".substack.com"):
        feed = raw if path.rstrip("/").endswith("/feed") else f"https://{parsed.netloc}/feed"
        return {
            "kind": "newsletter",
            "title": host.split(".")[0].replace("-", " ").title(),
            "url": f"https://{parsed.netloc}/",
            "feed_url": feed,
        }

    # Already looks like XML/RSS/Atom
    if any(tok in path.lower() for tok in (".xml", ".rss", ".atom", "/feed", "/rss", "/atom")):
        return {"kind": "rss", "title": host or raw, "url": raw, "feed_url": raw}

    # Generic website: autodiscover <link type="application/rss+xml">
    if fetch_html:
        try:
            html = _fetch_text(raw, timeout=7.0, max_bytes=400_000)
            m = _RSS_LINK_RE.search(html) or _RSS_LINK_ALT_RE.search(html)
            if m:
                href = m.group(1).strip()
                if href.startswith("//"):
                    href = f"{parsed.scheme}:{href}"
                elif href.startswith("/"):
                    href = f"{parsed.scheme}://{parsed.netloc}{href}"
                elif "://" not in href:
                    href = f"{parsed.scheme}://{parsed.netloc}/{href.lstrip('/')}"
                href = _validate_public_http_url(href)
                m_t = _TITLE_RE.search(html)
                title = _clean_text(m_t.group(1), 80) if m_t else host
                return {"kind": "rss", "title": title or host, "url": raw, "feed_url": href}
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    return {"kind": "rss", "title": host or raw, "url": raw, "feed_url": raw}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_feed_xml(xml_text: str, *, source: FeedSource) -> tuple[str, list[FeedItem]]:
    """Parse Atom (YouTube/Substack/GitHub) or RSS 2.0 XML into normalized FeedItems."""
    root = ET.fromstring(xml_text.strip())
    root_name = _local_name(root.tag)
    feed_title = source.title
    items: list[FeedItem] = []

    if root_name == "feed":
        # Atom feed (YouTube, GitHub, Reddit, blogs)
        for child in root:
            if _local_name(child.tag) == "title" and (child.text or "").strip():
                feed_title = _clean_text(child.text, 80)
                break
        for entry in root:
            if _local_name(entry.tag) != "entry":
                continue
            title = ""
            url = ""
            author = ""
            summary = ""
            thumb = ""
            pub = 0.0
            vid = ""
            for child in entry:
                name = _local_name(child.tag)
                if name == "title":
                    title = _clean_text(child.text, 200)
                elif name == "link":
                    href = child.attrib.get("href", "")
                    rel = child.attrib.get("rel", "alternate")
                    if href and (not url or rel == "alternate"):
                        url = href
                elif name == "author":
                    for ac in child:
                        if _local_name(ac.tag) == "name" and (ac.text or "").strip():
                            author = _clean_text(ac.text, 80)
                elif name in ("published", "updated") and not pub:
                    pub = _parse_timestamp(child.text)
                elif name in ("summary", "content") and not summary:
                    summary = _clean_text(child.text, 280)
                elif name == "videoid":
                    vid = (child.text or "").strip()
                elif name == "group":
                    for mc in child:
                        mname = _local_name(mc.tag)
                        if mname == "thumbnail" and mc.attrib.get("url"):
                            thumb = mc.attrib["url"]
                        elif mname == "description" and not summary:
                            summary = _clean_text(mc.text, 280)
                elif name == "thumbnail" and child.attrib.get("url") and not thumb:
                    thumb = child.attrib["url"]
            if not title or not url:
                continue
            if source.filter_shorts and "/shorts/" in url.lower():
                continue
            if not thumb and vid:
                thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
            item_id = hashlib.sha256(f"{source.source_id}:{url}".encode()).hexdigest()[:16]
            items.append(
                FeedItem(
                    item_id=item_id,
                    source_id=source.source_id,
                    source_title=feed_title,
                    kind=source.kind,
                    title=title,
                    url=url,
                    author=author or feed_title,
                    thumbnail_url=thumb,
                    summary=summary,
                    published_at=pub or time.time(),
                )
            )
    else:
        # RSS 2.0
        channel = next((c for c in root if _local_name(c.tag) == "channel"), root)
        for child in channel:
            if _local_name(child.tag) == "title" and (child.text or "").strip():
                feed_title = _clean_text(child.text, 80)
                break
        for entry in channel:
            if _local_name(entry.tag) != "item":
                continue
            title = ""
            url = ""
            author = ""
            summary = ""
            thumb = ""
            pub = 0.0
            for child in entry:
                name = _local_name(child.tag)
                if name == "title":
                    title = _clean_text(child.text, 200)
                elif name == "link" and (child.text or "").strip():
                    url = (child.text or "").strip()
                elif name in ("author", "creator") and not author:
                    author = _clean_text(child.text, 80)
                elif name in ("pubdate", "date") and not pub:
                    pub = _parse_timestamp(child.text)
                elif name in ("description", "encoded") and not summary:
                    summary = _clean_text(child.text, 280)
                elif name in ("thumbnail", "content", "enclosure") and not thumb:
                    cand = child.attrib.get("url", "")
                    if cand and (name == "thumbnail" or "image" in child.attrib.get("type", "").lower() or cand.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
                        thumb = cand
            if not title or not url:
                continue
            item_id = hashlib.sha256(f"{source.source_id}:{url}".encode()).hexdigest()[:16]
            items.append(
                FeedItem(
                    item_id=item_id,
                    source_id=source.source_id,
                    source_title=feed_title,
                    kind=source.kind,
                    title=title,
                    url=url,
                    author=author or feed_title,
                    thumbnail_url=thumb,
                    summary=summary,
                    published_at=pub or time.time(),
                )
            )

    items.sort(key=lambda x: x.published_at, reverse=True)
    return feed_title, items[:25]


class FeedStore:
    """SQLite WAL store for the user's Calm Personal Feed (BYOS)."""

    def __init__(self, state_dir: Path) -> None:
        self.db_path = Path(state_dir) / "personal_feed.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS feed_sources (
                    source_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'rss',
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    feed_url TEXT NOT NULL UNIQUE,
                    filter_shorts INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_fetched_at REAL NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS feed_items (
                    item_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'rss',
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    thumbnail_url TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    published_at REAL NOT NULL DEFAULT 0,
                    seen INTEGER NOT NULL DEFAULT 0,
                    saved INTEGER NOT NULL DEFAULT 0,
                    ai_digest TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    FOREIGN KEY(source_id) REFERENCES feed_sources(source_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_feed_items_pub ON feed_items(published_at DESC);
                """
            )

    def list_sources(self) -> list[FeedSource]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM feed_sources ORDER BY created_at DESC").fetchall()
        return [
            FeedSource(
                source_id=r["source_id"],
                kind=r["kind"],
                title=r["title"],
                url=r["url"],
                feed_url=r["feed_url"],
                filter_shorts=bool(r["filter_shorts"]),
                enabled=bool(r["enabled"]),
                last_fetched_at=float(r["last_fetched_at"]),
                last_error=r["last_error"],
                created_at=float(r["created_at"]),
            )
            for r in rows
        ]

    def add_source(
        self,
        url_or_handle: str,
        *,
        title: str = "",
        kind: str = "",
        filter_shorts: bool = True,
        fetch_now: bool = True,
    ) -> dict[str, Any]:
        resolved = resolve_feed_url(url_or_handle, fetch_html=fetch_now)
        src_kind = kind.strip().lower() or resolved["kind"]
        src_title = title.strip() or resolved["title"]
        now = time.time()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT source_id FROM feed_sources WHERE feed_url = ?",
                (resolved["feed_url"],),
            ).fetchone()
            if existing:
                source_id = existing["source_id"]
                conn.execute(
                    "UPDATE feed_sources SET title=?, kind=?, filter_shorts=?, enabled=1 WHERE source_id=?",
                    (src_title, src_kind, int(bool(filter_shorts)), source_id),
                )
            else:
                source_id = f"src_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO feed_sources(source_id, kind, title, url, feed_url, filter_shorts, enabled, last_fetched_at, last_error, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 0, '', ?)
                    """,
                    (source_id, src_kind, src_title, resolved["url"], resolved["feed_url"], int(bool(filter_shorts)), now),
                )
        fetched = 0
        err = ""
        if fetch_now:
            res = self.refresh_source(source_id)
            fetched = int(res.get("added", 0))
            err = str(res.get("error") or "")
        src = next((s for s in self.list_sources() if s.source_id == source_id), None)
        return {"ok": True, "source": src.to_dict() if src else {"source_id": source_id}, "added": fetched, "error": err}

    def remove_source(self, source_id: str) -> bool:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM feed_items WHERE source_id = ?", (source_id,))
            cur = conn.execute("DELETE FROM feed_sources WHERE source_id = ?", (source_id,))
            return cur.rowcount > 0

    def refresh_source(self, source_id: str) -> dict[str, Any]:
        src = next((s for s in self.list_sources() if s.source_id == source_id), None)
        if src is None:
            return {"ok": False, "error": "Source not found"}
        now = time.time()
        try:
            xml_text = _fetch_text(src.feed_url, timeout=8.0)
            feed_title, parsed_items = parse_feed_xml(xml_text, source=src)
        except Exception as exc:  # noqa: BLE001
            logger.debug("refresh_source: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            err = str(exc)[:240]
            with self._lock, self._connect() as conn:
                conn.execute("UPDATE feed_sources SET last_fetched_at=?, last_error=? WHERE source_id=?", (now, err, source_id))
            return {"ok": False, "source_id": source_id, "added": 0, "error": err}

        added = 0
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE feed_sources SET title=?, last_fetched_at=?, last_error='' WHERE source_id=?",
                (feed_title or src.title, now, source_id),
            )
            for item in parsed_items:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO feed_items
                    (item_id, source_id, source_title, kind, title, url, author, thumbnail_url, summary, published_at, seen, saved, ai_digest, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, '', ?)
                    """,
                    (
                        item.item_id,
                        item.source_id,
                        feed_title or item.source_title,
                        item.kind,
                        item.title,
                        item.url,
                        item.author,
                        item.thumbnail_url,
                        item.summary,
                        item.published_at,
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    added += 1
        return {"ok": True, "source_id": source_id, "title": feed_title, "added": added, "total_parsed": len(parsed_items)}

    def refresh_all(self) -> dict[str, Any]:
        sources = [s for s in self.list_sources() if s.enabled]
        results = [self.refresh_source(s.source_id) for s in sources]
        return {
            "ok": True,
            "refreshed": len(results),
            "added": sum(int(r.get("added", 0)) for r in results),
            "results": results,
        }

    def list_items(self, *, view: str = "all", limit: int = 80) -> list[FeedItem]:
        where = ""
        if view == "unread":
            where = "WHERE seen = 0"
        elif view == "saved":
            where = "WHERE saved = 1"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM feed_items {where} ORDER BY published_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
        return [
            FeedItem(
                item_id=r["item_id"],
                source_id=r["source_id"],
                source_title=r["source_title"],
                kind=r["kind"],
                title=r["title"],
                url=r["url"],
                author=r["author"],
                thumbnail_url=r["thumbnail_url"],
                summary=r["summary"],
                published_at=float(r["published_at"]),
                seen=bool(r["seen"]),
                saved=bool(r["saved"]),
                ai_digest=r["ai_digest"],
            )
            for r in rows
        ]

    def update_item(
        self,
        item_id: str,
        *,
        seen: bool | None = None,
        saved: bool | None = None,
        ai_digest: str | None = None,
    ) -> FeedItem | None:
        sets: list[str] = []
        vals: list[Any] = []
        if seen is not None:
            sets.append("seen = ?")
            vals.append(int(bool(seen)))
        if saved is not None:
            sets.append("saved = ?")
            vals.append(int(bool(saved)))
        if ai_digest is not None:
            sets.append("ai_digest = ?")
            vals.append(str(ai_digest))
        if sets:
            vals.append(item_id)
            with self._lock, self._connect() as conn:
                conn.execute(f"UPDATE feed_items SET {', '.join(sets)} WHERE item_id = ?", vals)
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM feed_items WHERE item_id = ?", (item_id,)).fetchone()
        if not r:
            return None
        return FeedItem(
            item_id=r["item_id"],
            source_id=r["source_id"],
            source_title=r["source_title"],
            kind=r["kind"],
            title=r["title"],
            url=r["url"],
            author=r["author"],
            thumbnail_url=r["thumbnail_url"],
            summary=r["summary"],
            published_at=float(r["published_at"]),
            seen=bool(r["seen"]),
            saved=bool(r["saved"]),
            ai_digest=r["ai_digest"],
        )

    def mark_all_caught_up(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE feed_items SET seen = 1 WHERE seen = 0")
            return cur.rowcount

    def snapshot(self, *, view: str = "all", limit: int = 80) -> dict[str, Any]:
        sources = self.list_sources()
        items = self.list_items(view=view, limit=limit)
        with self._lock, self._connect() as conn:
            unread = int(conn.execute("SELECT COUNT(*) FROM feed_items WHERE seen = 0").fetchone()[0])
            saved = int(conn.execute("SELECT COUNT(*) FROM feed_items WHERE saved = 1").fetchone()[0])
        return {
            "ok": True,
            "sources": [s.to_dict() for s in sources],
            "items": [i.to_dict() for i in items],
            "unread_count": unread,
            "saved_count": saved,
        }
