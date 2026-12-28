"""Small Hermes phone protocol helpers: model-id qualification and timestamp parsing."""

from __future__ import annotations

import logging

_LOG = logging.getLogger("jaeger_gateway.compat.hermes.phone_protocol")


def _qualify_phone_model(model, provider) -> str:
    """Keep a Hermes provider slug on the stored model id. Bare names route to the wrong backend."""
    if not isinstance(model, str):
        return ""
    bare = model.strip()
    if not bare:
        return ""
    slug = provider.strip() if isinstance(provider, str) else ""
    if bare.startswith("openai-codex:"):
        return "codex:" + bare.removeprefix("openai-codex:")
    if slug == "openai-codex":
        slug = "codex"
    if slug and ":" not in bare and "/" not in bare:
        from .phone_catalog import _CLOUD_PROVIDERS

        if slug in _CLOUD_PROVIDERS or slug in {"omlx", "gguf", "ollama"}:
            return f"{slug}:{bare}"
    return bare


def _epoch_ts(val) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str) and val.strip():
        from datetime import datetime
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
        except ValueError as exc:
            _LOG.debug("Ignoring non-ISO session timestamp %r: %s", val, exc)
            return 0.0
    return 0.0
