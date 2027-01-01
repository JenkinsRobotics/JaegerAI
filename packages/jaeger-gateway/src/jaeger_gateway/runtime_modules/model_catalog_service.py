"""Model catalog, provider configuration, model pulls, cookbook, roundtable, risk cards & evals."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import os
import sys
import threading
import time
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
    model_capabilities,
    on_device_runtime_info,
    recommend_models,
    resolve_ollama_cloud_key,
    resolve_omlx_base_url,
)

from jaeger_models.route_readiness import check_model_route

from ..client_controls import local_model_endpoint
from ..settings_providers import get_disconnected_providers, list_provider_endpoints
from .model_visibility import (
    PROVIDER_LABELS as _PROVIDER_LABELS,
    apply_model_visibility,
    discover_google_ultra_models,
    load_model_visibility,
    save_model_visibility,
    subscription_provider_rows,
    sync_subscription_connections,
)
from .subagent_loop_builder import guard_local_model_port
from .turn_model_router import UnconfiguredModel, base_model, jev_engine_status
logger = logging.getLogger(__name__)


_NON_CHAT_MODEL_MARKERS = (
    "-tts",
    "_tts",
    "customvoice",
    "kokoro",
    "piper",
    "whisper",
    "embed",
    "bge-",
    "rerank",
)

def is_chat_capable_model_id(model_id: str) -> bool:
    """Return False for TTS, STT/Whisper, embedding, and reranker models that cannot run chat turns."""
    low = str(model_id or "").strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_MODEL_MARKERS)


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
    # Run independent model-discovery probes concurrently to keep cold inventory latency low.
    def _probe_ollama() -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        loc = local_ollama
        if not (isinstance(base, OllamaModel) or hasattr(base, "model_id")):
            return [], [], loc
        om = ollama_client(rt)
        if isinstance(om, OllamaModel):
            loc = loc and local_model_endpoint(om._base_url)
        listed = om.list_models()
        running = om.list_running()
        if resolve_ollama_cloud_key():
            known_ids = {str(m.get("id") or "") for m in listed}
            listed = [*listed, *(m for m in list_hosted_ollama_cloud_models() if m["id"] not in known_ids)]
        return listed, running, loc

    def _probe_xai() -> list[dict[str, Any]]:
        return rt.xai_access.list_models() if hasattr(rt, "xai_access") else []

    def _probe_omlx_running() -> list[dict[str, Any]]:
        try:
            return list_resident_omlx_models()
        except ResidencyProbeError as exc:
            logging.getLogger(__name__).debug("oMLX running-model probe skipped in catalog: %s", exc)
            return []

    with ThreadPoolExecutor(max_workers=5, thread_name_prefix="jaeger-models-probe") as pool:
        f_ollama = pool.submit(_probe_ollama)
        f_sub = pool.submit(discover_cli_subscription_models)
        f_xai = pool.submit(_probe_xai)
        f_omlx = pool.submit(list_omlx_models)
        f_omlx_run = pool.submit(_probe_omlx_running)
        ollama_models, running_models, local_ollama = f_ollama.result()
        sub_entries = f_sub.result()
        xai_entries = f_xai.result()
        omlx_entries = f_omlx.result()
        omlx_running = f_omlx_run.result()

    routing_cfg = rt.routing.load()
    active = _canonical_active_model_id(rt, routing_cfg)

    seen: set[str] = set()
    models: list[dict[str, Any]] = []
    disconnected_ids = get_disconnected_providers(getattr(rt, "store", None))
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
        caps = model_capabilities(mid, provider=norm_provider)
        raw_efforts = entry.get("supported_efforts")
        if isinstance(raw_efforts, list) and raw_efforts:
            # Only expose levels both discovery and the transport support.
            caps["reasoning_efforts"] = [e for e in caps["reasoning_efforts"] if e in raw_efforts]
            caps["reasoning"] = bool(caps["reasoning_efforts"])
        caps["can_disable_reasoning"] = "none" in caps["reasoning_efforts"]
        if isinstance(entry.get("context_window"), int) and entry["context_window"] > 0:
            caps["context_tokens"] = int(entry["context_window"])
        if not chat_capable:
            caps["reasoning"] = False
            caps["can_disable_reasoning"] = False
            caps["reasoning_efforts"] = []
        is_disconnected = bool(disconnected_ids and (norm_provider in disconnected_ids or prov in disconnected_ids))
        raw_available = entry.get("available", True)
        effective_available = False if is_disconnected else bool(raw_available)
        models.append(
            {
                **dict(entry),
                "id": mid,
                "provider": norm_provider,
                "provider_label": _PROVIDER_LABELS.get(norm_provider, norm_provider),
                "is_cloud": is_cloud,
                "residency": "cloud" if is_cloud else "local",
                "chat_capable": chat_capable,
                "capabilities": caps,
                "available": effective_available,
                "disconnected": is_disconnected,
                "recommended": mid == preferred and not is_cloud and chat_capable and effective_available is True,
                "size_gb": round(size_b / (1024**3), 2) if (size_b and size_b > 50_000) else None,
                "pricing": pricing,
            }
        )

    if xai_entries:
        # Prefer native xAI OAuth over the Grok CLI fallback so Grok never appears twice.
        codex_first = [e for e in sub_entries if e.get("provider") in ("codex", "chatgpt")]
        rest_sub = [e for e in sub_entries if e.get("provider") not in ("codex", "chatgpt", "grok")]
        sub_entries = [*codex_first, *xai_entries, *rest_sub]
    else:
        # Keep OpenAI (ChatGPT OAuth) -> xAI Grok -> Antigravity -> other subscriptions in Hermes order.
        order_rank = {"codex": 0, "chatgpt": 0, "xai-oauth": 1, "grok": 2, "agy-gemini": 3, "agy-claude": 4, "claude": 5}
        sub_entries = sorted(sub_entries, key=lambda e: order_rank.get(str(e.get("provider") or ""), 50))
    for sub_entry in sub_entries:
        _append(sub_entry)
    ultra_entries = discover_google_ultra_models(getattr(rt, "state_dir", None))
    for ultra_entry in ultra_entries:
        _append(ultra_entry)
    for om_entry in omlx_entries:
        _append(om_entry)
    for nm in discover_local_models(rt.state_dir):
        _append(nm)
    sync_subscription_connections(rt, [*sub_entries, *omlx_entries, *ultra_entries], is_chat_capable=is_chat_capable_model_id)
    for m in ollama_models:
        _append(m)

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
        # Preserve the display identity under its real provider prefix instead of a synthetic "active" bucket.
        active_prov = active.split(":", 1)[0].strip().lower() if ":" in active else "active"
        known_prov = active_prov if active_prov in _PROVIDER_LABELS else "active"
        _append({"id": active, "provider": known_prov, "available": known_prov in {"agy-acp", "agy", "codex", "xai-oauth", "grok"}})

    if not models:
        # Fresh CI and first-run machines can have no discovered local or Ollama models.
        # Keep the built-in default visible so /v1/models is never an empty catalog.
        fallback_id = (os.getenv("JAEGER_GATEWAY_OLLAMA_MODEL") or "deepseek-v4-pro:0813-cloud").strip()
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


def _catalog_model(rt: Any, *, model: str, **kwargs: Any) -> Any:
    if model.startswith("chatgpt:"):
        return rt.plan_access.model(model)
    if model.startswith("xai-oauth:"):
        return rt.xai_access.model(model, **({k: v for k, v in kwargs.items() if k == "timeout_s"}))
    if model.startswith("google-ai-ultra:"):
        kwargs.setdefault("state_dir", rt.state_dir)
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
            "agy-acp:",
            "grok:",
            "claude:",
            "gemini-cli:",
            "google-ai-ultra:",
        ))
        selected = _catalog_model(rt, model=model_id, timeout_s=45.0 if slow_start else 10.0)
        options = {"think": False} if isinstance(selected, OllamaModel) else {}
        model = guard_local_model_port(selected, governor=rt.governor, owner_tag="model-readiness")
        # Hosted GLMs can spend the entire short probe on reasoning before visible output.
        limit = 1024 if model_id in {"deepseek-v4-pro:0813-cloud", "qwen3.5:397b-cloud"} else 32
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
        worker_policy=payload.get("worker_policy"),
        allow_cross_provider=payload.get("allow_cross_provider"),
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
    raw_providers = rt.provider_config.list_providers(probe_ollama=True)
    store = getattr(rt, "store", None)
    disconnected_ids = get_disconnected_providers(store)
    custom_endpoints = list_provider_endpoints(store)
    providers: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for sub_row in subscription_provider_rows(rt, disconnected_ids=disconnected_ids):
        pid = str(sub_row.get("id") or "").strip()
        if pid and pid not in seen_ids:
            seen_ids.add(pid)
            providers.append(sub_row)
    for p in raw_providers:
        entry = dict(p)
        pid = str(entry.get("id") or "").strip()
        if pid:
            seen_ids.add(pid)
        is_disc = bool(
            pid
            and (
                pid in disconnected_ids
                or (pid == "omlx" and "omlx_local" in disconnected_ids)
                or (pid == "omlx_local" and "omlx" in disconnected_ids)
            )
        )
        if is_disc:
            entry["connected"] = False
            entry["available"] = False
            entry["disconnected"] = True
            entry["detail"] = "Disconnected by user in Settings -> Providers"
        else:
            entry.setdefault("available", bool(entry.get("connected", False)))
            entry["disconnected"] = False
        providers.append(entry)
    for ep in custom_endpoints:
        eid = str(ep.get("id") or "").strip()
        if not eid or eid in seen_ids:
            continue
        seen_ids.add(eid)
        enabled = bool(ep.get("enabled", True))
        is_disc = eid in disconnected_ids
        connected = enabled and not is_disc
        prov_type = str(ep.get("provider") or "openai_compatible")
        base_url = str(ep.get("base_url") or "")
        providers.append(
            {
                "id": eid,
                "name": str(ep.get("name") or eid),
                "label": str(ep.get("name") or eid),
                "provider": prov_type,
                "kind": "custom_endpoint",
                "custom_endpoint": True,
                "configured": True,
                "connected": connected,
                "available": connected,
                "disconnected": is_disc,
                "enabled": enabled,
                "has_api_key": False,
                "api_key_masked": "",
                "base_url": base_url,
                "detail": (
                    f"Custom endpoint ({prov_type}) at {base_url}"
                    if connected
                    else "Custom endpoint disabled or disconnected"
                ),
                "running_models": [],
            }
        )
    installed_ids = {str(m.get("id") or "") for m in ollama_client(rt).list_models() if m.get("id")}
    return {
        "ok": True,
        "providers": providers,
        "endpoints": custom_endpoints,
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
        except Exception:
            logger.debug("Handled exception", exc_info=True)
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
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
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


def _is_stale_risk_card(model_id: str, card: Mapping[str, Any]) -> bool:
    prov = str(card.get("provider") or "")
    if ":" in prov:
        return True
    residency = str((card.get("pricing") or {}).get("data_residency") or "")
    if is_cloud_model_id(model_id) and residency == "local_on_device":
        return True
    return False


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
        cached = stored.get(mid)
        if cached and not _is_stale_risk_card(mid, cached):
            cards.append(cached)
        else:
            rebuilt = build_static_risk_card(
                mid,
                provider=str(entry.get("provider") or ""),
                size_bytes=entry.get("size") if isinstance(entry.get("size"), int) else None,
            ).to_dict()
            if cached:
                rt.model_ledger.save_risk_card(mid, str(rebuilt.get("provider") or ""), rebuilt)
            cards.append(rebuilt)
    if model_id and model_id not in seen:
        cached = stored.get(model_id)
        if cached and not _is_stale_risk_card(model_id, cached):
            cards.append(cached)
        else:
            rebuilt = build_static_risk_card(model_id).to_dict()
            if cached:
                rt.model_ledger.save_risk_card(model_id, str(rebuilt.get("provider") or ""), rebuilt)
            cards.append(rebuilt)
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
