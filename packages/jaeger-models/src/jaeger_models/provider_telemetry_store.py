"""Provider telemetry persistence: the embedded SQLite WAL usage ledger and risk-card store.

Split out of ``provider_telemetry.py`` (backend audit F-1). Import ``ModelUsageLedger``
from ``jaeger_models.provider_telemetry``, which re-exports it.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any, Mapping

from .provider_telemetry_summary import ModelUsageSummaryMixin, RateLimitSnapshot, estimate_model_pricing

logger = logging.getLogger(__name__)


def _facade_attr(name: str, default: Any) -> Any:
    """Resolve a public name through the ``provider_telemetry`` facade.

    Callers (and tests) that patch ``jaeger_models.provider_telemetry.<name>`` keep
    affecting the ledger exactly as when everything lived in that one module.
    """
    facade = sys.modules.get(__package__ + ".provider_telemetry")
    return getattr(facade, name, default) if facade is not None else default


class ModelUsageLedger(ModelUsageSummaryMixin):
    """Embedded SQLite WAL ledger tracking per-model token burn, USD cost, latency & rate limits."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS model_usage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    model_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    ttft_ms INTEGER NOT NULL DEFAULT 0,
                    tps REAL NOT NULL DEFAULT 0.0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                    http_status INTEGER NOT NULL DEFAULT 200,
                    rate_limited INTEGER NOT NULL DEFAULT 0,
                    rate_limit_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_model_ts
                    ON model_usage_events(model_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS usage_attribution (
                    event_id INTEGER UNIQUE REFERENCES model_usage_events(id) ON DELETE CASCADE,
                    created_at REAL NOT NULL, origin TEXT NOT NULL, reason TEXT NOT NULL,
                    assignment_id TEXT NOT NULL, attempted_provider TEXT, served_provider TEXT,
                    fallback INTEGER NOT NULL, outcome TEXT NOT NULL, duration_ms INTEGER NOT NULL,
                    CHECK ((event_id IS NULL) = (outcome = 'native_skip'))
                );
                CREATE TABLE IF NOT EXISTS model_risk_cards (
                    model_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    card_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )

    def record_native_skip(self, *, origin: str, reason: str, assignment_id: str, duration_ms: int) -> None:
        # Never inflate model call counts, health statistics or spend for native work.
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO usage_attribution
                   (created_at, origin, reason, assignment_id, fallback, outcome, duration_ms)
                   VALUES (?, ?, ?, ?, 0, 'native_skip', ?)""",
                (time.time(), origin, reason, assignment_id, max(0, duration_ms)),
            )

    def record_call(
        self,
        *,
        model_id: str,
        provider: str,
        prompt_tokens: int = 0,
        cached_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_tokens: int = 0,
        latency_ms: int = 0,
        ttft_ms: int = 0,
        tps: float = 0.0,
        estimated_cost_usd: float | None = None,
        http_status: int = 200,
        rate_limit: RateLimitSnapshot | Mapping[str, Any] | None = None,
        now: float | None = None,
        client: Any = None,
        origin: str = "unknown",
        reason: str = "unknown",
        assignment_id: str = "",
        attempted_provider: str = "",
        provider_confirmed: bool = True,
        fallback: bool = False,
        outcome: str = "",
    ) -> dict[str, Any]:
        """Append one usage event.

        ``client`` (the live model client the call went through) lets the derived cost
        and provider come from the endpoint actually used rather than the model-id
        string, so a hosted call whose request name lost its ``:cloud`` marker is still
        priced as cloud spend. Without it, only the supplied ID and provider are available.
        """
        ts = time.time() if now is None else float(now)
        pricing = _facade_attr("estimate_model_pricing", estimate_model_pricing)(
            model_id, provider=provider, client=client
        )
        provider = pricing.provider
        if estimated_cost_usd is None:
            estimated_cost_usd = pricing.estimate_turn_cost_usd(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens + reasoning_tokens,
                cached_tokens=cached_tokens,
            )
        rl_dict = (
            rate_limit.to_dict()
            if isinstance(rate_limit, _facade_attr("RateLimitSnapshot", RateLimitSnapshot))
            else dict(rate_limit or {})
        )
        rate_limited = 1 if (http_status == 429 or rl_dict.get("low_headroom")) else 0
        with self._lock, self._connect() as conn:
            event = conn.execute(
                """
                INSERT INTO model_usage_events (
                    model_id, provider, prompt_tokens, cached_tokens, completion_tokens,
                    reasoning_tokens, latency_ms, ttft_ms, tps, estimated_cost_usd,
                    http_status, rate_limited, rate_limit_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(model_id),
                    str(provider),
                    int(prompt_tokens),
                    int(cached_tokens),
                    int(completion_tokens),
                    int(reasoning_tokens),
                    int(latency_ms),
                    int(ttft_ms),
                    float(tps),
                    float(estimated_cost_usd),
                    int(http_status),
                    rate_limited,
                    json.dumps(rl_dict, ensure_ascii=True),
                    ts,
                ),
            )
            status = outcome or ("success" if 200 <= http_status < 300 else "failed")
            conn.execute(
                """INSERT INTO usage_attribution
                   (event_id, created_at, origin, reason, assignment_id, attempted_provider,
                    served_provider, fallback, outcome, duration_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (event.lastrowid, ts, origin, reason, assignment_id, attempted_provider or provider,
                 provider if status == "success" and provider_confirmed else None, int(fallback), status, latency_ms),
            )
        return {
            "model_id": model_id,
            "provider": provider,
            "estimated_cost_usd": round(float(estimated_cost_usd), 6),
            "rate_limited": bool(rate_limited),
        }

    def save_risk_card(self, model_id: str, provider: str, card: Mapping[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO model_risk_cards (model_id, provider, card_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(model_id) DO UPDATE SET
                    provider = excluded.provider,
                    card_json = excluded.card_json,
                    updated_at = excluded.updated_at
                """,
                (str(model_id), str(provider), json.dumps(dict(card), ensure_ascii=True), time.time()),
            )

    def get_risk_card(self, model_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT card_json, updated_at FROM model_risk_cards WHERE model_id = ?",
                (str(model_id),),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["card_json"])
            data["stored_at"] = row["updated_at"]
            return data
        except json.JSONDecodeError:
            logger.debug("stored risk card for %s is not valid JSON", model_id)
            return None

    def list_risk_cards(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT card_json, updated_at FROM model_risk_cards ORDER BY updated_at DESC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(row["card_json"])
                data["stored_at"] = row["updated_at"]
                out.append(data)
            except json.JSONDecodeError:
                logger.debug("skipping stored risk card that is not valid JSON")
                continue
        return out


