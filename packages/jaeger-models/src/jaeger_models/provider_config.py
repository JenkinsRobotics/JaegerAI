"""Provider credential, endpoint, and cloud model catalog management for jaeger-models.

Stores API keys and custom provider URLs outside the git repository in
``<state_dir>/secrets.env`` (chmod 0600) and mirrors updates into the live
process environment. Raw secrets are NEVER returned by status queries — only
masked previews and boolean configuration status.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from .provider_telemetry import estimate_model_pricing
from .providers import OllamaModel, is_cloud_model_id

__all__ = [
    "BUILTIN_CLOUD_MODELS",
    "PROVIDER_SPECS",
    "ProviderConfigStore",
    "ProviderSpec",
    "load_secrets_into_env",
    "mask_secret",
]

_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


def mask_secret(value: str) -> str:
    """Return a non-reversible masked preview of an API key."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••" + raw[-2:] if len(raw) >= 4 else "••••"
    return f"{raw[:4]}…{raw[-4:]}"


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = _ENV_LINE_RE.match(stripped)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            values[key] = val
    except OSError:
        return {}
    return values


def _write_env_file(path: Path, updates: Mapping[str, str | None]) -> None:
    """Atomically update keys in `<state_dir>/secrets.env` (0o600), preserving unrelated lines."""
    existing_lines: list[str] = []
    if path.is_file():
        try:
            existing_lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            existing_lines = []

    remaining = dict(updates)
    out_lines: list[str] = []
    for line in existing_lines:
        m = _ENV_LINE_RE.match(line.strip())
        if m and m.group(1) in remaining:
            key = m.group(1)
            new_val = remaining.pop(key)
            if new_val is not None and new_val != "":
                safe = new_val.replace("\n", "").replace("\r", "")
                out_lines.append(f"{key}={json.dumps(safe)}")
            # If None or empty string -> omit (clear key)
            continue
        out_lines.append(line)

    for key, new_val in remaining.items():
        if new_val is not None and new_val != "":
            safe = new_val.replace("\n", "").replace("\r", "")
            out_lines.append(f"{key}={json.dumps(safe)}")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    content = ("\n".join(out_lines) + "\n") if out_lines else ""
    tmp.write_text(content, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_secrets_into_env(state_dir: Path) -> int:
    """Load saved provider keys from `<state_dir>/secrets.env` without overriding explicit env vars."""
    path = Path(state_dir).expanduser().resolve() / "secrets.env"
    loaded = 0
    for key, val in _parse_env_file(path).items():
        if val and not os.environ.get(key):
            os.environ[key] = val
            loaded += 1
    return loaded


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    name: str
    kind: str  # "local" | "cloud"
    api_key_env: str = ""
    base_url_env: str = ""
    default_base_url: str = ""
    model_prefix: str = ""
    docs_url: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PROVIDER_SPECS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="ollama",
        name="Ollama (Local)",
        kind="local",
        base_url_env="OLLAMA_HOST",
        default_base_url="http://127.0.0.1:11434",
        model_prefix="",
        docs_url="https://ollama.com",
        description="On-device Apple Silicon GGUF inference — zero API cost, private, and supports pulling local & :cloud tags.",
    ),
    ProviderSpec(
        id="omlx",
        name="oMLX (Local Apple Silicon MLX)",
        kind="local",
        api_key_env="OMLX_API_KEY",
        base_url_env="OMLX_BASE_URL",
        default_base_url="http://127.0.0.1:8000",
        model_prefix="omlx:",
        docs_url="https://github.com/jundot/omlx",
        description="On-device MLX inference server (including SSD N-gram Offload for Qwen4-35B on 32 GB Apple Silicon).",
    ),
    ProviderSpec(
        id="ollama_cloud",
        name="Ollama Cloud",
        kind="cloud",
        api_key_env="OLLAMA_API_KEY",
        default_base_url="https://ollama.com",
        model_prefix="",
        docs_url="https://ollama.com/settings/keys",
        description="Hosted frontier models routed through Ollama (:cloud tags) with balance & usage telemetry.",
    ),
    ProviderSpec(
        id="anthropic",
        name="Anthropic",
        kind="cloud",
        api_key_env="ANTHROPIC_API_KEY",
        base_url_env="ANTHROPIC_BASE_URL",
        default_base_url="https://api.anthropic.com",
        model_prefix="anthropic:",
        docs_url="https://console.anthropic.com/settings/keys",
        description="Claude Opus, Sonnet, and Haiku models via native Messages API with prompt caching.",
    ),
    ProviderSpec(
        id="openai",
        name="OpenAI",
        kind="cloud",
        api_key_env="OPENAI_API_KEY",
        base_url_env="OPENAI_BASE_URL",
        default_base_url="https://api.openai.com/v1",
        model_prefix="openai:",
        docs_url="https://platform.openai.com/api-keys",
        description="GPT-5, GPT-4.1, and o-series models (or any OpenAI-compatible endpoint via custom Base URL).",
    ),
    ProviderSpec(
        id="openrouter",
        name="OpenRouter",
        kind="cloud",
        api_key_env="OPENROUTER_API_KEY",
        base_url_env="OPENROUTER_BASE_URL",
        default_base_url="https://openrouter.ai/api/v1",
        model_prefix="openrouter:",
        docs_url="https://openrouter.ai/keys",
        description="Unified gateway across 200+ cloud models with live credit balance and per-token pricing.",
    ),
    ProviderSpec(
        id="gemini",
        name="Google Gemini",
        kind="cloud",
        api_key_env="GEMINI_API_KEY",
        base_url_env="GEMINI_BASE_URL",
        default_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model_prefix="gemini:",
        docs_url="https://aistudio.google.com/apikey",
        description="Gemini 2.5 Pro & Flash with 1M context window via Google's OpenAI-compatible API.",
    ),
)

_SPEC_BY_ID: dict[str, ProviderSpec] = {s.id: s for s in PROVIDER_SPECS}

BUILTIN_CLOUD_MODELS: tuple[dict[str, Any], ...] = (
    # Ollama Cloud
    {"id": "mistral-large-4:cloud", "provider": "ollama_cloud", "label": "Mistral Large 4 (Ollama Cloud)", "pullable": True, "notes": "Strong general & tool calling via Ollama Cloud."},
    {"id": "deepseek-v4-pro:0813-cloud", "provider": "ollama_cloud", "label": "DeepSeek V4 Pro (Ollama Cloud)", "pullable": True, "notes": "High reasoning depth at low cost per MTok."},
    {"id": "deepseek-v4-flash:0731-cloud", "provider": "ollama_cloud", "label": "DeepSeek V4 Flash (Ollama Cloud)", "pullable": True, "notes": "Fast, inexpensive cloud coding & reasoning."},
    {"id": "qwen3.5:397b-cloud", "provider": "ollama_cloud", "label": "Qwen 3.5 397B (Ollama Cloud)", "pullable": True, "notes": "Frontier MoE reasoning & coding via Ollama Cloud."},
    {"id": "kimi-k2.7-code:cloud", "provider": "ollama_cloud", "label": "Kimi K2.7 Code (Ollama Cloud)", "pullable": True, "notes": "Agentic coding specialist via Ollama Cloud."},
    {"id": "glm-5.3:cloud", "provider": "ollama_cloud", "label": "GLM 5.3 (Ollama Cloud)", "pullable": True, "notes": "Strong multilingual & engineering assistant."},
    # Anthropic
    {"id": "anthropic:claude-sonnet-4-5", "provider": "anthropic", "label": "Claude Sonnet 4.5", "pullable": False, "notes": "Top-tier coding, tool use, and careful repo hygiene."},
    {"id": "anthropic:claude-opus-4-1", "provider": "anthropic", "label": "Claude Opus 4.1", "pullable": False, "notes": "Maximum frontier reasoning depth for hard architecture."},
    {"id": "anthropic:claude-haiku-4-5", "provider": "anthropic", "label": "Claude Haiku 4.5", "pullable": False, "notes": "Fast, economical Anthropic model."},
    # OpenAI
    {"id": "openai:gpt-5", "provider": "openai", "label": "GPT-5", "pullable": False, "notes": "Flagship OpenAI coding & reasoning model."},
    {"id": "openai:gpt-5-mini", "provider": "openai", "label": "GPT-5 Mini", "pullable": False, "notes": "Fast, cost-effective everyday OpenAI model."},
    {"id": "openai:o4-mini", "provider": "openai", "label": "o4-mini", "pullable": False, "notes": "Compact OpenAI reasoning specialist."},
    # OpenRouter
    {"id": "openrouter:anthropic/claude-sonnet-4.5", "provider": "openrouter", "label": "Claude Sonnet 4.5 (OpenRouter)", "pullable": False, "notes": "Claude Sonnet billed via OpenRouter credits."},
    {"id": "openrouter:google/gemini-2.5-pro", "provider": "openrouter", "label": "Gemini 2.5 Pro (OpenRouter)", "pullable": False, "notes": "1M-context reasoning via OpenRouter."},
    {"id": "openrouter:deepseek/deepseek-r1", "provider": "openrouter", "label": "DeepSeek R1 (OpenRouter)", "pullable": False, "notes": "Open-weights reasoning model via OpenRouter."},
    # Google Gemini
    {"id": "gemini:gemini-2.5-flash", "provider": "gemini", "label": "Gemini 2.5 Flash", "pullable": False, "notes": "Direct Google AI Studio — ultra-fast & low cost."},
    {"id": "gemini:gemini-pro-latest", "provider": "gemini", "label": "Gemini Pro (Latest)", "pullable": False, "notes": "Direct Google AI Studio — 1M context, flagship coding & multimodal."},
)


class ProviderConfigStore:
    """Manages provider credentials (`secrets.env`) and user-pinned cloud models (`cloud_models.json`)."""

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._secrets_path = self._state_dir / "secrets.env"
        self._cloud_models_path = self._state_dir / "cloud_models.json"

    def _effective_env(self, key: str) -> str:
        if not key:
            return ""
        val = os.environ.get(key, "")
        if val:
            return val
        return _parse_env_file(self._secrets_path).get(key, "")

    def list_pinned_cloud_models(self) -> list[dict[str, Any]]:
        if not self._cloud_models_path.is_file():
            return []
        try:
            raw = json.loads(self._cloud_models_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [dict(item) for item in raw if isinstance(item, Mapping) and item.get("id")]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def add_cloud_model(self, model_id: str, *, provider: str = "", label: str = "") -> dict[str, Any]:
        mid = (model_id or "").strip()
        if not mid:
            raise ValueError("model id is required")
        prov = (provider or "").strip().lower()
        if not prov:
            for spec in PROVIDER_SPECS:
                if spec.model_prefix and mid.startswith(spec.model_prefix):
                    prov = spec.id
                    break
            if not prov:
                prov = "ollama_cloud" if is_cloud_model_id(mid) else "ollama"
        elif prov in _SPEC_BY_ID:
            prefix = _SPEC_BY_ID[prov].model_prefix
            if prefix and not mid.startswith(prefix):
                mid = prefix + mid

        existing = self.list_pinned_cloud_models()
        entry = {
            "id": mid,
            "provider": prov,
            "label": (label or mid).strip(),
            "pinned": True,
        }
        updated = [e for e in existing if e.get("id") != mid]
        updated.append(entry)
        self._cloud_models_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._cloud_models_path.with_name(f".{self._cloud_models_path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._cloud_models_path)
        return entry

    def remove_cloud_model(self, model_id: str) -> bool:
        mid = (model_id or "").strip()
        existing = self.list_pinned_cloud_models()
        nxt = [e for e in existing if e.get("id") != mid]
        if len(nxt) == len(existing):
            return False
        self._cloud_models_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._cloud_models_path.with_name(f".{self._cloud_models_path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(nxt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._cloud_models_path)
        return True

    def list_providers(self, *, probe_ollama: bool = True) -> list[dict[str, Any]]:
        ollama_host = self._effective_env("OLLAMA_HOST") or "http://127.0.0.1:11434"
        ollama_probe: dict[str, Any] = {"ok": False, "models_count": 0}
        ollama_models: list[dict[str, Any]] = []
        ollama_running: list[dict[str, Any]] = []
        if probe_ollama:
            om = OllamaModel(base_url=ollama_host)
            ollama_models = om.list_models()
            ollama_running = om.list_running()
            ollama_probe = {"ok": len(ollama_models) > 0 or om.probe().get("ok", False), "models_count": len(ollama_models)}

        cloud_tags_in_ollama = [m for m in ollama_models if m.get("provider") == "ollama_cloud"]
        local_tags_in_ollama = [m for m in ollama_models if m.get("provider") != "ollama_cloud"]

        out: list[dict[str, Any]] = []
        for spec in PROVIDER_SPECS:
            raw_key = self._effective_env(spec.api_key_env) if spec.api_key_env else ""
            if spec.id == "gemini" and not raw_key:
                raw_key = self._effective_env("GOOGLE_API_KEY")
            base_url = (self._effective_env(spec.base_url_env) if spec.base_url_env else "") or spec.default_base_url

            if spec.id == "omlx":
                from .omlx import list_omlx_models

                omlx_models = list_omlx_models(base_url=base_url) if probe_ollama else []
                configured = True
                connected = len(omlx_models) > 0
                detail = (
                    f"{len(omlx_models)} local MLX model(s) served at {base_url}"
                    if connected
                    else f"oMLX server unreachable at {base_url}"
                )
            elif spec.id == "ollama":
                configured = True
                connected = bool(ollama_probe.get("ok"))
                detail = (
                    f"{len(local_tags_in_ollama)} local model(s), {len(ollama_running)} loaded in memory"
                    if connected
                    else f"Ollama daemon unreachable at {base_url}"
                )
            elif spec.id == "ollama_cloud":
                configured = bool(raw_key) or len(cloud_tags_in_ollama) > 0
                connected = configured and (bool(raw_key) or bool(ollama_probe.get("ok")))
                detail = (
                    f"{len(cloud_tags_in_ollama)} :cloud tag(s) in Ollama"
                    + (" + API key saved" if raw_key else " (add OLLAMA_API_KEY for live balance)")
                    if configured
                    else "Add OLLAMA_API_KEY or pull any :cloud model tag"
                )
            else:
                configured = bool(raw_key)
                connected = configured
                detail = (
                    f"API key configured ({mask_secret(raw_key)})"
                    if configured
                    else f"Set {spec.api_key_env} to enable {spec.name} models"
                )

            out.append(
                {
                    **spec.to_dict(),
                    "configured": configured,
                    "connected": connected,
                    "has_api_key": bool(raw_key),
                    "api_key_masked": mask_secret(raw_key),
                    "base_url": base_url,
                    "detail": detail,
                    "running_models": ollama_running if spec.id == "ollama" else [],
                }
            )
        return out

    def configure_provider(
        self,
        provider_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        clear_api_key: bool = False,
    ) -> dict[str, Any]:
        pid = (provider_id or "").strip().lower()
        if pid not in _SPEC_BY_ID:
            raise ValueError(f"Unknown provider {provider_id!r}; expected one of {tuple(_SPEC_BY_ID)}")
        spec = _SPEC_BY_ID[pid]
        updates: dict[str, str | None] = {}

        if spec.api_key_env:
            if clear_api_key:
                updates[spec.api_key_env] = None
                os.environ.pop(spec.api_key_env, None)
            elif api_key is not None and api_key.strip():
                clean_key = api_key.strip()
                updates[spec.api_key_env] = clean_key
                os.environ[spec.api_key_env] = clean_key

        if spec.base_url_env and base_url is not None:
            clean_url = base_url.strip()
            if clean_url:
                updates[spec.base_url_env] = clean_url
                os.environ[spec.base_url_env] = clean_url
            else:
                updates[spec.base_url_env] = None
                os.environ.pop(spec.base_url_env, None)

        if updates:
            _write_env_file(self._secrets_path, updates)

        statuses = {p["id"]: p for p in self.list_providers(probe_ollama=(pid == "ollama"))}
        return {"ok": True, "provider": statuses[pid], "providers": list(statuses.values())}

    def cloud_catalog(self, *, installed_ids: set[str] | None = None) -> list[dict[str, Any]]:
        """Return curated + user-pinned cloud models enriched with pricing and provider status."""
        installed = installed_ids or set()
        providers_map = {p["id"]: p for p in self.list_providers(probe_ollama=False)}
        seen: set[str] = set()
        entries: list[dict[str, Any]] = []

        for item in [*self.list_pinned_cloud_models(), *BUILTIN_CLOUD_MODELS]:
            mid = str(item["id"])
            if mid in seen:
                continue
            seen.add(mid)
            prov = str(item.get("provider") or "cloud")
            pinfo = providers_map.get(prov, {})
            pricing = estimate_model_pricing(mid, provider=prov).to_dict()
            entries.append(
                {
                    "id": mid,
                    "label": str(item.get("label") or mid),
                    "provider": prov,
                    "provider_name": str(pinfo.get("name") or prov),
                    "provider_configured": bool(pinfo.get("configured")),
                    "pullable": bool(item.get("pullable", False)),
                    "installed": mid in installed or bool(item.get("pinned")) or (bool(pinfo.get("configured")) and not item.get("pullable", False)),
                    "pinned": bool(item.get("pinned", False)),
                    "notes": str(item.get("notes") or ""),
                    "pricing": pricing,
                }
            )
        return entries
