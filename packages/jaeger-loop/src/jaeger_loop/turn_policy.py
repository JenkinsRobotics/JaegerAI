"""Turn intent classification, zero-tool greeting/smalltalk gate, and milestone update rules.

Internal reuse: selected text normalization, short-utterance completion, and
conversation-closing rules adapted from Jenkins Robotics jaeger-module-agent
(jaeger_agent/core/policy.py, commit cb7082b44af674b3f6d98b7be42792e6b69d6872,
Apache-2.0). ONNX VAD and local model paths are intentionally omitted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

TurnIntent = Literal["greeting", "smalltalk", "task"]
UpdateKind = Literal["milestone", "blocker", "completion", "checkin", "heartbeat"]

_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL | re.IGNORECASE)
_BRACKETED_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*")
_PUNCT_RE = re.compile(r"[^a-z0-9'\s]+")
_SPACE_RE = re.compile(r"\s+")
_TASK_HINT_RE = re.compile(
    r"(?:/|\\|\.[a-z0-9]{1,5}\b|`|" +
    r"\b(?:read|write|edit|fix|run|check|search|find|list|show|create|delete|build|test|" +
    r"deploy|open|explain|compare|summarize|summarise|inspect|status|health|space|memory|" +
    r"file|repo|git|commit|branch|bug|error|code|script|tool|skill|agent|server|host)\b)",
    re.IGNORECASE,
)
_ETA_REQUEST_RE = re.compile(
    r"\b(?:eta|how long|when will|time left|timeline|estimate|estimated time|how much longer)\b",
    re.IGNORECASE,
)

# Adapted from jaeger-module-agent/jaeger_agent/core/policy.py (Apache-2.0)
_CLOSERS = (
    "never mind", "nevermind", "forget it", "that's all", "thats all",
    "that is all", "that'll do", "that will do", "we're done", "were done",
    "we are done", "i'm done", "im done", "i am done", "all done", "all set",
    "i'm good", "im good", "i am good", "all good", "nothing else",
    "no thanks", "no thank you", "bye", "bye bye", "goodbye", "good bye",
    "see you", "see ya", "later", "goodnight", "good night", "talk later",
    "thanks bye", "thank you bye", "okay thanks", "ok thanks",
    "okay thank you", "ok thank you", "alright thanks", "alright bye",
    "got it thanks", "got it", "sounds good", "sounds great",
)

_CLOSE_PREFIXES = ("okay", "ok", "well", "alright", "cool", "thanks", "thank you")
_CLOSE_SUFFIXES = (
    "jaeger", "thanks", "thank you", "for now", "then",
    "mate", "buddy", "man", "pal", "appreciate it",
)

_GREETINGS = frozenset({
    "hi", "hello", "hey", "yo", "hiya", "howdy", "sup", "what's up", "whats up",
    "good morning", "good afternoon", "good evening", "morning", "afternoon", "evening",
    "hi there", "hello there", "hey there", "hey jaeger", "hi jaeger", "hello jaeger",
    "greetings", "hola", "heya",
})

_SMALLTALK = frozenset({
    "thanks", "thank you", "thank you so much", "thanks a lot", "thanks so much",
    "thanks appreciate it", "thank you appreciate it", "appreciate it", "much appreciated",
    "you're welcome", "youre welcome", "no problem", "no worries", "my pleasure",
    "how are you", "how are you doing", "how are you doing today", "how are you today", "how's it going", "hows it going",
    "how have you been", "nice to meet you", "good to see you", "pleasure",
    "cool", "nice", "awesome", "great", "perfect", "sweet", "cheers",
    "good job", "well done", "nice work", "great job", "love it",
    "ok", "okay", "alright", "sure", "yep", "yup", "nope", "lol", "haha",
})


def normalize(text: str) -> str:
    """Lowercase and collapse punctuation/whitespace (from jaeger-module-agent policy.py)."""
    cleaned = _PUNCT_RE.sub(" ", (text or "").lower())
    return _SPACE_RE.sub(" ", cleaned).strip()


def _normalise_close_text(text: str) -> str:
    return normalize(text).replace("'", "")


_NORMALISED_CLOSERS = frozenset(_normalise_close_text(c) for c in _CLOSERS)
_NORMALISED_GREETINGS = frozenset(_normalise_close_text(g) for g in _GREETINGS)
_NORMALISED_SMALLTALK = frozenset(_normalise_close_text(s) for s in _SMALLTALK)


def is_non_speech(text: str) -> bool:
    """True when text contains only bracketed/parenthetical markers or whitespace."""
    return not _BRACKETED_RE.sub("", text or "").strip()


def _is_close_clause(clause: str) -> bool:
    norm = _normalise_close_text(clause)
    if not norm:
        return False
    if norm in _NORMALISED_CLOSERS:
        return True
    for pre in _CLOSE_PREFIXES:
        p = pre + " "
        if norm.startswith(p) and norm[len(p):] in _NORMALISED_CLOSERS:
            return True
    for suf in _CLOSE_SUFFIXES:
        s = " " + suf
        if norm.endswith(s) and norm[:-len(s)] in _NORMALISED_CLOSERS:
            return True
    return False


def closes_conversation(text: str) -> bool:
    """True when an utterance is a pure conversational closer (from jaeger-module-agent)."""
    if not text or not text.strip():
        return False
    if _is_close_clause(text):
        return True
    clauses = [c for c in re.split(r"[.!?,;]+", text) if c.strip()]
    return bool(clauses) and all(_is_close_clause(c) for c in clauses)


def strip_prompt_wrappers(prompt: str) -> str:
    """Strip gateway-injected <system-reminder> blocks to recover the raw user utterance."""
    if not prompt:
        return ""
    return _SYSTEM_REMINDER_RE.sub("", prompt).strip()


def classify_turn_intent(prompt: str) -> TurnIntent:
    """Classify a user prompt into 'greeting', 'smalltalk', or 'task'.

    Conservative by design: only unambiguous short greetings and pleasantries
    return 'greeting' or 'smalltalk'. Any prompt mentioning files, tools, code,
    systems, or substantive questions classifies as 'task'.
    """
    raw = strip_prompt_wrappers(prompt)
    if not raw or is_non_speech(raw):
        return "smalltalk"
    if len(raw) > 80 or "\n" in raw:
        return "task"
    if _TASK_HINT_RE.search(raw):
        return "task"

    norm = _normalise_close_text(raw)
    if not norm:
        return "smalltalk"
    words = norm.split()
    if len(words) > 8:
        return "task"

    if norm in _NORMALISED_GREETINGS:
        return "greeting"
    for suf in (" jaeger", " there"):
        if norm.endswith(suf) and norm[:-len(suf)].strip() in _NORMALISED_GREETINGS:
            return "greeting"

    if norm in _NORMALISED_SMALLTALK or closes_conversation(raw):
        return "smalltalk"
    for g_pre in ("hello ", "hi ", "hey ", "hiya "):
        if norm.startswith(g_pre) and norm[len(g_pre):].strip() in _NORMALISED_SMALLTALK:
            return "smalltalk"
    clauses = [c.strip() for c in re.split(r"[.!?,;]+", raw) if c.strip()]
    if clauses and all(
        _normalise_close_text(c) in _NORMALISED_SMALLTALK
        or _normalise_close_text(c) in _NORMALISED_GREETINGS
        or _is_close_clause(c)
        for c in clauses
    ):
        if all(_normalise_close_text(c) in _NORMALISED_GREETINGS for c in clauses):
            return "greeting"
        return "smalltalk"

    return "task"


@dataclass(frozen=True)
class TurnPolicyDecision:
    """Resolved per-turn policy governing tool exposure and user-update cadence."""

    intent: TurnIntent
    policy: str
    allow_tools: bool
    milestone_only_updates: bool
    eta_requested: bool


def evaluate_turn_policy(prompt: str) -> TurnPolicyDecision:
    """Evaluate intent, tool exposure, and milestone-update rules for a turn."""
    raw = strip_prompt_wrappers(prompt)
    intent = classify_turn_intent(raw)
    eta_requested = bool(_ETA_REQUEST_RE.search(raw))
    if intent == "greeting":
        return TurnPolicyDecision(
            intent="greeting",
            policy="greeting_zero_tools",
            allow_tools=False,
            milestone_only_updates=False,
            eta_requested=False,
        )
    if intent == "smalltalk":
        return TurnPolicyDecision(
            intent="smalltalk",
            policy="smalltalk_zero_tools",
            allow_tools=False,
            milestone_only_updates=False,
            eta_requested=False,
        )
    return TurnPolicyDecision(
        intent="task",
        policy="standard",
        allow_tools=True,
        milestone_only_updates=True,
        eta_requested=eta_requested,
    )


def should_emit_user_update(kind: UpdateKind) -> bool:
    """Dispatcher parity behavior 7: emit updates on milestones/blockers/completion only."""
    return kind in ("milestone", "blocker", "completion")


def build_milestone_update_rule(decision: TurnPolicyDecision) -> str:
    """Return compact milestone-update guidance for Lead/direct task turns (parity behavior 7)."""
    if not decision.milestone_only_updates:
        return ""
    eta_clause = "Include a grounded ETA." if decision.eta_requested else "ETA only if asked."
    return (
        "<milestone_update_policy>Updates: brief plain milestone updates on completion/blockers; "
        f"exact changes, skip small check-ins. {eta_clause}</milestone_update_policy>"
    )


__all__ = [
    "TurnIntent",
    "TurnPolicyDecision",
    "UpdateKind",
    "build_milestone_update_rule",
    "classify_turn_intent",
    "closes_conversation",
    "evaluate_turn_policy",
    "is_non_speech",
    "normalize",
    "should_emit_user_update",
    "strip_prompt_wrappers",
]
