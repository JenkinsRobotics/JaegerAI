"""Model visibility filtering and subscription bucket sync helpers for `model_catalog_service`."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Ollama (Local)",
    "ollama_local": "Ollama (Local)",
    "omlx_local": "oMLX (Local)",
    "omlx": "oMLX (Local)",
    "omlx_remote": "oMLX (Remote)",
    "ollama_remote": "Ollama (Remote)",
    "local_gguf": "On-Device GGUF",
    "local_mlx": "On-Device MLX",
    "ollama_cloud": "Ollama Cloud",
    "codex": "OpenAI (ChatGPT OAuth)",
    "chatgpt": "OpenAI (ChatGPT OAuth)",
    "xai-oauth": "xAI Grok OAuth (SuperGrok / Premium+)",
    "agy": "Antigravity",
    "agy-gemini": "Google Gemini (Antigravity)",
    "agy-claude": "Anthropic Claude (Antigravity)",
    "agy-acp": "Antigravity Warm (ACP)",
    "google-ai-ultra": "Google AI Ultra (OAuth)",
    "grok": "xAI Grok (SuperGrok CLI)",
    "claude": "Anthropic Claude (CLI)",
    "gemini-cli": "Google Gemini (CLI)",
    "gemini": "Google Gemini",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "xai": "xAI Grok",
    "deepseek": "DeepSeek",
}


def load_model_visibility(state_dir: Path | None) -> dict[str, Any]:
    """Load persisted model visibility filter (`~/.jaeger/model_visibility.json`)."""
    out: dict[str, Any] = {
        "hidden_models": [],
        "hidden_providers": [],
        "allowed_models": [],
        "hide_non_chat": True,
    }
    if state_dir is None:
        return out
    path = Path(state_dir) / "model_visibility.json"
    if not path.is_file():
        return out
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.debug("Failed reading model_visibility.json; using defaults", exc_info=True)
        return out
    if not isinstance(raw, Mapping):
        return out
    for key in ("hidden_models", "hidden_providers", "allowed_models"):
        vals = raw.get(key)
        if isinstance(vals, list):
            out[key] = sorted({str(v).strip() for v in vals if isinstance(v, str) and str(v).strip()})
    if isinstance(raw.get("hide_non_chat"), bool):
        out["hide_non_chat"] = raw["hide_non_chat"]
    return out


def save_model_visibility(state_dir: Path, patch: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and atomically persist model visibility filters."""
    cur = load_model_visibility(state_dir)
    for key in ("hidden_models", "hidden_providers", "allowed_models"):
        if key in patch:
            vals = patch[key]
            if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                raise ValueError(f"{key} must be a list of strings")
            cur[key] = sorted({v.strip() for v in vals if v.strip()})
    if "hide_non_chat" in patch:
        if not isinstance(patch["hide_non_chat"], bool):
            raise ValueError("hide_non_chat must be a boolean")
        cur["hide_non_chat"] = patch["hide_non_chat"]
    path = Path(state_dir) / "model_visibility.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump(cur, fp, indent=2)
        fp.write("\n")
        tmp_name = fp.name
    os.replace(tmp_name, path)
    return cur


def apply_model_visibility(
    models: list[dict[str, Any]],
    *,
    active: str,
    visibility: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    """Filter hidden/unused models while always keeping the currently active model visible."""
    hidden_models = set(visibility.get("hidden_models") or ())
    hidden_providers = set(visibility.get("hidden_providers") or ())
    allowed_models = set(visibility.get("allowed_models") or ())
    hide_non_chat = bool(visibility.get("hide_non_chat", False))
    if not (hidden_models or hidden_providers or allowed_models or hide_non_chat):
        return models, 0
    kept: list[dict[str, Any]] = []
    hidden_count = 0
    for entry in models:
        mid = str(entry.get("id") or "")
        prov = str(entry.get("provider") or "")
        if mid == active:
            kept.append(entry)
            continue
        if hide_non_chat and entry.get("chat_capable") is False:
            hidden_count += 1
            continue
        if mid in hidden_models or prov in hidden_providers:
            hidden_count += 1
            continue
        if allowed_models and mid not in allowed_models:
            hidden_count += 1
            continue
        kept.append(entry)
    return kept, hidden_count


def sync_subscription_connections(
    rt: Any,
    sub_entries: list[dict[str, Any]],
    *,
    is_chat_capable: Any,
) -> None:
    """Mirror live CLI/OAuth subscription buckets + real quota into IntelligenceUsageManager."""
    plan_access = getattr(rt, "plan_access", None)
    manager = getattr(plan_access, "manager", None)
    if manager is None:
        return
    bucket_map = {
        "codex": "chatgpt",
        "xai-oauth": "grok",
        "agy-gemini": "gemini",
        "google-ai-ultra": "google-ai-ultra",
        "gemini-cli": "gemini",
        "agy-claude": "claude",
        "claude": "claude",
        "grok": "grok",
        "omlx": "omlx",
        "omlx_local": "omlx",
    }
    first_by_target: dict[str, dict[str, Any]] = {}
    for entry in sub_entries:
        prov = str(entry.get("provider") or "").strip().lower()
        target = bucket_map.get(prov)
        if target == "omlx" and not is_chat_capable(str(entry.get("id") or "")):
            continue
        if target == "google-ai-ultra" and entry.get("available") is False:
            continue
        if target and target not in first_by_target:
            first_by_target[target] = entry
    if "google-ai-ultra" not in first_by_target and hasattr(manager, "get_connection"):
        old = manager.get_connection("google-ai-ultra")
        if old and old.get("qualified"):
            manager.disconnect("google-ai-ultra")
    for target, entry in first_by_target.items():
        usage = entry.get("provider_usage") if isinstance(entry.get("provider_usage"), Mapping) else {}
        is_local = target == "omlx"
        pct = 100.0 if is_local else usage.get("remaining_percent")
        reset_ep = None if is_local else usage.get("resets_at_epoch")
        try:
            manager.upsert_connection(
                target,
                status="connected",
                qualified=True,
                model_id=str(entry.get("id") or ""),
                account_label="Local Mac oMLX" if is_local else str(entry.get("auth_method") or "subscription_cli"),
                billing_kind="local" if is_local else "subscription",
                quota_remaining_pct=float(pct) if isinstance(pct, (int, float)) else None,
                quota_reset_at=float(reset_ep) if isinstance(reset_ep, (int, float)) else None,
                estimate_source=(
                    "local_unlimited"
                    if is_local
                    else ("provider_live" if isinstance(pct, (int, float)) else "local_estimate")
                ),
                preserve_suspension=True,
            )
        except Exception:
            logger.debug("Could not sync subscription bucket %s into ledger", target, exc_info=True)


def discover_google_ultra_models(state_dir: Path | None) -> list[dict[str, Any]]:
    from jaeger_models.ultra_interactions import PLAN_MODELS
    from jaeger_models.ultra_oauth import balance, plan_status

    status = plan_status(state_dir)
    if status == "signed_out":
        return []
    usage = balance(state_dir)
    available = status not in {"chat_missing", "unverified_missing"}
    return [
        {"provider_usage": usage, "provider": "google-ai-ultra", "auth_method": "google_ai_plan", "id": mid, "label": spec["label"],
         "supported_efforts": list(spec["thinking_levels"]), "available": available, "chat_capable": True}
        for mid, spec in PLAN_MODELS.items()
    ]


def subscription_provider_rows(
    rt: Any,
    *,
    disconnected_ids: set[str],
) -> list[dict[str, Any]]:
    """Build honest provider-status rows for subscription & OAuth pools."""
    from jaeger_models import discover_cli_subscription_models
    from jaeger_models.google_ai_ultra import ULTRA_UNAVAILABLE
    from jaeger_models.intelligence_manager import evaluate_subscription_pools
    from jaeger_models.ultra_oauth import plan_status, registration

    root = getattr(rt, "state_dir", None)
    plan_ready = bool(registration(root))
    sub_models = [*discover_cli_subscription_models(), *discover_google_ultra_models(root)]
    by_prov: dict[str, list[dict[str, Any]]] = {}
    for entry in sub_models:
        p = str(entry.get("provider") or "").strip().lower()
        if p:
            by_prov.setdefault(p, []).append(entry)

    xai_connected = bool(getattr(rt, "xai_access", None) and rt.xai_access.connected())
    if xai_connected:
        by_prov["xai-oauth"] = rt.xai_access.list_models()
    plan_access = getattr(rt, "plan_access", None)
    manager = getattr(plan_access, "manager", None)
    advisories_by_bucket: dict[str, dict[str, Any]] = {}
    if manager is not None:
        try:
            usage = manager.usage_summary()
            for adv in evaluate_subscription_pools(usage.get("connections") or [], usage.get("by_provider") or []):
                advisories_by_bucket[str(adv["provider_id"])] = adv
        except Exception:
            logger.debug("Could not compute subscription pool advisories", exc_info=True)

    specs: list[tuple[str, str, str, bool, bool]] = [
        ("codex", "chatgpt", PROVIDER_LABELS["codex"], False, True),
        (
            "xai-oauth" if xai_connected else "grok",
            "grok",
            PROVIDER_LABELS["xai-oauth"] if xai_connected else PROVIDER_LABELS["grok"],
            False,
            True,
        ),
        ("agy-gemini", "gemini", PROVIDER_LABELS["agy-gemini"], True, False),
        ("agy-claude", "claude", PROVIDER_LABELS["agy-claude"], True, False),
        ("google-ai-ultra", "google-ai-ultra", PROVIDER_LABELS["google-ai-ultra"], False, False),
    ]
    rows: list[dict[str, Any]] = []
    for pid, bucket, label, inherited, split_sign_out in specs:
        models_for_pid = by_prov.get(pid, [])
        if pid == "google-ai-ultra":
            raw_connected = plan_ready and bool(models_for_pid)
        elif pid == "xai-oauth":
            raw_connected = xai_connected
        else:
            raw_connected = len(models_for_pid) > 0
        is_disc = pid in disconnected_ids
        connected = raw_connected and not is_disc
        usage = next((m.get("provider_usage") for m in models_for_pid if isinstance(m.get("provider_usage"), Mapping)), None)
        adv = advisories_by_bucket.get(bucket, {}) if connected else {}
        pct = (usage.get("remaining_percent") if isinstance(usage, Mapping) else adv.get("remaining_percent")) if connected else None
        reset_ep = (usage.get("resets_at_epoch") if isinstance(usage, Mapping) else adv.get("resets_at")) if connected else None
        detail = (
            "Disconnected by user in Settings -> Providers"
            if is_disc
            else (
                f"{len(models_for_pid)} model(s) ready"
                + (f" · {round(float(pct))}% pool remaining" if isinstance(pct, (int, float)) else "")
                if connected
                else "Subscription not connected"
            )
        )
        row: dict[str, Any] = {
            "id": pid,
            "name": label,
            "label": label,
            "flow": "oauth",
            "billing_kind": "subscription",
            "inherited": inherited,
            "split_sign_out": split_sign_out,
            "configured": raw_connected,
            "key_configured": False,
            "connected": connected,
            "available": connected,
            "disconnected": is_disc,
            "has_api_key": False,
            "api_key_masked": "",
            "detail": ULTRA_UNAVAILABLE if pid == "google-ai-ultra" and not plan_ready else detail,
            **({"plan_ready": plan_ready} if pid == "google-ai-ultra" else {}),
            "running_models": [],
        }
        if isinstance(pct, (int, float)):
            row["quota_remaining_pct"] = round(float(pct), 1)
        if isinstance(reset_ep, (int, float)) and reset_ep > 0:
            row["quota_reset_at"] = float(reset_ep)
        if adv.get("recommendation"):
            row["plan_advisory"] = str(adv["recommendation"])
        if pid == "google-ai-ultra" and connected:
            status = plan_status(root)
            if status != "verified":
                row["available"] = any(m.get("available") for m in models_for_pid)
                row["detail"] = {
                    "chat_missing": "Google sign-in succeeded, but Ultra chat returned 404. Confirm Jaeger’s access with Google, then select Check allowance.",
                    "unverified_missing": "Google sign-in succeeded, but the Ultra allowance check returned 404. Chat is unverified. Confirm Jaeger’s access with Google, then select Check allowance.",
                    "quota_missing": "Ultra chat worked. Google returned 404 for the allowance check.",
                }.get(status, "Signed in. Ultra chat has not been verified yet.")
                row["plan_advisory"] = row["detail"]
        rows.append(row)
    return rows
