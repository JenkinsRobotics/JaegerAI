"""Ollama Cloud helpers and default ModelPort factory (extracted from providers.py)."""

from __future__ import annotations

import logging
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

logger = logging.getLogger(__name__)


def _prov() -> Any:
    return sys.modules["jaeger_models.providers"]


def resolve_ollama_cloud_key() -> str:
    """Ollama Cloud API key from the environment (the Gateway loads `secrets.env` into it)."""
    return (os.environ.get("OLLAMA_API_KEY") or "").strip()


OLLAMA_CLOUD_DEFAULT_BASE_URL = "https://ollama.com/v1"


def ollama_cloud_base_url() -> str:
    """Hosted OpenAI-compatible endpoint; `OLLAMA_CLOUD_BASE_URL` overrides it."""
    return (os.environ.get("OLLAMA_CLOUD_BASE_URL") or "").strip().rstrip("/") or OLLAMA_CLOUD_DEFAULT_BASE_URL


def cloud_request_name(model_id: str) -> str:
    """Hosted model name for the direct Ollama Cloud API: the local-proxy marker (`:cloud` / `-cloud`) is dropped."""
    name = (model_id or "").strip()
    if name.startswith("ollama_cloud:"):
        name = name.split(":", 1)[1].strip()
    for marker in (":cloud", "-cloud"):
        if name.endswith(marker):
            return name[: -len(marker)].strip()
    return name


OLLAMA_CLOUD_HOSTED_MODELS_URL = "https://ollama.com/v1/models"


def cloud_tag_name(hosted_name: str) -> str:
    """Catalog id in the proxy-marker convention the runtime and UI already recognise (`deepseek-v4-pro:0813-cloud`, `gpt-oss:120b-cloud`)."""
    name = (hosted_name or "").strip()
    if not name or name.endswith((":cloud", "-cloud")):
        return name
    return f"{name}-cloud" if ":" in name else f"{name}:cloud"


def list_hosted_ollama_cloud_models(
    fetch: Callable[..., Any] | None = None, *, timeout_s: float = 2.0
) -> list[dict[str, Any]]:
    """Ollama Cloud catalog from the hosted API (listing needs no credentials), so cloud entries do not depend on the Ollama app."""
    getter = fetch or _prov()._get_json
    try:
        data = getter(OLLAMA_CLOUD_HOSTED_MODELS_URL, timeout_s=timeout_s)
    except Exception:
        logger.debug("Handled exception in providers_cloud", exc_info=True)
        return []
    items = data.get("data") if isinstance(data, Mapping) else None
    out: list[dict[str, Any]] = []
    for item in items or []:
        hosted = str(item.get("id") or "").strip() if isinstance(item, Mapping) else ""
        if hosted:
            out.append(
                {"id": _prov().cloud_tag_name(hosted), "provider": "ollama_cloud", "size": None, "modified_at": None, "hosted_name": hosted}
            )
    return out


def is_cloud_model_id(model_id: str, *, size_bytes: int | None = None) -> bool:
    """Return True if a model identifier targets a cloud provider or Ollama Cloud stub."""
    low = (model_id or "").strip().lower()
    if not low:
        return False
    if low.startswith(("omlx:", "mlx:", "gguf:")):
        return False
    if low.startswith((
        "chatgpt:",
        "xai-oauth:",
        "codex:",
        "agy:",
        "agy-gemini:",
        "agy-claude:",
        "agy-acp:",
        "grok:",
        "claude:",
        "gemini-cli:",
        "anthropic:",
        "openai:",
        "openrouter:",
        "gemini:",
        "google:",
        "google-ai-ultra:",
        "nous:",
        "ollama_cloud:",
    )):
        return True
    if ":" in low:
        from .optional_providers import OPTIONAL_PROVIDER_BY_ID
        pref = low.split(":", 1)[0]
        spec = OPTIONAL_PROVIDER_BY_ID.get(pref)
        if spec is not None:
            return spec.kind != "local"
    if low.endswith((":cloud", "-cloud")) or ":cloud" in low or "-cloud" in low:
        return True
    return size_bytes is not None and 0 < size_bytes < 50_000


def build_default_model(
    *,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout_s: float | None = None,
    preflight_gate: Any = None,
    is_autonomous: bool = False,
    allow_local_fallback: bool = True,
    state_dir: Any = None,
) -> Any:
    """Resolve the active model provider from env, ContextVar overlay, or explicit override."""
    if is_autonomous and (model or "").strip().startswith("google-ai-ultra:"):
        raise ValueError("The personal Google AI plan requires a user-initiated request.")
    built = _build_default_model_inner(model=model, ollama_url=ollama_url, timeout_s=timeout_s, state_dir=state_dir)
    if preflight_gate is not None:
        from .preflight import PreflightGuardedModel
        if not isinstance(built, PreflightGuardedModel):
            explicit_route = str(getattr(built, "route_id", "") or "")
            return PreflightGuardedModel(
                built,
                gate=preflight_gate,
                is_autonomous=is_autonomous,
                allow_local_fallback=allow_local_fallback,
                route_id=explicit_route,
            )
    return built


def _build_default_model_inner(
    *,
    model: str | None = None,
    ollama_url: str | None = None,
    timeout_s: float | None = None,
    state_dir: Any = None,
) -> Any:
    from .overlay import resolve_overlaid_model

    chosen_raw = (model or os.environ.get("JAEGER_GATEWAY_OLLAMA_MODEL") or "deepseek-v4-pro:0813-cloud").strip()
    if chosen_raw.startswith(("chatgpt:", "xai-oauth:")):
        raise ValueError("Use Gateway plan access for subscription models.")
    # An explicit personal plan must never be redirected to a metered model via an overlay.
    if chosen_raw.startswith("google-ai-ultra:"):
        from .ultra_interactions import UltraModel

        return UltraModel(chosen_raw, state_dir, timeout_s)
    overlaid = resolve_overlaid_model(chosen_raw)
    if not isinstance(overlaid, str):
        return overlaid
    chosen = overlaid.strip() or chosen_raw
    http_timeout = {} if timeout_s is None else {"timeout_s": timeout_s}
    if chosen.startswith("omlx:"):
        from .omlx import OmlxLocalModel

        return OmlxLocalModel(chosen, **http_timeout)
    if chosen.startswith("mlx:"):
        from .local_engine import MlxLocalModel

        return MlxLocalModel(chosen)
    if chosen.startswith("gguf:"):
        from .local_engine import LlamaCppChatModel

        return LlamaCppChatModel(chosen)
    if chosen.startswith("agy-acp:"):
        from .antigravity_acp import AntigravityAcpModel

        return AntigravityAcpModel(chosen, **http_timeout)
    if chosen.startswith(("codex:", "agy:", "agy-gemini:", "agy-claude:", "grok:", "claude:", "gemini-cli:")):
        from .cli_subscription import CliSubscriptionModel

        return CliSubscriptionModel(chosen, **http_timeout)
    if chosen.startswith("anthropic:"):
        return _prov().AnthropicModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            require_api_key=True,
            route_id=chosen,
            **http_timeout,
        )
    if chosen.startswith("openai:"):
        base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        # Match route readiness. Local OpenAI-compatible servers can be keyless.
        local = urllib.parse.urlsplit(base_url).hostname in ("localhost", "127.0.0.1", "::1")
        return _prov().OpenAICompatModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            base_url=base_url,
            require_api_key=not local,
            provider_id="openai",
            route_id=chosen,
            **http_timeout,
        )
    if chosen.startswith("openrouter:"):
        return _prov().OpenAICompatModel(
            chosen.split(":", 1)[1],
            api_key=os.environ.get("OPENROUTER_API_KEY", ""),
            base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
            require_api_key=True,
            provider_id="openrouter",
            route_id=chosen,
            **http_timeout,
        )
    if chosen.startswith(("gemini:", "google:")):
        slug = chosen.split(":", 1)[1]
        return _prov().OpenAICompatModel(
            slug,
            api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", ""),
            base_url=os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
            require_api_key=True,
            provider_id="gemini",
            route_id=f"gemini:{slug}",
            **http_timeout,
        )
    if ":" in chosen and not chosen.startswith(("ollama:", "ollama_cloud:")):
        from .optional_providers import resolve_optional_provider_model

        optional_model = resolve_optional_provider_model(chosen, state_dir=state_dir, timeout_s=timeout_s)
        if optional_model is not None:
            return optional_model
    declared_cloud = chosen.startswith("ollama_cloud:")
    if chosen.startswith(("ollama:", "ollama_cloud:")):
        chosen = chosen.split(":", 1)[1]
    cloud_key = _prov().resolve_ollama_cloud_key()
    if cloud_key and (declared_cloud or _prov().is_cloud_model_id(chosen)):
        # Hosted route (hermes-agent ollama-cloud pattern): does not need the local Ollama app to be running.
        return _prov().OpenAICompatModel(
            _prov().cloud_request_name(chosen),
            api_key=cloud_key,
            base_url=_prov().ollama_cloud_base_url(),
            require_api_key=True,
            provider_id="ollama_cloud",
            route_id=f"ollama_cloud:{chosen}",
            **http_timeout,
        )
    return _prov().OllamaModel(
        model=chosen,
        declared_cloud=declared_cloud,
        base_url=ollama_url or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
        timeout_s=timeout_s,
    )


