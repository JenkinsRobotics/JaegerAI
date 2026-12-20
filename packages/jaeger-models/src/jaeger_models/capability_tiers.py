"""4-tier capability routing for jaeger-models.

Canonical capability tiers (underscore aliases accepted and normalized):
- local-routine: local background model (enforces local-only, never cloud).
- standard: primary configured model.
- deep-coding: coding_model (falls back to primary if unset).
- private-only: local-only model, fail-closed (PermissionError) if no local model is configured/available.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Sequence

from .hybrid_routing import HybridRoutingConfig
from .providers import is_cloud_model_id

CAPABILITY_TIER_LOCAL_ROUTINE = "local-routine"
CAPABILITY_TIER_STANDARD = "standard"
CAPABILITY_TIER_DEEP_CODING = "deep-coding"
CAPABILITY_TIER_PRIVATE_ONLY = "private-only"

CAPABILITY_TIERS: tuple[str, ...] = (
    CAPABILITY_TIER_LOCAL_ROUTINE,
    CAPABILITY_TIER_STANDARD,
    CAPABILITY_TIER_DEEP_CODING,
    CAPABILITY_TIER_PRIVATE_ONLY,
)

_TIER_SET = frozenset(CAPABILITY_TIERS)

_CODING_PROMPT_RE = re.compile(
    r"\b(code|debug|refactor|fix bug|pytest|typescript|python|javascript|compile|build|"
    r"git commit|pull request|stack trace|traceback|syntax error|function|endpoint|api|"
    r"repo|script|sql|css|html|component)\b"
)


def normalize_capability_tier(value: str | None) -> str | None:
    """Normalize a capability tier name (accepts hyphen/underscore/space variants)."""
    raw = str(value or "").strip().lower()
    if not raw:
        return None
    normalized = raw.replace("_", "-").replace(" ", "-")
    normalized = re.sub(r"-+", "-", normalized)
    return normalized if normalized in _TIER_SET else None


def is_capability_tier(value: str | None) -> bool:
    """Return True if value is one of the 4 canonical capability tiers (or an alias)."""
    return normalize_capability_tier(value) is not None


@dataclass(frozen=True, slots=True)
class CapabilityTierResolution:
    """Resolved model target for a capability tier."""

    tier: str
    model_id: str
    local_only: bool
    source: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _router_candidate_models(router: Any, *, local_only: bool = False) -> list[tuple[str, str]]:
    """Extract candidate model IDs from a ModelRouter if provided."""
    if router is None:
        return []
    out: list[tuple[str, str]] = []
    for attr in ("auxiliary_model_id", "local_model_id", "primary_model_id", "default_model_id"):
        val = getattr(router, attr, None)
        if isinstance(val, str) and val.strip():
            mid = val.strip()
            if not local_only or not is_cloud_model_id(mid):
                out.append((f"router.{attr}", mid))
    for attr in ("primary", "auxiliary", "local_model"):
        mod = getattr(router, attr, None)
        if mod is not None:
            mid = str(getattr(mod, "model_id", "") or getattr(mod, "name", "") or "").strip()
            if mid and (not local_only or not is_cloud_model_id(mid)):
                out.append((f"router.{attr}", mid))
    return out


def _pick_first_local(
    candidates: Sequence[tuple[str, str]],
    *,
    available_local_models: Sequence[str] = (),
    router: Any = None,
) -> tuple[str, str] | None:
    seen: set[str] = set()
    all_candidates: list[tuple[str, str]] = list(candidates)
    for mid in available_local_models:
        all_candidates.append(("available_local", str(mid or "").strip()))
    all_candidates.extend(_router_candidate_models(router, local_only=True))
    for source, raw_mid in all_candidates:
        mid = str(raw_mid or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        if not is_cloud_model_id(mid):
            return source, mid
    return None


def _pick_first_any(
    candidates: Sequence[tuple[str, str]],
    *,
    router: Any = None,
) -> tuple[str, str] | None:
    seen: set[str] = set()
    all_candidates: list[tuple[str, str]] = list(candidates)
    all_candidates.extend(_router_candidate_models(router, local_only=False))
    for source, raw_mid in all_candidates:
        mid = str(raw_mid or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        return source, mid
    return None


def resolve_capability_tier(
    tier: str,
    config: HybridRoutingConfig,
    *,
    router: Any = None,
    available_local_models: Sequence[str] = (),
) -> CapabilityTierResolution:
    """Resolve one of the 4 canonical capability tiers against HybridRoutingConfig / ModelRouter.

    Never returns hardcoded cloud model names.
    """
    canonical = normalize_capability_tier(tier)
    if canonical is None:
        raise ValueError(
            f"Unknown capability tier {tier!r}. Expected one of: {', '.join(CAPABILITY_TIERS)}."
        )

    if canonical == CAPABILITY_TIER_LOCAL_ROUTINE:
        picked = _pick_first_local(
            (
                ("background", config.background),
                ("jev_local_model", config.jev_local_model),
                ("fallback", config.fallback),
                ("primary", config.primary),
            ),
            available_local_models=available_local_models,
            router=router,
        )
        if picked is None:
            raise PermissionError(
                "Capability tier 'local-routine' requires a local model, but none is configured or available."
            )
        source, mid = picked
        return CapabilityTierResolution(
            tier=canonical,
            model_id=mid,
            local_only=True,
            source=source,
            reason=f"Resolved local-routine tier to local {source} model.",
        )

    if canonical == CAPABILITY_TIER_PRIVATE_ONLY:
        picked = _pick_first_local(
            (
                ("jev_local_model", config.jev_local_model),
                ("fallback", config.fallback),
                ("background", config.background),
                ("primary", config.primary),
            ),
            available_local_models=available_local_models,
            router=router,
        )
        if picked is None:
            raise PermissionError(
                "Capability tier 'private-only' requires a local model (fail-closed), "
                "but no local model is configured or available."
            )
        source, mid = picked
        return CapabilityTierResolution(
            tier=canonical,
            model_id=mid,
            local_only=True,
            source=source,
            reason=f"Resolved private-only tier to local {source} model (cloud forbidden).",
        )

    if canonical == CAPABILITY_TIER_DEEP_CODING:
        picked = _pick_first_any(
            (
                ("coding_model", config.coding_model),
                ("primary", config.primary),
                ("jev_cloud_model", config.jev_cloud_model),
                ("fallback", config.fallback),
            ),
            router=router,
        )
        if picked is None:
            raise ValueError(
                "No coding_model or primary model configured for 'deep-coding' capability tier."
            )
        source, mid = picked
        return CapabilityTierResolution(
            tier=canonical,
            model_id=mid,
            local_only=not is_cloud_model_id(mid),
            source=source,
            reason=(
                f"Resolved deep-coding tier to {source}."
                if source == "coding_model"
                else f"coding_model unset; fell back to {source} for deep-coding tier."
            ),
        )

    picked = _pick_first_any(
        (
            ("primary", config.primary),
            ("jev_cloud_model", config.jev_cloud_model),
            ("fallback", config.fallback),
        ),
        router=router,
    )
    if picked is None:
        raise ValueError("No primary model configured for 'standard' capability tier.")
    source, mid = picked
    return CapabilityTierResolution(
        tier=canonical,
        model_id=mid,
        local_only=not is_cloud_model_id(mid),
        source=source,
        reason=f"Resolved standard tier to {source}.",
    )


def infer_capability_tier(
    prompt: str = "",
    *,
    is_autonomous: bool = False,
    sensitive: bool = False,
    explicit_tier: str | None = None,
) -> str:
    """Infer the canonical capability tier from turn attributes and prompt content."""
    if explicit_tier is not None and str(explicit_tier).strip():
        canonical = normalize_capability_tier(explicit_tier)
        if canonical is None:
            raise ValueError(
                f"Unknown capability tier {explicit_tier!r}. Expected one of: {', '.join(CAPABILITY_TIERS)}."
            )
        return canonical
    if sensitive:
        return CAPABILITY_TIER_PRIVATE_ONLY
    if is_autonomous:
        return CAPABILITY_TIER_LOCAL_ROUTINE
    low = " ".join(str(prompt or "").split()).lower()
    if low and _CODING_PROMPT_RE.search(low):
        return CAPABILITY_TIER_DEEP_CODING
    return CAPABILITY_TIER_STANDARD


__all__ = [
    "CAPABILITY_TIERS",
    "CAPABILITY_TIER_DEEP_CODING",
    "CAPABILITY_TIER_LOCAL_ROUTINE",
    "CAPABILITY_TIER_PRIVATE_ONLY",
    "CAPABILITY_TIER_STANDARD",
    "CapabilityTierResolution",
    "infer_capability_tier",
    "is_capability_tier",
    "normalize_capability_tier",
    "resolve_capability_tier",
]
