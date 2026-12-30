"""Locate installed subscription CLI binaries on PATH and common install directories."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

_EXTRA_BIN_DIRS: tuple[str, ...] = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.local/bin",
    "~/.grok/bin",
    "~/.npm-global/bin",
    "~/.bun/bin",
)


_SCRUBBED_SUBSCRIPTION_ENV_KEYS: frozenset[str] = frozenset({
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "GEMINI_API_KEY",
    "GEMINI_BASE_URL",
    "GOOGLE_API_KEY",
    "XAI_API_KEY",
    "XAI_BASE_URL",
    "OPENROUTER_API_KEY",
    "OPENROUTER_BASE_URL",
    "OLLAMA_API_KEY",
    "NOUS_API_KEY",
    "DEEPSEEK_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "FIREWORKS_API_KEY",
    "CEREBRAS_API_KEY",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
    "JAEGER_GATEWAY_TOKEN",
    "JAEGER_AUTH_TOKEN",
    "JAEGER_PORTAL_TOKEN",
})


def scrub_subscription_cli_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a subprocess environment with metered API keys and Gateway secrets stripped.

    Prevents subscription CLIs (`codex`, `claude`, `gemini`, `grok`, `agy`) from silently
    billing paid API keys loaded from `<state_dir>/secrets.env` or leaking Gateway tokens.
    """
    src = base_env if base_env is not None else os.environ
    env = {
        k: v
        for k, v in src.items()
        if k not in _SCRUBBED_SUBSCRIPTION_ENV_KEYS
        and not k.startswith("JAEGER_SECRET_")
    }
    env.setdefault("NO_COLOR", "1")
    return env


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for raw_dir in _EXTRA_BIN_DIRS:
        candidate = Path(raw_dir).expanduser() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None
