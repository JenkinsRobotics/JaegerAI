"""Safe, fail-closed Nexus Settings -> Providers tab read & action handlers.

Persists non-secret custom provider endpoints and local UI disconnect markers in
SQLite WAL (`nexus_provider_endpoints` / `nexus_provider_state`). Never accepts,
stores, or returns API keys, tokens, or credentials.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from .store import GatewayStore

logger = logging.getLogger(__name__)

SENSITIVE_KEY_RE = re.compile(
    r"password|secret|token|credential|api[_-]?key|private[_-]?key|authorization",
    re.IGNORECASE,
)
PROVIDER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,63}$")
ENDPOINT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")

SUPPORTED_PROVIDER_ACTIONS: frozenset[str] = frozenset({
    "connect",
    "disconnect",
    "sign_out",
    "manage_key",
    "add_endpoint",
    "edit_endpoint",
    "delete_endpoint",
})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nexus_provider_endpoints (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'openai_compatible',
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS nexus_provider_state (
    provider_id TEXT PRIMARY KEY,
    disconnected INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
"""

_DEFAULT_PROVIDERS: tuple[dict[str, Any], ...] = (
    {"id": "openai", "label": "OpenAI", "flow": "api_key", "inherited": False, "split_sign_out": False},
    {"id": "anthropic", "label": "Anthropic", "flow": "api_key", "inherited": False, "split_sign_out": False},
    {"id": "gemini", "label": "Google Gemini", "flow": "api_key", "inherited": False, "split_sign_out": False},
    {"id": "openrouter", "label": "OpenRouter", "flow": "api_key", "inherited": False, "split_sign_out": False},
    {"id": "xai", "label": "xAI Grok", "flow": "api_key", "inherited": False, "split_sign_out": False},
    {"id": "omlx_local", "label": "oMLX (Local)", "flow": "local", "inherited": True, "split_sign_out": False},
    {"id": "ollama", "label": "Ollama (Local)", "flow": "local", "inherited": True, "split_sign_out": False},
)


def _has_sensitive_key(value: Any) -> bool:
    if isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str) and SENSITIVE_KEY_RE.search(k):
                return True
            if _has_sensitive_key(v):
                return True
    elif isinstance(value, list):
        return any(_has_sensitive_key(item) for item in value)
    return False


def _ensure_tables(store: GatewayStore) -> None:
    with store._connect() as conn:
        conn.executescript(_SCHEMA)


def _sanitize_url(raw: Any, *, required: bool = True) -> str:
    if raw is None or raw == "":
        if required:
            raise ValueError("base_url must be a valid http(s) URL")
        return ""
    if not isinstance(raw, str):
        raise ValueError("base_url must be a string")
    url = raw.strip()
    if len(url) > 512:
        raise ValueError("base_url exceeds maximum length")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError("base_url must use http:// or https:// with a valid host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("base_url must not contain embedded credentials")
    return url


def _sanitize_provider_id(raw: Any) -> str:
    if not isinstance(raw, str) or not PROVIDER_ID_RE.match(raw.strip()):
        raise ValueError("provider must be a valid provider id")
    return raw.strip()


def _sanitize_endpoint_id(raw: Any, *, allow_generate: bool = False) -> str:
    if raw is None or raw == "":
        if allow_generate:
            return f"ep_{uuid.uuid4().hex[:10]}"
        raise ValueError("endpoint id is required")
    if not isinstance(raw, str) or not ENDPOINT_ID_RE.match(raw.strip()):
        raise ValueError("endpoint id must be a valid identifier")
    return raw.strip()


def _sanitize_endpoint_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("endpoint name must be a non-empty string")
    name = raw.strip()
    if len(name) > 120:
        raise ValueError("endpoint name exceeds 120 characters")
    return name


def _table_exists(store: Any, table_name: str) -> bool:
    if store is None or not hasattr(store, "_connect"):
        return False
    try:
        with store._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            return row is not None
    except Exception:
        logger.debug("Failed checking table %s existence", table_name, exc_info=True)
        return False


def get_disconnected_providers(store: Any) -> set[str]:
    """Return provider IDs marked disconnected in `nexus_provider_state` without mutating the DB."""
    if not _table_exists(store, "nexus_provider_state"):
        return set()
    try:
        with store._connect() as conn:
            rows = conn.execute(
                "SELECT provider_id FROM nexus_provider_state WHERE disconnected = 1"
            ).fetchall()
        return {str(r[0]) for r in rows if r and r[0]}
    except Exception:
        logger.debug("Failed reading nexus_provider_state", exc_info=True)
        return set()


def list_provider_endpoints(store: Any, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    """Return saved custom endpoints from `nexus_provider_endpoints` without mutating the DB."""
    if not _table_exists(store, "nexus_provider_endpoints"):
        return []
    try:
        sql = (
            "SELECT id, name, base_url, provider, enabled, updated_at "
            "FROM nexus_provider_endpoints"
            + (" WHERE enabled = 1" if enabled_only else "")
            + " ORDER BY name ASC, id ASC"
        )
        with store._connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [
            {
                "id": str(r[0]),
                "name": str(r[1]),
                "base_url": str(r[2]),
                "provider": str(r[3] or "openai_compatible"),
                "enabled": bool(r[4]),
                "updated_at": float(r[5]),
            }
            for r in rows
        ]
    except Exception:
        logger.debug("Failed reading nexus_provider_endpoints", exc_info=True)
        return []


def _list_endpoints(store: GatewayStore) -> list[dict[str, Any]]:
    _ensure_tables(store)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT id, name, base_url, provider, enabled, updated_at FROM nexus_provider_endpoints ORDER BY name ASC, id ASC"
        ).fetchall()
    return [
        {
            "id": str(r[0]),
            "name": str(r[1]),
            "base_url": str(r[2]),
            "provider": str(r[3] or "openai_compatible"),
            "enabled": bool(r[4]),
            "updated_at": float(r[5]),
        }
        for r in rows
    ]


def _disconnected_providers(store: GatewayStore) -> set[str]:
    _ensure_tables(store)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT provider_id FROM nexus_provider_state WHERE disconnected = 1"
        ).fetchall()
    return {str(r[0]) for r in rows}


def _set_provider_disconnected(store: GatewayStore, provider_id: str, disconnected: bool) -> None:
    _ensure_tables(store)
    now = time.time()
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO nexus_provider_state (provider_id, disconnected, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(provider_id) DO UPDATE SET disconnected = excluded.disconnected, updated_at = excluded.updated_at
            """,
            (provider_id, 1 if disconnected else 0, now),
        )


def _safe_base_url_or_empty(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    try:
        return _sanitize_url(raw, required=False)
    except ValueError:
        logger.debug("Ignoring invalid provider base_url", exc_info=True)
        return ""


def _sanitize_provider_row(raw: Mapping[str, Any], disconnected_ids: set[str]) -> dict[str, Any] | None:
    pid = str(raw.get("id") or raw.get("provider") or "").strip()
    if not pid:
        return None
    label = str(raw.get("label") or raw.get("name") or pid).strip()
    key_configured = bool(
        raw.get("key_configured")
        if "key_configured" in raw
        else raw.get("configured", raw.get("has_api_key", False))
    )
    raw_connected = raw.get("connected")
    if isinstance(raw_connected, bool):
        connected = raw_connected and (pid not in disconnected_ids)
    else:
        connected = bool(raw.get("available", key_configured)) and (pid not in disconnected_ids)
    flow = str(raw.get("flow") or ("local" if pid.startswith(("ollama", "omlx", "local_")) else "api_key")).strip()
    inherited = bool(raw.get("inherited", flow in ("local", "external")))
    split_sign_out = bool(raw.get("split_sign_out", flow == "oauth"))
    entry: dict[str, Any] = {
        "id": pid,
        "label": label,
        "connected": connected,
        "key_configured": key_configured,
        "flow": flow,
        "inherited": inherited,
        "split_sign_out": split_sign_out,
    }
    if pid == "google-ai-ultra":
        entry["plan_ready"] = raw.get("plan_ready") is True
    base_url = _safe_base_url_or_empty(raw.get("base_url"))
    if base_url:
        entry["base_url"] = base_url
    billing_kind = str(raw.get("billing_kind") or "").strip()
    if billing_kind:
        entry["billing_kind"] = billing_kind
    pct = raw.get("quota_remaining_pct")
    if isinstance(pct, (int, float)) and not isinstance(pct, bool) and 0.0 <= float(pct) <= 100.0:
        entry["quota_remaining_pct"] = round(float(pct), 1)
    reset_at = raw.get("quota_reset_at")
    if isinstance(reset_at, (int, float)) and not isinstance(reset_at, bool) and float(reset_at) > 0.0:
        entry["quota_reset_at"] = float(reset_at)
    advisory = str(raw.get("plan_advisory") or "").strip()
    if advisory and not SENSITIVE_KEY_RE.search(advisory):
        entry["plan_advisory"] = advisory[:240]
    return entry


def _collect_providers(
    store: GatewayStore,
    *,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    disconnected_ids = _disconnected_providers(store)
    by_id: dict[str, dict[str, Any]] = {}
    if callable(model_providers_getter):
        try:
            payload = model_providers_getter() or {}
            raw_list = payload.get("providers") if isinstance(payload, Mapping) else None
            if isinstance(raw_list, list):
                for row in raw_list:
                    if isinstance(row, Mapping) and not row.get("custom_endpoint"):
                        sanitized = _sanitize_provider_row(row, disconnected_ids)
                        if sanitized is not None:
                            by_id[sanitized["id"]] = sanitized
        except Exception:
            logger.debug("model_providers_getter failed during settings read", exc_info=True)
    if not by_id:
        for base in _DEFAULT_PROVIDERS:
            pid = base["id"]
            by_id[pid] = {
                "id": pid,
                "label": base["label"],
                "connected": False,
                "key_configured": False,
                "flow": base["flow"],
                "inherited": base["inherited"],
                "split_sign_out": base["split_sign_out"],
            }
    plan = by_id.get("google-ai-ultra")
    if plan and plan.get("connected") and plan.get("plan_ready"):
        from jaeger_models.ultra_oauth import display_account

        account = display_account(store.db_path.parent)
        if account:
            plan["plan_account"] = account
    return sorted(by_id.values(), key=lambda p: (not p["connected"], p["label"].lower()))


def read_providers_settings(
    store: GatewayStore,
    *,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return safe, non-secret provider statuses and persisted custom endpoints."""
    return {
        "ok": True,
        "providers": _collect_providers(store, model_providers_getter=model_providers_getter),
        "endpoints": _list_endpoints(store),
    }


def handle_providers_action(
    store: GatewayStore,
    action: str,
    data: Mapping[str, Any],
    *,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute one validated, fail-closed `settings.action('providers', ...)` command."""
    if action not in SUPPORTED_PROVIDER_ACTIONS:
        raise ValueError("Unsupported providers action")
    if not isinstance(data, Mapping):
        raise ValueError("Invalid providers action input")
    if _has_sensitive_key(data):
        raise ValueError("Secrets and API keys cannot be sent to the providers settings tab")

    if str(data.get("provider", "")).strip() == "google-ai-ultra":
        from jaeger_models.google_ai_ultra import ULTRA_UNAVAILABLE

        raise ValueError(ULTRA_UNAVAILABLE)

    if action == "connect":
        allowed = {"provider"}
        if not set(data.keys()) <= allowed:
            raise ValueError("Unexpected fields for connect action")
        pid = _sanitize_provider_id(data.get("provider"))
        _set_provider_disconnected(store, pid, False)
        providers = _collect_providers(store, model_providers_getter=model_providers_getter)
        match = next((p for p in providers if p["id"] == pid), None)
        connected = bool(match["connected"]) if match else False
        return {
            "ok": True,
            "action": "connect",
            "provider": pid,
            "connected": connected,
            "available": connected,
            "message": (
                f"{pid} is already connected."
                if connected
                else f"Complete sign-in for {pid} via the provider OAuth flow or CLI outside this tab."
            ),
            "providers": providers,
            "endpoints": _list_endpoints(store),
        }

    if action in ("disconnect", "sign_out"):
        allowed = {"provider"}
        if not set(data.keys()) <= allowed:
            raise ValueError(f"Unexpected fields for {action} action")
        pid = _sanitize_provider_id(data.get("provider"))
        _set_provider_disconnected(store, pid, True)
        return {
            "ok": True,
            "action": action,
            "provider": pid,
            "connected": False,
            "available": True,
            "revoked": False,
            "message": f"Cleared local connection state for {pid}; revoke remote provider tokens externally if needed.",
            "providers": _collect_providers(store, model_providers_getter=model_providers_getter),
            "endpoints": _list_endpoints(store),
        }

    if action == "manage_key":
        allowed = {"provider"}
        if not set(data.keys()) <= allowed:
            raise ValueError("Unexpected fields for manage_key action")
        pid = _sanitize_provider_id(data.get("provider"))
        providers = _collect_providers(store, model_providers_getter=model_providers_getter)
        match = next((p for p in providers if p["id"] == pid), None)
        return {
            "ok": True,
            "action": "manage_key",
            "provider": pid,
            "key_configured": bool(match["key_configured"]) if match else False,
            "available": True,
            "managed_via": "provider_config_or_vault",
            "message": "Credentials are never returned or edited in this tab; use /v1/models/providers or Vault.",
            "providers": providers,
            "endpoints": _list_endpoints(store),
        }

    if action == "add_endpoint":
        allowed = {"id", "name", "base_url", "provider", "enabled"}
        if not set(data.keys()) <= allowed:
            raise ValueError("Unexpected fields for add_endpoint action")
        if not data:
            return {
                "ok": True,
                "action": "add_endpoint",
                "available": True,
                "created": False,
                "requires_input": True,
                "required_fields": ["name", "base_url"],
                "endpoints": _list_endpoints(store),
            }
        eid = _sanitize_endpoint_id(data.get("id"), allow_generate=True)
        name = _sanitize_endpoint_name(data.get("name"))
        base_url = _sanitize_url(data.get("base_url"), required=True)
        provider = str(data.get("provider") or "openai_compatible").strip() or "openai_compatible"
        if not PROVIDER_ID_RE.match(provider):
            raise ValueError("Invalid provider type for endpoint")
        enabled = data.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        _ensure_tables(store)
        now = time.time()
        with store._connect() as conn:
            if conn.execute("SELECT 1 FROM nexus_provider_endpoints WHERE id = ?", (eid,)).fetchone():
                raise ValueError(f"Endpoint {eid!r} already exists")
            conn.execute(
                """
                INSERT INTO nexus_provider_endpoints (id, name, base_url, provider, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (eid, name, base_url, provider, 1 if enabled else 0, now),
            )
        endpoint = {"id": eid, "name": name, "base_url": base_url, "provider": provider, "enabled": enabled, "updated_at": now}
        return {
            "ok": True,
            "action": "add_endpoint",
            "available": True,
            "created": True,
            "endpoint": endpoint,
            "endpoints": _list_endpoints(store),
        }

    if action == "edit_endpoint":
        allowed = {"id", "name", "base_url", "provider", "enabled"}
        if not set(data.keys()) <= allowed:
            raise ValueError("Unexpected fields for edit_endpoint action")
        eid = _sanitize_endpoint_id(data.get("id"), allow_generate=False)
        _ensure_tables(store)
        with store._connect() as conn:
            row = conn.execute(
                "SELECT id, name, base_url, provider, enabled, updated_at FROM nexus_provider_endpoints WHERE id = ?",
                (eid,),
            ).fetchone()
            if row is None:
                raise KeyError(eid)
            cur_name, cur_url, cur_prov, cur_en, cur_ts = str(row[1]), str(row[2]), str(row[3]), bool(row[4]), float(row[5])
            changed = False
            if "name" in data:
                cur_name = _sanitize_endpoint_name(data["name"])
                changed = True
            if "base_url" in data:
                cur_url = _sanitize_url(data["base_url"], required=True)
                changed = True
            if "provider" in data:
                prov = str(data["provider"] or "").strip()
                if not PROVIDER_ID_RE.match(prov):
                    raise ValueError("Invalid provider type for endpoint")
                cur_prov = prov
                changed = True
            if "enabled" in data:
                if type(data["enabled"]) is not bool:
                    raise ValueError("enabled must be a boolean")
                cur_en = data["enabled"]
                changed = True
            if changed:
                cur_ts = time.time()
                conn.execute(
                    """
                    UPDATE nexus_provider_endpoints
                    SET name = ?, base_url = ?, provider = ?, enabled = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (cur_name, cur_url, cur_prov, 1 if cur_en else 0, cur_ts, eid),
                )
        endpoint = {"id": eid, "name": cur_name, "base_url": cur_url, "provider": cur_prov, "enabled": cur_en, "updated_at": cur_ts}
        return {
            "ok": True,
            "action": "edit_endpoint",
            "available": True,
            "updated": changed,
            "endpoint": endpoint,
            "endpoints": _list_endpoints(store),
        }

    # delete_endpoint
    allowed = {"id"}
    if not set(data.keys()) <= allowed:
        raise ValueError("Unexpected fields for delete_endpoint action")
    eid = _sanitize_endpoint_id(data.get("id"), allow_generate=False)
    _ensure_tables(store)
    with store._connect() as conn:
        cur = conn.execute("DELETE FROM nexus_provider_endpoints WHERE id = ?", (eid,))
        if cur.rowcount == 0:
            raise KeyError(eid)
    return {
        "ok": True,
        "action": "delete_endpoint",
        "available": True,
        "deleted": True,
        "id": eid,
        "endpoints": _list_endpoints(store),
    }
