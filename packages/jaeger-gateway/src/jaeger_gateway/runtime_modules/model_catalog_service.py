"""Model catalog, provider configuration, model pulls, cookbook, roundtable, risk cards & evals."""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from jaeger_models import (
    RISK_FLAG_CATALOG,
    VALID_ROUTING_MODES,
    EvalCandidate,
    JevRoutedModel,
    ModelEvalSuite,
    ModelRoundtable,
    OllamaModel,
    OmlxLocalModel,
    ResidencyProbeError,
    RoundtableParticipant,
    build_default_model,
    build_static_risk_card,
    discover_cli_subscription_models,
    discover_local_models,
    estimate_model_pricing,
    fetch_ollama_cloud_telemetry,
    fetch_openrouter_telemetry,
    install_local_model,
    is_cloud_model_id,
    list_hosted_ollama_cloud_models,
    list_omlx_models,
    list_resident_local_models,
    list_resident_omlx_models,
    on_device_runtime_info,
    recommend_models,
    resolve_ollama_cloud_key,
    resolve_omlx_base_url,
)

from jaeger_models.route_readiness import check_model_route

from ..client_controls import local_model_endpoint
from .subagent_loop_builder import guard_local_model_port
from .turn_model_router import UnconfiguredModel, base_model, jev_engine_status


_NON_CHAT_MODEL_MARKERS = (
    "-tts",
    "_tts",
    "customvoice",
    "kokoro",
    "piper",
    "whisper",
    "parakeet",
    "sensevoice",
    "embed",
    "bge-",
    "rerank",
)

_PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Ollama (Local)",
    "ollama_local": "Ollama (Local)",
    "omlx_local": "oMLX (Local)",
    "omlx_remote": "oMLX (Remote)",
    "ollama_remote": "Ollama (Remote)",
    "local_gguf": "On-Device GGUF",
    "local_mlx": "On-Device MLX",
    "ollama_cloud": "Ollama Cloud",
    "codex": "ChatGPT (Subscription)",
    "chatgpt": "ChatGPT (Subscription)",
    "xai-oauth": "Grok (xAI OAuth)",
    "agy": "Antigravity (Subscription)",
    "agy-gemini": "Gemini (Antigravity)",
    "agy-claude": "Claude (Antigravity)",
    "grok": "Grok (Subscription)",
    "claude": "Claude (Subscription)",
    "gemini-cli": "Gemini (Subscription)",
    "gemini": "Google Gemini",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "xai": "xAI",
    "deepseek": "DeepSeek",
}


def is_chat_capable_model_id(model_id: str) -> bool:
    """Return False for TTS, STT/Whisper, embedding, and reranker models that cannot run chat turns."""
    low = str(model_id or "").strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_MODEL_MARKERS)


_DEFAULT_VISIBILITY: dict[str, Any] = {
    "hidden_models": [],
    "hidden_providers": [],
    "allowed_models": [],
    "hide_non_chat": False,
}


def load_model_visibility(state_dir: Path | None) -> dict[str, Any]:
    """Load persisted model visibility filter (`~/.jaeger/model_visibility.json`)."""
    out = {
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
        logging.getLogger(__name__).debug("Failed reading model_visibility.json; using defaults", exc_info=True)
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


def _canonical_active_model_id(rt: Any, cfg: Any | None = None) -> str:
    """Preserve provider prefix (e.g. `gemini:`, `omlx:`) when runtime model strips it."""
    base = base_model(rt)
    raw = str(getattr(base, "model_id", getattr(base, "name", "")) or "").strip()
    routing_cfg = cfg if cfg is not None else rt.routing.load()
    primary = str(getattr(routing_cfg, "primary", "") or "").strip()
    if primary and raw and (primary == raw or primary.endswith(f":{raw}")):
        return primary
    return raw or primary


def ollama_client(rt: Any) -> OllamaModel:
    base = base_model(rt)
    if isinstance(base, OllamaModel):
        return base
    return OllamaModel(base_url=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))


def runtime_info(rt: Any) -> dict[str, Any]:
    base = base_model(rt)
    now = time.monotonic()
    cached_at, cached_probe = getattr(rt, "_ollama_probe_cache", (0.0, None))
    if isinstance(base, OllamaModel):
        if cached_probe is not None and (now - cached_at) < 15.0:
            ollama_probe = cached_probe
        else:
            probe_lock = getattr(rt, "_ollama_probe_lock", None)
            if probe_lock is None:
                probe_lock = threading.Lock()
                rt._ollama_probe_lock = probe_lock
            acquired = probe_lock.acquire(blocking=(cached_probe is None))
            if not acquired and cached_probe is not None:
                ollama_probe = cached_probe
            else:
                try:
                    now2 = time.monotonic()
                    cached_at2, cached_probe2 = getattr(rt, "_ollama_probe_cache", (0.0, None))
                    if cached_probe2 is not None and (now2 - cached_at2) < 15.0:
                        ollama_probe = cached_probe2
                    else:
                        ollama_probe = base.probe()
                        rt._ollama_probe_cache = (time.monotonic(), ollama_probe)
                finally:
                    if acquired:
                        probe_lock.release()
    else:
        ollama_probe = {"ok": True}
    all_tools = list(rt.tools.list_tools(limit=sys.maxsize))
    visible_tools = list(rt.tools.list_tools())
    return {
        "model": getattr(base, "model_id", base.name),
        "profile": "core" if rt.portable_core else "full",
        "version": rt._boot_app_version,
        "git_commit": rt._boot_git_commit,
        "routing": rt.routing.load().to_dict(),
        "autonomy_mode": rt._autonomy_mode.value,
        "elevated": rt._elevated_mode,
        "sandbox": rt.sandbox.name,
        "workspace": str(rt.workspace),
        "state_dir": str(rt.state_dir),
        "tools_count": len(all_tools),
        "tools_visible_count": len(visible_tools),
        "cognition": rt.cognition.state.to_dict(),
        "browser": rt.browser_manager.status(),
        "checks": {
            "gateway": {"ok": True},
            "ollama": ollama_probe,
            "webui": {"ok": bool(rt.static_ui_dir and rt.static_ui_dir.is_dir())},
        },
    }


def models_info(rt: Any) -> dict[str, Any]:
    base = base_model(rt)
    ollama_models: list[dict[str, Any]] = []
    running_models: list[dict[str, Any]] = []
    # Discovery and the currently selected model can use different endpoints.
    # Only suggest a model as on-device when both its routes are local.
    local_omlx = local_model_endpoint(resolve_omlx_base_url())
    local_ollama = local_model_endpoint(os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
    if isinstance(base, OllamaModel) or hasattr(base, "model_id"):
        om = ollama_client(rt)
        if isinstance(om, OllamaModel):
            local_ollama = local_ollama and local_model_endpoint(om._base_url)
        ollama_models = om.list_models()
        running_models = om.list_running()
        if resolve_ollama_cloud_key():
            # With a saved key, cloud entries must not disappear with the Ollama app: the hosted catalog lists without credentials.
            known_ids = {str(m.get("id") or "") for m in ollama_models}
            ollama_models = [*ollama_models, *(m for m in list_hosted_ollama_cloud_models() if m["id"] not in known_ids)]
    routing_cfg = rt.routing.load()
    active = _canonical_active_model_id(rt, routing_cfg)

    seen: set[str] = set()
    models: list[dict[str, Any]] = []
    # A first-run preference is a hint. Only the user's verified selection pins a model.
    preferred = os.getenv("JAEGER_SETUP_PREFERRED_MODEL", "").strip()

    def _append(entry: Mapping[str, Any]) -> None:
        mid = str(entry.get("id") or "").strip()
        if not mid or mid in seen:
            return
        seen.add(mid)
        size_b = entry.get("size") if isinstance(entry.get("size"), int) else None
        prov = str(entry.get("provider") or "")
        pricing = estimate_model_pricing(mid, provider=prov, size_bytes=size_b).to_dict()
        if mid.startswith("omlx:") or prov in {"omlx", "omlx_local"}:
            local = local_omlx
            if isinstance(base, OmlxLocalModel) and base.model_id == mid:
                local = local and local_model_endpoint(base.server_root)
            remote_provider = "" if local else "omlx_remote"
        elif prov in {"", "ollama", "ollama_local"} or mid.startswith("ollama:"):
            remote_provider = "" if local_ollama else "ollama_remote"
        else:
            remote_provider = ""
        if remote_provider and pricing["data_residency"] == "local_on_device":
            # The provider protocol alone cannot prove local residency or free usage.
            pricing.update(provider=remote_provider, data_residency="cloud_standard", pricing_source="unknown")
        norm_provider = str(pricing["provider"] or prov or "ollama")
        is_cloud = pricing["data_residency"] != "local_on_device"
        chat_capable = is_chat_capable_model_id(mid)
        models.append(
            {
                **dict(entry),
                "id": mid,
                "provider": norm_provider,
                "provider_label": _PROVIDER_LABELS.get(norm_provider, norm_provider),
                "is_cloud": is_cloud,
                "residency": "cloud" if is_cloud else "local",
                "chat_capable": chat_capable,
                "recommended": mid == preferred and not is_cloud and chat_capable and entry.get("available", True) is True,
                "size_gb": round(size_b / (1024**3), 2) if (size_b and size_b > 50_000) else None,
                "pricing": pricing,
            }
        )

    sub_entries = discover_cli_subscription_models()
    if hasattr(rt, "xai_access"):
        sub_entries.extend(rt.xai_access.list_models())
    for sub_entry in sub_entries:
        _append(sub_entry)
    _sync_subscription_connections(rt, sub_entries)
    for nm in discover_local_models(rt.state_dir):
        _append(nm)
    for om_entry in list_omlx_models():
        _append(om_entry)
    for m in ollama_models:
        _append(m)

    omlx_running: list[dict[str, Any]] = []
    try:
        omlx_running = list_resident_omlx_models()
    except ResidencyProbeError as exc:
        logging.getLogger(__name__).debug("oMLX running-model probe skipped in catalog: %s", exc)
        omlx_running = []
    running_models = [*list_resident_local_models(), *omlx_running, *running_models]

    for item in rt.provider_config.cloud_catalog(installed_ids=seen):
        if item.get("pinned") or (item.get("provider_configured") and not item.get("pullable")):
            _append(
                {
                    "id": item["id"],
                    "provider": item["provider"],
                    "label": item.get("label", item["id"]),
                    "pinned": bool(item.get("pinned")),
                    "available": bool(item.get("provider_configured")),
                }
            )

    if active and active not in seen:
        # Preserve the display identity even if the default is absent on a fresh install.
        _append({"id": active, "provider": "active", "available": False})

    if not models:
        # Fresh CI and first-run machines can have no discovered local or Ollama models.
        # Keep the built-in default visible so /v1/models is never an empty catalog.
        fallback_id = (os.getenv("JAEGER_GATEWAY_OLLAMA_MODEL") or "mistral-large-4:cloud").strip()
        if fallback_id:
            _append({"id": fallback_id, "provider": "default", "available": False})

    visibility = load_model_visibility(getattr(rt, "state_dir", None))
    visible_models, hidden_count = apply_model_visibility(models, active=active, visibility=visibility)

    last_jev = None
    if isinstance(rt.model, JevRoutedModel) and rt.model.last_decision is not None:
        last_jev = rt.model.last_decision.to_dict()

    return {
        "active": active,
        # A discovered tag may happen to match the built-in fallback before any choice was made.
        "default_configured": bool(
            routing_cfg.primary or isinstance(rt.model, JevRoutedModel) or os.getenv("JAEGER_GATEWAY_OLLAMA_MODEL", "").strip()
        ),
        "models": visible_models,
        "all_models": models,
        "hidden_count": hidden_count,
        "visibility": visibility,
        "running_models": running_models,
        "routing": routing_cfg.to_dict(),
        "jev_active": isinstance(rt.model, JevRoutedModel),
        "last_jev_decision": last_jev,
        "jev_engine": jev_engine_status(rt),
        "on_device": on_device_runtime_info(rt.state_dir),
    }


def _sync_subscription_connections(rt: Any, sub_entries: list[dict[str, Any]]) -> None:
    """Mirror live CLI subscription buckets + real quota into IntelligenceUsageManager."""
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
    }
    first_by_target: dict[str, dict[str, Any]] = {}
    for entry in sub_entries:
        prov = str(entry.get("provider") or "").strip().lower()
        target = bucket_map.get(prov)
        if target and target not in first_by_target:
            first_by_target[target] = entry
    for target, entry in first_by_target.items():
        usage = entry.get("provider_usage") if isinstance(entry.get("provider_usage"), Mapping) else {}
        pct = usage.get("remaining_percent")
        reset_ep = usage.get("resets_at_epoch")
        try:
            manager.upsert_connection(
                target,
                status="connected",
                qualified=True,
                model_id=str(entry.get("id") or ""),
                account_label=str(entry.get("auth_method") or "subscription_cli"),
                billing_kind="subscription",
                quota_remaining_pct=float(pct) if isinstance(pct, (int, float)) else None,
                quota_reset_at=float(reset_ep) if isinstance(reset_ep, (int, float)) else None,
                estimate_source="provider_live" if isinstance(pct, (int, float)) else "local_estimate",
            )
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).debug("Could not sync subscription bucket %s into ledger", target, exc_info=True)


def _catalog_model(rt: Any, *, model: str, **kwargs: Any) -> Any:
    if model.startswith("chatgpt:"):
        return rt.plan_access.model(model)
    if model.startswith("xai-oauth:"):
        return rt.xai_access.model(model, **({k: v for k, v in kwargs.items() if k == "timeout_s"}))
    return build_default_model(model=model, **kwargs)


def select_model(rt: Any, model_id: str) -> dict[str, Any]:
    # Construct before committing the pin. A missing backend must not leave
    # a previous live model behind a new on-disk selection.
    selected = rt._build_active_model(explicit_model_id=model_id)
    current = rt.routing.load()
    cloud = is_cloud_model_id(model_id)
    cfg = rt.routing.update(
        primary=model_id,
        primary_pinned=True,
        coding_model=model_id if current.coding_model and current.coding_model == current.primary else None,
        jev_local_model=model_id if current.routing_mode == "jev" and not cloud else None,
        jev_cloud_model=model_id if current.routing_mode == "jev" and cloud else None,
    )
    rt.model = selected
    return {"active": _canonical_active_model_id(rt, cfg), "routing": cfg.to_dict()}


def get_routing(rt: Any) -> dict[str, Any]:
    routing_cfg = rt.routing.load()
    last_jev = None
    last_gov = None
    if isinstance(rt.model, JevRoutedModel):
        if rt.model.last_decision is not None:
            last_jev = rt.model.last_decision.to_dict()
        last_gov = rt.model.last_governance
    return {
        "active": _canonical_active_model_id(rt, routing_cfg),
        "routing": routing_cfg.to_dict(),
        "jev_active": isinstance(rt.model, JevRoutedModel),
        "last_jev_decision": last_jev,
        "last_governance": last_gov,
    }


def check_routing(rt: Any, *, live: bool, candidate: str | None = None) -> dict[str, Any]:
    cfg = rt.routing.load()
    slots = {"primary": cfg.primary or _canonical_active_model_id(rt, cfg), "fallback": cfg.fallback}
    if cfg.routing_mode == "jev":
        slots.update(jev_local=cfg.jev_local_model, jev_cloud=cfg.jev_cloud_model)

    # First use must never send a paid test prompt to unrelated fallback or JEV routes.
    if candidate is not None:
        slots = {"candidate": candidate}
    reply = ""

    def probe(model_id: str) -> Mapping[str, Any]:
        nonlocal reply
        # Allow a cold local load or CLI subscription turn inside the setup dialog's 60-second request.
        slow_start = candidate is not None and model_id.startswith((
            "omlx:",
            "codex:",
            "agy:",
            "agy-gemini:",
            "agy-claude:",
            "grok:",
            "claude:",
            "gemini-cli:",
        ))
        selected = _catalog_model(rt, model=model_id, timeout_s=45.0 if slow_start else 10.0)
        options = {"think": False} if isinstance(selected, OllamaModel) else {}
        model = guard_local_model_port(selected, governor=rt.governor, owner_tag="model-readiness")
        # Hosted GLMs can spend the entire short probe on reasoning before visible output.
        limit = 1024 if model_id in {"glm-5.4:cloud", "glm-5.3-flash:cloud"} else 32
        response = model.complete([{"role": "user", "content": "Reply with OK."}], tools=[], max_tokens=limit, **options)
        if candidate is not None and isinstance(response.get("content"), str):
            reply = response["content"].strip()[:256]
        return response

    checks: dict[str, dict[str, Any]] = {}
    for slot, model_id in slots.items():
        if not model_id:
            continue
        if model_id not in checks:
            checks[model_id] = {**check_model_route(model_id, live_probe=probe if live else None), "slots": []}
        checks[model_id]["slots"].append(slot)
    result = {"ok": True, "mode": "live" if live else "static", "routes": list(checks.values())}
    if candidate is not None and checks[candidate]["verified"] and reply:
        result["reply"] = reply
    return result


def update_routing(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    cfg = rt.routing.update(
        primary_pinned=payload.get("primary_pinned"),
        reasoning_effort=payload.get("reasoning_effort"),
        primary=payload["primary"] if "primary" in payload else None,
        background=payload["background"] if "background" in payload else None,
        vision=payload["vision"] if "vision" in payload else None,
        coding_model=payload["coding_model"] if "coding_model" in payload else None,
        research_model=payload["research_model"] if "research_model" in payload else None,
        fallback=payload["fallback"] if "fallback" in payload else None,
        routing_mode=payload["routing_mode"] if "routing_mode" in payload else None,
        jev_decider_model=payload["jev_decider_model"] if "jev_decider_model" in payload else None,
        jev_local_model=payload["jev_local_model"] if "jev_local_model" in payload else None,
        jev_cloud_model=payload["jev_cloud_model"] if "jev_cloud_model" in payload else None,
        jev_min_confidence=payload["jev_min_confidence"] if "jev_min_confidence" in payload else None,
        jev_sensitive_local_only=(
            payload["jev_sensitive_local_only"] if "jev_sensitive_local_only" in payload else None
        ),
        daily_cloud_budget_usd=payload["daily_cloud_budget_usd"] if "daily_cloud_budget_usd" in payload else None,
        autonomous_cloud_budget_usd=payload["autonomous_cloud_budget_usd"] if "autonomous_cloud_budget_usd" in payload else None,
        overnight_local_first=payload["overnight_local_first"] if "overnight_local_first" in payload else None,
        quiet_start_hour=payload["quiet_start_hour"] if "quiet_start_hour" in payload else None,
        quiet_end_hour=payload["quiet_end_hour"] if "quiet_end_hour" in payload else None,
        ram_pressure_cloud_threshold_pct=payload["ram_pressure_cloud_threshold_pct"] if "ram_pressure_cloud_threshold_pct" in payload else None,
        provider_error_circuit_threshold=payload["provider_error_circuit_threshold"] if "provider_error_circuit_threshold" in payload else None,
    )
    rebuild_keys = {
        "primary_pinned",
        "primary",
        "fallback",
        "reasoning_effort",
        "routing_mode",
        "jev_decider_model",
        "jev_local_model",
        "jev_cloud_model",
        "jev_min_confidence",
        "jev_sensitive_local_only",
    }
    if rebuild_keys.intersection(payload):
        try:
            rt.model = rt._build_active_model()
        except (ImportError, OSError, RuntimeError, ValueError):
            # A written route must never keep serving a different previous model.
            rt.model = UnconfiguredModel()
            raise
    base = base_model(rt)
    return {
        "active": getattr(base, "model_id", base.name),
        "routing": cfg.to_dict(),
        "jev_active": isinstance(rt.model, JevRoutedModel),
    }


def providers_info(rt: Any) -> dict[str, Any]:
    providers = rt.provider_config.list_providers(probe_ollama=True)
    installed_ids = {str(m.get("id") or "") for m in ollama_client(rt).list_models() if m.get("id")}
    return {
        "ok": True,
        "providers": providers,
        "cloud_catalog": rt.provider_config.cloud_catalog(installed_ids=installed_ids),
        "valid_routing_modes": list(VALID_ROUTING_MODES),
    }


def configure_provider(rt: Any, provider_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    res = rt.provider_config.configure_provider(
        provider_id,
        api_key=str(payload["api_key"]) if "api_key" in payload and payload["api_key"] is not None else None,
        base_url=str(payload["base_url"]) if "base_url" in payload and payload["base_url"] is not None else None,
        clear_api_key=bool(payload.get("clear_api_key", False)),
    )
    # Cached adapters capture credentials and endpoints at construction.
    rt._task_model_cache.clear()
    cfg = rt.routing.load()
    if cfg.primary or cfg.routing_mode == "jev" or os.getenv("JAEGER_GATEWAY_OLLAMA_MODEL"):
        rt.model = rt._build_active_model()
    installed_ids = {str(m.get("id") or "") for m in ollama_client(rt).list_models() if m.get("id")}
    res["cloud_catalog"] = rt.provider_config.cloud_catalog(installed_ids=installed_ids)
    return res


def pull_model(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    model_id = str(payload.get("model") or "").strip()
    provider = str(payload.get("provider") or "").strip().lower()
    label = str(payload.get("label") or "").strip()
    if not model_id:
        raise ValueError("model is required")
    if provider in ("local_mlx", "local_gguf", "mlx", "gguf") or model_id.lower().startswith(("mlx:", "gguf:")):
        if not model_id.lower().startswith(("mlx:", "gguf:")):
            pref = "mlx:" if provider in ("local_mlx", "mlx") else "gguf:"
            model_id = f"{pref}{model_id}"
        return install_local_model(model_id, state_dir=rt.state_dir)

    api_prefixes = ("anthropic:", "openai:", "openrouter:", "gemini:")
    if provider in ("anthropic", "openai", "openrouter", "gemini") or model_id.lower().startswith(api_prefixes):
        entry = rt.provider_config.add_cloud_model(model_id, provider=provider, label=label)
        return {
            "ok": True,
            "action": "registered_cloud_model",
            "model": entry["id"],
            "provider": entry["provider"],
            "entry": entry,
        }
    pulled = ollama_client(rt).pull_model(model_id)
    return {"action": "ollama_pull", **pulled}


def cookbook_info(
    rt: Any,
    *,
    modality: str = "all",
    host_ram_gb: float | None = None,
    include_unfit: bool = True,
) -> dict[str, Any]:
    installed: list[str] = []
    base = base_model(rt)
    if isinstance(base, OllamaModel):
        try:
            installed = [str(m.get("id") or "") for m in base.list_models() if m.get("id")]
        except Exception:  # noqa: BLE001
            installed = []
    return recommend_models(
        modality=modality,
        host_ram_gb=host_ram_gb,
        installed_names=installed,
        include_unfit=include_unfit,
    )


def run_roundtable(
    rt: Any,
    *,
    prompt: str,
    models: list[str] | None = None,
    blind: bool = False,
    critique_round: bool = False,
    consensus: bool = True,
) -> dict[str, Any]:
    requested = [str(m).strip() for m in (models or ()) if str(m).strip()][:5]
    participants: list[RoundtableParticipant] = []
    if not requested:
        cfg = rt.routing.load()
        active = base_model(rt)
        participants.append(
            RoundtableParticipant(
                name=str(getattr(active, "model_id", active.name)),
                model=active,
            )
        )
        if cfg.fallback and cfg.fallback != participants[0].name:
            participants.append(
                RoundtableParticipant(name=cfg.fallback, model=_catalog_model(rt, model=cfg.fallback))
            )
    else:
        for mid in requested:
            m = _catalog_model(rt, model=mid)
            if not consensus and len(requested) == 1 and isinstance(m, OllamaModel):
                m.reasoning_effort = "low"
            participants.append(RoundtableParticipant(name=mid, model=m))
    roundtable = ModelRoundtable(participants, synthesizer=base_model(rt))
    return roundtable.run(
        prompt,
        blind=blind,
        critique_round=critique_round,
        consensus=consensus,
    ).to_dict()


def installed_model_entries(rt: Any) -> list[dict[str, Any]]:
    base = base_model(rt)
    if isinstance(base, OllamaModel):
        try:
            return list(base.list_models())
        except Exception:  # noqa: BLE001
            return []
    mid = str(getattr(base, "model_id", base.name))
    return [{"id": mid, "provider": getattr(base, "name", "model"), "size": None}]


def model_telemetry_info(
    rt: Any,
    *,
    window_days: float = 7.0,
    include_live_providers: bool = True,
    include_openrouter_catalog: bool = False,
) -> dict[str, Any]:
    entries = installed_model_entries(rt)
    catalog = [
        estimate_model_pricing(
            str(m.get("id") or ""),
            provider=str(m.get("provider") or ""),
            size_bytes=m.get("size") if isinstance(m.get("size"), int) else None,
        ).to_dict()
        for m in entries
        if m.get("id")
    ]
    providers: dict[str, Any] = {}
    if include_live_providers:
        providers["ollama_cloud"] = fetch_ollama_cloud_telemetry(
            usage_range=f"{max(1, int(round(window_days)))}d"
        )
        if include_openrouter_catalog or os.environ.get("OPENROUTER_API_KEY"):
            providers["openrouter"] = fetch_openrouter_telemetry(
                include_catalog=include_openrouter_catalog,
            )
    return {
        "ok": True,
        "active_model": str(getattr(base_model(rt), "model_id", base_model(rt).name)),
        "ledger": rt.model_ledger.summarize(window_days=window_days),
        "installed_pricing": catalog,
        "providers": providers,
    }


def model_risk_cards(rt: Any, *, model_id: str | None = None) -> dict[str, Any]:
    stored = {c["model_id"]: c for c in rt.model_ledger.list_risk_cards() if c.get("model_id")}
    entries = installed_model_entries(rt)
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        mid = str(entry.get("id") or "").strip()
        if not mid or (model_id and mid != model_id):
            continue
        seen.add(mid)
        if mid in stored:
            cards.append(stored[mid])
        else:
            cards.append(
                build_static_risk_card(
                    mid,
                    provider=str(entry.get("provider") or ""),
                    size_bytes=entry.get("size") if isinstance(entry.get("size"), int) else None,
                ).to_dict()
            )
    if model_id and model_id not in seen:
        cards.append(stored.get(model_id) or build_static_risk_card(model_id).to_dict())
    return {
        "ok": True,
        "count": len(cards),
        "cards": cards,
        "flag_catalog": {k: v.to_dict() for k, v in RISK_FLAG_CATALOG.items()},
    }


def run_model_eval(rt: Any, *, models: list[str] | None = None) -> dict[str, Any]:
    entries_by_id = {
        str(e.get("id") or ""): e
        for e in installed_model_entries(rt)
        if e.get("id")
    }
    requested = [str(m).strip() for m in (models or ()) if str(m).strip()][:5]
    if not requested:
        active = base_model(rt)
        requested = [str(getattr(active, "model_id", active.name))]
    candidates: list[EvalCandidate] = []
    for mid in requested:
        entry = entries_by_id.get(mid, {})
        candidates.append(
            EvalCandidate(
                model_id=mid,
                model=_catalog_model(rt, model=mid),
                provider=str(entry.get("provider") or ""),
                size_bytes=entry.get("size") if isinstance(entry.get("size"), int) else None,
            )
        )
    suite = ModelEvalSuite(ledger=rt.model_ledger)
    return suite.compare(candidates)
