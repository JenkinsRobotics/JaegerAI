"""Unified validated provider configuration schema and declarative fallback chains.

Defines a single schema for:
- Local (MLX / oMLX only; never Ollama) and cloud providers,
- Declarative per-task fallback chains across chat, code, vision, and voice,
- Health check / cooldown failover policy, and
- Enforced usage-tracker bindings for every keyed provider.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from jaeger_models.fallback_chain import FallbackStep
from jaeger_models.optional_providers import OPTIONAL_PROVIDER_SPECS
from jaeger_models.provider_config import PROVIDER_SPECS
from jaeger_models.provider_usage import (
    ProviderUsageRegistry,
    build_default_usage_registry,
)

SCHEMA_VERSION = 1
TASK_KINDS: tuple[str, ...] = ("chat", "code", "vision", "voice")
_TASK_KIND_SET: frozenset[str] = frozenset(TASK_KINDS)
VALID_PROVIDER_KINDS: frozenset[str] = frozenset({"local", "cloud"})
VALID_LOCAL_BACKENDS: frozenset[str] = frozenset({"omlx", "mlx"})
DISALLOWED_LOCAL_BACKENDS: frozenset[str] = frozenset({"ollama"})

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,127}$")


class ProviderConfigError(ValueError):
    """Raised when a unified provider configuration fails schema validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors: tuple[str, ...] = tuple(errors)
        super().__init__("Invalid provider config: " + "; ".join(self.errors))


@dataclass(frozen=True, slots=True)
class ProviderEntrySchema:
    """Validated declaration for one local or cloud model provider."""

    id: str
    kind: str  # "local" | "cloud"
    backend: str = ""  # for local: "omlx" | "mlx"
    base_url: str = ""
    api_key_env: str = ""
    requires_key: bool = False
    usage_tracker: str = ""
    capabilities: tuple[str, ...] = ("chat",)
    models: tuple[str, ...] = ()
    timeout_s: float = 60.0
    max_retries: int = 1
    enabled: bool = True
    priority: int = 100
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "backend": self.backend,
            "base_url": self.base_url,
            "api_key_env": self.api_key_env,
            "requires_key": self.requires_key,
            "usage_tracker": self.usage_tracker,
            "capabilities": list(self.capabilities),
            "models": list(self.models),
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
            "enabled": self.enabled,
            "priority": self.priority,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class FallbackChainEntry:
    """One ordered candidate inside a declarative per-task fallback chain."""

    provider_id: str
    model_id: str = ""
    label: str = ""

    def to_fallback_step(self, *, resolved_model_id: str = "") -> FallbackStep:
        mid = (resolved_model_id or self.model_id).strip()
        return FallbackStep(
            provider_key=self.provider_id,
            model_id=mid,
            label=self.label or f"{self.provider_id}:{mid or 'auto'}",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "label": self.label,
        }


@dataclass(frozen=True, slots=True)
class TaskFallbackChain:
    """Declarative ordered fallback chain for a single task kind."""

    task_kind: str
    steps: tuple[FallbackChainEntry, ...]
    allow_local_fallback: bool = True
    max_attempts: int = 4

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_kind": self.task_kind,
            "steps": [step.to_dict() for step in self.steps],
            "allow_local_fallback": self.allow_local_fallback,
            "max_attempts": self.max_attempts,
        }


@dataclass(frozen=True, slots=True)
class HealthPolicySchema:
    """Health-check and failover cooldown thresholds."""

    unhealthy_threshold: int = 2
    cooldown_s: float = 60.0
    max_cooldown_s: float = 3600.0
    probe_timeout_s: float = 3.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "unhealthy_threshold": self.unhealthy_threshold,
            "cooldown_s": self.cooldown_s,
            "max_cooldown_s": self.max_cooldown_s,
            "probe_timeout_s": self.probe_timeout_s,
        }


@dataclass(frozen=True, slots=True)
class UnifiedProviderConfig:
    """Root validated configuration for providers, per-task chains, and health policy."""

    schema_version: int
    providers: dict[str, ProviderEntrySchema]
    task_chains: dict[str, TaskFallbackChain]
    default_task: str = "chat"
    health_policy: HealthPolicySchema = field(default_factory=HealthPolicySchema)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "default_task": self.default_task,
            "health_policy": self.health_policy.to_dict(),
            "providers": {pid: p.to_dict() for pid, p in self.providers.items()},
            "task_chains": {tk: tc.to_dict() for tk, tc in self.task_chains.items()},
        }


def _validate_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _validate_provider(
    entry: ProviderEntrySchema,
    *,
    usage_registry: ProviderUsageRegistry | None,
) -> list[str]:
    errs: list[str] = []
    if not _SLUG_RE.match(entry.id):
        errs.append(f"provider id {entry.id!r} must match {_SLUG_RE.pattern}")
    if entry.kind not in VALID_PROVIDER_KINDS:
        errs.append(f"provider {entry.id!r} has invalid kind {entry.kind!r}")
    backend = entry.backend.strip().lower()
    if "ollama" in entry.id.strip().lower():
        errs.append(f"provider id {entry.id!r} refers to disallowed provider ollama; use MLX/oMLX only")
    backend_disallowed = "ollama" in backend or backend in DISALLOWED_LOCAL_BACKENDS
    if backend_disallowed:
        errs.append(f"provider {entry.id!r} uses disallowed local backend {backend!r}; use MLX/oMLX only")
    if entry.kind == "local" and not backend_disallowed and backend not in VALID_LOCAL_BACKENDS:
        errs.append(f"local provider {entry.id!r} backend must be one of {sorted(VALID_LOCAL_BACKENDS)}")
    if "ollama" in entry.api_key_env.strip().lower():
        errs.append(f"provider {entry.id!r} api_key_env refers to disallowed provider ollama; use MLX/oMLX only")
    if any(m.strip().lower().startswith(("ollama:", "ollama/", "ollama_cloud:", "ollama_cloud/")) for m in entry.models):
        errs.append(f"provider {entry.id!r} declares disallowed ollama models; use MLX/oMLX only")
    if entry.base_url:
        if not _validate_url(entry.base_url):
            errs.append(f"provider {entry.id!r} has invalid base_url {entry.base_url!r}")
        else:
            try:
                port = urlparse(entry.base_url).port
            except ValueError as exc:
                errs.append(f"provider {entry.id!r} has invalid base_url {entry.base_url!r}: {exc}")
                port = None
            if "ollama" in unquote(entry.base_url).lower() or port == 11434:
                errs.append(f"provider {entry.id!r} base_url refers to disallowed provider ollama; use MLX/oMLX only")
    if entry.api_key_env and not _ENV_VAR_RE.match(entry.api_key_env):
        errs.append(f"provider {entry.id!r} has invalid api_key_env {entry.api_key_env!r}")
    if not entry.capabilities:
        errs.append(f"provider {entry.id!r} must declare at least one capability")
    else:
        bad_caps = [c for c in entry.capabilities if c not in _TASK_KIND_SET]
        if bad_caps:
            errs.append(f"provider {entry.id!r} has unknown capabilities {bad_caps}")
    if entry.timeout_s <= 0 or entry.timeout_s > 600:
        errs.append(f"provider {entry.id!r} timeout_s must be in (0, 600]")
    if entry.max_retries < 0 or entry.max_retries > 5:
        errs.append(f"provider {entry.id!r} max_retries must be in [0, 5]")
    if entry.requires_key:
        if not entry.usage_tracker.strip():
            errs.append(f"keyed provider {entry.id!r} must declare a non-empty usage_tracker")
        if usage_registry is not None and not usage_registry.is_tracked(entry.id):
            errs.append(f"keyed provider {entry.id!r} is not registered in ProviderUsageRegistry")
    return errs


def validate_provider_config(
    config: UnifiedProviderConfig,
    *,
    usage_registry: ProviderUsageRegistry | None = None,
) -> list[str]:
    """Validate a UnifiedProviderConfig and return all validation error strings."""
    errors: list[str] = []
    if config.schema_version != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version {config.schema_version}; expected {SCHEMA_VERSION}")
    if config.default_task not in _TASK_KIND_SET:
        errors.append(f"default_task {config.default_task!r} must be one of {list(TASK_KINDS)}")
    if not config.providers:
        errors.append("providers map must not be empty")

    hp = config.health_policy
    if hp.unhealthy_threshold < 1 or hp.unhealthy_threshold > 20:
        errors.append("health_policy.unhealthy_threshold must be in [1, 20]")
    if hp.cooldown_s <= 0 or hp.max_cooldown_s < hp.cooldown_s:
        errors.append("health_policy.cooldown_s must be > 0 and <= max_cooldown_s")
    if hp.probe_timeout_s <= 0 or hp.probe_timeout_s > 60:
        errors.append("health_policy.probe_timeout_s must be in (0, 60]")

    for pid, entry in config.providers.items():
        if "ollama" in str(pid).lower() and "ollama" not in entry.id.lower():
            errors.append(f"provider key {pid!r} refers to disallowed provider ollama; use MLX/oMLX only")
        if pid != entry.id:
            errors.append(f"provider key {pid!r} does not match entry.id {entry.id!r}")
        errors.extend(_validate_provider(entry, usage_registry=usage_registry))

    if not config.task_chains:
        errors.append("task_chains must declare at least one task chain")
    for tk, chain in config.task_chains.items():
        if tk not in _TASK_KIND_SET or chain.task_kind != tk:
            errors.append(f"invalid task_chain key {tk!r}; expected one of {list(TASK_KINDS)}")
        if not chain.steps:
            errors.append(f"task_chain {tk!r} must have at least one fallback step")
        if chain.max_attempts < 1 or chain.max_attempts > 10:
            errors.append(f"task_chain {tk!r} max_attempts must be in [1, 10]")
        for step in chain.steps:
            if step.provider_id not in config.providers:
                errors.append(f"task_chain {tk!r} references unknown provider {step.provider_id!r}")
    return errors


def _parse_provider_entry(pid: str, raw: Mapping[str, Any]) -> ProviderEntrySchema:
    api_key_env = str(raw.get("api_key_env") or "").strip()
    requires_key = bool(raw.get("requires_key", bool(api_key_env)))
    caps_raw = raw.get("capabilities")
    caps = tuple(str(c).strip().lower() for c in caps_raw) if isinstance(caps_raw, (list, tuple)) else ("chat",)
    models_raw = raw.get("models")
    models = tuple(str(m).strip() for m in models_raw if str(m).strip()) if isinstance(models_raw, (list, tuple)) else ()
    meta = raw.get("metadata")
    return ProviderEntrySchema(
        id=str(raw.get("id") or pid).strip().lower(),
        kind=str(raw.get("kind") or "").strip().lower(),
        backend=str(raw.get("backend") or "").strip().lower(),
        base_url=str(raw.get("base_url") or "").strip(),
        api_key_env=api_key_env,
        requires_key=requires_key,
        usage_tracker=str(raw.get("usage_tracker") or "").strip(),
        capabilities=caps,
        models=models,
        timeout_s=float(raw.get("timeout_s", 60.0)),
        max_retries=int(raw.get("max_retries", 1)),
        enabled=bool(raw.get("enabled", True)),
        priority=int(raw.get("priority", 100)),
        metadata=dict(meta) if isinstance(meta, Mapping) else {},
    )


def _parse_task_chain(task_kind: str, raw: Mapping[str, Any]) -> TaskFallbackChain:
    steps_raw = raw.get("steps")
    steps: list[FallbackChainEntry] = []
    if isinstance(steps_raw, (list, tuple)):
        for item in steps_raw:
            if not isinstance(item, Mapping):
                continue
            steps.append(
                FallbackChainEntry(
                    provider_id=str(item.get("provider_id") or "").strip().lower(),
                    model_id=str(item.get("model_id") or "").strip(),
                    label=str(item.get("label") or "").strip(),
                )
            )
    return TaskFallbackChain(
        task_kind=str(raw.get("task_kind") or task_kind).strip().lower(),
        steps=tuple(steps),
        allow_local_fallback=bool(raw.get("allow_local_fallback", True)),
        max_attempts=int(raw.get("max_attempts", 4)),
    )


def parse_provider_config(
    raw: Mapping[str, Any],
    *,
    usage_registry: ProviderUsageRegistry | None = None,
) -> UnifiedProviderConfig:
    """Parse and strictly validate a raw mapping into UnifiedProviderConfig."""
    if not isinstance(raw, Mapping):
        raise ProviderConfigError(["root config must be a mapping"])

    raw_providers = raw.get("providers")
    if not isinstance(raw_providers, Mapping):
        raise ProviderConfigError(["providers must be a mapping"])
    providers: dict[str, ProviderEntrySchema] = {}
    for pid, entry_raw in raw_providers.items():
        if not isinstance(entry_raw, Mapping):
            raise ProviderConfigError([f"provider {pid!r} must be a mapping"])
        parsed = _parse_provider_entry(str(pid), entry_raw)
        providers[parsed.id] = parsed

    raw_chains = raw.get("task_chains")
    if not isinstance(raw_chains, Mapping):
        raise ProviderConfigError(["task_chains must be a mapping"])
    chains: dict[str, TaskFallbackChain] = {}
    for tk, chain_raw in raw_chains.items():
        if not isinstance(chain_raw, Mapping):
            raise ProviderConfigError([f"task_chain {tk!r} must be a mapping"])
        parsed_chain = _parse_task_chain(str(tk), chain_raw)
        chains[parsed_chain.task_kind] = parsed_chain

    hp_raw = raw.get("health_policy")
    if isinstance(hp_raw, Mapping):
        health_policy = HealthPolicySchema(
            unhealthy_threshold=int(hp_raw.get("unhealthy_threshold", 2)),
            cooldown_s=float(hp_raw.get("cooldown_s", 60.0)),
            max_cooldown_s=float(hp_raw.get("max_cooldown_s", 3600.0)),
            probe_timeout_s=float(hp_raw.get("probe_timeout_s", 3.0)),
        )
    else:
        health_policy = HealthPolicySchema()

    config = UnifiedProviderConfig(
        schema_version=int(raw.get("schema_version", SCHEMA_VERSION)),
        providers=providers,
        task_chains=chains,
        default_task=str(raw.get("default_task") or "chat").strip().lower(),
        health_policy=health_policy,
    )
    errors = validate_provider_config(config, usage_registry=usage_registry)
    if errors:
        raise ProviderConfigError(errors)
    return config


def load_provider_config(
    path: Path | str,
    *,
    usage_registry: ProviderUsageRegistry | None = None,
) -> UnifiedProviderConfig:
    """Load and validate a JSON provider configuration file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ProviderConfigError(["JSON root must be an object"])
    return parse_provider_config(raw, usage_registry=usage_registry)


def build_default_provider_config(
    *,
    usage_registry: ProviderUsageRegistry | None = None,
) -> UnifiedProviderConfig:
    """Build the default MLX/oMLX + cloud provider schema with zero hardcoded local models."""
    reg = usage_registry or build_default_usage_registry()
    providers: dict[str, ProviderEntrySchema] = {}

    for spec in PROVIDER_SPECS:
        if spec.id in ("ollama", "ollama_cloud"):
            continue
        is_local = spec.kind == "local"
        requires_key = bool(spec.api_key_env) and not is_local
        tracker = reg.get(spec.id)
        caps: tuple[str, ...] = TASK_KINDS if is_local else (
            ("chat", "code", "vision", "voice") if spec.id in ("gemini", "openai") else ("chat", "code", "vision")
        )
        providers[spec.id] = ProviderEntrySchema(
            id=spec.id,
            kind=spec.kind,
            backend="omlx" if spec.id == "omlx" else "",
            base_url=spec.default_base_url,
            api_key_env=spec.api_key_env,
            requires_key=requires_key,
            usage_tracker=tracker.tracker_id if tracker is not None else "",
            capabilities=caps,
            models=(),
            priority=10 if is_local else 50,
        )

    for opt in OPTIONAL_PROVIDER_SPECS:
        if opt.id in providers or opt.kind == "local":
            continue
        tracker = reg.get(opt.id)
        requires_key = bool(opt.api_key_env) and opt.auth_type != "local_optional_key"
        providers[opt.id] = ProviderEntrySchema(
            id=opt.id,
            kind="cloud",
            base_url=opt.default_base_url,
            api_key_env=opt.api_key_env,
            requires_key=requires_key,
            usage_tracker=tracker.tracker_id if tracker is not None else "",
            capabilities=("chat", "code"),
            models=(),
            enabled=False,
            priority=90,
        )

    chains: dict[str, TaskFallbackChain] = {
        "chat": TaskFallbackChain(
            task_kind="chat",
            steps=(
                FallbackChainEntry(provider_id="omlx", model_id="", label="oMLX local (discovered)"),
                FallbackChainEntry(provider_id="anthropic", model_id="anthropic:claude-sonnet-4-5"),
                FallbackChainEntry(provider_id="openai", model_id="openai:gpt-5-mini"),
                FallbackChainEntry(provider_id="gemini", model_id="gemini:gemini-2.5-flash"),
            ),
        ),
        "code": TaskFallbackChain(
            task_kind="code",
            steps=(
                FallbackChainEntry(provider_id="anthropic", model_id="anthropic:claude-sonnet-4-5"),
                FallbackChainEntry(provider_id="openai", model_id="openai:gpt-5"),
                FallbackChainEntry(provider_id="omlx", model_id="", label="oMLX local code (discovered)"),
            ),
        ),
        "vision": TaskFallbackChain(
            task_kind="vision",
            steps=(
                FallbackChainEntry(provider_id="omlx", model_id="", label="oMLX local vision (discovered)"),
                FallbackChainEntry(provider_id="gemini", model_id="gemini:gemini-2.5-flash"),
                FallbackChainEntry(provider_id="openai", model_id="openai:gpt-5-mini"),
            ),
        ),
        "voice": TaskFallbackChain(
            task_kind="voice",
            steps=(
                FallbackChainEntry(provider_id="omlx", model_id="", label="oMLX local voice (discovered)"),
                FallbackChainEntry(provider_id="gemini", model_id="gemini:gemini-2.5-flash"),
                FallbackChainEntry(provider_id="openai", model_id="openai:gpt-5-mini"),
            ),
        ),
    }

    config = UnifiedProviderConfig(
        schema_version=SCHEMA_VERSION,
        providers=providers,
        task_chains=chains,
        default_task="chat",
        health_policy=HealthPolicySchema(),
    )
    errors = validate_provider_config(config, usage_registry=reg)
    if errors:
        raise ProviderConfigError(errors)
    return config
