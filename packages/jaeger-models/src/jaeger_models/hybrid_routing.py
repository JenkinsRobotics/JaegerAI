"""User-owned Hybrid Cloud + Local Model Tier Routing store for jaeger-models.

Lets each user/coworker pick the best model per workload tier in `<state_dir>/model_routing.json`:
- `primary`: flagship chat, coding, and complex reasoning (cloud or local)
- `background`: fast/efficient tier for autonomous self-actions, subagents & cron jobs
- `vision`: local or cloud vision model for Droid camera frames
- `fallback`: local fallback model when cloud is unreachable or offline
- `routing_mode`: `"primary_fallback"` (default) or `"jev"` (fast local JEV decider routing between local & cloud)
- `jev_decider_model` / `jev_local_model` / `jev_cloud_model` / `jev_min_confidence` / `jev_sensitive_local_only`
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from .reasoning_effort import VALID_REASONING_EFFORTS, normalize_reasoning_effort

__all__ = ["HybridRoutingConfig", "HybridRoutingStore", "VALID_REASONING_EFFORTS", "VALID_ROUTING_MODES", "VALID_WORKER_POLICIES"]

VALID_WORKER_POLICIES = ("cloud_only", "cloud_preferred", "local_only", "local_preferred")
VALID_ROUTING_MODES: tuple[str, ...] = ("primary_fallback", "jev")


def _clamp_confidence(value: Any, default: float = 0.5) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return round(min(max(v, 0.0), 1.0), 3)


@dataclass(frozen=True, slots=True)
class HybridRoutingConfig:
    primary: str = ""
    background: str = ""
    vision: str = "qwen3-vl:8b-instruct"
    coding_model: str = ""
    research_model: str = ""
    reasoning_effort: str = "medium"
    fallback: str = ""
    routing_mode: str = "primary_fallback"
    jev_decider_model: str = ""
    jev_local_model: str = ""
    jev_cloud_model: str = ""
    jev_min_confidence: float = 0.5
    jev_sensitive_local_only: bool = True
    daily_cloud_budget_usd: float = 5.0
    autonomous_cloud_budget_usd: float = 1.5
    overnight_local_first: bool = True
    quiet_start_hour: int = 22
    quiet_end_hour: int = 6
    ram_pressure_cloud_threshold_pct: float = 82.0
    provider_error_circuit_threshold: int = 3
    # Manual selection is distinct from an intentionally configured hybrid route.
    primary_pinned: bool = False
    # Empty only for installations predating explicit worker policy.
    worker_policy: str = ""
    allow_cross_provider: bool = False

    def __post_init__(self) -> None:
        if self.worker_policy not in ("", *VALID_WORKER_POLICIES):
            raise ValueError("Unsupported worker_policy")
        if type(self.allow_cross_provider) is not bool:
            raise ValueError("allow_cross_provider must be a boolean")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class HybridRoutingStore:
    """Atomic JSON persistence for `<state_dir>/model_routing.json`."""

    def __init__(self, state_dir: Path) -> None:
        self._path = Path(state_dir).expanduser().resolve() / "model_routing.json"

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> HybridRoutingConfig:
        raw: dict[str, Any] = {}
        if self._path.is_file():
            try:
                parsed = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(parsed, Mapping):
                    raw = dict(parsed)
            except (OSError, json.JSONDecodeError):
                raw = {}
        raw_mode = str(raw.get("routing_mode") or os.environ.get("JAEGER_ROUTING_MODE") or "primary_fallback").strip().lower()
        routing_mode = raw_mode if raw_mode in VALID_ROUTING_MODES else "primary_fallback"
        return HybridRoutingConfig(
            reasoning_effort=normalize_reasoning_effort(raw.get("reasoning_effort"), default="medium") or "medium",
            primary=str(raw.get("primary") or os.environ.get("JAEGER_MODEL") or "").strip(),
            background=str(raw.get("background") or os.environ.get("JAEGER_BACKGROUND_MODEL") or "").strip(),
            vision=str(raw.get("vision") or os.environ.get("JAEGER_VISION_MODEL") or "qwen3-vl:8b-instruct").strip(),
            coding_model=str(raw.get("coding_model") or os.environ.get("JAEGER_CODING_MODEL") or "").strip(),
            research_model=str(raw.get("research_model") or os.environ.get("JAEGER_RESEARCH_MODEL") or "").strip(),
            fallback=str(raw.get("fallback") or os.environ.get("JAEGER_FALLBACK_MODEL") or "").strip(),
            routing_mode=routing_mode,
            worker_policy=raw.get("worker_policy", ""),
            allow_cross_provider=raw.get("allow_cross_provider") is True,
            primary_pinned=raw.get("primary_pinned") is True,
            jev_decider_model=str(raw.get("jev_decider_model") or os.environ.get("JAEGER_JEV_DECIDER_MODEL") or "").strip(),
            jev_local_model=str(raw.get("jev_local_model") or os.environ.get("JAEGER_JEV_LOCAL_MODEL") or "").strip(),
            jev_cloud_model=str(raw.get("jev_cloud_model") or os.environ.get("JAEGER_JEV_CLOUD_MODEL") or "").strip(),
            jev_min_confidence=_clamp_confidence(raw.get("jev_min_confidence"), 0.5),
            jev_sensitive_local_only=bool(raw.get("jev_sensitive_local_only", True)),
            daily_cloud_budget_usd=max(0.0, float(raw.get("daily_cloud_budget_usd", os.environ.get("JAEGER_DAILY_CLOUD_BUDGET_USD") or 5.0))),
            autonomous_cloud_budget_usd=max(0.0, float(raw.get("autonomous_cloud_budget_usd", os.environ.get("JAEGER_AUTONOMOUS_CLOUD_BUDGET_USD") or 1.5))),
            overnight_local_first=bool(raw.get("overnight_local_first", True)),
            quiet_start_hour=max(0, min(23, int(raw.get("quiet_start_hour", 22)))),
            quiet_end_hour=max(0, min(23, int(raw.get("quiet_end_hour", 6)))),
            ram_pressure_cloud_threshold_pct=max(50.0, min(98.0, float(raw.get("ram_pressure_cloud_threshold_pct", 82.0)))),
            provider_error_circuit_threshold=max(1, min(20, int(raw.get("provider_error_circuit_threshold", 3)))),
        )

    def update(
        self,
        *,
        reasoning_effort: str | None = None,
        primary: str | None = None,
        background: str | None = None,
        vision: str | None = None,
        coding_model: str | None = None,
        research_model: str | None = None,
        fallback: str | None = None,
        routing_mode: str | None = None,
        jev_decider_model: str | None = None,
        jev_local_model: str | None = None,
        jev_cloud_model: str | None = None,
        jev_min_confidence: float | None = None,
        jev_sensitive_local_only: bool | None = None,
        daily_cloud_budget_usd: float | None = None,
        autonomous_cloud_budget_usd: float | None = None,
        overnight_local_first: bool | None = None,
        quiet_start_hour: int | None = None,
        quiet_end_hour: int | None = None,
        ram_pressure_cloud_threshold_pct: float | None = None,
        provider_error_circuit_threshold: int | None = None,
        worker_policy: str | None = None,
        allow_cross_provider: bool | None = None,
        primary_pinned: bool | None = None,
    ) -> HybridRoutingConfig:
        cur = self.load()
        next_mode = cur.routing_mode
        if routing_mode is not None:
            cand = str(routing_mode).strip().lower()
            if cand not in VALID_ROUTING_MODES:
                raise ValueError(f"Unsupported routing_mode {routing_mode!r}; expected one of {VALID_ROUTING_MODES}")
            next_mode = cand
        if primary_pinned is not None and type(primary_pinned) is not bool:
            raise ValueError("primary_pinned must be a boolean")
        if primary_pinned is None:
            # Editing effort or background settings never drops a manual pin.
            primary_pinned = cur.primary_pinned and primary is None and routing_mode is None
        if primary_pinned and not (cur.primary if primary is None else str(primary).strip()):
            raise ValueError("Select a model before pinning it.")
        if reasoning_effort is not None:
            norm_effort = normalize_reasoning_effort(reasoning_effort, default=None)
            if norm_effort is None or norm_effort not in VALID_REASONING_EFFORTS:
                raise ValueError(
                    f"Unsupported reasoning_effort {reasoning_effort!r}; expected one of {VALID_REASONING_EFFORTS}"
                )
            reasoning_effort = norm_effort
        if worker_policy == "":
            raise ValueError("Select a worker policy")
        nxt = HybridRoutingConfig(
            worker_policy=cur.worker_policy if worker_policy is None else worker_policy,
            allow_cross_provider=cur.allow_cross_provider if allow_cross_provider is None else allow_cross_provider,
            primary_pinned=primary_pinned,
            reasoning_effort=cur.reasoning_effort if reasoning_effort is None else reasoning_effort,
            primary=cur.primary if primary is None else str(primary).strip(),
            background=cur.background if background is None else str(background).strip(),
            vision=cur.vision if vision is None else (str(vision).strip() or "qwen3-vl:8b-instruct"),
            coding_model=cur.coding_model if coding_model is None else str(coding_model).strip(),
            research_model=cur.research_model if research_model is None else str(research_model).strip(),
            fallback=cur.fallback if fallback is None else str(fallback).strip(),
            routing_mode=next_mode,
            jev_decider_model=cur.jev_decider_model if jev_decider_model is None else str(jev_decider_model).strip(),
            jev_local_model=cur.jev_local_model if jev_local_model is None else str(jev_local_model).strip(),
            jev_cloud_model=cur.jev_cloud_model if jev_cloud_model is None else str(jev_cloud_model).strip(),
            jev_min_confidence=cur.jev_min_confidence if jev_min_confidence is None else _clamp_confidence(jev_min_confidence, cur.jev_min_confidence),
            jev_sensitive_local_only=cur.jev_sensitive_local_only if jev_sensitive_local_only is None else bool(jev_sensitive_local_only),
            daily_cloud_budget_usd=cur.daily_cloud_budget_usd if daily_cloud_budget_usd is None else max(0.0, float(daily_cloud_budget_usd)),
            autonomous_cloud_budget_usd=cur.autonomous_cloud_budget_usd if autonomous_cloud_budget_usd is None else max(0.0, float(autonomous_cloud_budget_usd)),
            overnight_local_first=cur.overnight_local_first if overnight_local_first is None else bool(overnight_local_first),
            quiet_start_hour=cur.quiet_start_hour if quiet_start_hour is None else max(0, min(23, int(quiet_start_hour))),
            quiet_end_hour=cur.quiet_end_hour if quiet_end_hour is None else max(0, min(23, int(quiet_end_hour))),
            ram_pressure_cloud_threshold_pct=cur.ram_pressure_cloud_threshold_pct if ram_pressure_cloud_threshold_pct is None else max(50.0, min(98.0, float(ram_pressure_cloud_threshold_pct))),
            provider_error_circuit_threshold=cur.provider_error_circuit_threshold if provider_error_circuit_threshold is None else max(1, min(20, int(provider_error_circuit_threshold))),
        )
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f".{self._path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(nxt.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)
        return nxt
