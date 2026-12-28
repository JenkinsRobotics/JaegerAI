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
from .decide_core import (
    CHOICE_PHRASINGS,
    Call,
    ChoiceAnswer,
    ChoiceQuestion,
    DEFAULT_NOUL,
    DecisionValidationError,
    MAX_CHOICE_OPTIONS,
    MAX_QUESTIONS,
    MAX_SCORE_LEVELS,
    MAX_STATE_BYTES,
    MAX_TEXT,
    MIN_SCORE_LEVELS,
    NO_PARENT,
    NoulQuestion,
    PromptTree,
    Question,
    ReplayScorer,
    SCORE_PHRASINGS,
    ScoreAnswer,
    ScoreQuestion,
    TreeNode,
    YesNoScorer,
    _NO_RE,
    _WS,
    _YES_RE,
    _check_text,
    _pava,
    _strip,
    added_tokens,
    binary_prompt,
    choice_instructions,
    choose,
    plan_calls,
    prompt_tree,
    rate,
    render_state,
    score_instructions,
    text_of,
    validate_request,
)
from .decide_gguf import (
    BUILTIN_JEV_DECIDER_ID,
    JEVOS_CHECKSUMS_URL,
    JEVOS_RELEASE_VERSION,
    JEVOS_VARIANTS,
    _PREFIX_CACHE_MIN_TOKENS,
    _SCORER_CACHE,
    _SCORER_CACHE_LOCK,
    _SCORER_CACHE_MAX,
    _default_state_dir,
    _parse_sha256sums,
    _sha256_file,
    check_upstream_jev_release,
    discover_jev_gguf,
    install_jevos_gguf,
    llamacpp_available,
)
from .decide_router import (
    DecisionRouter,
    RouteDecision,
    _infer_prompt_profile,
    decide,
)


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


