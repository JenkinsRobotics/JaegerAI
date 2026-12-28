"""High-level decide() entry point and DecisionRouter prompt-profile routing."""

from __future__ import annotations

import json
import logging
import re
import statistics
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .decide_core import (
    CHOICE_PHRASINGS,
    Question,
    SCORE_PHRASINGS,
    binary_prompt,
    choice_instructions,
    render_state,
    score_instructions,
    ChoiceQuestion,
    NoulQuestion,
    ScoreQuestion,
    YesNoScorer,
    choose,
    plan_calls,
    rate,
    validate_request,
)

logger = logging.getLogger(__name__)


def decide(
    state: Any,
    questions: Mapping[str, Mapping[str, Any]],
    scorer: YesNoScorer,
    *,
    bos: str = "",
) -> dict[str, Any]:
    """Answer a Jev-shaped request: {qid: {"type": ..., ...}} in wire format.

    When ``scorer`` exposes ``score_batch(prompts)`` (e.g. :class:`LlamaCppScorer`),
    all binary prompts across every question in the request are evaluated together
    in a single shared-prefix KV-cache pass.
    """
    parsed = validate_request(state, questions)
    state_text = render_state(state)

    prompts: list[str] = []
    specs: list[tuple[str, Question, int, int]] = []
    for qid, q in parsed.items():
        start = len(prompts)
        if isinstance(q, NoulQuestion):
            instruction = q.instructions
            if q.criteria_true or q.criteria_false:
                instruction += "\n" + (q.criteria_true or "") + ("\n" + q.criteria_false if q.criteria_false else "")
            prompts.append(binary_prompt(state_text, instruction, bos))
        elif isinstance(q, ChoiceQuestion):
            n = len(q.options)
            for phrasing in CHOICE_PHRASINGS:
                for i in range(n):
                    prompts.append(
                        binary_prompt(
                            state_text,
                            choice_instructions(q.instructions, q.options, i, phrasing, q.descriptions),
                            bos,
                        )
                    )
        else:  # ScoreQuestion
            n = len(q.levels)
            for phrasing in SCORE_PHRASINGS:
                for k in range(1, n):
                    prompts.append(
                        binary_prompt(
                            state_text,
                            score_instructions(q.instructions, q.levels, k, phrasing),
                            bos,
                        )
                    )
        specs.append((qid, q, start, len(prompts)))

    batch_fn = getattr(scorer, "score_batch", None)
    if prompts:
        if callable(batch_fn):
            all_ps = [min(max(float(p), 0.0), 1.0) for p in batch_fn(prompts)]
        else:
            all_ps = [scorer.p_yes(p) for p in prompts]
    else:
        all_ps = []

    answers: dict[str, Any] = {}
    for qid, q, start, end in specs:
        ps = all_ps[start:end]
        if isinstance(q, NoulQuestion):
            answers[qid] = {"type": "noul", "noul": ps[0] if ps else 0.5}
        elif isinstance(q, ChoiceQuestion):
            ans = choose(ps, len(q.options))
            answers[qid] = {
                "type": "choice",
                "choice": {opt: p for opt, p in zip(q.options, ans.probabilities)},
                "best": q.options[ans.best],
                "confidence": ans.confidence,
            }
        else:  # ScoreQuestion
            ans = rate(ps, len(q.levels))
            answers[qid] = {
                "type": "score",
                "score": ans.score,
                "probabilities": {lv: p for lv, p in zip(q.levels, ans.probabilities)},
                "confidence": ans.confidence,
            }
    return answers


# --- routing: local-first with smart fast determination ---------------------


@dataclass(frozen=True)
class RouteDecision:
    target: str  # "local" | "cloud"
    confidence: float
    reason: str
    answers: Mapping[str, Any] = field(default_factory=dict)
    latency_ms: float = 0.0
    scorer_mode: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _infer_prompt_profile(
    *,
    prompt: str,
    task_kind: str,
    complexity: str,
    sensitive: bool,
    history_turns: int = 0,
) -> dict[str, Any]:
    text = (prompt or "").strip()
    lower = text.lower()
    inferred_complexity = complexity
    if complexity == "auto":
        hard_cues = (
            "architect", "refactor", "security", "audit", "debug", "prove",
            "compare", "benchmark", "design", "multi-step", "implement",
            "migration", "root cause", "tradeoff", "script",
        )
        easy_cues = ("hi", "hello", "hey", "thanks", "ok", "status", "time", "ping", "summarize")
        if len(text) > 500 or "```" in text or any(c in lower for c in hard_cues):
            inferred_complexity = "high"
        elif len(text) < 120 and (any(lower.startswith(c) for c in easy_cues) or history_turns <= 2):
            inferred_complexity = "low"
        else:
            inferred_complexity = "medium"
    profile: dict[str, Any] = {
        "task_kind": task_kind,
        "complexity": inferred_complexity,
        "sensitive": sensitive,
        "has_local_model": True,
        "prompt_chars": len(text),
        "history_turns": history_turns,
    }
    if text:
        profile["prompt_excerpt"] = text[:600]
    return profile


class DecisionRouter:
    """Local-first router: rules first, then a fast local decision model.

    1. Hard rules (zero model cost): sensitive/PII -> local only (fail closed
       even if scorer errors); explicit ``force_cloud`` / ``force_local``.
    2. Local decider (jev-donated choice question): given the request profile,
       choose "local" vs "cloud".
    3. Confidence below ``min_confidence`` escalates to cloud.
    4. Scorer failures never crash routing: sensitive requests stay local,
       non-sensitive requests fall back to ``on_error_target`` (default cloud).
    """

    def __init__(
        self,
        scorer: YesNoScorer,
        *,
        min_confidence: float = 0.5,
        local_only_when_sensitive: bool = True,
        on_error_target: str = "cloud",
        max_history: int = 200,
    ) -> None:
        self.scorer = scorer
        self.min_confidence = min(max(float(min_confidence), 0.0), 1.0)
        self.local_only_when_sensitive = bool(local_only_when_sensitive)
        self.on_error_target = "local" if on_error_target == "local" else "cloud"
        self._history: deque[RouteDecision] = deque(maxlen=max(1, int(max_history)))

    @property
    def history(self) -> list[RouteDecision]:
        return list(self._history)

    def route(
        self,
        *,
        sensitive: bool = False,
        task_kind: str = "general",
        complexity: str = "medium",  # low | medium | high | auto
        force_cloud: bool = False,
        force_local: bool = False,
        prompt: str = "",
        history_turns: int = 0,
        state: str | None = None,
    ) -> RouteDecision:
        t0 = time.perf_counter()
        if sensitive and self.local_only_when_sensitive:
            d = RouteDecision("local", 1.0, "sensitive: fail-closed local", latency_ms=0.0, scorer_mode="rule")
        elif force_cloud:
            d = RouteDecision("cloud", 1.0, "forced cloud", latency_ms=0.0, scorer_mode="rule")
        elif force_local:
            d = RouteDecision("local", 1.0, "forced local", latency_ms=0.0, scorer_mode="rule")
        else:
            if state is not None:
                evidence: Any = state
            elif (prompt or "").strip():
                text = prompt.strip()
                if len(text) > 1200:
                    text = text[:900] + "\n...\n" + text[-280:]
                meta_bits: list[str] = []
                if task_kind and task_kind not in ("general", "chat"):
                    meta_bits.append(f"Task kind: {task_kind}")
                if complexity in ("low", "high"):
                    meta_bits.append(f"Complexity hint: {complexity}")
                if history_turns > 6:
                    meta_bits.append(f"Conversation turns: {history_turns}")
                evidence = ("\n".join(meta_bits) + "\n\n" + text) if meta_bits else text
            else:
                profile = _infer_prompt_profile(
                    prompt=prompt,
                    task_kind=task_kind,
                    complexity=complexity,
                    sensitive=sensitive,
                    history_turns=history_turns,
                )
                profile.pop("has_local_model", None)
                evidence = json.dumps(profile, sort_keys=True, ensure_ascii=False)
            try:
                answers = decide(
                    evidence,
                    {
                        "route": {
                            "type": "choice",
                            "instructions": "Choose which model tier should handle this user request.",
                            "criteria": {
                                "local": "Greeting, quick factual question, simple math, brainstorming or ideas, short list or summary, or routine personal Mac/Mail/Notes/Reminders task",
                                "cloud": "Complex software architecture, multi-file refactoring, deep technical analysis, formal proof, security audit, or multi-service debugging",
                            },
                        }
                    },
                    self.scorer,
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                scorer_mode = str(getattr(self.scorer, "last_mode", "custom") or "custom")
                ch = answers["route"]
                target = ch["best"]
                conf = float(ch["confidence"])
                if conf < self.min_confidence:
                    target, reason = "cloud", f"low confidence {conf:.2f} < {self.min_confidence:.2f}: escalate"
                else:
                    reason = f"local decider chose {target} (confidence {conf:.2f})"
                d = RouteDecision(target, conf, reason, answers, latency_ms=elapsed_ms, scorer_mode=scorer_mode)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Handled exception in decide_router", exc_info=True)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                fallback_target = "local" if (sensitive and self.local_only_when_sensitive) else self.on_error_target
                d = RouteDecision(
                    fallback_target,
                    0.0,
                    f"scorer unavailable ({type(exc).__name__}): fallback to {fallback_target}",
                    latency_ms=elapsed_ms,
                    scorer_mode="error_fallback",
                    error=str(exc)[:240],
                )
        self._history.append(d)
        return d
