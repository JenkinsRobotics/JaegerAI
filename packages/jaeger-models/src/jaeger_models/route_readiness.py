"""Readiness evidence for a configured model route."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from importlib.util import find_spec
from typing import Any
from urllib.parse import urlsplit

from .catalog import BUILTIN_PROFILES
from .fallback_chain import FallbackReason, classify_provider_error
from .optional_providers import OPTIONAL_PROVIDER_BY_ID, is_optional_provider_configured
from .provider_config import PROVIDER_SPECS
from .providers import ollama_cloud_base_url, resolve_ollama_cloud_key


def check_model_route(
    model_id: str, *, live_probe: Callable[[str], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    prefix, separator, suffix = model_id.partition(":")
    specs = {spec.id: spec for spec in PROVIDER_SPECS}
    cli_providers = ("codex", "agy", "agy-gemini", "agy-claude", "agy-acp", "grok", "claude", "gemini-cli")
    opt_spec = (
        OPTIONAL_PROVIDER_BY_ID.get(prefix.strip().lower())
        if separator and not suffix.strip().lower().endswith(("cloud", "-cloud"))
        else None
    )
    if opt_spec is not None and prefix not in specs:
        requested = suffix
        result = {"model_id": model_id, "provider": opt_spec.id, "status": "configured", "verified": False}
        if not requested.strip():
            return {**result, "status": "missing_model_id"}
        base_url = (os.environ.get(opt_spec.base_url_env, "") if opt_spec.base_url_env else "").strip() or opt_spec.default_base_url
        if base_url:
            result["base_url"] = base_url.rstrip("/")
        if not is_optional_provider_configured(opt_spec):
            return {**result, "status": "missing_credentials"}
        return result
    provider = prefix if separator and prefix in {*specs, "mlx", "gguf", "xai-oauth", *cli_providers} else "ollama"
    requested = suffix if provider == prefix and separator else model_id
    if provider == "ollama" and requested.casefold().endswith((":cloud", "-cloud")):
        provider = "ollama_cloud"
    spec = specs.get(provider)
    result = {"model_id": model_id, "provider": provider, "status": "configured", "verified": False}
    profile = BUILTIN_PROFILES.get(model_id) or BUILTIN_PROFILES.get(requested)
    if profile is not None:
        result["catalog_context_tokens"] = profile.context_window
    if not requested.strip():
        return {**result, "status": "missing_model_id"}
    if provider == "xai-oauth":
        result["base_url"] = "https://api.x.ai/v1"
    elif provider in cli_providers:
        from .cli_subscription import _find_binary

        bin_name = "gemini" if provider == "gemini-cli" else ("agy" if provider.startswith("agy") else provider)
        if _find_binary(bin_name) is None:
            return {**result, "status": "transport_unavailable"}
    elif provider in ("mlx", "gguf"):
        dependency = "mlx_lm" if provider == "mlx" else "llama_cpp"
        if find_spec(dependency) is None:
            return {**result, "status": "transport_unavailable"}
    else:
        # With a saved key the cloud route is served by Ollama's hosted API and does not depend on the local app.
        direct_cloud = provider == "ollama_cloud" and bool(resolve_ollama_cloud_key())
        if direct_cloud:
            raw_url = ollama_cloud_base_url()
        else:
            endpoint_spec = specs["ollama"] if provider == "ollama_cloud" else spec
            assert endpoint_spec is not None
            raw_url = os.environ.get(endpoint_spec.base_url_env)  # type: ignore[arg-type]
            if provider == "omlx" and not raw_url:
                raw_url = os.environ.get("OMLX_HOST")
            raw_url = raw_url or endpoint_spec.default_base_url
        try:
            url = urlsplit(raw_url)
            valid = url.scheme in ("https", "http") and url.hostname and not url.username and not url.password
        except ValueError:
            valid = False
        if not valid:
            return {**result, "status": "invalid_endpoint"}
        result["base_url"] = raw_url.rstrip("/")
        if not direct_cloud and provider not in ("ollama", "ollama_cloud", "omlx") and spec is not None:
            key = os.environ.get(spec.api_key_env) or (os.environ.get("GOOGLE_API_KEY") if provider == "gemini" else "")
            local_compat = provider == "openai" and url.hostname in ("localhost", "127.0.0.1", "::1")
            if not key and not local_compat:
                return {**result, "status": "missing_credentials"}
    if live_probe is None:
        return result
    if provider in ("mlx", "gguf"):
        return {**result, "status": "live_probe_unavailable"}
    try:
        response = live_probe(model_id)
    except (OSError, RuntimeError, ValueError) as exc:
        code = getattr(exc, "code", None) or getattr(exc.__cause__, "code", None)
        if provider == "omlx" and code == 507:
            return {**result, "status": "probe_failed", "reason": "insufficient_memory"}
        if code == 410:
            return {**result, "status": "probe_failed", "reason": "model_retired"}
        reason = classify_provider_error(str(exc), status_code=code if isinstance(code, int) else None)
        return {**result, "status": "probe_failed", "reason": reason.value if reason != FallbackReason.NO_FALLBACK else "provider_error"}
    served = response.get("served_model")
    if not isinstance(served, str) or not served.strip():
        return {**result, "status": "served_model_unreported"}
    requested_name = requested.casefold()
    valid_names = {requested_name}
    if provider == "ollama_cloud":
        # Ollama may omit its routing suffix, while the model's version remains significant.
        valid_names.add(requested_name.removesuffix(":cloud").removesuffix("-cloud"))
    if served.casefold() not in valid_names:
        return {**result, "status": "served_model_mismatch"}
    if not str(response.get("content") or "").strip():
        return {**result, "status": "empty_response"}
    return {**result, "status": "verified", "verified": True}
