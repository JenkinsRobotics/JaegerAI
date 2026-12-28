"""Core jaeger-decide prompt rendering, PAVA scoring, prefix tree, call planning, and request validation."""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence, Union

logger = logging.getLogger(__name__)

MAX_STATE_BYTES = 256_000
MAX_QUESTIONS = 1024
MAX_TEXT = 8000
MAX_CHOICE_OPTIONS = 26
MIN_SCORE_LEVELS = 2
MAX_SCORE_LEVELS = 10

DEFAULT_NOUL = "Does the evidence support a yes?"
CHOICE_PHRASINGS = ("Among the candidates, is it this one?",)
SCORE_PHRASINGS = ("Is the answer at the following level or higher?",)

_WS = re.compile(r"\s+")


def _strip(s: str) -> str:
    """Python str.strip() equivalent (py_strip)."""
    return s.strip()


# --- prompt.hpp -------------------------------------------------------------


def render_state(state: Any) -> str:
    """The evidence block: plain text stripped, anything else canonical JSON."""
    if isinstance(state, str) and "</evidence>" not in state.lower():
        body = _strip(state)
    else:
        body = json.dumps(state, indent=1, ensure_ascii=False)
    return "<evidence>\n" + body + "\n</evidence>"


def text_of(v: Any) -> str:
    """A string stripped; anything else canonical JSON (sort_keys, compact, no NaN)."""
    if isinstance(v, str):
        return _strip(v)
    try:
        return json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except ValueError as e:
        raise DecisionValidationError(
            [(["body"], f"Out of range float values are not JSON compliant: {e}", "value_error")]
        ) from e


def binary_prompt(state_text: str, instruction: str, bos: str = "") -> str:
    return bos + state_text + "\n\nQuestion: " + instruction + "\nAnswer:"


def choice_instructions(
    instructions: str,
    options: Sequence[str],
    i: int,
    phrasing: str = CHOICE_PHRASINGS[0],
    descriptions: Sequence[str] = (),
) -> str:
    labels = [
        f"{o}: {descriptions[idx]}" if (idx < len(descriptions) and descriptions[idx]) else o
        for idx, o in enumerate(options)
    ]
    out = instructions + "\nCandidates:"
    for label in labels:
        out += f"\n- {label}"
    return out + "\n" + phrasing + "\nCandidate: " + labels[i]


def score_instructions(
    instructions: str,
    levels: Sequence[str],
    k: int,
    phrasing: str = SCORE_PHRASINGS[0],
) -> str:
    out = instructions + "\nScale from lowest to highest: "
    for i, lv in enumerate(levels):
        out += (" < " if i else "") + lv
    return out + "\n" + phrasing + "\nLevel: " + levels[k]


# --- choice.hpp -------------------------------------------------------------


@dataclass(frozen=True)
class ChoiceAnswer:
    best: int
    probabilities: tuple[float, ...]
    confidence: float


def choose(ps: Sequence[float], n: int) -> ChoiceAnswer:
    """`ps` holds P(yes) per phrasing and option, phrasing-major (ps[f*n + i]).

    Mean over phrasings per option, normalized to sum 1; confidence is the peak
    rescaled from uniform (0) to certain (1).
    """
    phrasings = len(ps) // n
    p = [0.0] * n
    for f in range(phrasings):
        for i in range(n):
            p[i] += ps[f * n + i] / phrasings
    total = sum(p)
    if total > 0.0:
        p = [x / total for x in p]
    else:
        p = [1.0 / n] * n
    best = 0
    for i in range(1, n):
        if p[i] > p[best]:
            best = i
    uniform = 1.0 / n
    confidence = min(max((p[best] - uniform) / (1.0 - uniform), 0.0), 1.0)
    return ChoiceAnswer(best=best, probabilities=tuple(p), confidence=confidence)


# --- score.hpp --------------------------------------------------------------


@dataclass(frozen=True)
class ScoreAnswer:
    score: float
    probabilities: tuple[float, ...]
    confidence: float


def _pava(ge: list[float]) -> list[float]:
    """Pool adjacent violators: make `ge` non-increasing via pooled means."""
    pools: list[list[float]] = []  # [sum, count]
    for v in ge:
        pools.append([v, 1.0])
        while (
            len(pools) > 1
            and pools[-2][0] * pools[-1][1] < pools[-1][0] * pools[-2][1]
        ):
            last = pools.pop()
            pools[-1][0] += last[0]
            pools[-1][1] += last[1]
    out: list[float] = []
    for s, c in pools:
        out.extend([min(max(s / c, 0.0), 1.0)] * int(c))
    return out


def rate(ps: Sequence[float], n: int) -> ScoreAnswer:
    """`ps` holds P(level >= k) per phrasing and k = 1..n-1, phrasing-major.

    Mean over phrasings, PAVA-monotonized, P(level=k) = P(>=k) - P(>=k+1) with
    P(>=0)=1, P(>=n)=0. Confidence: 1 - E|i-mode| / same for uniform about the
    middle, clamped.
    """
    t = n - 1
    phrasings = len(ps) // t
    ge = [0.0] * t
    for f in range(phrasings):
        for k in range(t):
            ge[k] += ps[f * t + k] / phrasings
    ge = _pava(ge)
    p = [max(0.0, (1.0 if i == 0 else ge[i - 1]) - (0.0 if i == t else ge[i])) for i in range(n)]
    score = 0.0
    mode = 0
    for i in range(n):
        score += i * p[i]
        if p[i] > p[mode]:
            mode = i
    spread = 0.0
    uniform = 0.0
    middle = t / 2.0
    for i in range(n):
        spread += p[i] * abs(i - mode)
        uniform += abs(i - middle) / n
    confidence = min(max(1.0 - spread / uniform, 0.0), 1.0) if uniform > 0 else 1.0
    return ScoreAnswer(score=score, probabilities=tuple(p), confidence=confidence)


# --- tree.hpp / calls.hpp ---------------------------------------------------


@dataclass
class TreeNode:
    parent: int  # NO_PARENT = -1
    prompt: int
    from_: int
    to: int


NO_PARENT = -1


@dataclass
class PromptTree:
    nodes: list[TreeNode] = field(default_factory=list)
    leaf: list[int] = field(default_factory=list)
    tokens: int = 0


def prompt_tree(prompts: Sequence[Sequence[int]], skip: int) -> PromptTree:
    """Prefix tree of `prompts` after their first `skip` shared tokens."""
    t = PromptTree()
    t.leaf = [0] * len(prompts)

    def add(parent: int, prompt: int, frm: int, to: int) -> int:
        t.nodes.append(TreeNode(parent, prompt, frm, to))
        t.tokens += to - frm
        return len(t.nodes) - 1

    def grow(members: list[int], d: int, parent: int) -> None:
        children: list[list[int]] = []
        leaf: list[bool] = []
        by_token: dict[int, int] = {}
        for m in members:
            p = prompts[m]
            if len(p) - 1 <= d:
                children.append([m])
                leaf.append(True)
                continue
            tok = p[d]
            if tok not in by_token:
                by_token[tok] = len(children)
                children.append([])
                leaf.append(False)
            children[by_token[tok]].append(m)
        for c, group in enumerate(children):
            a = prompts[group[0]]
            if leaf[c]:
                t.leaf[group[0]] = add(parent, group[0], len(a) - 1, len(a))
                continue
            end = min(len(prompts[m]) - 1 for m in group)
            e = d + 1
            while e < end and all(prompts[m][e] == a[e] for m in group):
                e += 1
            grow(group, e, add(parent, group[0], d, e))

    grow(list(range(len(prompts))), skip, NO_PARENT)
    return t


def added_tokens(
    prompts: Sequence[Sequence[int]],
    members: Sequence[int],
    p: int,
    skip: int,
) -> int:
    """Tokens prompt `p` adds to a tree already holding `members` (all after `skip`)."""
    a = prompts[p]
    body = len(a) - 1
    shared = skip
    for m in members:
        b = prompts[m]
        k = skip
        n = min(body, len(b) - 1)
        while k < n and a[k] == b[k]:
            k += 1
        shared = max(shared, k)
    return len(a) - shared


@dataclass(frozen=True)
class Call:
    state_from: int
    state_to: int
    questions: tuple[int, ...]


def plan_calls(
    frm: int,
    P: int,
    prompts: Sequence[Sequence[int]],
    piece_budget: int,
    call_budget: int,
    max_count: int,
) -> list[Call]:
    """Split a request into model calls (calls.hpp plan_calls)."""
    calls: list[Call] = []
    pos = frm
    cheapest = min((len(p) - P for p in prompts), default=0)
    while pos < P and P - pos + cheapest > call_budget:
        n = min(piece_budget, P - pos)
        calls.append(Call(pos, pos + n, ()))
        pos += n
    k = 0
    while k < len(prompts):
        questions: list[int] = []
        used = P - pos
        while k < len(prompts):
            cost = added_tokens(prompts, questions, k, P)
            if questions and (len(questions) >= max_count or used + cost > call_budget):
                break
            used += cost
            questions.append(k)
            k += 1
        calls.append(Call(pos, P, tuple(questions)))
        pos = P
    if not prompts and pos < P:
        calls.append(Call(pos, P, ()))
    return calls


# --- wire.hpp validation ----------------------------------------------------


class DecisionValidationError(ValueError):
    """Request validation failure; `items` = [(loc, msg, type), ...]."""

    def __init__(self, items: Sequence[tuple[Sequence[str], str, str]]) -> None:
        self.items: list[tuple[tuple[str, ...], str, str]] = [
            (tuple(loc), str(m), str(t)) for loc, m, t in items
        ]
        super().__init__("; ".join(m for _, m, _ in self.items) or "invalid decision request")


@dataclass(frozen=True)
class NoulQuestion:
    instructions: str = DEFAULT_NOUL
    criteria_true: str | None = None
    criteria_false: str | None = None


@dataclass(frozen=True)
class ChoiceQuestion:
    instructions: str
    options: tuple[str, ...]
    descriptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScoreQuestion:
    instructions: str
    levels: tuple[str, ...]


Question = Union[NoulQuestion, ChoiceQuestion, ScoreQuestion]


def _check_text(loc: list[str], v: Any, errs: list, *, optional: bool = False) -> str | None:
    if v is None and optional:
        return None
    if not isinstance(v, str):
        errs.append((loc, "Input should be a valid string", "string_type"))
        return None
    s = _strip(v)
    if not (1 <= len(s) <= MAX_TEXT):
        errs.append((loc, f"String should have between 1 and {MAX_TEXT} characters", "string_too_short" if not s else "string_too_long"))
        return None
    return s


def validate_request(state: Any, questions: Mapping[str, Mapping[str, Any]]) -> dict[str, Question]:
    """wire.cpp check_native limits. Returns parsed questions; raises DecisionValidationError."""
    errs: list[tuple[list[str], str, str]] = []
    try:
        state_bytes = len(json.dumps(state, ensure_ascii=False).encode("utf-8")) if not isinstance(state, str) else len(state.encode("utf-8"))
    except (TypeError, ValueError):
        state_bytes = 0
    if state_bytes > MAX_STATE_BYTES:
        errs.append((["body", "state"], f"State is larger than {MAX_STATE_BYTES} bytes", "value_error"))
    if not isinstance(questions, Mapping):
        errs.append((["body", "questions"], "Input should be a valid dictionary", "dict_type"))
        raise DecisionValidationError(errs)
    if len(questions) > MAX_QUESTIONS:
        errs.append((["body", "questions"], f"At most {MAX_QUESTIONS} questions per request", "value_error"))
    parsed: dict[str, Question] = {}
    for qid, q in questions.items():
        at = ["body", "questions", str(qid)]
        if not isinstance(q, Mapping):
            errs.append((at, "Input should be a valid dictionary", "model_attributes_type"))
            continue
        tag = q.get("type")
        if tag == "noul":
            ins = _check_text(at + ["instructions"], q.get("instructions") or DEFAULT_NOUL, errs, optional=True) or DEFAULT_NOUL
            crit = q.get("criteria")
            ct = cf = None
            if crit is not None:
                if not isinstance(crit, Mapping):
                    errs.append((at + ["criteria"], "Input should be a valid dictionary", "dict_type"))
                else:
                    ct = _check_text(at + ["criteria", "true"], crit.get("true"), errs, optional=True)
                    cf = _check_text(at + ["criteria", "false"], crit.get("false"), errs, optional=True)
            parsed[str(qid)] = NoulQuestion(instructions=ins, criteria_true=ct, criteria_false=cf)
        elif tag == "choice":
            ins = _check_text(at + ["instructions"], q.get("instructions"), errs) or ""
            crit = q.get("criteria")
            opts: list[str] = []
            descs: list[str] = []
            if not isinstance(crit, Mapping):
                errs.append((at + ["criteria"], "Field required / valid dictionary", "missing"))
            else:
                for k, v in crit.items():
                    s = _check_text(at + ["criteria", str(k)], v, errs, optional=True)
                    opts.append(str(k))
                    descs.append(s or "")
                if not (1 <= len(opts) <= MAX_CHOICE_OPTIONS):
                    errs.append((at + ["criteria"], f"Between 1 and {MAX_CHOICE_OPTIONS} options", "value_error"))
            parsed[str(qid)] = ChoiceQuestion(instructions=ins, options=tuple(opts), descriptions=tuple(descs))
        elif tag == "score":
            ins = _check_text(at + ["instructions"], q.get("instructions"), errs) or ""
            crit = q.get("criteria")
            levels: list[str] = []
            if isinstance(crit, list):
                for i, v in enumerate(crit):
                    _check_text(at + ["criteria", str(i)], v, errs, optional=True)
                    levels.append(str(v))
                if not (MIN_SCORE_LEVELS <= len(levels) <= MAX_SCORE_LEVELS):
                    errs.append((at + ["criteria"], f"Between {MIN_SCORE_LEVELS} and {MAX_SCORE_LEVELS} levels", "value_error"))
            else:
                errs.append((at + ["criteria"], "Field required (list of levels)", "missing"))
            parsed[str(qid)] = ScoreQuestion(instructions=ins, levels=tuple(levels))
        else:
            errs.append((at + ["type"], f"Invalid question type {tag!r}; expected 'noul', 'choice' or 'score'", "union_tag_invalid"))
    if errs:
        raise DecisionValidationError(errs)
    return parsed


# --- scorers ----------------------------------------------------------------


class YesNoScorer(Protocol):
    """Answers one binary prompt with P(yes)."""

    def p_yes(self, prompt: str) -> float: ...


class ReplayScorer:
    """Deterministic scorer for tests: queue of probabilities, or a callable."""

    def __init__(self, responses: Sequence[float] | Callable[[str], float]) -> None:
        self._fn = responses if callable(responses) else (lambda _p, q=list(responses): q.pop(0) if q else 0.5)
        self.calls: list[str] = []

    def p_yes(self, prompt: str) -> float:
        self.calls.append(prompt)
        return min(max(float(self._fn(prompt)), 0.0), 1.0)


_YES_RE = re.compile(r"^\s*(yes|y|true|1)\b", re.IGNORECASE)
_NO_RE = re.compile(r"^\s*(no|n|false|0)\b", re.IGNORECASE)


