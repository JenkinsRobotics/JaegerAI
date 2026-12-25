"""ModelRouter, StickyFallbackModel, and deterministic ReplayModel.

Harvested from:
- hermes-agent (`auxiliary_client.py`): routes side tasks (compression,
  classification, title gen) to fast/cheap/local auxiliary models.
- pydantic-ai (`model_fallback.py`) + agno (`fallback.py`): sticky failover
  across subsequent turns to preserve KV prompt-cache prefix hits, with
  failure-class chains (`rate_limit`, `context_overflow`, `error`).
- SWE-agent (`models.py`): deterministic `ReplayModel` for zero-API-cost tests.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ModelPort, ModelProfile

from .catalog import ModelCatalog
from .decide import DecisionRouter, RouteDecision
from .fallback_chain import FallbackReason, SharedProviderRestRegistry, classify_provider_error, extract_error_rest_info
from .http_transport import check_cancelled
from .invocation import complete_model
from .providers import PartialModelStreamError, invoke_model_attempt
import logging

logger = logging.getLogger(__name__)


def _provider_rest_key(model: ModelPort) -> str:
    """Derive a stable provider cooldown key for SharedProviderRestRegistry."""
    raw_id = str(getattr(model, "model_id", "") or getattr(model, "name", "") or "").strip().lower()
    raw_name = str(getattr(model, "name", "") or "").strip().lower()
    if raw_id.endswith((":cloud", "-cloud")) or raw_name.endswith((":cloud", "-cloud")):
        return "ollama_cloud"
    for pref in ("ollama_cloud:", "gemini:", "google:", "anthropic:", "openai:", "openrouter:", "xai:", "deepseek:"):
        if raw_id.startswith(pref) or raw_name.startswith(pref):
            key = pref.rstrip(":")
            return "gemini" if key == "google" else key
    if raw_id.startswith("gemini-") or ":gemini-" in raw_name:
        return "gemini"
    if raw_id.startswith("claude-") or ":claude-" in raw_name:
        return "anthropic"
    if raw_id.startswith(("gpt-", "o1-", "o3-", "o4-")):
        return "openai"
    if raw_name.startswith("ollama:"):
        return "ollama"
    if "/" in raw_id:
        return "openrouter"
    return raw_name.split(":", 1)[0] or "default"


class ReplayModel:
    """Deterministic ModelPort test double replaying queued responses (SWE-agent)."""

    def __init__(
        self,
        responses: Sequence[Mapping[str, Any] | Exception],
        *,
        model_id: str = "local/mlx-qwen3-coder",
        catalog: ModelCatalog | None = None,
    ) -> None:
        self._model_id = model_id
        self._catalog = catalog or ModelCatalog()
        self._queue: deque[Mapping[str, Any] | Exception] = deque(responses)
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return f"replay:{self._model_id}"

    def profile(self, model_id: str | None = None) -> ModelProfile:
        return self._catalog.resolve(model_id or self._model_id)

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
        self.calls.append({"messages": list(messages), "kwargs": dict(kwargs)})
        if not self._queue:
            raise RuntimeError(f"ReplayModel({self._model_id}) exhausted response queue.")
        item = self._queue.popleft()
        if isinstance(item, Exception):
            raise item
        return dict(item)


class CallableModel:
    """Adapter wrapping any provider callable into a ModelPort."""

    def __init__(
        self,
        model_id: str,
        fn: Callable[[Sequence[Mapping[str, Any]], dict[str, Any]], Mapping[str, Any]],
        *,
        catalog: ModelCatalog | None = None,
    ) -> None:
        self._model_id = model_id
        self._fn = fn
        self._catalog = catalog or ModelCatalog()

    @property
    def name(self) -> str:
        return self._model_id

    def profile(self, model_id: str | None = None) -> ModelProfile:
        return self._catalog.resolve(model_id or self._model_id)

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
        return self._fn(messages, kwargs)


@dataclass(frozen=True)
class ModelRequestAttempt:
    """Audit record for one model attempt (Pydantic-AI carry_attempts pattern)."""

    model_name: str
    ok: bool
    error_type: str = ""
    error: str = ""
    error_category: str = ""


@dataclass(frozen=True)
class ResponseFold:
    """Pure stream fold state (OpenCode llm.ts ResponseFold pattern)."""

    text: str = ""
    reasoning: str = ""
    tool_calls: tuple[dict[str, Any], ...] = ()
    finish_reason: str | None = None
    usage: Mapping[str, Any] = field(default_factory=dict)

    def apply(self, event: Mapping[str, Any]) -> "ResponseFold":
        kind = str(event.get("type") or "")
        if kind == "text_delta":
            return ResponseFold(
                text=self.text + str(event.get("delta") or ""),
                reasoning=self.reasoning,
                tool_calls=self.tool_calls,
                finish_reason=self.finish_reason,
                usage=self.usage,
            )
        if kind == "reasoning_delta":
            return ResponseFold(
                text=self.text,
                reasoning=self.reasoning + str(event.get("delta") or ""),
                tool_calls=self.tool_calls,
                finish_reason=self.finish_reason,
                usage=self.usage,
            )
        if kind == "tool_call":
            tc = dict(event.get("tool_call") or {})
            return ResponseFold(
                text=self.text,
                reasoning=self.reasoning,
                tool_calls=(*self.tool_calls, tc),
                finish_reason=self.finish_reason,
                usage=self.usage,
            )
        if kind == "finish":
            merged_usage = {**dict(self.usage), **dict(event.get("usage") or {})}
            return ResponseFold(
                text=self.text,
                reasoning=self.reasoning,
                tool_calls=self.tool_calls,
                finish_reason=str(event.get("finish_reason") or "stop"),
                usage=merged_usage,
            )
        return self


@dataclass
class StickyFallbackModel:
    """Failover ModelPort that pins the healthy fallback to preserve prompt caches,
    re-prepares requests per candidate, and records every failed attempt."""

    primary: ModelPort
    fallbacks: tuple[ModelPort, ...] = ()
    overflow_fallbacks: tuple[ModelPort, ...] = ()
    sticky: bool = True
    prepare_request: Callable[[ModelPort, Sequence[Mapping[str, Any]], dict[str, Any]], tuple[Sequence[Mapping[str, Any]], dict[str, Any]]] | None = None
    classify_failure: Callable[[Exception], str] | None = None
    rests: SharedProviderRestRegistry | None = None
    _pinned: ModelPort | None = field(default=None, init=False, repr=False)
    last_responder: ModelPort | None = field(default=None, init=False, repr=False, compare=False)
    last_attempts: list[ModelRequestAttempt] = field(default_factory=list, init=False, repr=False)

    @property
    def name(self) -> str:
        active = self._pinned or self.primary
        return f"sticky_fallback({active.name})"

    @property
    def active_model(self) -> ModelPort:
        return self._pinned or self.primary

    def reset_sticky(self) -> None:
        self._pinned = None

    def profile(self, model_id: str) -> ModelProfile:
        return self.active_model.profile(model_id)

    def _invoke(self, model: ModelPort, messages: Sequence[Mapping[str, Any]], kwargs: dict[str, Any]) -> Mapping[str, Any]:
        req_msgs, req_kw = (
            self.prepare_request(model, messages, dict(kwargs))
            if self.prepare_request is not None
            else (messages, dict(kwargs))
        )
        return invoke_model_attempt(lambda: complete_model(model, req_msgs, **req_kw), reject_partial_fallback=True)

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
        self.last_responder = None
        self.last_attempts = []
        self._last_responder = None
        first = self._pinned or self.primary
        candidates: list[ModelPort] = [first]
        for m in (self.primary, *self.fallbacks):
            if m not in candidates:
                candidates.append(m)
        if self.rests is not None and len(candidates) > 1:
            ready = [m for m in candidates if self.rests.is_resting(_provider_rest_key(m)) is None]
            if ready:
                resting = [m for m in candidates if m not in ready]
                candidates = [*ready, *resting]

        last_exc: Exception | None = None
        for idx, model in enumerate(candidates):
            pkey = _provider_rest_key(model)
            try:
                res = self._invoke(model, messages, kwargs)
                self.last_responder = model
                self.last_attempts.append(ModelRequestAttempt(model_name=model.name, ok=True))
                if self.rests is not None:
                    self.rests.clear_rest(pkey)
                if self.sticky:
                    self._pinned = None if model is self.primary else model
                return res
            except Exception as exc:
                check_cancelled(kwargs.get("cancel_event"))
                last_exc = exc
                category = self.classify_failure(exc) if self.classify_failure else ""
                self.last_attempts.append(
                    ModelRequestAttempt(model_name=model.name, ok=False, error_type=type(exc).__name__,
                                        error=str(exc)[:240], error_category=category)
                )
                if self.rests is not None:
                    reason, reset_at = extract_error_rest_info(exc)
                    if reason != FallbackReason.NO_FALLBACK:
                        self.rests.mark_resting(pkey, reason, reset_at=reset_at)
                if category == "fatal" or isinstance(exc, PartialModelStreamError):
                    raise
                msg = str(exc).lower()
                if idx == 0 and self.overflow_fallbacks and any(
                    tok in msg for tok in ("context_length", "context window", "too many tokens", "413")
                ):
                    for ov in self.overflow_fallbacks:
                        try:
                            res = self._invoke(ov, messages, kwargs)
                            self.last_responder = ov
                            self.last_attempts.append(ModelRequestAttempt(model_name=ov.name, ok=True))
                            if self.sticky:
                                self._pinned = ov
                            return res
                        except Exception as ov_exc:
                            check_cancelled(kwargs.get("cancel_event"))
                            if isinstance(ov_exc, PartialModelStreamError):
                                raise
                            last_exc = ov_exc
                            self.last_attempts.append(
                                ModelRequestAttempt(model_name=ov.name, ok=False, error_type=type(ov_exc).__name__, error=str(ov_exc)[:240])
                            )
        assert last_exc is not None
        raise last_exc


class ModelRouter:
    """Routes primary, auxiliary (compression/classify), and privacy-gated turns."""

    def __init__(
        self,
        *,
        primary: ModelPort,
        auxiliary: ModelPort | None = None,
        local_only_model: ModelPort | None = None,
        catalog: ModelCatalog | None = None,
    ) -> None:
        self._primary = primary
        self._auxiliary = auxiliary or primary
        self._local = local_only_model
        self._catalog = catalog or ModelCatalog()

    @property
    def name(self) -> str:
        return f"router({self._primary.name})"

    def select(self, *, task_kind: str = "primary", sensitive: bool = False) -> ModelPort:
        if sensitive:
            if self._local is not None:
                return self._local
            # Fail closed on sensitive egress if primary is cloud-only
            if not self._primary.profile(self._primary.name).local_only:
                raise PermissionError("Sensitive turn blocked: no local-only model configured.")
            return self._primary
        if task_kind in ("compact", "classify", "title", "auxiliary"):
            return self._auxiliary
        return self._primary

    def profile(self, model_id: str) -> ModelProfile:
        return self._catalog.resolve(model_id)

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
        task_kind = str(kwargs.pop("task_kind", "primary"))
        sensitive = bool(kwargs.pop("sensitive", False))
        target = self.select(task_kind=task_kind, sensitive=sensitive)
        return complete_model(target, messages, **kwargs)


class JevRoutedModel:
    """ModelPort that dynamically routes each turn between local and cloud models
    using a JEV :class:`DecisionRouter`, with fail-closed privacy protection and
    automatic execution failover."""

    def __init__(
        self,
        *,
        local_model: ModelPort,
        cloud_model: ModelPort,
        router: DecisionRouter,
        default_target: str = "local",
        resource_policy: Any = None,
        rests: SharedProviderRestRegistry | None = None,
    ) -> None:
        self.local_model = local_model
        self.cloud_model = cloud_model
        self.router = router
        self._default_target = "cloud" if default_target == "cloud" else "local"
        self._resource_policy = resource_policy
        self.rests = rests
        self.last_decision: RouteDecision | None = None
        self.last_governance: dict[str, Any] | None = None
        self.last_attempts: list[ModelRequestAttempt] = []
        self._last_responder: ModelPort | None = None
        self._last_route_key: tuple[str, str, bool, bool, bool, str] | None = None

    @property
    def last_responder(self) -> ModelPort | None:
        return self._last_responder

    @property
    def active_model(self) -> ModelPort:
        if self.last_governance is not None and self.last_governance.get("target") in ("local", "cloud"):
            return self.local_model if self.last_governance["target"] == "local" else self.cloud_model
        if self.last_decision is not None:
            return self.local_model if self.last_decision.target == "local" else self.cloud_model
        return self.local_model if self._default_target == "local" else self.cloud_model

    @property
    def name(self) -> str:
        return f"jev_routed({self.local_model.name}|{self.cloud_model.name})"

    def profile(self, model_id: str | None = None) -> ModelProfile:
        active = self.active_model
        resolved_id = model_id or getattr(active, "model_id", active.name)
        return active.profile(resolved_id)

    @staticmethod
    def _extract_last_user_prompt(messages: Sequence[Mapping[str, Any]]) -> str:
        for msg in reversed(messages):
            if str(msg.get("role") or "") == "user":
                content = msg.get("content")
                if isinstance(content, str):
                    return content
                if isinstance(content, Sequence):
                    parts = [str(p.get("text") or "") for p in content if isinstance(p, Mapping) and p.get("text")]
                    if parts:
                        return "\n".join(parts)
        return ""

    _TOOL_INTENT_MARKERS: tuple[str, ...] = (
        "check", "find", "search", "read", "write", "edit", "run", "open", "send",
        "approve", "fix", "build", "deploy", "create", "delete", "list", "show",
        "status", "watch", "youtube", "email", "mail", "note", "ssh", "git",
        "file", "folder", "code", "server", "start", "stop", "restart", "install",
        "update", "test", "plan", "debug", "refactor", "architect", "audit", "analyze",
        "look", "inspect", "connect", "pull", "push", "commit", "clean", "move",
        "make", "get", "fetch", "download", "schedule", "remind", "help me", "can you",
        "please", "tool", "card", "board", "task", "goal", "repo", "branch", "commit",
    )

    @classmethod
    def _is_pure_quick_casual_prompt(cls, prompt_text: str) -> bool:
        """True only for unmistakable short, single-line casual replies with no tool/action intent."""
        text = prompt_text.strip()
        if not text or len(text) > 80 or "\n" in text:
            return False
        low = text.lower()
        if any(tok in low for tok in ("http://", "https://", "/", "~", ".py", ".ts", ".js", ".md", ".json")):
            return False
        return not any(marker in low for marker in cls._TOOL_INTENT_MARKERS)

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Mapping[str, Any]:
        task_kind = str(kwargs.pop("task_kind", "chat"))
        sensitive = bool(kwargs.pop("sensitive", False))
        force_local = bool(kwargs.pop("force_local", False))
        force_cloud = bool(kwargs.pop("force_cloud", False)) and not force_local
        local_required = force_local or (sensitive and self.router.local_only_when_sensitive)
        complexity = str(kwargs.pop("complexity", "auto"))
        is_autonomous = bool(kwargs.pop("is_autonomous", False))
        has_tools = bool(kwargs.get("tools"))

        prompt_text = self._extract_last_user_prompt(messages)
        route_key = (prompt_text, task_kind, sensitive, force_cloud, force_local, complexity, is_autonomous, has_tools)

        # Lightweight local models handle quick non-tool responses (and fail-closed sensitive turns),
        # while cloud models handle tool orchestration, autonomous workers, and multi-turn chats so
        # a small local model never decides which tools to call or bloats 32 GB RAM with tool schemas.
        has_tool_history = any(
            str(m.get("role") or "") == "tool" or bool(m.get("tool_calls"))
            for m in messages[-12:]
        )
        total_context_chars = sum(len(str(m.get("content") or "")) for m in messages[-20:])
        is_quick_casual = (
            not is_autonomous
            and not has_tool_history
            and len(messages) <= 6
            and total_context_chars <= 6000
            and self._is_pure_quick_casual_prompt(prompt_text)
        )
        require_cloud_for_tools = (
            has_tools
            and not sensitive
            and not force_local
            and not force_cloud
            and not is_quick_casual
        )
        owner_multiturn_cloud = (
            not is_autonomous
            and not sensitive
            and not force_local
            and not force_cloud
            and (has_tool_history or len(messages) > 6 or total_context_chars > 6000)
        )

        # Re-use the same routing decision across tool-loop follow-up steps of the same user turn
        # so multi-step turns stay coherent on one model and avoid re-running the decider per tool call.
        if (
            self.last_decision is not None
            and self._last_route_key == route_key
            and any(str(m.get("role") or "") == "tool" for m in messages[-4:])
        ):
            decision = self.last_decision
        elif require_cloud_for_tools:
            decision = RouteDecision(
                "cloud",
                1.0,
                "tool_orchestration_cloud_only",
                latency_ms=0.0,
                scorer_mode="rule",
            )
            self.last_decision = decision
            self._last_route_key = route_key
        elif owner_multiturn_cloud:
            decision = RouteDecision(
                "cloud",
                1.0,
                "owner_multiturn_cloud_continuity",
                latency_ms=0.0,
                scorer_mode="rule",
            )
            self.last_decision = decision
            self._last_route_key = route_key
        else:
            decision = self.router.route(
                sensitive=sensitive,
                task_kind=task_kind,
                complexity=complexity,
                force_cloud=force_cloud,
                force_local=force_local,
                prompt=prompt_text,
                history_turns=len(messages),
            )
            self.last_decision = decision
            self._last_route_key = route_key
        self.last_attempts = []
        self._last_responder = None

        effective_target = decision.target
        self.last_governance = None
        if self._resource_policy is not None and not force_cloud and not force_local:
            try:
                gov = self._resource_policy({
                    "target": decision.target,
                    "sensitive": sensitive,
                    "local_only_when_sensitive": self.router.local_only_when_sensitive,
                    "is_autonomous": is_autonomous,
                    "has_tools": has_tools and not is_quick_casual,
                    "task_kind": task_kind,
                    "complexity": complexity,
                    "cloud_model_id": getattr(self.cloud_model, "model_id", self.cloud_model.name),
                    "local_model_id": getattr(self.local_model, "model_id", self.local_model.name),
                })
                if isinstance(gov, Mapping) and gov.get("target") in (("local",) if local_required else ("local", "cloud")):
                    self.last_governance = dict(gov)
                    effective_target = str(gov["target"])
            except Exception:  # noqa: BLE001 — governance callback must never break inference
                logger.debug("Suppressed exception", exc_info=True)

        if local_required:
            effective_target = "local"
        chosen = self.local_model if effective_target == "local" else self.cloud_model
        backup = self.cloud_model if chosen is self.local_model else self.local_model
        allow_backup = backup is not chosen and not (local_required or force_cloud)

        candidates = [chosen, backup] if allow_backup else [chosen]
        if self.rests is not None and len(candidates) > 1:
            ready = [m for m in candidates if self.rests.is_resting(_provider_rest_key(m)) is None]
            if ready:
                candidates = [*ready, *[m for m in candidates if m not in ready]]
        last_exc: Exception | None = None
        for model in candidates:
            pkey = _provider_rest_key(model)
            try:
                call_kwargs = dict(kwargs)
                # When JEV picks the lightweight local model for a quick non-sensitive response,
                # strip tool schemas so local responds fast without deciding/hallucinating tool calls
                # or bloating unified RAM with large tool definitions.
                if (
                    model is self.local_model
                    and effective_target == "local"
                    and not sensitive
                    and not force_local
                    and is_quick_casual
                ):
                    call_kwargs.pop("tools", None)
                    call_kwargs.pop("tool_choice", None)
                # Fast adaptive thinking: at non-high effort, skip slow <think> loops on:
                #  (a) JEV-routed local turns (6x faster TTFT/latency), and
                #  (b) short casual cloud turns (avoid 30s hidden-thought stalls on simple Q&A)
                # while keeping full reasoning intact on complex/engineering/high-effort turns.
                effort = str(getattr(model, "reasoning_effort", "") or "").strip().lower()
                low_prompt = prompt_text.lower()
                is_casual_short = (
                    len(prompt_text) < 120
                    and complexity != "high"
                    and not any(
                        kw in low_prompt
                        for kw in (
                            "debug", "refactor", "architect", "audit", "analyze", "benchmark",
                            "plan", "implement", "design", "compare", "explain why", "step by step",
                        )
                    )
                )
                if (
                    getattr(model, "_supports_think_kwarg", False)
                    and "think" not in call_kwargs
                    and effort != "high"
                    and (
                        (model is self.local_model and decision.target == "local")
                        or (model is self.cloud_model and is_casual_short)
                    )
                ):
                    call_kwargs["think"] = False
                res = invoke_model_attempt(
                    lambda _m=model, _kw=call_kwargs: complete_model(_m, messages, **_kw),
                    reject_partial_fallback=True,
                )
                self._last_responder = model
                self.last_attempts.append(ModelRequestAttempt(model_name=model.name, ok=True))
                if self.rests is not None:
                    self.rests.clear_rest(pkey)
                return res
            except Exception as exc:  # noqa: BLE001
                check_cancelled(kwargs.get("cancel_event"))
                last_exc = exc
                if self.rests is not None:
                    reason, reset_at = extract_error_rest_info(exc)
                    if reason != FallbackReason.NO_FALLBACK:
                        self.rests.mark_resting(pkey, reason, reset_at=reset_at)
                self.last_attempts.append(
                    ModelRequestAttempt(
                        model_name=model.name,
                        ok=False,
                        error_type=type(exc).__name__,
                        error=str(exc)[:240],
                    )
                )
                if isinstance(exc, PartialModelStreamError):
                    raise
        assert last_exc is not None
        raise last_exc
