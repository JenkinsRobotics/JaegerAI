"""ResourceGovernor residency guard for local heavy model ports (extracted from subagent_loop_builder)."""

from __future__ import annotations

from dataclasses import replace
import logging
from typing import Any

from jaeger_models import (
    JevRoutedModel,
    StickyFallbackModel,
    estimate_local_model_gb,
    infer_local_model_backend,
    is_local_heavy_model,
)
from jaeger_models.invocation import complete_model
from jaeger_orchestration import PriorityTier

logger = logging.getLogger(__name__)


class _GovernorGuardedModel:
    """Wrap any local heavy ModelPort (Ollama, oMLX, MLX, GGUF) with ResourceGovernor cross-engine residency."""

    def __init__(self, inner: Any, *, governor: Any, owner_tag: str, is_autonomous: bool, fallback_factory: Any = None) -> None:
        self._inner = inner
        self._governor = governor
        self._owner_tag = owner_tag
        self._tier = PriorityTier.AWARENESS_SAFETY if is_autonomous else PriorityTier.OWNER_WORK
        self._fallback_factory = fallback_factory

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "guarded_model")

    @property
    def model_id(self) -> str:
        base = getattr(self._inner, "active_model", getattr(self._inner, "primary", self._inner))
        return str(getattr(base, "model_id", getattr(base, "name", "local")))

    @property
    def active_model(self) -> Any:
        return getattr(self._inner, "active_model", self._inner)

    @property
    def last_responder(self) -> Any:
        resp = getattr(self._inner, "last_responder", None)
        return resp if resp is not None else self._inner

    @property
    def fallbacks(self) -> Any:
        return getattr(self._inner, "fallbacks", ())

    @property
    def last_attempts(self) -> Any:
        return getattr(self._inner, "last_attempts", [])

    def profile(self, model_id: str | None = None) -> Any:
        return self._inner.profile(model_id or self.model_id)

    def complete(self, messages: Any, **kwargs: Any) -> Any:
        mid = self.model_id
        local_backend = infer_local_model_backend(mid)
        acquired = False
        if local_backend is not None and self._governor is not None:
            acquired, reason = self._governor.acquire_heavy_model(
                mid,
                tier=self._tier,
                owner_tag=self._owner_tag,
                estimated_gb=estimate_local_model_gb(mid, model=self._inner),
                backend=local_backend,
            )
            if not acquired:
                fallback_candidates = []
                if callable(self._fallback_factory):
                    fb = self._fallback_factory()
                    if fb is not None:
                        fallback_candidates.append(fb)
                for leg in getattr(self._inner, "fallbacks", ()) or ():
                    if leg is not None and leg not in fallback_candidates:
                        fallback_candidates.append(leg)
                for fb in fallback_candidates:
                    fb_mid = str(getattr(getattr(fb, "active_model", getattr(fb, "primary", fb)), "model_id", ""))
                    if infer_local_model_backend(fb_mid) is None:
                        logger.warning(
                            "Local model slot unavailable (%s: %s); falling back to %s for %s",
                            mid, reason, fb_mid or type(fb).__name__, self._owner_tag,
                        )
                        return complete_model(fb, messages, **kwargs)
                raise RuntimeError(f"Local model slot unavailable ({mid}): {reason}")
        try:
            return complete_model(self._inner, messages, **kwargs)
        finally:
            if acquired and self._governor is not None:
                self._governor.release_heavy_model(mid)


def guard_local_model_port(
    model: Any, *, governor: Any, owner_tag: str, is_autonomous: bool = False, fallback_factory: Any = None,
) -> Any:
    """Ensure every local heavy-model leg (direct, JevRoutedModel, StickyFallbackModel) is governor-guarded."""
    if governor is None or model is None or isinstance(model, _GovernorGuardedModel):
        return model
    from jaeger_models.preflight import PreflightGuardedModel
    kw = dict(governor=governor, owner_tag=owner_tag, is_autonomous=is_autonomous, fallback_factory=fallback_factory)
    if isinstance(model, PreflightGuardedModel):
        guarded_inner = guard_local_model_port(model._inner, **kw)  # noqa: SLF001
        if guarded_inner is model._inner:  # noqa: SLF001
            return model
        return PreflightGuardedModel(
            guarded_inner, gate=model._gate, is_autonomous=model._is_autonomous,  # noqa: SLF001
            route_id=model._route_id, allow_provider_failover=model._allow_provider_failover,  # noqa: SLF001
            allow_local_fallback=model._allow_local_fallback,  # noqa: SLF001
            local_fallback_model=model._local_fallback_model, model_builder=model._model_builder,  # noqa: SLF001
        )
    if isinstance(model, JevRoutedModel):
        return JevRoutedModel(
            local_model=guard_local_model_port(model.local_model, **kw),
            cloud_model=guard_local_model_port(model.cloud_model, **kw),
            router=model.router, default_target=model._default_target,  # noqa: SLF001
            resource_policy=model._resource_policy, rests=model.rests,  # noqa: SLF001
        )
    if isinstance(model, StickyFallbackModel):
        return replace(
            model,
            primary=guard_local_model_port(model.primary, **kw),
            fallbacks=tuple(guard_local_model_port(fb, **kw) for fb in model.fallbacks),
            overflow_fallbacks=tuple(guard_local_model_port(fb, **kw) for fb in model.overflow_fallbacks),
        )
    mid = str(getattr(model, "model_id", getattr(model, "name", "")))
    if is_local_heavy_model(mid):
        return _GovernorGuardedModel(model, **kw)
    return model
