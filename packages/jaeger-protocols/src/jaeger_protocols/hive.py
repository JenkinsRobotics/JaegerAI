"""Multi-node Jaeger Hive Mind: persistent node identity, revocable enrollment,
idempotent SQLite WAL outbox/inbox sync, and lease-fenced delegation.

Design & security invariants (Directive §4 + A09):
1. Each physical or virtual embodiment has a distinct persistent ``node_id`` under one
   shared ``owner_id`` — never duplicating or fragmenting owner identity.
2. Enrollment is cryptographic (HMAC-SHA256 signed envelopes with per-peer secret) and
   revocable: a revoked node is rejected immediately on reconnect.
3. Only authorized ``derived`` observations, memory deltas, and short-lived task leases
   sync across peers — NEVER raw video/audio, credentials, live SQLite files, or raw
   actuator/motor writes.
4. Every envelope is deduplicated by ``(sender_node_id, event_id)`` so network partition
   recovery replays cleanly with exactly-once ingestion and zero stale command replay.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import HiveEnvelope, NodeIdentity, SensorPacket
import logging

logger = logging.getLogger(__name__)

ALLOWED_HIVE_KINDS = frozenset({
    "observation",
    "memory_delta",
    "task_delegate",
    "lease",
    "estop_alert",
    "heartbeat",
})

FORBIDDEN_HIVE_PRIVACY_CLASSES = frozenset({"raw_ephemeral", "restricted", "secret", "biometric_raw"})


def _canonical_envelope_bytes(env: HiveEnvelope) -> bytes:
    body = {
        "event_id": env.event_id,
        "sender_node_id": env.sender_node_id,
        "owner_id": env.owner_id,
        "kind": env.kind,
        "payload": dict(env.payload),
        "lamport_ts": int(env.lamport_ts),
        "sent_at": round(float(env.sent_at), 6),
        "expires_at": round(float(env.expires_at), 6),
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_envelope(env: HiveEnvelope, shared_secret: str) -> HiveEnvelope:
    sig = hmac.new(
        shared_secret.encode("utf-8"),
        _canonical_envelope_bytes(env),
        hashlib.sha256,
    ).hexdigest()
    return HiveEnvelope(
        event_id=env.event_id,
        sender_node_id=env.sender_node_id,
        owner_id=env.owner_id,
        kind=env.kind,
        payload=env.payload,
        lamport_ts=env.lamport_ts,
        sent_at=env.sent_at,
        expires_at=env.expires_at,
        signature=sig,
    )


def verify_envelope_signature(env: HiveEnvelope, shared_secret: str) -> bool:
    if not env.signature or not shared_secret:
        return False
    expected = hmac.new(
        shared_secret.encode("utf-8"),
        _canonical_envelope_bytes(env),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(env.signature, expected)


@dataclass(frozen=True)
class HiveLease:
    lease_id: str
    resource_id: str
    holder_node_id: str
    priority: int
    generation: int
    acquired_at: float
    expires_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "lease_id": self.lease_id,
            "resource_id": self.resource_id,
            "holder_node_id": self.holder_node_id,
            "priority": self.priority,
            "generation": self.generation,
            "acquired_at": self.acquired_at,
            "expires_at": self.expires_at,
        }


class HiveMeshNode:
    """Persistent, offline-capable Hive node backed by embedded SQLite WAL."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        owner_id: str = "owner-default",
        node_id: str | None = None,
        display_name: str = "Jaeger Node",
        chassis_class: str = "generic",
        capabilities: Sequence[str] = ("chat", "memory"),
        endpoint: str = "",
        boot_id: str | None = None,
        local_policy_check: Callable[[HiveEnvelope], tuple[bool, str]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._identity_path = self._dir / "node_identity.json"
        self._db_path = self._dir / "hive_state.sqlite3"
        self._lock = threading.RLock()
        self._clock = clock
        self._boot_id = (boot_id or f"boot_{uuid.uuid4().hex[:12]}").strip()
        self._local_policy_check = local_policy_check
        self._lamport = 0
        self._handlers: dict[str, list[Callable[[HiveEnvelope], Any]]] = {}
        self._identity, self._node_secret = self._load_or_create_identity(
            owner_id=owner_id,
            node_id=node_id,
            display_name=display_name,
            chassis_class=chassis_class,
            capabilities=tuple(capabilities),
            endpoint=endpoint,
        )
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _load_or_create_identity(
        self,
        *,
        owner_id: str,
        node_id: str | None,
        display_name: str,
        chassis_class: str,
        capabilities: tuple[str, ...],
        endpoint: str,
    ) -> tuple[NodeIdentity, str]:
        if self._identity_path.is_file():
            try:
                raw = json.loads(self._identity_path.read_text(encoding="utf-8"))
                nid = str(raw.get("node_id") or node_id or f"node_{uuid.uuid4().hex[:10]}")
                secret = str(raw.get("node_secret") or secrets.token_hex(32))
                pub = str(raw.get("public_key") or hashlib.sha256(secret.encode()).hexdigest())
                ident = NodeIdentity(
                    node_id=nid,
                    owner_id=str(raw.get("owner_id") or owner_id),
                    display_name=str(raw.get("display_name") or display_name),
                    public_key=pub,
                    chassis_class=str(raw.get("chassis_class") or chassis_class),
                    boot_id=self._boot_id,
                    capabilities=tuple(raw.get("capabilities") or capabilities),
                    scopes=tuple(raw.get("scopes") or ("observe", "sync", "delegate")),
                    endpoint=str(raw.get("endpoint") or endpoint),
                    created_at=float(raw.get("created_at") or self._clock()),
                )
                return ident, secret
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        nid = str(node_id or f"node_{uuid.uuid4().hex[:10]}")
        secret = secrets.token_hex(32)
        pub = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        ident = NodeIdentity(
            node_id=nid,
            owner_id=owner_id,
            display_name=display_name,
            public_key=pub,
            chassis_class=chassis_class,
            boot_id=self._boot_id,
            capabilities=capabilities,
            scopes=("observe", "sync", "delegate"),
            endpoint=endpoint,
            created_at=self._clock(),
        )
        disk = {**ident.to_dict(), "node_secret": secret}
        self._identity_path.write_text(json.dumps(disk, indent=2, sort_keys=True), encoding="utf-8")
        try:
            self._identity_path.chmod(0o600)
        except OSError as exc:
            logger.debug("_load_or_create_identity: suppressed %s: %s", type(exc).__name__, exc)
        return ident, secret

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS hive_peers (
                    node_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    public_key TEXT NOT NULL,
                    shared_secret TEXT NOT NULL,
                    chassis_class TEXT NOT NULL DEFAULT 'generic',
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    scopes_json TEXT NOT NULL DEFAULT '["observe","sync","delegate"]',
                    endpoint TEXT NOT NULL DEFAULT '',
                    revoked INTEGER NOT NULL DEFAULT 0,
                    enrolled_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS hive_outbox (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    target_node_id TEXT NOT NULL DEFAULT '*',
                    kind TEXT NOT NULL,
                    envelope_json TEXT NOT NULL,
                    lamport_ts INTEGER NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hive_inbox (
                    sender_node_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    lamport_ts INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    received_at REAL NOT NULL,
                    PRIMARY KEY (sender_node_id, event_id)
                );
                CREATE TABLE IF NOT EXISTS hive_leases (
                    resource_id TEXT PRIMARY KEY,
                    lease_id TEXT NOT NULL,
                    holder_node_id TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 1,
                    generation INTEGER NOT NULL DEFAULT 1,
                    acquired_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hive_peer_cursors (
                    peer_node_id TEXT PRIMARY KEY,
                    last_sent_seq INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            row = conn.execute("SELECT COALESCE(MAX(lamport_ts), 0) FROM hive_outbox").fetchone()
            row2 = conn.execute("SELECT COALESCE(MAX(lamport_ts), 0) FROM hive_inbox").fetchone()
            self._lamport = max(int(row[0] or 0), int(row2[0] or 0))

    @property
    def local_identity(self) -> NodeIdentity:
        return self._identity

    def _next_lamport(self, observed: int = 0) -> int:
        with self._lock:
            self._lamport = max(self._lamport, int(observed)) + 1
            return self._lamport

    # ── Peer enrollment & revocation ────────────────────────────────────
    def enroll_peer(
        self,
        peer: NodeIdentity,
        *,
        shared_secret: str,
        scopes: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Enroll a distinct device identity under the same owner_id."""
        if peer.node_id == self._identity.node_id:
            raise ValueError("Cannot enroll self as remote peer")
        if peer.owner_id != self._identity.owner_id:
            raise PermissionError(
                f"Cross-owner enrollment rejected ({peer.owner_id!r} != {self._identity.owner_id!r})"
            )
        if not shared_secret or len(shared_secret) < 16:
            raise ValueError("shared_secret must be at least 16 characters")
        eff_scopes = tuple(scopes) if scopes is not None else tuple(peer.scopes or ("observe", "sync", "delegate"))
        # Remote peers are NEVER granted raw actuator write scope by enrollment
        safe_scopes = tuple(s for s in eff_scopes if s not in ("raw_actuator", "estop_release"))
        now = self._clock()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO hive_peers(
                    node_id, owner_id, display_name, public_key, shared_secret,
                    chassis_class, capabilities_json, scopes_json, endpoint,
                    revoked, enrolled_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    display_name=excluded.display_name,
                    public_key=excluded.public_key,
                    shared_secret=excluded.shared_secret,
                    chassis_class=excluded.chassis_class,
                    capabilities_json=excluded.capabilities_json,
                    scopes_json=excluded.scopes_json,
                    endpoint=excluded.endpoint,
                    revoked=0,
                    last_seen_at=excluded.last_seen_at""",
                (
                    peer.node_id,
                    peer.owner_id,
                    peer.display_name,
                    peer.public_key,
                    shared_secret,
                    peer.chassis_class,
                    json.dumps(list(peer.capabilities)),
                    json.dumps(list(safe_scopes)),
                    peer.endpoint,
                    now,
                    now,
                ),
            )
        return {"ok": True, "node_id": peer.node_id, "owner_id": peer.owner_id, "scopes": list(safe_scopes)}

    def revoke_peer(self, node_id: str, *, reason: str = "operator_revoked") -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE hive_peers SET revoked = 1 WHERE node_id = ?", (node_id,))
            conn.execute("DELETE FROM hive_leases WHERE holder_node_id = ?", (node_id,))
            return {"ok": cur.rowcount > 0, "node_id": node_id, "revoked": True, "reason": reason}

    def _get_peer_record(self, node_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT node_id, owner_id, display_name, public_key, shared_secret, chassis_class, "
                "capabilities_json, scopes_json, endpoint, revoked, enrolled_at, last_seen_at "
                "FROM hive_peers WHERE node_id = ?",
                (node_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "node_id": row[0],
            "owner_id": row[1],
            "display_name": row[2],
            "public_key": row[3],
            "shared_secret": row[4],
            "chassis_class": row[5],
            "capabilities": tuple(json.loads(row[6] or "[]")),
            "scopes": tuple(json.loads(row[7] or "[]")),
            "endpoint": row[8],
            "revoked": bool(row[9]),
            "enrolled_at": float(row[10]),
            "last_seen_at": float(row[11]),
        }

    def peers(self, *, include_revoked: bool = False) -> Sequence[NodeIdentity]:
        with self._lock, self._connect() as conn:
            q = (
                "SELECT node_id, owner_id, display_name, public_key, chassis_class, "
                "capabilities_json, scopes_json, endpoint, revoked, enrolled_at FROM hive_peers"
            )
            if not include_revoked:
                q += " WHERE revoked = 0"
            rows = conn.execute(q + " ORDER BY node_id ASC").fetchall()
        return tuple(
            NodeIdentity(
                node_id=r[0],
                owner_id=r[1],
                display_name=r[2],
                public_key=r[3],
                chassis_class=r[4],
                capabilities=tuple(json.loads(r[5] or "[]")),
                scopes=tuple(json.loads(r[6] or "[]")),
                endpoint=r[7],
                revoked=bool(r[8]),
                created_at=float(r[9]),
            )
            for r in rows
        )

    def select_peer_for_capability(self, capability: str) -> NodeIdentity | None:
        """Find an active enrolled peer advertising ``capability`` (for distributed delegation / model offload)."""
        target = str(capability or "").strip().lower()
        for peer in self.peers(include_revoked=False):
            if any(c.lower() == target for c in peer.capabilities):
                return peer
        return None

    # ── Outbox publishing & derived-observation filtering ───────────────
    def publish_observation(self, packet: SensorPacket, *, ttl_s: float = 120.0) -> HiveEnvelope:
        """Queue an authorized derived observation in the SQLite outbox (never raw video/audio)."""
        if str(packet.privacy_class or "").strip().lower() in FORBIDDEN_HIVE_PRIVACY_CLASSES:
            raise PermissionError(f"Cannot replicate privacy_class={packet.privacy_class!r} across Hive")
        payload = {
            "device_id": packet.device_id,
            "modality": packet.modality,
            "confidence": packet.confidence,
            "privacy_class": packet.privacy_class,
            "ttl_s": packet.ttl_s,
            "summary": dict(packet.payload),
        }
        return self.enqueue_outbox("observation", payload, event_id=packet.event_id, ttl_s=ttl_s)

    def enqueue_outbox(
        self,
        kind: str,
        payload: Mapping[str, Any],
        *,
        target_node_id: str = "*",
        event_id: str | None = None,
        ttl_s: float = 120.0,
    ) -> HiveEnvelope:
        if kind not in ALLOWED_HIVE_KINDS:
            raise PermissionError(f"Disallowed Hive envelope kind: {kind!r}")
        if str(payload.get("privacy_class") or "derived").strip().lower() in FORBIDDEN_HIVE_PRIVACY_CLASSES:
            raise PermissionError("Refusing to enqueue non-derived/restricted payload into Hive outbox")
        now = self._clock()
        lamport = self._next_lamport()
        env = HiveEnvelope(
            event_id=event_id or f"hev_{uuid.uuid4().hex[:12]}",
            sender_node_id=self._identity.node_id,
            owner_id=self._identity.owner_id,
            kind=kind,
            payload=dict(payload),
            lamport_ts=lamport,
            sent_at=now,
            expires_at=now + max(1.0, float(ttl_s)),
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO hive_outbox(event_id, target_node_id, kind, envelope_json, lamport_ts, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (env.event_id, target_node_id, kind, json.dumps(env.to_dict(), sort_keys=True), lamport, now),
            )
        return env

    def on_message(self, kind: str, handler: Callable[[HiveEnvelope], Any]) -> Callable[[], None]:
        with self._lock:
            self._handlers.setdefault(kind, []).append(handler)

        def _unsub() -> None:
            with self._lock:
                arr = self._handlers.get(kind)
                if arr and handler in arr:
                    arr.remove(handler)

        return _unsub

    # ── Authenticated, idempotent inbox ingestion ───────────────────────
    def receive(self, envelope: HiveEnvelope) -> dict[str, Any]:
        """Verify peer enrollment, revocation, signature, expiry, policy, and deduplicate by event_id."""
        now = self._clock()
        if envelope.kind not in ALLOWED_HIVE_KINDS:
            return {"ok": False, "accepted": False, "reason": f"forbidden_kind:{envelope.kind}"}
        if envelope.owner_id != self._identity.owner_id:
            return {"ok": False, "accepted": False, "reason": "owner_mismatch"}
        peer = self._get_peer_record(envelope.sender_node_id)
        if peer is None:
            return {"ok": False, "accepted": False, "reason": "unknown_peer"}
        if peer["revoked"]:
            return {"ok": False, "accepted": False, "reason": "peer_revoked"}
        if not verify_envelope_signature(envelope, peer["shared_secret"]):
            return {"ok": False, "accepted": False, "reason": "invalid_signature"}
        exp = float(envelope.expires_at)
        if not math.isfinite(exp) or now > exp:
            return {"ok": False, "accepted": False, "reason": "envelope_expired"}

        # Scope enforcement per message kind
        required_scope = {
            "observation": "observe",
            "memory_delta": "sync",
            "task_delegate": "delegate",
            "lease": "delegate",
            "estop_alert": "observe",
            "heartbeat": "observe",
        }.get(envelope.kind, "sync")
        if required_scope not in peer["scopes"]:
            return {"ok": False, "accepted": False, "reason": f"missing_scope:{required_scope}"}

        if str(envelope.payload.get("privacy_class") or "derived").strip().lower() in FORBIDDEN_HIVE_PRIVACY_CLASSES:
            return {"ok": False, "accepted": False, "reason": "forbidden_privacy_class"}

        if self._local_policy_check is not None:
            allowed, deny_reason = self._local_policy_check(envelope)
            if not allowed:
                return {"ok": False, "accepted": False, "reason": f"local_policy_denied:{deny_reason}"}

        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE hive_peers SET last_seen_at = ? WHERE node_id = ?",
                (now, envelope.sender_node_id),
            )
            cur = conn.execute(
                "INSERT OR IGNORE INTO hive_inbox(sender_node_id, event_id, kind, lamport_ts, payload_json, received_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    envelope.sender_node_id,
                    envelope.event_id,
                    envelope.kind,
                    int(envelope.lamport_ts),
                    json.dumps(dict(envelope.payload), sort_keys=True),
                    now,
                ),
            )
            inserted = cur.rowcount > 0
            self._next_lamport(envelope.lamport_ts)
            handlers = list(self._handlers.get(envelope.kind, ())) + list(self._handlers.get("*", ()))

        if not inserted:
            return {"ok": True, "accepted": False, "duplicate": True, "event_id": envelope.event_id}

        for fn in handlers:
            try:
                fn(envelope)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return {"ok": True, "accepted": True, "duplicate": False, "event_id": envelope.event_id}

    def sync_to_peer(self, target_node: "HiveMeshNode") -> dict[str, Any]:
        """Deliver queued outbox envelopes to an enrolled target peer with cursor tracking and dedup."""
        peer_id = target_node.local_identity.node_id
        peer_rec = self._get_peer_record(peer_id)
        if peer_rec is None or peer_rec["revoked"]:
            return {"ok": False, "error": "peer_not_enrolled_or_revoked", "sent": 0}
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT last_sent_seq FROM hive_peer_cursors WHERE peer_node_id = ?",
                (peer_id,),
            ).fetchone()
            cursor = int(row[0]) if row else 0
            rows = conn.execute(
                "SELECT seq, envelope_json FROM hive_outbox "
                "WHERE seq > ? AND (target_node_id = '*' OR target_node_id = ?) "
                "ORDER BY seq ASC",
                (cursor, peer_id),
            ).fetchall()

        accepted = 0
        duplicates = 0
        rejected = 0
        last_reason = ""
        new_cursor = cursor
        cursor_blocked = False
        for seq, raw_json in rows:
            d = json.loads(raw_json)
            env = HiveEnvelope(
                event_id=d["event_id"],
                sender_node_id=d["sender_node_id"],
                owner_id=d["owner_id"],
                kind=d["kind"],
                payload=d["payload"],
                lamport_ts=int(d["lamport_ts"]),
                sent_at=float(d["sent_at"]),
                expires_at=float(d["expires_at"]),
            )
            signed = sign_envelope(env, peer_rec["shared_secret"])
            res = target_node.receive(signed)
            if res.get("accepted"):
                accepted += 1
                if not cursor_blocked:
                    new_cursor = max(new_cursor, int(seq))
            elif res.get("duplicate"):
                duplicates += 1
                if not cursor_blocked:
                    new_cursor = max(new_cursor, int(seq))
            else:
                rejected += 1
                last_reason = str(res.get("reason") or "rejected")
                if last_reason == "envelope_expired":
                    if not cursor_blocked:
                        new_cursor = max(new_cursor, int(seq))
                elif last_reason in ("peer_revoked", "unknown_peer", "invalid_signature"):
                    break
                else:
                    cursor_blocked = True

        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO hive_peer_cursors(peer_node_id, last_sent_seq) VALUES (?, ?) "
                "ON CONFLICT(peer_node_id) DO UPDATE SET last_sent_seq = excluded.last_sent_seq",
                (peer_id, new_cursor),
            )
        return {
            "ok": rejected == 0 or last_reason == "envelope_expired",
            "peer_node_id": peer_id,
            "accepted": accepted,
            "duplicates": duplicates,
            "rejected": rejected,
            "last_reason": last_reason,
            "cursor": new_cursor,
        }

    # ── Lease-fenced delegation & conflict arbitration ──────────────────
    def claim_lease(
        self,
        resource_id: str,
        *,
        ttl_s: float = 30.0,
        priority: int = 1,
        holder_node_id: str | None = None,
    ) -> dict[str, Any]:
        holder = str(holder_node_id or self._identity.node_id)
        if holder != self._identity.node_id:
            peer = self._get_peer_record(holder)
            if peer is None or peer["revoked"]:
                return {"ok": False, "error": "peer_not_enrolled_or_revoked"}
        now = self._clock()
        exp = now + max(1.0, float(ttl_s))
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT lease_id, holder_node_id, priority, generation, expires_at "
                "FROM hive_leases WHERE resource_id = ?",
                (resource_id,),
            ).fetchone()
            if row is not None:
                cur_lease_id, cur_holder, cur_prio, cur_gen, cur_exp = row
                if now < float(cur_exp) and cur_holder != holder:
                    if int(priority) <= int(cur_prio):
                        return {
                            "ok": False,
                            "error": f"lease_held_by:{cur_holder}",
                            "holder_node_id": cur_holder,
                            "expires_at": float(cur_exp),
                        }
                new_gen = int(cur_gen) + 1
            else:
                new_gen = 1
            lease = HiveLease(
                lease_id=f"lease_{uuid.uuid4().hex[:10]}",
                resource_id=resource_id,
                holder_node_id=holder,
                priority=int(priority),
                generation=new_gen,
                acquired_at=now,
                expires_at=exp,
            )
            conn.execute(
                """INSERT INTO hive_leases(
                    resource_id, lease_id, holder_node_id, priority, generation, acquired_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(resource_id) DO UPDATE SET
                    lease_id=excluded.lease_id,
                    holder_node_id=excluded.holder_node_id,
                    priority=excluded.priority,
                    generation=excluded.generation,
                    acquired_at=excluded.acquired_at,
                    expires_at=excluded.expires_at""",
                (
                    lease.resource_id,
                    lease.lease_id,
                    lease.holder_node_id,
                    lease.priority,
                    lease.generation,
                    lease.acquired_at,
                    lease.expires_at,
                ),
            )
            return {"ok": True, "lease": lease.to_dict()}

    def release_lease(self, resource_id: str, *, holder_node_id: str | None = None) -> dict[str, Any]:
        holder = str(holder_node_id or self._identity.node_id)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM hive_leases WHERE resource_id = ? AND holder_node_id = ?",
                (resource_id, holder),
            )
            return {"ok": cur.rowcount > 0, "resource_id": resource_id}

    def list_leases(self) -> list[dict[str, Any]]:
        now = self._clock()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM hive_leases WHERE expires_at <= ?", (now,))
            rows = conn.execute(
                "SELECT lease_id, resource_id, holder_node_id, priority, generation, acquired_at, expires_at "
                "FROM hive_leases ORDER BY resource_id ASC"
            ).fetchall()
        return [
            HiveLease(r[0], r[1], r[2], int(r[3]), int(r[4]), float(r[5]), float(r[6])).to_dict()
            for r in rows
        ]

    def inbox_events(self, *, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT sender_node_id, event_id, kind, lamport_ts, payload_json, received_at "
                    "FROM hive_inbox WHERE kind = ? ORDER BY received_at DESC LIMIT ?",
                    (kind, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT sender_node_id, event_id, kind, lamport_ts, payload_json, received_at "
                    "FROM hive_inbox ORDER BY received_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
        return [
            {
                "sender_node_id": r[0],
                "event_id": r[1],
                "kind": r[2],
                "lamport_ts": int(r[3]),
                "payload": json.loads(r[4] or "{}"),
                "received_at": float(r[5]),
            }
            for r in rows
        ]

    def status(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            outbox_cnt = int(conn.execute("SELECT COUNT(*) FROM hive_outbox").fetchone()[0])
            inbox_cnt = int(conn.execute("SELECT COUNT(*) FROM hive_inbox").fetchone()[0])
        return {
            "identity": self._identity.to_dict(),
            "peers": [p.to_dict() for p in self.peers(include_revoked=True)],
            "active_peer_count": len(self.peers(include_revoked=False)),
            "outbox_count": outbox_cnt,
            "inbox_count": inbox_cnt,
            "active_leases": self.list_leases(),
            "lamport_ts": self._lamport,
        }


__all__ = [
    "ALLOWED_HIVE_KINDS",
    "FORBIDDEN_HIVE_PRIVACY_CLASSES",
    "HiveLease",
    "HiveMeshNode",
    "sign_envelope",
    "verify_envelope_signature",
]
