"""Phase 3 Intelligence Management: connections, routing explainability, atomic usage/budget manager, and context planner.

Provider-neutral control layer:
- Separates subscription connections (ChatGPT, Grok, Gemini, Claude) from optional metered API keys
  and hardware-qualified local oMLX models.
- Enforces atomic SQLite reservations before cloud dispatch across all profiles and workers.
- Suspends exhausted accounts immediately and fails over only to eligible connected subscriptions;
  never auto-converts subscription traffic to paid metered API usage.
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SUPPORTED_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        "provider_id": "chatgpt",
        "label": "ChatGPT",
        "billing_kind": "subscription",
        "auth_method": "oauth_siwc",
        "docs_url": "https://developers.openai.com/siwc/token-sharing-open-source/sign-in",
        "capabilities": ["chat", "reasoning", "coding", "tools", "streaming"],
    },
    {
        "provider_id": "grok",
        "label": "Grok",
        "billing_kind": "subscription",
        "auth_method": "oauth",
        "capabilities": ["chat", "reasoning", "research", "tools", "streaming"],
    },
    {
        "provider_id": "gemini",
        "label": "Gemini",
        "billing_kind": "subscription",
        "auth_method": "oauth",
        "capabilities": ["chat", "reasoning", "coding", "multimodal", "tools", "streaming"],
    },
    {
        "provider_id": "google-ai-ultra",
        "label": "Google AI Ultra",
        "billing_kind": "subscription",
        "auth_method": "google_ai_plan",
        "capabilities": ["chat", "reasoning", "coding", "tools", "streaming"],
    },
    {
        "provider_id": "claude",
        "label": "Claude",
        "billing_kind": "subscription",
        "auth_method": "oauth",
        "capabilities": ["chat", "reasoning", "coding", "tools", "streaming"],
    },
    {
        "provider_id": "api_key",
        "label": "Metered API Keys (Optional)",
        "billing_kind": "metered_api",
        "auth_method": "api_key",
        "capabilities": ["chat", "reasoning", "coding", "tools", "streaming"],
    },
    {
        "provider_id": "omlx",
        "label": "Local Mac Intelligence (oMLX)",
        "billing_kind": "local",
        "auth_method": "local",
        "capabilities": ["audio", "video", "perception", "transcription", "identification", "lightweight"],
    },
)

LOCAL_FIRST_WORKLOADS = frozenset({
    "webcam",
    "microphone",
    "transcription",
    "scene_detection",
    "speaker_id",
    "routine_monitoring",
    "context_prep",
    "camera_event",
})

CLOUD_DEFAULT_WORKLOADS = frozenset({
    "conversation",
    "greeting",
    "planning",
    "coding",
    "research",
    "complex_tools",
})


@dataclass(frozen=True)
class ReservationDecision:
    allowed: bool
    reservation_id: str | None
    account_id: str | None
    provider_id: str | None
    billing_kind: str
    reason: str
    fallback_used: bool = False
    reset_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _suspended(row, now: float) -> bool:
    if float(row["suspended_until"] or 0) > now:
        return True
    if row["quota_remaining_pct"] is None or row["quota_remaining_pct"] > 0:
        return False
    return not row["quota_reset_at"] or float(row["quota_reset_at"]) > now


class IntelligenceUsageManager:
    """SQLite-backed atomic connection registry, quota/budget ledger, and failover coordinator."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS intelligence_connections (
                    provider_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    billing_kind TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'disconnected',
                    qualified INTEGER NOT NULL DEFAULT 0,
                    model_id TEXT NOT NULL DEFAULT '',
                    account_label TEXT NOT NULL DEFAULT '',
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    quota_remaining_pct REAL,
                    quota_reset_at REAL,
                    estimate_source TEXT NOT NULL DEFAULT 'local_estimate',
                    suspended_until REAL NOT NULL DEFAULT 0,
                    suspended_reason TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_policy (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    metered_enabled INTEGER NOT NULL DEFAULT 0,
                    daily_foreground_budget_usd REAL NOT NULL DEFAULT 0.0,
                    daily_autonomous_budget_usd REAL NOT NULL DEFAULT 0.0,
                    allow_subscription_failover INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    billing_kind TEXT NOT NULL,
                    workload TEXT NOT NULL,
                    is_autonomous INTEGER NOT NULL DEFAULT 0,
                    reserved_usd REAL NOT NULL DEFAULT 0.0,
                    actual_usd REAL NOT NULL DEFAULT 0.0,
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'reserved',
                    created_at REAL NOT NULL,
                    settled_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_res_day ON usage_reservations(created_at, state);
                """
            )
            now = time.time()
            conn.execute(
                """
                INSERT OR IGNORE INTO usage_policy
                (id, metered_enabled, daily_foreground_budget_usd, daily_autonomous_budget_usd, allow_subscription_failover, updated_at)
                VALUES (1, 0, 0.0, 0.0, 1, ?)
                """,
                (now,),
            )
            # Pre-release databases allowed clients to claim a successful connection.
            # Require a fresh server-side proof once, preserving history and spending caps.
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
                conn.execute("UPDATE intelligence_connections SET qualified = 0, status = 'disconnected'")
                conn.execute("PRAGMA user_version = 1")
            conn.execute("COMMIT")
            for spec in SUPPORTED_PROVIDERS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO intelligence_connections
                    (provider_id, label, billing_kind, status, qualified, capabilities_json, updated_at)
                    VALUES (?, ?, ?, 'disconnected', 0, ?, ?)
                    """,
                    (
                        spec["provider_id"],
                        spec["label"],
                        spec["billing_kind"],
                        json.dumps(spec["capabilities"]),
                        now,
                    ),
                )
        finally:
            conn.close()

    def get_policy(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM usage_policy WHERE id = 1").fetchone()
            return {
                "metered_enabled": bool(row["metered_enabled"]),
                "daily_foreground_budget_usd": float(row["daily_foreground_budget_usd"]),
                "daily_autonomous_budget_usd": float(row["daily_autonomous_budget_usd"]),
                "allow_subscription_failover": bool(row["allow_subscription_failover"]),
                "updated_at": float(row["updated_at"]),
            }
        finally:
            conn.close()

    def update_policy(
        self,
        *,
        metered_enabled: bool | None = None,
        daily_foreground_budget_usd: float | None = None,
        daily_autonomous_budget_usd: float | None = None,
        allow_subscription_failover: bool | None = None,
    ) -> dict[str, Any]:
        cur = self.get_policy()
        next_metered = cur["metered_enabled"] if metered_enabled is None else bool(metered_enabled)
        next_fg = cur["daily_foreground_budget_usd"] if daily_foreground_budget_usd is None else max(0.0, float(daily_foreground_budget_usd))
        next_auto = cur["daily_autonomous_budget_usd"] if daily_autonomous_budget_usd is None else max(0.0, float(daily_autonomous_budget_usd))
        next_failover = cur["allow_subscription_failover"] if allow_subscription_failover is None else bool(allow_subscription_failover)
        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                UPDATE usage_policy
                SET metered_enabled = ?, daily_foreground_budget_usd = ?,
                    daily_autonomous_budget_usd = ?, allow_subscription_failover = ?, updated_at = ?
                WHERE id = 1
                """,
                (int(next_metered), next_fg, next_auto, int(next_failover), now),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
        return self.get_policy()

    def upsert_connection(
        self,
        provider_id: str,
        *,
        status: str = "connected",
        qualified: bool = False,
        model_id: str = "",
        account_label: str = "",
        billing_kind: str | None = None,
        quota_remaining_pct: float | None = None,
        quota_reset_at: float | None = None,
        estimate_source: str = "local_estimate",
        preserve_suspension: bool = False,
    ) -> dict[str, Any]:
        pid = provider_id.strip().lower()
        spec = next((s for s in SUPPORTED_PROVIDERS if s["provider_id"] == pid), None)
        label = spec["label"] if spec else pid.title()
        bkind = billing_kind or (spec["billing_kind"] if spec else "metered_api")
        caps = json.dumps(spec["capabilities"]) if spec else "[]"
        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            susp_sql = (
                "suspended_until = CASE WHEN intelligence_connections.suspended_until > excluded.updated_at THEN intelligence_connections.suspended_until ELSE 0 END,\n"
                "                    suspended_reason = CASE WHEN intelligence_connections.suspended_until > excluded.updated_at THEN intelligence_connections.suspended_reason ELSE '' END,"
                if preserve_suspension
                else "suspended_until = 0,\n                    suspended_reason = '',"
            )
            conn.execute(
                f"""
                INSERT INTO intelligence_connections
                (provider_id, label, billing_kind, status, qualified, model_id, account_label,
                 capabilities_json, quota_remaining_pct, quota_reset_at, estimate_source,
                 suspended_until, suspended_reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    status = excluded.status,
                    qualified = excluded.qualified,
                    model_id = CASE WHEN excluded.model_id != '' THEN excluded.model_id ELSE intelligence_connections.model_id END,
                    account_label = CASE WHEN excluded.account_label != '' THEN excluded.account_label ELSE intelligence_connections.account_label END,
                    quota_remaining_pct = excluded.quota_remaining_pct,
                    quota_reset_at = excluded.quota_reset_at,
                    estimate_source = excluded.estimate_source,
                    {susp_sql}
                    updated_at = excluded.updated_at
                """,
                (pid, label, bkind, status, int(bool(qualified)), model_id, account_label, caps, quota_remaining_pct, quota_reset_at, estimate_source, now),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
        return self.get_connection(pid) or {}

    def disconnect(self, provider_id: str) -> bool:
        pid = provider_id.strip().lower()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE intelligence_connections
                SET status = 'disconnected', qualified = 0, suspended_until = 0, suspended_reason = '', updated_at = ?
                WHERE provider_id = ?
                """,
                (time.time(), pid),
            )
            conn.execute("COMMIT")
            return cur.rowcount > 0
        finally:
            conn.close()

    def _row_to_conn(self, row: sqlite3.Row, now: float) -> dict[str, Any]:
        suspended = _suspended(row, now)
        return {
            "provider_id": row["provider_id"],
            "label": row["label"],
            "billing_kind": row["billing_kind"],
            "status": "exhausted" if suspended else row["status"],
            "qualified": bool(row["qualified"]),
            "model_id": row["model_id"],
            "account_label": row["account_label"],
            "capabilities": json.loads(row["capabilities_json"] or "[]"),
            "quota_remaining_pct": row["quota_remaining_pct"],
            "quota_reset_at": row["quota_reset_at"],
            "estimate_source": row["estimate_source"],
            "suspended": suspended,
            "suspended_until": float(row["suspended_until"] or 0) if suspended and row["suspended_until"] else None,
            "suspended_reason": row["suspended_reason"] if suspended else "",
            "updated_at": float(row["updated_at"]),
        }

    def get_connection(self, provider_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM intelligence_connections WHERE provider_id = ?", (provider_id.strip().lower(),)).fetchone()
            return self._row_to_conn(row, time.time()) if row else None
        finally:
            conn.close()

    def list_connections(self, *, qualified_only: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        conn = self._connect()
        try:
            q = "SELECT * FROM intelligence_connections"
            if qualified_only:
                q += " WHERE qualified = 1 AND status = 'connected'"
            q += " ORDER BY CASE billing_kind WHEN 'subscription' THEN 0 WHEN 'local' THEN 1 ELSE 2 END, provider_id ASC"
            return [self._row_to_conn(r, now) for r in conn.execute(q).fetchall()]
        finally:
            conn.close()

    def mark_exhausted(self, provider_id: str, *, reset_at: float | None = None, reason: str = "allowance_exhausted") -> dict[str, Any] | None:
        pid = provider_id.strip().lower()
        now = time.time()
        until = float(reset_at) if reset_at and reset_at > now else 0.0
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                UPDATE intelligence_connections
                SET quota_remaining_pct = 0.0, quota_reset_at = ?, suspended_until = ?, suspended_reason = ?, updated_at = ?
                WHERE provider_id = ?
                """,
                (until or None, until, reason, now, pid),
            )
            conn.execute("COMMIT")
        finally:
            conn.close()
        return self.get_connection(pid)

    def _daily_spend(self, conn: sqlite3.Connection, *, is_autonomous: bool, billing_kind: str) -> float:
        since = time.time() - 86400.0
        row = conn.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN state = 'settled' THEN actual_usd ELSE reserved_usd END), 0.0) AS total
            FROM usage_reservations
            WHERE created_at >= ? AND billing_kind = ? AND is_autonomous = ? AND state IN ('reserved', 'settled')
            """,
            (since, billing_kind, int(bool(is_autonomous))),
        ).fetchone()
        return float(row["total"] or 0.0)

    def reserve(
        self,
        *,
        preferred_provider: str,
        workload: str = "conversation",
        profile_id: str = "default",
        request_id: str = "",
        estimated_cost_usd: float = 0.0,
        is_autonomous: bool = False,
        allow_failover: bool = True,
        verification: bool = False,
    ) -> ReservationDecision:
        """Atomically reserve allowance before dispatch; never auto-converts subscription to metered API."""
        now = time.time()
        pref = preferred_provider.strip().lower()
        req_id = request_id.strip() or f"req_{uuid.uuid4().hex[:10]}"
        est = max(0.0, float(estimated_cost_usd))

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM usage_reservations WHERE request_id = ?", (req_id,)).fetchone():
                conn.execute("ROLLBACK")
                return ReservationDecision(False, None, None, pref, "unknown", "duplicate_request")
            pol = conn.execute("SELECT * FROM usage_policy WHERE id = 1").fetchone()
            metered_enabled = bool(pol["metered_enabled"])
            fg_budget = float(pol["daily_foreground_budget_usd"])
            auto_budget = float(pol["daily_autonomous_budget_usd"])
            allow_failover = allow_failover and bool(pol["allow_subscription_failover"])

            rows = [dict(r) for r in conn.execute("SELECT * FROM intelligence_connections").fetchall()]
            by_id = {r["provider_id"]: r for r in rows}
            target = by_id.get(pref)

            def _is_eligible(row: dict[str, Any]) -> tuple[bool, str]:
                if row["provider_id"] == "google-ai-ultra" and is_autonomous:
                    return False, "personal_plan_requires_user"
                if verification and row["provider_id"] == "chatgpt" and row["billing_kind"] == "subscription":
                    # Only an explicit sign-in check can retry a pause without a known reset.
                    if float(row["suspended_until"] or 0) > now:
                        return False, "account_exhausted_suspended"
                    return True, "verification"
                if row["status"] != "connected" or not bool(row["qualified"]):
                    return False, "provider_not_qualified"
                if _suspended(row, now):
                    return False, "account_exhausted_suspended"
                if row["billing_kind"] == "metered_api":
                    if not metered_enabled:
                        return False, "metered_spending_disabled"
                    if est <= 0 or not math.isfinite(est):
                        return False, "estimated_cost_required"
                    limit = auto_budget if is_autonomous else fg_budget
                    spent = self._daily_spend(conn, is_autonomous=is_autonomous, billing_kind="metered_api")
                    if limit <= 0.0 or (spent + est) > limit:
                        return False, "metered_budget_exceeded"
                return True, "ok"

            chosen: dict[str, Any] | None = None
            fallback_used = False
            last_reason = "unknown_provider"
            reset_at: float | None = None

            if target is not None:
                ok, reason = _is_eligible(target)
                if ok:
                    chosen = target
                else:
                    last_reason = reason
                    reset_at = float(target["suspended_until"]) if float(target["suspended_until"] or 0) > now else None
                    # Subscription failover ONLY switches to another eligible subscription (never metered_api!)
                    if target["billing_kind"] == "subscription" and allow_failover:
                        for cand in rows:
                            if cand["provider_id"] in (pref, "google-ai-ultra") or cand["billing_kind"] != "subscription":
                                continue
                            cok, _ = _is_eligible(cand)
                            if cok:
                                chosen = cand
                                fallback_used = True
                                break

            if chosen is None:
                conn.execute("ROLLBACK")
                return ReservationDecision(
                    allowed=False,
                    reservation_id=None,
                    account_id=target["account_label"] if target else None,
                    provider_id=pref,
                    billing_kind=target["billing_kind"] if target else "unknown",
                    reason=last_reason,
                    fallback_used=False,
                    reset_at=reset_at,
                )

            res_id = f"res_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO usage_reservations
                (reservation_id, request_id, profile_id, provider_id, billing_kind, workload,
                 is_autonomous, reserved_usd, actual_usd, state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'reserved', ?)
                """,
                (res_id, req_id, profile_id, chosen["provider_id"], chosen["billing_kind"], workload, int(bool(is_autonomous)), est, now),
            )
            conn.execute("COMMIT")
            return ReservationDecision(
                allowed=True,
                reservation_id=res_id,
                account_id=chosen["account_label"] or chosen["provider_id"],
                provider_id=chosen["provider_id"],
                billing_kind=chosen["billing_kind"],
                reason="failover_subscription_selected" if fallback_used else "reserved",
                fallback_used=fallback_used,
            )
        finally:
            conn.close()

    def settle(
        self,
        reservation_id: str,
        *,
        actual_cost_usd: float = 0.0,
        tokens_in: int = 0,
        tokens_out: int = 0,
        exhausted: bool = False,
        reset_at: float | None = None,
        cancelled: bool = False,
    ) -> dict[str, Any] | None:
        now = time.time()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM usage_reservations WHERE reservation_id = ?", (reservation_id,)).fetchone()
            if row is None or row["state"] != "reserved":
                conn.execute("ROLLBACK")
                return None
            new_state = "released" if (cancelled or exhausted) else "settled"
            conn.execute(
                """
                UPDATE usage_reservations
                SET state = ?, actual_usd = ?, tokens_in = ?, tokens_out = ?, settled_at = ?
                WHERE reservation_id = ?
                """,
                (new_state, max(0.0, float(actual_cost_usd)), int(tokens_in), int(tokens_out), now, reservation_id),
            )
            if exhausted:
                # Make the rejection visible in the same transaction as settlement.
                until = float(reset_at) if reset_at and reset_at > now else None
                conn.execute(
                    """UPDATE intelligence_connections SET quota_remaining_pct=0, quota_reset_at=?,
                       suspended_until=?, suspended_reason='provider_quota_exhausted', updated_at=?
                       WHERE provider_id=?""", (until, until or 0, now, row["provider_id"]),
                )
            conn.execute("COMMIT")
        finally:
            conn.close()
        return {"reservation_id": reservation_id, "state": new_state, "exhausted": exhausted}

    def usage_summary(self) -> dict[str, Any]:
        since = time.time() - 86400.0
        conn = self._connect()
        try:
            totals = conn.execute(
                """
                SELECT provider_id, billing_kind,
                       COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(CASE WHEN state = 'settled' THEN actual_usd ELSE reserved_usd END), 0.0) AS spend_usd
                FROM usage_reservations
                WHERE created_at >= ? AND state IN ('reserved', 'settled')
                GROUP BY provider_id, billing_kind
                """,
                (since,),
            ).fetchall()
            active_res = conn.execute("SELECT COUNT(*) AS c FROM usage_reservations WHERE state = 'reserved'").fetchone()
            connections = self.list_connections()
            by_provider = [dict(r) for r in totals]
            return {
                "window_hours": 24,
                "active_reservations": int(active_res["c"] or 0),
                "policy": self.get_policy(),
                "connections": connections,
                "by_provider": by_provider,
                "pool_advisories": evaluate_subscription_pools(connections, by_provider),
            }
        finally:
            conn.close()


def evaluate_subscription_pools(
    connections: list[dict[str, Any]],
    usage_by_provider: list[dict[str, Any]] | None = None,
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Compute honest, deterministic quota health & tier-fit advisories across subscription pools."""
    ts = time.time() if now is None else float(now)
    usage_map = {str(u.get("provider_id") or ""): u for u in (usage_by_provider or [])}
    subs = [c for c in connections if str(c.get("billing_kind") or "") == "subscription"]
    healthy_alts = sorted(
        (
            c
            for c in subs
            if c.get("status") == "connected"
            and not c.get("suspended")
            and isinstance(c.get("quota_remaining_pct"), (int, float))
            and float(c["quota_remaining_pct"]) >= 40.0
        ),
        key=lambda c: float(c["quota_remaining_pct"]),
        reverse=True,
    )
    advisories: list[dict[str, Any]] = []
    for conn in subs:
        pid = str(conn.get("provider_id") or "")
        label = str(conn.get("label") or pid)
        connected = conn.get("status") == "connected"
        suspended = bool(conn.get("suspended"))
        pct_raw = conn.get("quota_remaining_pct")
        pct = float(pct_raw) if isinstance(pct_raw, (int, float)) else None
        reset_raw = conn.get("quota_reset_at")
        reset_at = float(reset_raw) if isinstance(reset_raw, (int, float)) and reset_raw > 0 else None
        hours_to_reset = ((reset_at - ts) / 3600.0) if reset_at and reset_at > ts else None
        u = usage_map.get(pid, {})
        req_24h = int(u.get("requests") or 0)
        tok_24h = int(u.get("tokens_in") or 0) + int(u.get("tokens_out") or 0)
        alt = next((c for c in healthy_alts if c.get("provider_id") != pid), None)
        alt_hint = f"{alt['label']} ({round(float(alt['quota_remaining_pct']))}% left)" if alt else "local oMLX"

        if not connected:
            status = "disconnected"
            rec = f"Not connected. Sign in to include {label} in subscription failover and pool monitoring."
        elif suspended or (pct is not None and pct <= 0.0):
            status = "exhausted"
            rec = f"Pool exhausted until reset — route active work to {alt_hint}, or upgrade this tier if limits hit regularly."
        elif pct is None:
            status = "unverified"
            rec = f"Connected ({conn.get('model_id') or pid}), but live remaining allowance is not reported by this provider."
        elif pct <= 30.0:
            status = "low"
            rec = f"Running low ({pct:.0f}% left) — save for high-value tasks and route routine turns to {alt_hint}."
        elif (pct >= 85.0 and hours_to_reset is not None and hours_to_reset <= 48.0) or (pct >= 95.0 and req_24h == 0):
            status = "underutilized"
            rec = f"Plenty of unused headroom ({pct:.0f}% left) — route more daily work here or consider if a lower tier fits your usage."
        else:
            status = "balanced"
            rec = f"Healthy utilization ({pct:.0f}% left) — current plan tier is well-matched to your workload."

        advisories.append(
            {
                "provider_id": pid,
                "label": label,
                "status": status,
                "remaining_percent": round(pct, 1) if pct is not None else None,
                "resets_at": reset_at,
                "requests_24h": req_24h,
                "tokens_24h": tok_24h,
                "recommendation": rec,
            }
        )
    return advisories


def explain_model_route(
    manager: IntelligenceUsageManager,
    *,
    workload: str = "conversation",
    privacy_local_only: bool = False,
    override_provider: str = "",
) -> dict[str, Any]:
    """Explain automatic model selection, restrictions, and estimated usage (Phase 3B)."""
    wl = (workload or "conversation").strip().lower()
    conns = [c for c in manager.list_connections(qualified_only=True) if not c["suspended"]]
    by_id = {c["provider_id"]: c for c in conns}
    local_conn = by_id.get("omlx")
    subs = [c for c in conns if c["billing_kind"] == "subscription" and c["qualified"] and not c["suspended"]]

    if privacy_local_only or wl in LOCAL_FIRST_WORKLOADS:
        selected = local_conn if (local_conn and local_conn["qualified"]) else None
        return {
            "workload": wl,
            "execution_tier": "local",
            "selected_provider": "omlx" if selected else None,
            "selected_model": selected["model_id"] if selected else None,
            "reason": "Local perception/privacy workload routed on-device via oMLX.",
            "restrictions": ["raw_media_local_only", "max_one_heavy_resident_32gb"],
            "estimated_cost_usd": 0.0,
            "billing_kind": "local",
            "available": bool(selected),
        }

    if override_provider:
        ov = by_id.get(override_provider.strip().lower())
        if ov and ov["billing_kind"] == "metered_api" and not manager.get_policy()["metered_enabled"]:
            ov = None
        if ov and ov["qualified"] and not ov["suspended"]:
            return {
                "workload": wl,
                "execution_tier": "local" if ov["billing_kind"] == "local" else "cloud",
                "selected_provider": ov["provider_id"],
                "selected_model": ov["model_id"] or ov["provider_id"],
                "reason": f"User override selected {ov['label']}.",
                "restrictions": [],
                "estimated_cost_usd": 0.0 if ov["billing_kind"] != "metered_api" else 0.02,
                "billing_kind": ov["billing_kind"],
                "available": True,
            }

    if subs:
        chosen = subs[0]
        return {
            "workload": wl,
            "execution_tier": "cloud",
            "selected_provider": chosen["provider_id"],
            "selected_model": chosen["model_id"] or f"{chosen['provider_id']}:default",
            "reason": f"Cloud-by-default routing selected qualified subscription {chosen['label']}.",
            "restrictions": ["no_auto_conversion_to_metered_api"],
            "estimated_cost_usd": 0.0,
            "billing_kind": "subscription",
            "available": True,
            "fallback_subscriptions": [c["provider_id"] for c in subs[1:]],
        }

    return {
        "workload": wl,
        "execution_tier": "local_fallback",
        "selected_provider": "omlx" if local_conn else None,
        "selected_model": local_conn["model_id"] if local_conn else None,
        "reason": "No qualified cloud subscription available; falling back to local oMLX or pausing cloud-only work.",
        "restrictions": ["cloud_unavailable", "no_auto_conversion_to_metered_api"],
        "estimated_cost_usd": 0.0,
        "billing_kind": "local",
        "available": bool(local_conn),
    }


def plan_context_budget(
    *,
    workload: str,
    messages: list[dict[str, Any]],
    active_objectives: list[str] | None = None,
    corrections: list[str] | None = None,
    model_id: str = "",
) -> dict[str, Any]:
    """Right-size context window, tool scope, and preserved objectives per workload (Phase 3D)."""
    wl = (workload or "conversation").strip().lower()
    budgets = {
        "greeting": {"max_history": 4, "include_full_tools": False, "max_context_tokens": 2048},
        "camera_event": {"max_history": 6, "include_full_tools": False, "max_context_tokens": 4096},
        "conversation": {"max_history": 24, "include_full_tools": True, "max_context_tokens": 16384},
        "coding": {"max_history": 40, "include_full_tools": True, "max_context_tokens": 65536},
        "research": {"max_history": 32, "include_full_tools": True, "max_context_tokens": 32768},
    }
    cfg = budgets.get(wl, budgets["conversation"])
    keep = messages[-cfg["max_history"]:]
    summarized_count = max(0, len(messages) - len(keep))
    return {
        "workload": wl,
        "model_id": model_id,
        "kept_messages": len(keep),
        "summarized_older_messages": summarized_count,
        "include_full_tools": cfg["include_full_tools"],
        "max_context_tokens": cfg["max_context_tokens"],
        "preserved_objectives": list(active_objectives or []),
        "preserved_corrections": list(corrections or []),
    }
