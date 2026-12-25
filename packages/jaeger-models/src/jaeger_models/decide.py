"""jaeger-decide: fast local/cloud decision engine for jaeger-models.

Donor code ported from feder-cr/jev (jevos, MIT License, (c) 2026 Loris Salsi,
Federico Elia) — see THIRD_PARTY_NOTICES.md. Ported pieces:

- ``choice.hpp``  -> :func:`choose` (choice distribution from yes/no answers)
- ``score.hpp``   -> :func:`rate` (score distribution via pool-adjacent-violators)
- ``calls.hpp``   -> :func:`plan_calls` (split a request into model calls)
- ``tree.hpp``    -> :func:`prompt_tree` / :func:`added_tokens` (prefix-tree prompt sharing)
- ``prompt.hpp``  -> :func:`render_state` / :func:`binary_prompt` / question instructions
- ``wire.hpp``    -> :func:`validate_request` (limits: 256 KB state, 1024 questions,
  8000-char texts, 26 choice options, 2-10 score levels)

Scorers:
- :class:`LlamaCppScorer`: in-process Metal/CPU GGUF scorer (zero Ollama or
  external daemon required) with unified KV-cache prefix-tree batching and
  cross-call prefix reuse. Runs ``jevos-v5-q4_k_m.gguf`` in ~19-35 ms on
  Apple Silicon Metal.
- :class:`OllamaScorer`: optional HTTP fallback using Ollama ``/api/generate``
  logprobs / sampling when a user explicitly selects an Ollama model tag.
- :class:`ReplayScorer`: deterministic scorer for unit tests.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import statistics
import threading
import time
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, Union
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_JEV_DECIDER_ID",
    "JEVOS_RELEASE_VERSION",
    "JEVOS_VARIANTS",
    "MAX_CHOICE_OPTIONS",
    "MAX_QUESTIONS",
    "MAX_SCORE_LEVELS",
    "MAX_STATE_BYTES",
    "MAX_TEXT",
    "MIN_SCORE_LEVELS",
    "ChoiceAnswer",
    "ChoiceQuestion",
    "DecisionRouter",
    "DecisionValidationError",
    "LlamaCppScorer",
    "NoulQuestion",
    "OllamaScorer",
    "ReplayScorer",
    "RouteDecision",
    "ScoreAnswer",
    "ScoreQuestion",
    "YesNoScorer",
    "added_tokens",
    "binary_prompt",
    "check_upstream_jev_release",
    "choose",
    "choice_instructions",
    "clear_llamacpp_scorer_cache",
    "decide",
    "discover_jev_gguf",
    "get_cached_llamacpp_scorer",
    "install_jevos_gguf",
    "llamacpp_available",
    "peek_cached_llamacpp_scorer",
    "plan_calls",
    "prompt_tree",
    "rate",
    "render_state",
    "score_instructions",
    "text_of",
    "validate_request",
]

# --- wire limits (wire.cpp) -------------------------------------------------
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


def _logprobs_p_yes(out: Mapping[str, Any]) -> float | None:
    """Extract P(yes) from Ollama top-level `logprobs` response if present."""
    entries = out.get("logprobs")
    if not isinstance(entries, list) or not entries:
        return None
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        top = entry.get("top_logprobs")
        candidates: list[Mapping[str, Any]] = []
        if isinstance(top, list) and top:
            candidates = [c for c in top if isinstance(c, Mapping)]
        elif "token" in entry and "logprob" in entry:
            candidates = [entry]
        p_y = 0.0
        p_n = 0.0
        for cand in candidates:
            tok = str(cand.get("token") or "")
            lp = cand.get("logprob")
            if not isinstance(lp, (int, float)) or not math.isfinite(float(lp)):
                continue
            prob = math.exp(float(lp))
            if _YES_RE.match(tok):
                p_y += prob
            elif _NO_RE.match(tok):
                p_n += prob
        if p_y + p_n > 0.0:
            return min(max(p_y / (p_y + p_n), 0.0), 1.0)
    return None


class OllamaScorer:
    """Local yes/no scorer over Ollama /api/generate.

    Attempts a single 1-token forward pass using Ollama's top-level
    ``logprobs: true`` / ``top_logprobs: 20`` (with ``think: false`` so
    reasoning models emit Yes/No on token 1). If the server or model does not
    return usable logprobs, cleanly falls back to sampling ``samples`` short
    completions and taking the yes fraction.
    """

    def __init__(
        self,
        model: str = "qwen2.5-coder:7b",
        host: str = "http://127.0.0.1:11434",
        *,
        samples: int = 3,
        use_logprobs: bool = True,
        timeout_s: float = 15.0,
        keep_alive: str = "5m",
    ) -> None:
        self.model = model
        self.host = host.rstrip("/")
        self.samples = max(1, int(samples))
        self.use_logprobs = bool(use_logprobs)
        self.timeout_s = float(timeout_s)
        self.keep_alive = keep_alive
        self.latency_ms: deque[float] = deque(maxlen=500)
        self.last_mode: str = "logprobs" if self.use_logprobs else "sampling"

    def _generate(
        self,
        prompt: str,
        *,
        num_predict: int,
        temperature: float,
        logprobs: bool,
    ) -> Mapping[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": {"num_predict": num_predict, "temperature": temperature},
        }
        if logprobs:
            body["logprobs"] = True
            body["top_logprobs"] = 20
        req = urllib.request.Request(
            self.host + "/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        self.latency_ms.append((time.perf_counter() - t0) * 1000.0)
        return out

    def p_yes(self, prompt: str) -> float:
        if self.use_logprobs:
            out = self._generate(prompt, num_predict=1, temperature=0.0, logprobs=True)
            lp_prob = _logprobs_p_yes(out)
            if lp_prob is not None:
                self.last_mode = "logprobs"
                return lp_prob
            # Logprobs unavailable or non-yes/no top tokens -> fall back cleanly
            text = str(out.get("response", ""))
            first_vote = 1.0 if _YES_RE.match(text) else (0.0 if _NO_RE.match(text) else 0.5)
            if self.samples <= 1:
                self.last_mode = "sampling"
                return first_vote
            yes = first_vote
            for _ in range(self.samples - 1):
                s_out = self._generate(prompt, num_predict=4, temperature=0.8, logprobs=False)
                s_text = str(s_out.get("response", ""))
                if _YES_RE.match(s_text):
                    yes += 1.0
                elif _NO_RE.match(s_text):
                    yes += 0.0
                else:
                    yes += 0.5
            self.last_mode = "sampling"
            return yes / self.samples

        yes = 0.0
        for _ in range(self.samples):
            out = self._generate(prompt, num_predict=4, temperature=0.8, logprobs=False)
            text = str(out.get("response", ""))
            if _YES_RE.match(text):
                yes += 1.0
            elif _NO_RE.match(text):
                yes += 0.0
            else:
                yes += 0.5  # ambiguous counts half
        self.last_mode = "sampling"
        return yes / self.samples


# --- in-process GGUF scorer (llama.cpp Metal / CPU, zero Ollama required) ---

BUILTIN_JEV_DECIDER_ID = "builtin:jevos"
JEVOS_RELEASE_VERSION = "jevos-v5"
JEVOS_CHECKSUMS_URL = (
    f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/SHA256SUMS.txt"
)
JEVOS_VARIANTS: dict[str, dict[str, Any]] = {
    "q4_k_m": {
        "filename": "jevos-v5-q4_k_m.gguf",
        "url": f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/jevos-v5-q4_k_m.gguf",
        "approx_mb": 619,
        "recommended": True,
        "description": "4-bit K-quant (fastest, ~619 MB RAM, MIT open weights)",
    },
    "q8_0": {
        "filename": "jevos-v5-q8_0.gguf",
        "url": f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/jevos-v5-q8_0.gguf",
        "approx_mb": 936,
        "recommended": False,
        "description": "8-bit quant (highest precision, ~936 MB RAM, MIT open weights)",
    },
}

_PREFIX_CACHE_MIN_TOKENS = 32
_SCORER_CACHE_LOCK = threading.Lock()
_SCORER_CACHE: dict[str, "LlamaCppScorer"] = {}
_SCORER_CACHE_MAX = 2


def llamacpp_available() -> bool:
    """Return True when ``llama_cpp`` (llama-cpp-python) is importable."""
    return importlib.util.find_spec("llama_cpp") is not None


def _default_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser()
    env_dir = os.environ.get("JAEGER_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".jaeger"


def discover_jev_gguf(state_dir: Path | str | None = None) -> Path | None:
    """Locate a local JEV GGUF model on disk (zero network, zero Ollama).

    Search order:
    1. ``JAEGER_DECIDE_GGUF`` env var (if set and readable)
    2. ``<state_dir>/models/jevos/`` (preferring ``jevos-v5-q4_k_m.gguf``,
       then ``jevos-v5-q8_0.gguf``, then newest ``jevos-*.gguf``)
    """
    env_path = os.environ.get("JAEGER_DECIDE_GGUF", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p

    models_dir = _default_state_dir(state_dir) / "models" / "jevos"
    if not models_dir.is_dir():
        return None
    preferred = (
        "jevos-v5-q4_k_m.gguf",
        "jevos-v5-q8_0.gguf",
        "jevos-v4-q4_k_m.gguf",
        "jevos-v4-q8_0.gguf",
    )
    for name in preferred:
        cand = models_dir / name
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand
    others = sorted(
        (p for p in models_dir.glob("*.gguf") if p.is_file() and p.stat().st_size > 1_000_000),
        key=lambda p: p.name,
        reverse=True,
    )
    return others[0] if others else None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_sha256sums(text: str, filename: str) -> str | None:
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == filename:
            return parts[0].lower()
    return None


def install_jevos_gguf(
    state_dir: Path | str | None = None,
    *,
    variant: str = "q4_k_m",
    timeout_s: float = 300.0,
) -> dict[str, Any]:
    """Download & SHA256-verify the MIT open-weights jevos GGUF into ``~/.jaeger/models/jevos/``."""
    spec = JEVOS_VARIANTS.get(variant)
    if spec is None:
        raise ValueError(f"Unknown jevos variant {variant!r}; expected one of {sorted(JEVOS_VARIANTS)}")

    filename = str(spec["filename"])
    dest_dir = _default_state_dir(state_dir) / "models" / "jevos"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    req_sums = urllib.request.Request(
        JEVOS_CHECKSUMS_URL,
        headers={"User-Agent": "JaegerAI/jaeger-models"},
    )
    with urllib.request.urlopen(req_sums, timeout=min(timeout_s, 30.0)) as resp:
        sums_text = resp.read().decode("utf-8", errors="replace")
    expected_sha = _parse_sha256sums(sums_text, filename)
    if not expected_sha:
        raise ValueError(f"Could not find checksum for {filename} in {JEVOS_CHECKSUMS_URL}")

    if dest.is_file() and _sha256_file(dest) == expected_sha:
        return {
            "ok": True,
            "already_installed": True,
            "path": str(dest),
            "filename": filename,
            "variant": variant,
            "version": JEVOS_RELEASE_VERSION,
            "sha256": expected_sha,
            "size_bytes": dest.stat().st_size,
        }

    part = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    total = 0
    try:
        req_bin = urllib.request.Request(
            str(spec["url"]),
            headers={"User-Agent": "JaegerAI/jaeger-models"},
        )
        with urllib.request.urlopen(req_bin, timeout=timeout_s) as resp, part.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                total += len(chunk)
        actual_sha = h.hexdigest()
        if actual_sha != expected_sha:
            part.unlink(missing_ok=True)
            raise ValueError(
                f"SHA256 mismatch for {filename}: expected {expected_sha}, got {actual_sha}"
            )
        part.replace(dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise

    clear_llamacpp_scorer_cache(dest)
    return {
        "ok": True,
        "already_installed": False,
        "path": str(dest),
        "filename": filename,
        "variant": variant,
        "version": JEVOS_RELEASE_VERSION,
        "sha256": actual_sha,
        "size_bytes": total,
    }


def check_upstream_jev_release(*, timeout_s: float = 10.0) -> dict[str, Any]:
    """Query GitHub releases for ``feder-cr/jev`` so Jaeger can audit upstream improvements."""
    url = "https://api.github.com/repos/feder-cr/jev/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "JaegerAI/jaeger-models",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    latest_tag = str(data.get("tag_name") or "").strip()
    return {
        "ok": True,
        "current_version": JEVOS_RELEASE_VERSION,
        "latest_version": latest_tag or JEVOS_RELEASE_VERSION,
        "update_available": bool(latest_tag and latest_tag != JEVOS_RELEASE_VERSION),
        "release_name": str(data.get("name") or latest_tag),
        "published_at": str(data.get("published_at") or ""),
        "release_url": str(data.get("html_url") or "https://github.com/feder-cr/jev/releases"),
        "assets": [
            {"name": str(a.get("name") or ""), "size": int(a.get("size") or 0)}
            for a in (data.get("assets") or [])
            if str(a.get("name") or "").endswith((".gguf", ".txt"))
        ],
    }


def _logsumexp(values: Sequence[float]) -> float:
    m = max(values)
    return m + math.log(sum(math.exp(v - m) for v in values))


def _common_prefix_len(seqs: Sequence[Sequence[int]]) -> int:
    if not seqs:
        return 0
    limit = min(len(s) for s in seqs)
    first = seqs[0]
    i = 0
    while i < limit and all(s[i] == first[i] for s in seqs[1:]):
        i += 1
    return i


class _TrieNode:
    __slots__ = ("tok", "pos", "seqs", "children", "leaves")

    def __init__(self, tok: int = -1, pos: int = -1) -> None:
        self.tok = tok
        self.pos = pos
        self.seqs: list[int] = []
        self.children: dict[int, "_TrieNode"] = {}
        self.leaves: list[int] = []


def _build_prefix_trie_nodes(
    tok_lists: Sequence[Sequence[int]],
    seq_ids: Sequence[int],
    start_pos: int = 0,
) -> list[_TrieNode]:
    """Build a causal DFS-ordered prefix trie for ``tok_lists`` starting at ``start_pos``."""
    root = _TrieNode()
    for local_i, toks in enumerate(tok_lists):
        sid = seq_ids[local_i]
        cur = root
        for pos in range(start_pos, len(toks)):
            tok = toks[pos]
            nxt = cur.children.get(tok)
            if nxt is None:
                nxt = _TrieNode(tok, pos)
                cur.children[tok] = nxt
            nxt.seqs.append(sid)
            cur = nxt
        cur.leaves.append(sid)

    nodes: list[_TrieNode] = []
    stack: list[_TrieNode] = list(reversed(list(root.children.values())))
    while stack:
        nd = stack.pop()
        nodes.append(nd)
        if nd.children:
            stack.extend(reversed(list(nd.children.values())))
    return nodes


class LlamaCppScorer:
    """In-process Metal/CPU GGUF decision scorer using unified KV-cache prefix trees.

    Runs directly inside Jaeger's Python process via ``llama_cpp`` with zero
    dependency on Ollama or any external daemon. Automatically detects
    ``jev.prompt_version == "binary"`` (``jevos-v5`` -> tokens ``"1"``/``"0"``)
    or falls back to multi-token yes/no log-sum-exp for any general GGUF model.
    """

    def __init__(
        self,
        model_path: str | Path,
        *,
        n_ctx: int = 4096,
        n_batch: int = 1024,
        n_ubatch: int = 512,
        n_seq_max: int = 16,
        n_gpu_layers: int = -1,
        n_threads: int | None = None,
        flash_attn: bool = True,
        enable_prefix_cache: bool = True,
    ) -> None:
        from llama_cpp import Llama, llama_cpp as lc  # type: ignore[import-not-found]

        self._lc = lc
        self.model_path = str(Path(model_path).expanduser().resolve())
        if not Path(self.model_path).is_file():
            raise FileNotFoundError(f"GGUF model not found: {self.model_path}")

        self.n_ctx = max(512, int(n_ctx))
        self.n_batch = max(256, min(int(n_batch), self.n_ctx))
        self.n_ubatch = max(128, min(int(n_ubatch), self.n_batch))
        self.n_seq_max = max(2, int(n_seq_max))
        self.n_gpu_layers = int(n_gpu_layers)
        self.n_threads = int(n_threads) if n_threads is not None else min(6, max(2, (os.cpu_count() or 4) // 2))
        self.enable_prefix_cache = bool(enable_prefix_cache)
        self._lock = threading.Lock()
        self.latency_ms: deque[float] = deque(maxlen=500)
        self.last_mode: str = "llamacpp_tree"
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self._cached_prefix: list[int] = []
        self._closed = False

        t0 = time.perf_counter()
        self._llm = Llama(
            model_path=self.model_path,
            n_ctx=256,
            n_gpu_layers=self.n_gpu_layers,
            n_threads=self.n_threads,
            n_threads_batch=self.n_threads,
            verbose=False,
        )
        self.load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self.metadata = dict(self._llm.metadata or {})
        self.model_name = str(
            self.metadata.get("general.name")
            or Path(self.model_path).stem
        )
        self.prompt_version = str(self.metadata.get("jev.prompt_version") or "yesno").strip().lower()

        if self.prompt_version == "binary":
            t1 = self._llm.tokenize(b"1", add_bos=False, special=False)
            t0_tok = self._llm.tokenize(b"0", add_bos=False, special=False)
            if not t1 or not t0_tok:
                raise RuntimeError(f"Could not resolve binary '1'/'0' tokens for {self.model_path}")
            self._yes_ids: tuple[int, ...] = (int(t1[0]),)
            self._no_ids: tuple[int, ...] = (int(t0_tok[0]),)
        else:
            yes_ids: list[int] = []
            no_ids: list[int] = []
            for s in ("yes", "Yes", " yes", " Yes", "1"):
                toks = self._llm.tokenize(s.encode("utf-8"), add_bos=False, special=False)
                if len(toks) == 1 and int(toks[0]) not in yes_ids:
                    yes_ids.append(int(toks[0]))
            for s in ("no", "No", " no", " No", "0"):
                toks = self._llm.tokenize(s.encode("utf-8"), add_bos=False, special=False)
                if len(toks) == 1 and int(toks[0]) not in no_ids:
                    no_ids.append(int(toks[0]))
            if not yes_ids or not no_ids:
                raise RuntimeError(f"Could not resolve yes/no tokens for {self.model_path}")
            self._yes_ids = tuple(yes_ids)
            self._no_ids = tuple(no_ids)

        cparams = lc.llama_context_default_params()
        cparams.n_ctx = self.n_ctx
        cparams.n_batch = self.n_batch
        cparams.n_ubatch = self.n_ubatch
        cparams.n_seq_max = self.n_seq_max
        cparams.kv_unified = True
        if hasattr(cparams, "flash_attn_type"):
            cparams.flash_attn_type = 1 if flash_attn else 0
        cparams.n_threads = self.n_threads
        cparams.n_threads_batch = self.n_threads
        self._ctx = lc.llama_init_from_model(self._llm.model, cparams)
        if not self._ctx:
            raise RuntimeError(f"llama_init_from_model failed for {self.model_path}")
        self._mem = lc.llama_get_memory(self._ctx)

    def _tokenize(self, prompt: str) -> list[int]:
        toks = [int(t) for t in self._llm.tokenize(prompt.encode("utf-8"), add_bos=True, special=True)]
        max_len = self.n_ctx - 4
        if len(toks) > max_len:
            # Preserve BOS + beginning of evidence AND the trailing question + "\nAnswer:"
            tail_keep = min(max_len // 2, 512)
            head_keep = max_len - tail_keep
            toks = toks[:head_keep] + toks[-tail_keep:]
        return toks

    def _prob_from_logits(self, logits_ptr: Any) -> float:
        if len(self._yes_ids) == 1 and len(self._no_ids) == 1:
            diff = float(logits_ptr[self._yes_ids[0]]) - float(logits_ptr[self._no_ids[0]])
        else:
            ly = _logsumexp([float(logits_ptr[i]) for i in self._yes_ids])
            ln = _logsumexp([float(logits_ptr[i]) for i in self._no_ids])
            diff = ly - ln
        if not math.isfinite(diff):
            return 0.5
        diff = max(-40.0, min(40.0, diff))
        return 1.0 / (1.0 + math.exp(-diff))

    def _decode_nodes(
        self,
        nodes: Sequence[_TrieNode],
        max_seq_per_tok: int,
    ) -> dict[int, float]:
        """Decode a causal list of trie nodes in one ``llama_decode`` call and return {seq_id: p_yes}."""
        lc = self._lc
        n_tok = len(nodes)
        if n_tok == 0:
            return {}
        batch = lc.llama_batch_init(n_tok, 0, max(1, max_seq_per_tok))
        leaf_bi: dict[int, int] = {}
        try:
            batch.n_tokens = n_tok
            for bi, nd in enumerate(nodes):
                batch.token[bi] = nd.tok
                batch.pos[bi] = nd.pos
                batch.n_seq_id[bi] = len(nd.seqs)
                for k, sid in enumerate(nd.seqs):
                    batch.seq_id[bi][k] = sid
                has_leaf = bool(nd.leaves)
                batch.logits[bi] = 1 if has_leaf else 0
                for sid in nd.leaves:
                    leaf_bi[sid] = bi
            rc = lc.llama_decode(self._ctx, batch)
            if rc != 0:
                raise RuntimeError(f"llama_decode failed with code {rc} (n_tokens={n_tok})")
            out: dict[int, float] = {}
            for sid, bi in leaf_bi.items():
                lp = lc.llama_get_logits_ith(self._ctx, bi)
                out[sid] = self._prob_from_logits(lp)
            return out
        finally:
            lc.llama_batch_free(batch)

    def _decode_linear_prefix(self, tokens: Sequence[int], seq_id: int = 0) -> None:
        """Decode a shared state prefix into ``seq_id`` in ``n_batch``-sized chunks."""
        lc = self._lc
        chunk_size = max(64, self.n_batch // 2)
        pos = 0
        total = len(tokens)
        while pos < total:
            end = min(total, pos + chunk_size)
            n_tok = end - pos
            batch = lc.llama_batch_init(n_tok, 0, 1)
            try:
                batch.n_tokens = n_tok
                for bi in range(n_tok):
                    batch.token[bi] = tokens[pos + bi]
                    batch.pos[bi] = pos + bi
                    batch.n_seq_id[bi] = 1
                    batch.seq_id[bi][0] = seq_id
                    batch.logits[bi] = 0
                rc = lc.llama_decode(self._ctx, batch)
                if rc != 0:
                    raise RuntimeError(f"llama_decode prefix chunk failed rc={rc}")
            finally:
                lc.llama_batch_free(batch)
            pos = end

    def score_batch(self, prompts: Sequence[str]) -> list[float]:
        """Score a batch of yes/no prompts in a unified KV-cache prefix tree."""
        if not prompts:
            return []
        with self._lock:
            if self._closed:
                raise RuntimeError("LlamaCppScorer has been closed")
            t0 = time.perf_counter()
            lc = self._lc
            tok_lists = [self._tokenize(p) for p in prompts]
            n_prompts = len(tok_lists)
            min_len = min(len(t) for t in tok_lists)
            common_all = min(_common_prefix_len(tok_lists), max(0, min_len - 1))

            # Check cross-call prefix reuse (keep seq_id=0's cached KV prefix when >= 32 tokens match)
            reused = 0
            if self.enable_prefix_cache and self._cached_prefix and common_all >= _PREFIX_CACHE_MIN_TOKENS:
                lim = min(len(self._cached_prefix), common_all)
                first = tok_lists[0]
                while reused < lim and self._cached_prefix[reused] == first[reused]:
                    reused += 1
                if reused < _PREFIX_CACHE_MIN_TOKENS:
                    reused = 0

            # Fast path: entire prefix tree fits in a single llama_decode call
            if n_prompts <= self.n_seq_max:
                seq_ids = list(range(n_prompts))
                nodes = _build_prefix_trie_nodes(tok_lists, seq_ids, start_pos=reused)
                if len(nodes) <= self.n_batch:
                    if reused > 0:
                        self.cache_hits += 1
                        lc.llama_memory_seq_rm(self._mem, 0, reused, -1)
                        for sid in range(1, self.n_seq_max):
                            lc.llama_memory_seq_rm(self._mem, sid, -1, -1)
                        for sid in range(1, n_prompts):
                            lc.llama_memory_seq_cp(self._mem, 0, sid, 0, reused)
                        self.last_mode = "llamacpp_cached"
                    else:
                        self.cache_misses += 1
                        lc.llama_memory_clear(self._mem, False)
                        self.last_mode = "llamacpp_tree"

                    by_sid = self._decode_nodes(nodes, max_seq_per_tok=n_prompts)
                    probs = [by_sid.get(sid, 0.5) for sid in seq_ids]
                    if self.enable_prefix_cache and common_all >= _PREFIX_CACHE_MIN_TOKENS:
                        self._cached_prefix = list(tok_lists[0][:common_all])
                    else:
                        self._cached_prefix = []
                    self.latency_ms.append((time.perf_counter() - t0) * 1000.0)
                    return probs

            # Chunked path: large state or many questions (> n_seq_max or > n_batch)
            self.cache_misses += 1
            self._cached_prefix = []
            lc.llama_memory_clear(self._mem, False)
            probs = [0.5] * n_prompts
            # Reserve seq_id=0 as the shared prefix anchor; use 1..n_seq_max-1 for question chunks
            max_q_per_call = max(1, self.n_seq_max - 1)
            if common_all > 0:
                self._decode_linear_prefix(tok_lists[0][:common_all], seq_id=0)
            calls = plan_calls(
                common_all,
                common_all,
                tok_lists,
                piece_budget=max(64, self.n_batch // 2),
                call_budget=self.n_batch,
                max_count=max_q_per_call,
            )
            for call in calls:
                if not call.questions:
                    continue
                sub_toks = [tok_lists[q_idx] for q_idx in call.questions]
                chunk_sids = list(range(1, len(sub_toks) + 1))
                for sid in chunk_sids:
                    lc.llama_memory_seq_rm(self._mem, sid, -1, -1)
                    if common_all > 0:
                        lc.llama_memory_seq_cp(self._mem, 0, sid, 0, common_all)
                nodes = _build_prefix_trie_nodes(sub_toks, chunk_sids, start_pos=common_all)
                if len(nodes) <= self.n_batch:
                    by_sid = self._decode_nodes(nodes, max_seq_per_tok=len(chunk_sids))
                    for sid, q_idx in zip(chunk_sids, call.questions):
                        probs[q_idx] = by_sid.get(sid, 0.5)
                else:
                    # Single ultra-long question fallback: decode sequentially in pieces
                    for sid, q_idx in zip(chunk_sids, call.questions):
                        lc.llama_memory_seq_rm(self._mem, sid, -1, -1)
                        if common_all > 0:
                            lc.llama_memory_seq_cp(self._mem, 0, sid, 0, common_all)
                        tail = tok_lists[q_idx][common_all:]
                        if len(tail) > 1:
                            # Decode all but last token in chunks
                            pos = common_all
                            end_pre = len(tok_lists[q_idx]) - 1
                            step = max(64, self.n_batch // 2)
                            while pos < end_pre:
                                nxt = min(end_pre, pos + step)
                                sub_nodes = [
                                    _TrieNode(tok_lists[q_idx][p], p)
                                    for p in range(pos, nxt)
                                ]
                                for nd in sub_nodes:
                                    nd.seqs = [sid]
                                self._decode_nodes(sub_nodes, max_seq_per_tok=1)
                                pos = nxt
                        last_pos = len(tok_lists[q_idx]) - 1
                        leaf = _TrieNode(tok_lists[q_idx][last_pos], last_pos)
                        leaf.seqs = [sid]
                        leaf.leaves = [sid]
                        by_sid = self._decode_nodes([leaf], max_seq_per_tok=1)
                        probs[q_idx] = by_sid.get(sid, 0.5)
                for sid in chunk_sids:
                    lc.llama_memory_seq_rm(self._mem, sid, -1, -1)

            if self.enable_prefix_cache and common_all >= _PREFIX_CACHE_MIN_TOKENS:
                self._cached_prefix = list(tok_lists[0][:common_all])
            self.last_mode = "llamacpp_chunked"
            self.latency_ms.append((time.perf_counter() - t0) * 1000.0)
            return probs

    def p_yes(self, prompt: str) -> float:
        return self.score_batch([prompt])[0]

    def stats(self) -> dict[str, Any]:
        samples = list(self.latency_ms)
        return {
            "engine": "llamacpp_in_process",
            "model_path": self.model_path,
            "model_name": self.model_name,
            "prompt_version": self.prompt_version,
            "n_gpu_layers": self.n_gpu_layers,
            "n_ctx": self.n_ctx,
            "load_ms": self.load_ms,
            "calls": len(samples),
            "median_ms": round(statistics.median(samples), 2) if samples else None,
            "last_ms": round(samples[-1], 2) if samples else None,
            "last_mode": self.last_mode,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
        }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if getattr(self, "_ctx", None):
                try:
                    self._lc.llama_free(self._ctx)
                except Exception:
                    logger.debug("Suppressed exception", exc_info=True)
                self._ctx = None
            if getattr(self, "_llm", None) is not None:
                try:
                    self._llm.close()
                except Exception:
                    logger.debug("Suppressed exception", exc_info=True)
                self._llm = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)


def get_cached_llamacpp_scorer(
    model_path: str | Path,
    *,
    n_ctx: int = 4096,
    n_gpu_layers: int = -1,
) -> LlamaCppScorer:
    """Return a warm process-wide ``LlamaCppScorer`` for ``model_path`` (max 2 cached)."""
    key = str(Path(model_path).expanduser().resolve())
    with _SCORER_CACHE_LOCK:
        existing = _SCORER_CACHE.get(key)
        if existing is not None and not existing._closed:
            return existing
        while len(_SCORER_CACHE) >= _SCORER_CACHE_MAX:
            oldest_key = next(iter(_SCORER_CACHE))
            old = _SCORER_CACHE.pop(oldest_key)
            old.close()
        scorer = LlamaCppScorer(key, n_ctx=n_ctx, n_gpu_layers=n_gpu_layers)
        _SCORER_CACHE[key] = scorer
        return scorer


def peek_cached_llamacpp_scorer(model_path: str | Path) -> LlamaCppScorer | None:
    """Return an already-loaded cached ``LlamaCppScorer`` without loading from disk."""
    key = str(Path(model_path).expanduser().resolve())
    with _SCORER_CACHE_LOCK:
        existing = _SCORER_CACHE.get(key)
        if existing is not None and not existing._closed:
            return existing
        return None


def clear_llamacpp_scorer_cache(model_path: str | Path | None = None) -> None:
    """Close and evict cached ``LlamaCppScorer`` instances (prevents ggml-metal exit SIGABRT)."""
    import gc

    with _SCORER_CACHE_LOCK:
        if model_path is None:
            for s in list(_SCORER_CACHE.values()):
                try:
                    s.close()
                except Exception:
                    logger.debug("Suppressed exception", exc_info=True)
            _SCORER_CACHE.clear()
            gc.collect()
            return
        key = str(Path(model_path).expanduser().resolve())
        old = _SCORER_CACHE.pop(key, None)
        if old is not None:
            try:
                old.close()
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
            gc.collect()


import atexit as _atexit  # noqa: E402

_atexit.register(clear_llamacpp_scorer_cache)


# --- decide -----------------------------------------------------------------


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
