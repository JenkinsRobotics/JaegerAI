"""Canonical reasoning-effort vocabulary, wire clamping, and per-model capabilities.

Single source of truth shared across `jaeger-models`, `jaeger-gateway`, Nexus WebUI,
and the Hermes iOS compatibility layer:
- Supports the full effort ladder (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`).
- Normalizes synonyms (`off`/`disabled`/`false`/`0` -> `none`, `min` -> `minimal`, `med` -> `medium`).
- Clamps cleanly to each provider/model wire vocabulary so upstream endpoints never 400.
- Exposes honest per-model capabilities (`reasoning`, `can_disable_reasoning`, `fast`, `reasoning_efforts`).
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "EFFORT_LADDER",
    "VALID_REASONING_EFFORTS",
    "clamp_reasoning_effort",
    "model_capabilities",
    "normalize_reasoning_effort",
    "supported_efforts_for_model",
]

EFFORT_LADDER: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)

VALID_REASONING_EFFORTS: tuple[str, ...] = EFFORT_LADDER

_EFFORT_SYNONYMS: dict[str, str] = {
    "none": "none",
    "off": "none",
    "disable": "none",
    "disabled": "none",
    "false": "none",
    "0": "none",
    "minimal": "minimal",
    "min": "minimal",
    "low": "low",
    "medium": "medium",
    "med": "medium",
    "default": "medium",
    "high": "high",
    "xhigh": "xhigh",
    "x-high": "xhigh",
    "extra-high": "xhigh",
    "extra_high": "xhigh",
    "max": "max",
    "ultra": "ultra",
}

_CODEX_NO_DISABLE_PREFIXES: tuple[str, ...] = (
    "gpt-6.3-astra",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-sol",
    "gpt-6-astra",
)

_NON_REASONING_MARKERS: tuple[str, ...] = (
    "non-reasoning",
    "non_reasoning",
    "-tts",
    "_tts",
    "whisper",
    "embed",
    "rerank",
)


def normalize_reasoning_effort(raw: Any, *, default: str | None = None) -> str | None:
    """Normalize any user/wire reasoning effort string into `EFFORT_LADDER`, else *default*."""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return "medium" if raw else "none"
    text = str(raw).strip().lower()
    if not text:
        return default
    return _EFFORT_SYNONYMS.get(text, default)


def _split_provider_slug(model_id: str, provider: str = "") -> tuple[str, str]:
    mid = str(model_id or "").strip()
    prov = str(provider or "").strip().lower()
    if ":" in mid:
        left, right = mid.split(":", 1)
        if not prov:
            prov = left.strip().lower()
        return prov, right.strip().lower()
    return prov, mid.lower()


def supported_efforts_for_model(model_id: str, *, provider: str = "") -> tuple[str, ...]:
    """Return the wire-accepted effort levels for *model_id* on *provider*."""
    prov, bare = _split_provider_slug(model_id, provider)
    if any(tok in bare for tok in _NON_REASONING_MARKERS):
        return ()
    if prov in ("codex", "chatgpt", "openai", "openai-codex"):
        if any(bare.startswith(pref) for pref in _CODEX_NO_DISABLE_PREFIXES):
            return ("low", "medium", "high", "xhigh", "max")
        if bare.startswith(("gpt-6", "gpt-5.6")):
            return ("none", "low", "medium", "high", "xhigh", "max")
        return ("none", "low", "medium", "high", "xhigh")
    if prov in ("grok", "xai", "xai-oauth"):
        if bare.startswith(("grok-4.7", "grok-4.6", "grok-4.5")):
            return ("low", "medium", "high", "xhigh")
        return ("low", "medium", "high")
    if prov == "google-ai-ultra":
        from .ultra_interactions import PLAN_MODELS

        spec = PLAN_MODELS.get(f"google-ai-ultra:{bare}")
        return spec["thinking_levels"] if spec else ()
    if prov in ("agy-gemini", "agy-acp", "gemini", "gemini-cli"):
        if "orchestrator" in bare:
            return ()
        if "neon" in bare or "hydrogen" in bare or "helium" in bare:
            return ("low", "medium", "high", "xhigh")
        return ("low", "medium", "high")
    if prov == "agy-claude":
        return ("low", "medium", "high")
    if prov in ("claude", "anthropic"):
        return ("none", "low", "medium", "high", "max")
    if prov in ("omlx", "omlx_local", "ollama", "ollama_local", "ollama_cloud", "gguf", "local_gguf", "local_mlx"):
        return ("none", "low", "medium", "high")
    return ("none", "low", "medium", "high")


def clamp_reasoning_effort(effort: Any, *, provider: str = "", model: str = "") -> str | None:
    """Clamp *effort* to the nearest supported wire level (preferring nearest weaker level)."""
    norm = normalize_reasoning_effort(effort, default=None)
    if norm is None:
        return None
    supported = supported_efforts_for_model(model, provider=provider)
    if not supported:
        return None
    if norm in supported:
        return norm
    target_idx = EFFORT_LADDER.index(norm)
    weaker = [lvl for lvl in supported if EFFORT_LADDER.index(lvl) < target_idx]
    if weaker:
        return max(weaker, key=EFFORT_LADDER.index)
    return min(supported, key=EFFORT_LADDER.index)


_NON_CHAT_MARKERS: tuple[str, ...] = (
    "-tts",
    "_tts",
    "whisper",
    "embed",
    "rerank",
)

_VISION_MARKERS: tuple[str, ...] = (
    "gpt-6",
    "gpt-5",
    "gpt-4o",
    "gpt-4.1",
    "claude-3",
    "claude-4",
    "claude-5",
    "claude-sonnet",
    "claude-opus",
    "claude-haiku-4",
    "gemini",
    "grok-4",
    "grok-2-vision",
    "vision",
    "-vl",
    "llava",
    "pixtral",
    "ministral-3",
    "gemma-4",
)


def model_capabilities(model_id: str, *, provider: str = "") -> dict[str, Any]:
    """Return normalized capabilities dict for Nexus WebUI and Hermes iOS model pickers."""
    prov, bare = _split_provider_slug(model_id, provider)
    efforts = supported_efforts_for_model(model_id, provider=prov)
    non_chat = any(tok in bare for tok in _NON_CHAT_MARKERS)
    reasoning = bool(efforts) and not any(tok in bare for tok in _NON_REASONING_MARKERS)
    can_disable = reasoning
    vision = prov != "google-ai-ultra" and not non_chat and any(tok in bare for tok in _VISION_MARKERS)
    tools = not non_chat and not bare.startswith(("o1-mini", "o1-preview"))
    structured_output = prov != "google-ai-ultra" and not non_chat
    prompt_caching = not non_chat and (
        prov in (
            "codex",
            "chatgpt",
            "openai",
            "openai-codex",
            "agy-claude",
            "claude",
            "anthropic",
            "agy-gemini",
            "agy-acp",
            "gemini",
            "gemini-cli",
            "google-ai-ultra",
            "grok",
            "xai",
            "xai-oauth",
            "deepseek",
            "omlx",
            "omlx_local",
            "local_mlx",
        )
        or any(bare.startswith(p) for p in ("gpt-", "claude-", "gemini-", "grok-", "deepseek-"))
    )
    return {
        "fast": False,
        "reasoning": reasoning,
        "can_disable_reasoning": can_disable,
        "reasoning_efforts": list(efforts) if reasoning else [],
        "vision": vision,
        "tools": tools,
        "structured_output": structured_output,
        "prompt_caching": prompt_caching,
    }
