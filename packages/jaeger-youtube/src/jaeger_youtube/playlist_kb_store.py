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
) -> dict[str, Any]:
    """Run one-time local PKCE OAuth consent in the owner's browser to authorize verified playlist removal."""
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
            logger.debug("YouTube OAuth callback: " + format, *args)

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": YOUTUBE_WRITE_SCOPE,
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
    token_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
    os.chmod(token_path, 0o600)
    return {"ok": True, "token_path": str(token_path), "scope": tok.get("scope", YOUTUBE_WRITE_SCOPE)}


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


def load_ingested_video_ids(refs_db: Path) -> set[str]:
    if not refs_db.is_file():
        return set()
    with sqlite3.connect(refs_db) as conn:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "playlist_kb_cards" not in tbls:
            return set()
        return {r[0] for r in conn.execute("SELECT video_id FROM playlist_kb_cards").fetchall()}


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


def load_youtube_write_token(token_path: Path, client_path: Path) -> str | None:
    """Return a valid YouTube OAuth access token with write scope, refreshing if needed; None if unavailable."""
    if not token_path.is_file():
        return None
    try:
        tok = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("Could not read YouTube write token %s: %s", token_path, exc)
        return None
    scope = str(tok.get("scope") or "")
    if YOUTUBE_WRITE_SCOPE not in scope and "youtube.force-ssl" not in scope:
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


__all__ = [
    "YOUTUBE_WRITE_SCOPE",
    "delete_playlist_item_verified",
    "index_card_sqlite",
    "load_ingested_video_ids",
    "load_youtube_write_token",
    "mark_video_removed",
    "verify_card_complete",
]
