"""Explicit worker routing: select once, authorize each attempt, never inherit an opaque chain."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from jaeger_models import (
    HybridRoutingConfig,
    OllamaModel,
    StickyFallbackModel,
    is_cloud_model_id,
)
from jaeger_models.fallback_chain import FallbackReason, extract_error_rest_info
from jaeger_models.local_concurrency import mark_background_local_model
from jaeger_models.overlay import resolve_overlaid_model
from jaeger_models.preflight import PreflightBlockedError, PreflightGuardedModel


def worker_ids(cfg: HybridRoutingConfig, override: str = "") -> list[str]:
    from jaeger_models import normalize_capability_tier, resolve_capability_tier

    pin = override or (cfg.primary if cfg.primary_pinned else "")
    if override and (tier := normalize_capability_tier(override)):
        pin = resolve_capability_tier(tier, cfg).model_id
        if not pin:
            raise ValueError("Worker tier is not configured")
    configured = (
        cfg.background,
        cfg.primary,
        cfg.jev_cloud_model,
        cfg.jev_local_model,
        cfg.fallback,
        cfg.coding_model,
        cfg.research_model,
    )
    ids = [pin] if pin else list(dict.fromkeys(mid for mid in configured if mid))
    cloud = [mid for mid in ids if is_cloud_model_id(mid)]
    local = [mid for mid in ids if mid not in cloud]
    if not cfg.allow_cross_provider and cloud:
        provider = cloud[0].partition(":")[0]
        cloud = [mid for mid in cloud if mid.partition(":")[0] == provider]
    if cfg.worker_policy == "cloud_only":
        return cloud
    if cfg.worker_policy == "local_only":
        return local
    return cloud + local if cfg.worker_policy == "cloud_preferred" else local + cloud


class WorkerChain(StickyFallbackModel):
    """Signal capacity exhaustion privately; never infer queue moves from generated text."""

    route_id: str
    meta: dict[str, Any]

    def complete(self, messages, **kwargs):
        self.meta.pop("worker_exhausted", None)
        try:
            return super().complete(messages, **kwargs)
        except Exception as exc:
            if isinstance(exc, PreflightBlockedError) or extract_error_rest_info(exc)[
                0
            ] in {
                FallbackReason.USAGE_LIMIT,
                FallbackReason.RATE_LIMITED,
                FallbackReason.OUT_OF_CREDITS,
                FallbackReason.OVERLOADED,
                FallbackReason.OFFLINE,
            }:
                self.meta["worker_exhausted"] = True
            raise


def policy_model(
    rt: Any,
    cfg: HybridRoutingConfig,
    *,
    is_autonomous: bool,
    override: str = "",
    meta: dict[str, Any] | None = None,
    owner: str = "background",
) -> WorkerChain:
    from .model_governor_guard import guard_local_model_port
    from .turn_model_router import build_runtime_model

    state = meta if meta is not None else {}
    legs = []
    ids = worker_ids(cfg, override)
    if not ids:
        state["worker_exhausted"] = True
        raise RuntimeError("No configured worker route satisfies policy and pin")
    for mid in ids:
        if resolve_overlaid_model(mid) != mid:
            raise ValueError("Worker policy forbids model overlays")
        leg = build_runtime_model(rt, model=mid)
        if isinstance(leg, (StickyFallbackModel, PreflightGuardedModel)):
            raise ValueError("Worker requires a single provider per authorized route")
        pair = state.get("pair") or {}
        if pair.get("effort") and hasattr(leg, "reasoning_effort"):
            leg.reasoning_effort = pair["effort"]
        if is_cloud_model_id(mid):
            host = urlsplit(
                str(getattr(leg, "_base_url", getattr(leg, "base_url", "")))
            ).hostname
            if isinstance(leg, OllamaModel) or host in {
                "localhost",
                "127.0.0.1",
                "::1",
            }:
                continue  # A cloud tag without hosted credentials can resolve to local Ollama.
        else:
            leg = guard_local_model_port(
                leg,
                governor=getattr(rt, "governor", None),
                owner_tag=owner,
                is_autonomous=is_autonomous,
            )
            leg = mark_background_local_model(leg)
        if gate := getattr(rt, "preflight_gate", None):
            leg = PreflightGuardedModel(
                leg,
                gate=gate,
                route_id=mid,
                is_autonomous=is_autonomous,
                allow_local_fallback=False,
                allow_provider_failover=False,
            )
        legs.append((mid, leg))
    if not legs:
        state["worker_exhausted"] = True
        raise RuntimeError("No hosted worker route available")

    def check_settings(model, messages, kwargs):
        if cfg != rt.routing.load():
            raise ValueError("Worker policy changed. Dispatch again.")
        return messages, kwargs

    def classify(exc):
        if isinstance(exc, PreflightBlockedError):
            return "retryable"
        reliability = getattr(rt, "reliability", None)
        return reliability.classify_error(exc) if reliability else ""

    chain = WorkerChain(
        primary=legs[0][1],
        fallbacks=tuple(leg for _, leg in legs[1:]),
        prepare_request=check_settings,
        classify_failure=classify,
    )
    chain.route_id = legs[0][0]
    chain.meta = state
    return chain


@dataclass(frozen=True, repr=False)
class BackgroundRoute:
    """Keep the admission settings and lead together through the worker handoff."""

    settings: HybridRoutingConfig
    lead: Any
    is_autonomous: bool

    @classmethod
    def capture(cls, rt: Any, *, is_autonomous: bool) -> BackgroundRoute:
        lead = rt.model
        settings = rt.routing.load()
        if lead is not rt.model:
            raise ValueError("Inherited model selection changed during dispatch. Dispatch again.")
        return cls(settings, lead, is_autonomous)

    def validate(self, rt: Any) -> None:
        current = rt.routing.load()
        if (
            current.background != self.settings.background
            or ((getattr(current, "worker_policy", "") or getattr(self.settings, "worker_policy", "")) and current != self.settings)
            or (self.is_autonomous and current != self.settings)
            or (not self.settings.background and self.lead is not rt.model)
        ):
            raise ValueError("Inherited model selection changed before launch. Dispatch again.")

    def launch(self, rt: Any) -> Any:
        self.validate(rt)
        return rt._background_model(is_autonomous=self.is_autonomous, routing_snapshot=self)
