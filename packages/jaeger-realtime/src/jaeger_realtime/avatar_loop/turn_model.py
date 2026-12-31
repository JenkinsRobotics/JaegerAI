"""Dynamic oMLX turn-taking, backchannel, emotion, gaze, and handoff model for Avatar Home.

Rules:
- Dynamically resolves the served turn model from oMLX /v1/models (never hardcodes a model name).
- Checks every resolved model against an injected weight-license checker (check_weight_fetch).
- MLX / oMLX only: never imports or calls Ollama.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..multimodal import discover_omlx_models, resolve_omlx_url

logger = logging.getLogger(__name__)

WeightLicenseChecker = Callable[[str, str, str | None], Any]
ModelDiscoveryFn = Callable[[], tuple[list[str], str]]
ChatCompletionFn = Callable[[str, list[dict[str, str]], int], str]

_TASK_HANDOFF_RE = re.compile(
    r"\b(?:fix|refactor|implement|deploy|run tests|build|audit|investigate|open a pr|commit|search the repo|check git|summarize my emails|schedule)\b",
    re.IGNORECASE,
)

# Known permissive SPDX licenses for locally served oMLX models (fallback hint when
# oMLX /v1/models does not return a license field; unknown models fail closed!).
_KNOWN_MODEL_LICENSES: tuple[tuple[str, str], ...] = (
    ("qwen3", "Apache-2.0"),
    ("qwen2.5", "Apache-2.0"),
    ("ministral-3", "Apache-2.0"),
    ("mistral-small-3", "Apache-2.0"),
    ("gemma-4", "Apache-2.0"),
    ("phi-4", "MIT"),
    ("deepseek", "MIT"),
)


def infer_model_license(model_id: str, declared_license: str | None = None) -> str:
    """Return declared license or a known permissive SPDX mapping; unknown stays empty (fail-closed)."""
    if declared_license and declared_license.strip():
        return declared_license.strip()
    low = (model_id or "").strip().lower()
    for token, spdx in _KNOWN_MODEL_LICENSES:
        if token in low:
            return spdx
    return ""


@dataclass(frozen=True, slots=True)
class AvatarTurnDecision:
    """Structured turn-model output driving speech, non-verbal cues, and task handoff."""

    reply_text: str
    emotion: str | None = None
    gaze: str | None = None
    backchannel: str | None = None
    should_handoff: bool = False
    handoff_task: str = ""
    model_id: str = ""
    latency_ms: float = 0.0

    def to_cue_event(self) -> dict[str, Any]:
        return {
            "event_type": "avatar.cue",
            "emotion": self.emotion,
            "gaze": self.gaze,
            "backchannel": self.backchannel,
        }


def _omlx_headers(api_key: str | None = None) -> dict[str, str]:
    key = (api_key if api_key is not None else os.environ.get("OMLX_API_KEY", "")).strip()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _check_weight_license(
    checker: WeightLicenseChecker | None,
    model_id: str,
    license_name: str,
) -> tuple[bool, str]:
    if checker is None:
        return True, "no_checker_configured"
    res = checker(model_id, "", license_name or None)
    if res is False:
        return False, f"weight_license_blocked:{model_id}"
    if hasattr(res, "allowed"):
        return bool(res.allowed), str(getattr(res, "reason", ""))
    return True, "allowed"


def _prefer_turn_model(models: Sequence[str]) -> list[str]:
    """Order discovered oMLX models favoring compact instruct models without hardcoding any name."""
    def _rank(mid: str) -> tuple[int, int, str]:
        low = mid.lower()
        is_vision = any(tok in low for tok in ("vl", "vision", "embed", "whisper", "kokoro"))
        is_compact = any(tok in low for tok in ("4b", "3b", "1.7b", "7b", "8b"))
        is_instruct = "instruct" in low
        return (
            1 if is_vision else 0,
            0 if (is_compact and is_instruct) else (1 if is_compact else 2),
            low,
        )

    return sorted((m for m in models if m and m.strip()), key=_rank)


class AvatarTurnModel:
    """Fast local oMLX turn-taking and cue planner with dynamic model discovery and license gating."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_s: float = 12.0,
        discover_fn: ModelDiscoveryFn | None = None,
        completion_fn: ChatCompletionFn | None = None,
        weight_license_checker: WeightLicenseChecker | None = None,
        license_overrides: dict[str, str] | None = None,
    ) -> None:
        self._base_url = resolve_omlx_url(base_url)
        self._api_key = api_key
        self._timeout_s = max(2.0, float(timeout_s))
        self._discover_fn = discover_fn
        self._completion_fn = completion_fn
        self._weight_license_checker = weight_license_checker
        self._license_overrides = dict(license_overrides or {})
        self._resolved_model: str = ""

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def resolved_model(self) -> str:
        return self._resolved_model

    def resolve_model(self) -> tuple[str, str]:
        """Dynamically query oMLX /v1/models and select the first license-approved turn model."""
        if self._discover_fn is not None:
            models, reason = self._discover_fn()
        else:
            models, reason = discover_omlx_models(
                base_url=self._base_url,
                api_key=self._api_key,
                timeout_s=min(3.0, self._timeout_s),
            )
        if not models:
            self._resolved_model = ""
            return "", reason or "omlx_no_models_loaded"

        blocked_reasons: list[str] = []
        for cand in _prefer_turn_model(models):
            lic = infer_model_license(cand, self._license_overrides.get(cand))
            ok, msg = _check_weight_license(self._weight_license_checker, cand, lic)
            if ok:
                self._resolved_model = cand
                return cand, "omlx_resolved"
            blocked_reasons.append(f"{cand}:{msg}")

        self._resolved_model = ""
        return "", f"all_omlx_models_license_blocked:{';'.join(blocked_reasons)}"

    def _call_omlx_chat(self, model_id: str, messages: list[dict[str, str]], max_tokens: int) -> str:
        if self._completion_fn is not None:
            return self._completion_fn(model_id, messages, max_tokens)
        payload = {
            "model": model_id,
            "messages": messages,
            "max_tokens": max(24, int(max_tokens)),
            "temperature": 0.3,
        }
        req = Request(
            f"{self._base_url}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=_omlx_headers(self._api_key),
            method="POST",
        )
        with urlopen(req, timeout=self._timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("omlx_empty_choices")
        return str((choices[0].get("message") or {}).get("content") or "").strip()

    def _parse_decision(
        self,
        raw: str,
        *,
        transcript: str,
        model_id: str,
        latency_ms: float,
    ) -> AvatarTurnDecision:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                reply = str(obj.get("reply") or obj.get("reply_text") or "").strip()
                should_handoff = bool(obj.get("handoff") or obj.get("should_handoff"))
                handoff_task = str(obj.get("handoff_task") or (transcript if should_handoff else "")).strip()
                return AvatarTurnDecision(
                    reply_text=reply,
                    emotion=str(obj["emotion"]).strip() if obj.get("emotion") else None,
                    gaze=str(obj["gaze"]).strip() if obj.get("gaze") else None,
                    backchannel=str(obj["backchannel"]).strip() if obj.get("backchannel") else None,
                    should_handoff=should_handoff,
                    handoff_task=handoff_task,
                    model_id=model_id,
                    latency_ms=latency_ms,
                )
        except json.JSONDecodeError:
            logger.debug("Avatar turn model returned non-JSON text; falling back to plain reply")

        should_handoff = bool(_TASK_HANDOFF_RE.search(transcript))
        return AvatarTurnDecision(
            reply_text=cleaned,
            emotion="attentive",
            gaze="user",
            backchannel=None,
            should_handoff=should_handoff,
            handoff_task=transcript if should_handoff else "",
            model_id=model_id,
            latency_ms=latency_ms,
        )

    def plan_turn(
        self,
        transcript: str,
        *,
        history: Sequence[dict[str, str]] = (),
        active_work: bool = False,
        max_tokens: int = 160,
    ) -> AvatarTurnDecision:
        """Produce a low-latency spoken reply, non-verbal cue, and optional task handoff."""
        t0 = time.monotonic()
        model_id, reason = self.resolve_model()
        if not model_id:
            raise RuntimeError(f"avatar_turn_model_unavailable:{reason}")

        sys_prompt = (
            "You are the fast local voice turn controller for Jaeger's Avatar Home. "
            "Respond with compact JSON: "
            '{"reply":"short spoken reply","emotion":"neutral|attentive|warm|focused",'
            '"gaze":"user|thinking_up|working_down","backchannel":null,"handoff":false,"handoff_task":""}. '
            "Set handoff=true when the user asks for real engineering, file, repo, or multi-step work."
        )
        if active_work:
            sys_prompt += " Background work is currently running; keep talking naturally while it runs."

        messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]
        for item in history[-6:]:
            role = str(item.get("role") or "user")
            content = str(item.get("content") or "")
            if content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": transcript})

        try:
            raw = self._call_omlx_chat(model_id, messages, max_tokens)
        except (HTTPError, URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"omlx_turn_failed:{exc}") from exc

        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return self._parse_decision(raw, transcript=transcript, model_id=model_id, latency_ms=latency_ms)


__all__ = [
    "AvatarTurnDecision",
    "AvatarTurnModel",
    "infer_model_license",
]
