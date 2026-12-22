"""Model visibility filtering and subscription bucket sync helpers for `model_catalog_service`."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

logger = logging.getLogger(__name__)


def load_model_visibility(state_dir: Path | None) -> dict[str, Any]:
    """Load persisted model visibility filter (`~/.jaeger/model_visibility.json`)."""
    out: dict[str, Any] = {
        "hidden_models": [],
        "hidden_providers": [],
        "allowed_models": [],
        "hide_non_chat": False,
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
    if manager is None or not sub_entries:
        return
    bucket_map = {
        "codex": "chatgpt",
        "xai-oauth": "grok",
        "agy-gemini": "gemini",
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
        if target and target not in first_by_target:
            first_by_target[target] = entry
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
            )
        except Exception:  # noqa: BLE001
            logger.debug("Could not sync subscription bucket %s into ledger", target, exc_info=True)
