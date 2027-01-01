"""Durable SQLite indexing, YouTube OAuth write token refresh, and verified playlist deletion."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import os
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .data_api import _API_ROOT

logger = logging.getLogger(__name__)

YOUTUBE_WRITE_SCOPE = "https://www.googleapis.com/auth/youtube"


def connect_youtube_write_oauth(
    *,
    client_path: Path,
    token_path: Path,
    timeout_seconds: int = 240,
    scope: str = YOUTUBE_WRITE_SCOPE,
) -> dict[str, Any]:
    """Run one-time local PKCE OAuth consent in the owner's browser to authorize the requested YouTube scopes."""
    if not client_path.is_file():
        raise FileNotFoundError(f"YouTube OAuth Desktop client JSON not found: {client_path}")
    raw = json.loads(client_path.read_text(encoding="utf-8"))
    client = raw.get("installed") or raw.get("web") or raw
    client_id = str(client.get("client_id") or "").strip()
    client_secret = str(client.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Invalid Google OAuth Desktop client JSON (missing client_id/client_secret)")

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if (qs.get("state") or [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Invalid OAuth state.")
                return
            if "error" in qs:
                result["error"] = (qs.get("error") or ["denied"])[0]
            elif "code" in qs:
                result["code"] = (qs.get("code") or [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h1>JaegerAI YouTube OAuth complete.</h1><p>You may close this tab.</p>")

        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("YouTube OAuth callback received")

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scope,
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    })
    server.timeout = 1.0
    webbrowser.open(auth_url)
    deadline = time.time() + timeout_seconds
    try:
        while time.time() < deadline and not result:
            server.handle_request()
    finally:
        server.server_close()

    if "error" in result:
        raise RuntimeError(f"YouTube OAuth denied: {result['error']}")
    code = result.get("code") or ""
    if not code:
        raise TimeoutError("Timed out waiting for YouTube OAuth consent in browser.")

    form = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "code_verifier": verifier,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    tok["expires_at"] = time.time() + int(tok.get("expires_in") or 3600)
    tok["saved_at"] = time.time()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(tok, stream, indent=2)
    return {"ok": True, "token_path": str(token_path), "scope": tok.get("scope", scope)}


def verify_card_complete(card_path: Path) -> bool:
    """Confirm a saved Knowledge Card exists on disk and contains all three required lenses."""
    if not card_path.is_file():
        return False
    txt = card_path.read_text(encoding="utf-8", errors="replace")
    return (
        len(txt) >= 300
        and "## Subject Knowledge" in txt
        and "## Filmmaking & Cinematography" in txt
        and "## YouTuber Metrics" in txt
    )


def load_ingested_video_ids(
    refs_db: Path,
    *,
    require_existing_files: bool = True,
    verify_files: bool = False,
) -> set[str]:
    if not refs_db.is_file():
        return set()
    with sqlite3.connect(refs_db) as conn:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "playlist_kb_cards" not in tbls:
            return set()
        rows = conn.execute(
            "SELECT video_id, card_path, removed_from_playlist FROM playlist_kb_cards"
        ).fetchall()
    valid: set[str] = set()
    for vid, cpath_raw, removed in rows:
        if removed:
            valid.add(str(vid))
            continue
        cpath = Path(str(cpath_raw or "")) if cpath_raw else None
        if verify_files:
            if cpath is not None and verify_card_complete(cpath):
                valid.add(str(vid))
        elif require_existing_files and cpath is not None:
            if cpath.is_file():
                valid.add(str(vid))
        else:
            valid.add(str(vid))
    return valid


def mark_video_removed(refs_db: Path, video_id: str) -> None:
    with sqlite3.connect(refs_db) as conn:
        conn.execute(
            "UPDATE playlist_kb_cards SET removed_from_playlist = 1, removed_at = ? WHERE video_id = ?",
            (time.time(), video_id),
        )
        conn.commit()


def index_card_sqlite(
    refs_db: Path,
    meta: Any,
    *,
    card_path: Path,
    synthesis_mode: str,
    coverage: list[str],
    assets: list[str],
    card_text: str,
    shared_brain_db: Path | None = None,
) -> None:
    """Persist Knowledge Card metadata into Jaeger's youtube_references.sqlite3 and shared_brain."""
    refs_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(refs_db) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS playlist_kb_cards (
                video_id TEXT PRIMARY KEY,
                playlist_id TEXT NOT NULL,
                playlist_item_id TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                published_at TEXT,
                duration_seconds INTEGER,
                view_count INTEGER,
                like_count INTEGER,
                comment_count INTEGER,
                like_rate_pct REAL,
                views_per_day REAL,
                synthesis_mode TEXT,
                coverage_json TEXT,
                assets_json TEXT,
                card_path TEXT NOT NULL,
                card_sha256 TEXT NOT NULL,
                removed_from_playlist INTEGER DEFAULT 0,
                removed_at REAL,
                ingested_at REAL NOT NULL
            )"""
        )
        sha = hashlib.sha256(card_text.encode("utf-8")).hexdigest()
        conn.execute(
            """INSERT OR REPLACE INTO playlist_kb_cards
               (video_id, playlist_id, playlist_item_id, title, channel, published_at,
                duration_seconds, view_count, like_count, comment_count, like_rate_pct,
                views_per_day, synthesis_mode, coverage_json, assets_json, card_path,
                card_sha256, removed_from_playlist, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       COALESCE((SELECT removed_from_playlist FROM playlist_kb_cards WHERE video_id=?), 0), ?)""",
            (
                meta.video_id, meta.playlist_id, meta.playlist_item_id, meta.title, meta.channel,
                meta.published_at, meta.duration_seconds, meta.view_count, meta.like_count,
                meta.comment_count, meta.like_rate_pct, meta.views_per_day, synthesis_mode,
                json.dumps(coverage), json.dumps(assets), str(card_path), sha, meta.video_id, time.time(),
            ),
        )
        conn.commit()

    if shared_brain_db is not None and shared_brain_db.is_file():
        try:
            with sqlite3.connect(shared_brain_db) as sb:
                tbls = {r[0] for r in sb.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "memories" in tbls:
                    cols = {r[1] for r in sb.execute("PRAGMA table_info(memories)").fetchall()}
                    if {"id", "topic", "content", "tags", "source", "created_at", "updated_at"}.issubset(cols):
                        now_ts = time.time()
                        mem_id = f"ytkb:{meta.video_id}"
                        summary = (
                            f"YouTube KB [{meta.video_id}] {meta.title} ({meta.channel}) — "
                            f"{meta.view_count:,} views, {meta.like_rate_pct}% likes, {meta.views_per_day}/day. "
                            f"Card: {card_path}\n{card_text[:1200]}"
                        )
                        sb.execute(
                            """INSERT OR REPLACE INTO memories (id, topic, content, tags, source, created_at, updated_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            (
                                mem_id,
                                f"youtube-kb/{meta.channel}",
                                summary,
                                "youtube,filmmaking,kb,ares",
                                "jaeger-youtube-kb",
                                now_ts,
                                now_ts,
                            ),
                        )
                        sb.commit()
        except sqlite3.Error as exc:
            logger.debug("Optional shared_brain index mirror skipped for %s: %s", meta.video_id, exc)


def load_youtube_write_token(
    token_path: Path, client_path: Path, *, required_scopes: tuple[str, ...] = (),
) -> str | None:
    """Return a valid YouTube OAuth access token with write scope, refreshing if needed; None if unavailable."""
    if not token_path.is_file():
        return None
    try:
        tok = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("Could not read YouTube write token %s: %s", token_path, exc)
        return None
    scope = str(tok.get("scope") or "")
    granted = set(scope.split())
    if required_scopes:
        if not granted.issuperset(required_scopes):
            return None
    elif not granted.intersection({YOUTUBE_WRITE_SCOPE, "https://www.googleapis.com/auth/youtube.force-ssl"}):
        return None
    access = str(tok.get("access_token") or "").strip()
    expires_at = float(tok.get("expires_at") or 0.0)
    if access and expires_at > time.time() + 60:
        return access
    refresh = str(tok.get("refresh_token") or "").strip()
    if not refresh or not client_path.is_file():
        return None
    try:
        client_raw = json.loads(client_path.read_text(encoding="utf-8"))
        client = client_raw.get("installed") or client_raw.get("web") or client_raw
        form = urllib.parse.urlencode({
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            refreshed = json.loads(resp.read().decode("utf-8"))
        new_access = str(refreshed.get("access_token") or "").strip()
        if not new_access:
            return None
        tok["access_token"] = new_access
        tok["expires_at"] = time.time() + int(refreshed.get("expires_in") or 3600)
        token_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
        return new_access
    except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
        logger.warning("YouTube write OAuth refresh failed: %s", exc)
        return None


def delete_playlist_item_verified(
    playlist_item_id: str,
    access_token: str,
) -> tuple[bool, str]:
    """Delete one verified playlist occurrence via YouTube Data API v3 (`playlistItems.delete`, 50 units)."""
    url = f"{_API_ROOT}/playlistItems?{urllib.parse.urlencode({'id': playlist_item_id})}"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        method="DELETE",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status in (200, 204), f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return False, str(exc)


def trim_rolling_overlap(prev_words: list[str], cur_words: list[str]) -> list[str]:
    """Strip only rolling suffix/prefix overlap against the immediately preceding cue."""
    if not prev_words or not cur_words:
        return cur_words
    prev_low = [w.lower() for w in prev_words]
    cur_low = [w.lower() for w in cur_words]
    for k in range(min(len(prev_low), len(cur_low)), 0, -1):
        if prev_low[-k:] == cur_low[:k]:
            return cur_words[k:]
    return cur_words


def _next_utc_midnight(now_ts: float) -> float:
    from datetime import UTC, datetime

    dt = datetime.fromtimestamp(now_ts, tz=UTC)
    return datetime(dt.year, dt.month, dt.day, tzinfo=UTC).timestamp() + 86400.0


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError) as exc:
        logger.debug("Could not parse JSON state at %s: %s", path, exc)
        return {}


def _write_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def collect_playlist_candidates(
    *,
    state_dir: Path,
    refs_db: Path,
    playlist_id: str,
    limit: int,
    now_ts: float,
    fetch_fn: Any,
) -> dict[str, Any]:
    """Page through a playlist with persisted cursor resume, invalid-token reset, and quota deferral."""
    quota_path = state_dir / "youtube_quota_state.json"
    reset_at = float(_read_json_dict(quota_path).get("reset_at") or 0.0)
    if reset_at > now_ts:
        return {"deferred": True, "reason": "quota_exceeded", "reset_at": reset_at, "candidates": [], "total_results": 0, "has_more": True, "exhausted": False}

    cursor_path = state_dir / "youtube_playlist_cursors.json"
    cursors = _read_json_dict(cursor_path)
    seen_vids = set(load_ingested_video_ids(refs_db, require_existing_files=True))
    page_size = min(50, max(limit * 4, 15))
    candidates: list[Any] = []
    seen_tokens: set[str] = set()
    page_token = str(cursors.get(playlist_id) or "").strip()
    total_results = 0
    has_more = False
    exhausted = False
    for _ in range(20):
        try:
            batch = fetch_fn(state_dir, playlist_id, max_items=page_size, page_token=page_token)
        except Exception as exc:
            low = str(exc).lower()
            if "quotaexceeded" in low or "dailylimitexceeded" in low or "quota" in low:
                next_reset = _next_utc_midnight(now_ts)
                _write_json_dict(quota_path, {"reset_at": next_reset, "recorded_at": now_ts, "error": str(exc)[:240]})
                return {"deferred": True, "reason": "quota_exceeded", "reset_at": next_reset, "candidates": [], "total_results": total_results, "has_more": True, "exhausted": False}
            if page_token and ("pagetoken" in low or "invalid page token" in low or "invalidtoken" in low):
                page_token = ""
                cursors.pop(playlist_id, None)
                _write_json_dict(cursor_path, cursors)
                continue
            raise
        total_results = max(total_results, int(batch.get("total_results") or 0))
        page_videos = list(batch.get("videos") or [])
        for idx, v in enumerate(page_videos):
            if v.video_id not in seen_vids:
                seen_vids.add(v.video_id)
                candidates.append(v)
                if len(candidates) >= limit:
                    if any(rem.video_id not in seen_vids for rem in page_videos[idx + 1 :]):
                        has_more = True
                    break
        next_tok = str(batch.get("next_page_token") or "").strip()
        if len(candidates) >= limit:
            if not has_more and next_tok:
                has_more = True
                cursors[playlist_id] = next_tok
            elif has_more:
                cursors[playlist_id] = page_token
            else:
                cursors.pop(playlist_id, None)
                exhausted = True
            _write_json_dict(cursor_path, cursors)
            break
        if not next_tok or next_tok in seen_tokens:
            cursors.pop(playlist_id, None)
            _write_json_dict(cursor_path, cursors)
            exhausted = True
            has_more = False
            break
        seen_tokens.add(next_tok)
        page_token = next_tok
        cursors[playlist_id] = next_tok
        _write_json_dict(cursor_path, cursors)
    return {"deferred": False, "candidates": candidates, "total_results": total_results, "has_more": has_more, "exhausted": exhausted}


__all__ = [
    "YOUTUBE_WRITE_SCOPE",
    "collect_playlist_candidates",
    "delete_playlist_item_verified",
    "index_card_sqlite",
    "load_ingested_video_ids",
    "load_youtube_write_token",
    "mark_video_removed",
    "trim_rolling_overlap",
    "verify_card_complete",
]
