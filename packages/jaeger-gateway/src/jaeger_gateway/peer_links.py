"""H23: Authenticated LAN peer links between Jaeger gateways.

Provides SQLite WAL persistence for registered LAN peer gateways, one-time
inbound bearer token generation/rotation (stored only as SHA-256 hashes),
strict LAN/loopback/Tailscale URL validation, outbound health pings and
authenticated bot-to-bot message relay, and durable peer exchange history.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import hashlib
import hmac
import ipaddress
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import aiohttp

VALID_SCOPES = frozenset({"message", "control"})
ALLOWED_LAN_SUFFIXES = (".local", ".lan", ".internal", ".home.arpa", ".ts.net")

_LAN_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),  # RFC 6598 / Tailscale CGNAT
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),  # IPv6 Unique Local
)

TransportFn = Callable[
    [str, str, dict[str, str], dict[str, Any] | None, float],
    Awaitable[tuple[int, str]],
]


def generate_peer_token() -> str:
    """Return a fresh high-entropy bearer token for peer-to-peer auth."""
    return f"jgp_{secrets.token_urlsafe(32)}"


def hash_peer_token(token: str) -> str:
    """Return the SHA-256 hex digest of a peer bearer token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_peer_token(token: str, expected_hash: str) -> bool:
    """Constant-time verification of a peer bearer token against its SHA-256 hex digest."""
    if not token or not expected_hash:
        return False
    return hmac.compare_digest(hash_peer_token(token), expected_hash)


def _is_lan_host(hostname: str) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return any(host.endswith(suffix) and len(host) > len(suffix) for suffix in ALLOWED_LAN_SUFFIXES)
    if ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return False
    return any(ip in net for net in _LAN_NETWORKS)


def validate_peer_base_url(raw_url: str) -> str:
    """Validate and normalize a LAN/loopback/Tailscale Jaeger gateway base URL."""
    url = str(raw_url or "").strip()
    if not url:
        raise ValueError("Peer base_url is required.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Peer base_url must use http:// or https://.")
    if parsed.username or parsed.password:
        raise ValueError("Peer base_url must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("Peer base_url must not include query parameters or fragments.")
    hostname = parsed.hostname or ""
    if not hostname:
        raise ValueError("Peer base_url must include a hostname or IP address.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Peer base_url has an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Peer base_url port must be between 1 and 65535.")
    if not _is_lan_host(hostname):
        raise ValueError(
            "Peer base_url must target loopback, a private LAN IP, Tailscale (100.64.0.0/10 or *.ts.net), "
            "or a local mDNS/LAN hostname (*.local, *.lan, *.internal, *.home.arpa)."
        )
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def _clean_scope(scope: str | None) -> str:
    val = str(scope or "message").strip().lower()
    if val not in VALID_SCOPES:
        raise ValueError(f"Invalid peer scope {val!r}; expected one of {sorted(VALID_SCOPES)}.")
    return val


async def _default_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: dict[str, Any] | None,
    timeout_s: float,
) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=max(1.0, float(timeout_s)))
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.request(method, url, headers=headers, json=json_body) as resp:
            text = await resp.text()
            return resp.status, text


class PeerLinkService:
    """Durable SQLite WAL registry and authenticated relay for LAN peer Jaeger gateways."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        transport: TransportFn | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._transport: TransportFn = transport or _default_transport
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS peer_links (
                    peer_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    remote_bot_id TEXT NOT NULL DEFAULT 'jaeger',
                    local_bot_id TEXT NOT NULL DEFAULT 'jaeger',
                    scope TEXT NOT NULL DEFAULT 'message',
                    outbound_token TEXT NOT NULL DEFAULT '',
                    inbound_token_hash TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'unknown',
                    last_seen_at REAL,
                    last_error TEXT,
                    last_latency_ms INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS peer_exchanges (
                    exchange_id TEXT PRIMARY KEY,
                    peer_id TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    from_bot TEXT NOT NULL,
                    to_bot TEXT NOT NULL,
                    content TEXT NOT NULL,
                    reply_content TEXT,
                    session_id TEXT,
                    run_id TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (peer_id) REFERENCES peer_links(peer_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_peer_exchanges_peer_created
                    ON peer_exchanges(peer_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_peer_exchanges_created
                    ON peer_exchanges(created_at DESC);
                """
            )

    @staticmethod
    def _peer_row_to_public(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "peer_id": str(row["peer_id"]),
            "name": str(row["name"]),
            "base_url": str(row["base_url"]),
            "remote_bot_id": str(row["remote_bot_id"]),
            "local_bot_id": str(row["local_bot_id"]),
            "scope": str(row["scope"]),
            "has_outbound_token": bool(str(row["outbound_token"] or "").strip()),
            "has_inbound_token": bool(str(row["inbound_token_hash"] or "").strip()),
            "enabled": bool(row["enabled"]),
            "status": str(row["status"]),
            "last_seen_at": row["last_seen_at"],
            "last_error": row["last_error"],
            "last_latency_ms": row["last_latency_ms"],
            "notes": str(row["notes"] or ""),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    @staticmethod
    def _exchange_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            meta = json.loads(row["metadata_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            logger.debug("handled exception in peer_links", exc_info=True)
            meta = {}
        return {
            "exchange_id": str(row["exchange_id"]),
            "peer_id": str(row["peer_id"]),
            "direction": str(row["direction"]),
            "from_bot": str(row["from_bot"]),
            "to_bot": str(row["to_bot"]),
            "content": str(row["content"]),
            "reply_content": row["reply_content"],
            "session_id": row["session_id"],
            "run_id": row["run_id"],
            "status": str(row["status"]),
            "error": row["error"],
            "metadata": meta,
            "created_at": float(row["created_at"]),
        }

    def create_peer(
        self,
        *,
        name: str,
        base_url: str,
        remote_bot_id: str = "jaeger",
        local_bot_id: str = "jaeger",
        scope: str = "message",
        outbound_token: str = "",
        enabled: bool = True,
        notes: str = "",
        peer_id: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Peer name is required.")
        clean_url = validate_peer_base_url(base_url)
        clean_scope = _clean_scope(scope)
        clean_remote = str(remote_bot_id or "jaeger").strip() or "jaeger"
        clean_local = str(local_bot_id or "jaeger").strip() or "jaeger"
        pid = str(peer_id or f"peer_{secrets.token_hex(6)}").strip()
        if not pid or "/" in pid or " " in pid:
            raise ValueError("Invalid peer_id.")
        inbound_token = generate_peer_token()
        inbound_hash = hash_peer_token(inbound_token)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO peer_links (
                    peer_id, name, base_url, remote_bot_id, local_bot_id, scope,
                    outbound_token, inbound_token_hash, enabled, status, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?, ?)
                """,
                (
                    pid,
                    clean_name,
                    clean_url,
                    clean_remote,
                    clean_local,
                    clean_scope,
                    str(outbound_token or "").strip(),
                    inbound_hash,
                    1 if enabled else 0,
                    str(notes or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (pid,)).fetchone()
        assert row is not None
        return self._peer_row_to_public(row), inbound_token

    def list_peers(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM peer_links ORDER BY created_at DESC, peer_id ASC").fetchall()
        return [self._peer_row_to_public(r) for r in rows]

    def summary(self) -> dict[str, int]:
        peers = self.list_peers()
        return {
            "total": len(peers),
            "enabled": sum(1 for p in peers if p["enabled"]),
            "online": sum(1 for p in peers if p["status"] == "online"),
        }

    def get_peer(self, peer_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
        return self._peer_row_to_public(row) if row is not None else None

    def _get_peer_raw(self, peer_id: str) -> sqlite3.Row | None:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()

    # health: allow JH008 -- pre-existing structure on master; split tracked separately
    def update_peer(self, peer_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"name", "base_url", "remote_bot_id", "local_bot_id", "scope", "outbound_token", "enabled", "notes"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "name":
                val = str(v).strip()
                if not val:
                    raise ValueError("Peer name cannot be empty.")
                updates[k] = val
            elif k == "base_url":
                updates[k] = validate_peer_base_url(str(v))
            elif k == "scope":
                updates[k] = _clean_scope(str(v))
            elif k in ("remote_bot_id", "local_bot_id"):
                val = str(v).strip()
                if not val:
                    raise ValueError(f"{k} cannot be empty.")
                updates[k] = val
            elif k == "outbound_token":
                updates[k] = str(v).strip()
            elif k == "enabled":
                updates[k] = 1 if bool(v) else 0
            elif k == "notes":
                updates[k] = str(v).strip()

        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
            if existing is None:
                return None
            if updates:
                updates["updated_at"] = time.time()
                set_clause = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE peer_links SET {set_clause} WHERE peer_id = ?",
                    [*updates.values(), peer_id],
                )
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
        return self._peer_row_to_public(row) if row is not None else None

    def delete_peer(self, peer_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM peer_links WHERE peer_id = ?", (peer_id,))
            return cur.rowcount > 0

    def rotate_inbound_token(self, peer_id: str) -> tuple[dict[str, Any], str] | None:
        new_token = generate_peer_token()
        new_hash = hash_peer_token(new_token)
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE peer_links SET inbound_token_hash = ?, updated_at = ? WHERE peer_id = ?",
                (new_hash, now, peer_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
        assert row is not None
        return self._peer_row_to_public(row), new_token

    def authenticate_inbound(self, peer_id: str, token: str) -> tuple[dict[str, Any] | None, str | None]:
        """Verify inbound peer credentials. Returns (peer_dict, error_code)."""
        raw = self._get_peer_raw(peer_id)
        if raw is None or not verify_peer_token(token, str(raw["inbound_token_hash"] or "")):
            return None, "unauthorized"
        if not bool(raw["enabled"]):
            return None, "peer_disabled"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE peer_links SET status = 'online', last_seen_at = ?, last_error = NULL, updated_at = ? WHERE peer_id = ?",
                (now, now, peer_id),
            )
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
        assert row is not None
        return self._peer_row_to_public(row), None

    def _set_health(
        self,
        peer_id: str,
        *,
        status: str,
        latency_ms: int | None = None,
        error: str | None = None,
        seen: bool = False,
    ) -> dict[str, Any] | None:
        now = time.time()
        with self._lock, self._connect() as conn:
            if seen:
                conn.execute(
                    """
                    UPDATE peer_links
                    SET status = ?, last_seen_at = ?, last_error = ?, last_latency_ms = ?, updated_at = ?
                    WHERE peer_id = ?
                    """,
                    (status, now, error, latency_ms, now, peer_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE peer_links
                    SET status = ?, last_error = ?, last_latency_ms = ?, updated_at = ?
                    WHERE peer_id = ?
                    """,
                    (status, error, latency_ms, now, peer_id),
                )
            row = conn.execute("SELECT * FROM peer_links WHERE peer_id = ?", (peer_id,)).fetchone()
        return self._peer_row_to_public(row) if row is not None else None

    def record_exchange(
        self,
        *,
        peer_id: str,
        direction: str,
        from_bot: str,
        to_bot: str,
        content: str,
        status: str,
        reply_content: str | None = None,
        session_id: str | None = None,
        run_id: str | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        eid = f"pex_{secrets.token_hex(6)}"
        now = time.time()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO peer_exchanges (
                    exchange_id, peer_id, direction, from_bot, to_bot, content,
                    reply_content, session_id, run_id, status, error, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    peer_id,
                    direction,
                    from_bot,
                    to_bot,
                    content,
                    reply_content,
                    session_id,
                    run_id,
                    status,
                    error,
                    meta_json,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM peer_exchanges WHERE exchange_id = ?", (eid,)).fetchone()
        assert row is not None
        return self._exchange_row_to_dict(row)

    def list_exchanges(
        self,
        *,
        peer_id: str | None = None,
        direction: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if peer_id:
            clauses.append("peer_id = ?")
            params.append(peer_id)
        if direction in ("inbound", "outbound"):
            clauses.append("direction = ?")
            params.append(direction)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM peer_exchanges {where} ORDER BY created_at DESC LIMIT ?",
                [*params, capped],
            ).fetchall()
        return [self._exchange_row_to_dict(r) for r in rows]

    async def ping_peer(self, peer_id: str, *, timeout_s: float = 10.0) -> dict[str, Any]:
        raw = self._get_peer_raw(peer_id)
        if raw is None:
            raise KeyError(peer_id)
        url = f"{str(raw['base_url']).rstrip('/')}/v1/health"
        headers: dict[str, str] = {"Accept": "application/json"}
        outbound_token = str(raw["outbound_token"] or "").strip()
        if outbound_token:
            headers["Authorization"] = f"Bearer {outbound_token}"
        t0 = time.monotonic()
        try:
            http_status, body = await self._transport("GET", url, headers, None, timeout_s)
            latency_ms = int((time.monotonic() - t0) * 1000)
            if 200 <= http_status < 300:
                peer = self._set_health(peer_id, status="online", latency_ms=latency_ms, error=None, seen=True)
                return {"ok": True, "reachable": True, "http_status": http_status, "latency_ms": latency_ms, "peer": peer}
            if http_status in (401, 403):
                err = f"Peer rejected credentials (HTTP {http_status})."
                peer = self._set_health(peer_id, status="auth_error", latency_ms=latency_ms, error=err, seen=False)
                return {"ok": False, "reachable": True, "http_status": http_status, "latency_ms": latency_ms, "error": err, "peer": peer}
            err = f"Peer health returned HTTP {http_status}: {body[:160]}"
            peer = self._set_health(peer_id, status="offline", latency_ms=latency_ms, error=err, seen=False)
            return {"ok": False, "reachable": False, "http_status": http_status, "latency_ms": latency_ms, "error": err, "peer": peer}
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in peer_links", exc_info=True)
            latency_ms = int((time.monotonic() - t0) * 1000)
            err = f"{type(exc).__name__}: {exc}"[:240]
            peer = self._set_health(peer_id, status="offline", latency_ms=latency_ms, error=err, seen=False)
            return {"ok": False, "reachable": False, "http_status": 0, "latency_ms": latency_ms, "error": err, "peer": peer}

    async def send_message(
        self,
        peer_id: str,
        *,
        content: str,
        from_bot: str | None = None,
        to_bot: str | None = None,
        dispatch: bool = False,
        metadata: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        raw = self._get_peer_raw(peer_id)
        if raw is None:
            raise KeyError(peer_id)
        if not bool(raw["enabled"]):
            raise PermissionError("Peer link is disabled.")
        clean_content = str(content or "").strip()
        if not clean_content:
            raise ValueError("Message content is required.")
        sender = str(from_bot or raw["local_bot_id"] or "jaeger").strip()
        recipient = str(to_bot or raw["remote_bot_id"] or "jaeger").strip()
        url = f"{str(raw['base_url']).rstrip('/')}/v1/peers/inbound"
        row_remote_peer = raw["remote_peer_id"] if "remote_peer_id" in raw.keys() else None
        remote_peer_id = str((metadata or {}).get("remote_peer_id") or row_remote_peer or peer_id).strip()
        raw_hop = (metadata or {}).get("hop_count")
        try:
            prev_hop = int(raw_hop) if raw_hop is not None else 0
        except (TypeError, ValueError) as exc:
            raise ValueError("hop_count must be a non-negative integer") from exc
        if prev_hop < 0:
            raise ValueError("hop_count must be a non-negative integer")
        hop_count = prev_hop + 1
        if hop_count > 6:
            raise PermissionError(f"peer_loop_detected: outbound hop_count {hop_count} exceeded max_hops=6")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Jaeger-Peer-Id": remote_peer_id,
            "X-Jaeger-Peer-Hops": str(hop_count),
        }
        outbound_token = str(raw["outbound_token"] or "").strip()
        if outbound_token:
            headers["Authorization"] = f"Bearer {outbound_token}"
        payload = {
            "peer_id": remote_peer_id,
            "from_bot": sender,
            "to_bot": recipient,
            "content": clean_content,
            "dispatch": bool(dispatch),
            "hop_count": hop_count,
            "metadata": dict(metadata or {}),
        }
        t0 = time.monotonic()
        try:
            http_status, body = await self._transport("POST", url, headers, payload, timeout_s)
            latency_ms = int((time.monotonic() - t0) * 1000)
            parsed: dict[str, Any] = {}
            try:
                decoded = json.loads(body) if body else {}
                if isinstance(decoded, dict):
                    parsed = decoded
            except Exception:
                logger.debug("handled exception in peer_links", exc_info=True)
                parsed = {}
            if 200 <= http_status < 300:
                reply_text = str(parsed.get("reply") or parsed.get("reply_content") or "").strip() or None
                remote_session = str(parsed.get("session_id") or "").strip() or None
                remote_run = str(parsed.get("run_id") or "").strip() or None
                peer = self._set_health(peer_id, status="online", latency_ms=latency_ms, error=None, seen=True)
                ex = self.record_exchange(
                    peer_id=peer_id,
                    direction="outbound",
                    from_bot=sender,
                    to_bot=recipient,
                    content=clean_content,
                    reply_content=reply_text,
                    session_id=remote_session,
                    run_id=remote_run,
                    status="replied" if reply_text else "sent",
                    metadata={"http_status": http_status, "dispatch": bool(dispatch), **dict(metadata or {})},
                )
                return ex, peer
            err = str(parsed.get("error") or parsed.get("detail") or f"HTTP {http_status}: {body[:160]}")
            health_status = "auth_error" if http_status in (401, 403) else "offline"
            peer = self._set_health(peer_id, status=health_status, latency_ms=latency_ms, error=err, seen=False)
            ex = self.record_exchange(
                peer_id=peer_id,
                direction="outbound",
                from_bot=sender,
                to_bot=recipient,
                content=clean_content,
                status="failed",
                error=err,
                metadata={"http_status": http_status, "dispatch": bool(dispatch), **dict(metadata or {})},
            )
            return ex, peer
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in peer_links", exc_info=True)
            latency_ms = int((time.monotonic() - t0) * 1000)
            err = f"{type(exc).__name__}: {exc}"[:240]
            peer = self._set_health(peer_id, status="offline", latency_ms=latency_ms, error=err, seen=False)
            ex = self.record_exchange(
                peer_id=peer_id,
                direction="outbound",
                from_bot=sender,
                to_bot=recipient,
                content=clean_content,
                status="failed",
                error=err,
                metadata={"dispatch": bool(dispatch), **dict(metadata or {})},
            )
            return ex, peer


__all__ = [
    "ALLOWED_LAN_SUFFIXES",
    "PeerLinkService",
    "VALID_SCOPES",
    "generate_peer_token",
    "hash_peer_token",
    "validate_peer_base_url",
    "verify_peer_token",
]
