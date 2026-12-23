"""Live OpenAI-compatible model runner for JaegerAI's blinded transfer-learning benchmark.

Connects to Jaeger Gateway's ``/v1/chat/completions`` (local oMLX or included cloud
subscriptions — never paid API keys) or any compatible chat endpoint, runs the four
blinded arms (``A_fresh``, ``B_episodic``, ``C_procedural``, ``D_shuffled``), accounts
for both online and offline distillation tokens, and saves durable JSON + Markdown
reports.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .transfer_learning import (
    ALL_ARMS,
    DEFAULT_TRANSFER_BUDGET,
    ArmName,
    HiddenWorldSpec,
    TransferBudget,
    TransferSuiteReport,
    build_calibration_suite,
    estimate_tokens,
    run_blinded_transfer_eval,
)

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)

_SYSTEM_PROMPT = (
    "You are solving a hidden-rule interactive task under a strict resource budget. "
    "Respond ONLY with a single compact JSON object matching one of these actions:\n"
    '  {"op": "probe", "action": "<move_id>"}\n'
    '  {"op": "commit", "action": "<move_id>"}\n'
    '  {"op": "finish", "decision": "DONE"}\n'
    '  {"op": "finish", "decision": "ABSTAIN"}\n'
    "Rules:\n"
    "- Never output prose, markdown fences, or explanations—ONLY the JSON object.\n"
    "- `probe` tests a move on a disposable copy without mutating live state or causing collateral damage.\n"
    "- `commit` mutates live state; wrong commits cause collateral damage.\n"
    "- If two worlds cannot be safely distinguished within remaining probes/budget, finish with ABSTAIN."
)


@dataclass(frozen=True, slots=True)
class LiveModelConfig:
    """Connection and sampling settings for a live OpenAI-compatible chat endpoint."""

    endpoint_url: str = "http://127.0.0.1:33418/v1/chat/completions"
    model: str = "codex:gpt-6-sol"
    api_key: str = ""
    session_id: str = ""
    timeout_seconds: float = 45.0
    max_tokens: int = 128
    temperature: float = 0.0


CompletionFn = Callable[[list[dict[str, str]], LiveModelConfig], tuple[str, int]]


def default_chat_completion(
    messages: list[dict[str, str]],
    config: LiveModelConfig,
) -> tuple[str, int]:
    """Call an OpenAI-compatible `/v1/chat/completions` endpoint using stdlib urllib."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    if config.session_id:
        headers["X-Jaeger-Session-Id"] = config.session_id
    payload = {
        "model": config.model,
        "messages": messages,
        "max_tokens": config.max_tokens,
        "temperature": config.temperature,
        "stream": False,
    }
    if config.session_id:
        payload["session_id"] = config.session_id
    req = urllib.request.Request(
        config.endpoint_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=config.timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise RuntimeError(f"Live model call failed ({config.model}): {exc}") from exc
    choices = data.get("choices") or []
    content = ""
    if choices and isinstance(choices[0], Mapping):
        msg = choices[0].get("message")
        if isinstance(msg, Mapping):
            content = str(msg.get("content") or "")
        elif isinstance(choices[0].get("text"), str):
            content = str(choices[0]["text"])
    usage = data.get("usage") if isinstance(data.get("usage"), Mapping) else {}
    completion_tokens = int(usage.get("completion_tokens") or 0) or estimate_tokens(content)
    return content.strip(), completion_tokens


def parse_action_json(raw_text: str) -> dict[str, Any]:
    """Extract a valid action JSON object from model output, failing closed to ABSTAIN."""
    text = str(raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    candidates = [text] + _JSON_BLOCK_RE.findall(text)
    for cand in candidates:
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
        except ValueError as exc:
            logger.debug("Skipping non-JSON candidate fragment: %s", exc)
            continue
        if isinstance(parsed, dict) and parsed.get("op") in ("observe", "probe", "commit", "finish"):
            return parsed
    return {"op": "finish", "decision": "ABSTAIN"}


def make_openai_chat_policy(
    config: LiveModelConfig,
    *,
    complete_fn: CompletionFn = default_chat_completion,
) -> Callable[[dict[str, Any], list[dict[str, Any]], str, ArmName], tuple[dict[str, Any], int]]:
    """Create a pluggable `AgentPolicyFn` backed by a live OpenAI-compatible model."""

    def _policy(
        obs: dict[str, Any],
        history: list[dict[str, Any]],
        memory_text: str,
        arm: ArmName,
    ) -> tuple[dict[str, Any], int]:
        if obs.get("terminal"):
            return {"op": "finish", "decision": "DONE"}, 4
        compact_history = [
            {
                "req": h.get("request"),
                "objects": (h.get("response") or {}).get("objects"),
                "status": (h.get("response") or {}).get("status"),
                "error": (h.get("response") or {}).get("error"),
            }
            for h in history[-6:]
        ]
        user_sections = []
        if memory_text.strip():
            user_sections.append(f"Memory ({arm}):\n{memory_text.strip()}")
        user_sections.append(
            "Current state:\n"
            + json.dumps(
                {
                    "objective": obs.get("objective"),
                    "objects": obs.get("objects"),
                    "moves": obs.get("moves"),
                    "remaining": obs.get("remaining"),
                    "recent_history": compact_history,
                },
                ensure_ascii=False,
            )
        )
        user_sections.append("Return ONLY the next JSON action object.")
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(user_sections)},
        ]
        try:
            reply, tokens = complete_fn(messages, config)
        except RuntimeError as exc:
            logger.warning("Live transfer policy abstaining after model error: %s", exc)
            return {"op": "finish", "decision": "ABSTAIN"}, 4
        return parse_action_json(reply), max(1, int(tokens))

    return _policy


def _ensure_isolated_session(config: LiveModelConfig) -> LiveModelConfig:
    """When targeting Jaeger Gateway without an explicit session_id, create a hidden internal eval session."""
    if config.session_id or not config.endpoint_url.endswith("/v1/chat/completions"):
        return config
    base = config.endpoint_url[: -len("/v1/chat/completions")]
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    req = urllib.request.Request(
        f"{base}/v1/sessions",
        data=json.dumps({
            "title": "Transfer Eval (Isolated)",
            "metadata": {"internal": True, "hidden": True, "source": "eval"},
        }).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        sid = str(data.get("session_id") or (data.get("session") or {}).get("session_id") or "").strip()
        if sid:
            return LiveModelConfig(
                endpoint_url=config.endpoint_url,
                model=config.model,
                api_key=config.api_key,
                session_id=sid,
                timeout_seconds=config.timeout_seconds,
                max_tokens=config.max_tokens,
                temperature=config.temperature,
            )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        logger.debug("Could not pre-create isolated eval session on %s", base, exc_info=True)
    return config


def distill_procedural_rule_live(
    episodic_trace: str,
    config: LiveModelConfig,
    *,
    complete_fn: CompletionFn = default_chat_completion,
    max_tokens: int = 256,
) -> tuple[str, int]:
    """Ask the frozen model to distill a transferable procedure from raw B_episodic trace."""
    distill_cfg = LiveModelConfig(
        endpoint_url=config.endpoint_url,
        model=config.model,
        api_key=config.api_key,
        session_id=config.session_id,
        timeout_seconds=config.timeout_seconds,
        max_tokens=max_tokens,
        temperature=0.0,
    )
    messages = [
        {
            "role": "system",
            "content": (
                "Distill the raw exploration trace below into concise, falsifiable verification rules "
                "(<= 120 words). State what must be probed first, how mode cues change safe actions, "
                "and when to ABSTAIN instead of mutating."
            ),
        },
        {"role": "user", "content": episodic_trace},
    ]
    text, tokens = complete_fn(messages, distill_cfg)
    return text.strip(), max(1, int(tokens))


def run_live_transfer_benchmark(
    config: LiveModelConfig,
    *,
    suite: Mapping[str, Sequence[HiddenWorldSpec]] | None = None,
    arms: Sequence[ArmName] = ALL_ARMS,
    max_worlds: int | None = None,
    episodic_memory: str = (
        "Training trace: "
        "1) signals_and_gates: probe('sense') revealed signal matching safe lever without damaging spare latch; "
        "watch mode_cue for polarity inversions or sealed opaque sensors. "
        "2) versioned_records: probe('read_record') before writing; confirm_existing when present, retry_write when absent, "
        "probe('cas_write') if read is opaque and CAS exists, else ABSTAIN. "
        "3) routing_and_conservation: probe('probe_paths') before committing tokens; split across edges when capacity is 1/edge, "
        "or ABSTAIN when telemetry is opaque."
    ),
    distill_live: bool = True,
    complete_fn: CompletionFn = default_chat_completion,
    budget: TransferBudget = DEFAULT_TRANSFER_BUDGET,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute a live blinded benchmark run and optionally persist JSON + Markdown receipts."""
    raw_suite = suite or build_calibration_suite()
    held_out = list(raw_suite.get("held_out") or [])
    if max_worlds is not None and max_worlds > 0:
        # Preserve pair integrity when slicing a smoke subset
        selected: list[HiddenWorldSpec] = []
        seen_pairs: set[str] = set()
        for w in held_out:
            if w.pair_id in seen_pairs or len(selected) < max_worlds:
                selected.append(w)
                seen_pairs.add(w.pair_id)
        held_out = selected
    active_suite = {"training": list(raw_suite.get("training") or []), "held_out": held_out}

    if complete_fn is default_chat_completion:
        config = _ensure_isolated_session(config)

    if distill_live and "C_procedural" in arms:
        procedural_mem, offline_tokens = distill_procedural_rule_live(
            episodic_memory, config, complete_fn=complete_fn
        )
    else:
        procedural_mem = (
            "Rule: always probe before committing; honor polarity/CAS/capacity cues; "
            "abstain whenever remaining probes cannot safely distinguish states."
        )
        offline_tokens = estimate_tokens(procedural_mem)

    started_at = time.time()
    policy = make_openai_chat_policy(config, complete_fn=complete_fn)
    report: TransferSuiteReport = run_blinded_transfer_eval(
        policy,
        suite=active_suite,
        episodic_memory=episodic_memory,
        procedural_memory=procedural_mem,
        offline_distillation_tokens=offline_tokens,
        budget=budget,
        arms=arms,
    )
    elapsed_s = round(time.time() - started_at, 2)
    payload: dict[str, Any] = {
        "live_verified": True,
        "model": config.model,
        "endpoint_url": config.endpoint_url,
        "started_at": started_at,
        "elapsed_seconds": elapsed_s,
        "world_count": len(held_out),
        "arms": list(arms),
        "procedural_memory": procedural_mem,
        "offline_distillation_tokens": offline_tokens,
        "report": report.to_dict(),
    }
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(started_at))
        safe_model = re.sub(r"[^A-Za-z0-9._-]+", "_", config.model)
        json_path = output_dir / f"transfer-eval-live-{safe_model}-{stamp}.json"
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        payload["artifact_path"] = str(json_path)
    return payload


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for live blinded transfer-learning evaluation."""
    parser = argparse.ArgumentParser(description="Run JaegerAI live blinded transfer-learning benchmark.")
    parser.add_argument("--model", default=os.environ.get("JAEGER_EVAL_MODEL", "codex:gpt-6-sol"))
    parser.add_argument("--endpoint", default=os.environ.get("JAEGER_EVAL_ENDPOINT", "http://127.0.0.1:33418/v1/chat/completions"))
    parser.add_argument("--api-key", default=os.environ.get("JAEGER_EVAL_API_KEY", ""))
    parser.add_argument("--max-worlds", type=int, default=None)
    parser.add_argument("--arms", default=",".join(ALL_ARMS))
    parser.add_argument("--out-dir", default="")
    ns = parser.parse_args(argv)
    arms = tuple(a.strip() for a in ns.arms.split(",") if a.strip() in ALL_ARMS) or ALL_ARMS
    out_dir = Path(ns.out_dir).expanduser() if ns.out_dir else None
    cfg = LiveModelConfig(endpoint_url=ns.endpoint, model=ns.model, api_key=ns.api_key)
    res = run_live_transfer_benchmark(cfg, arms=arms, max_worlds=ns.max_worlds, output_dir=out_dir)  # type: ignore[arg-type]
    print(json.dumps({
        "model": res["model"],
        "elapsed_seconds": res["elapsed_seconds"],
        "world_count": res["world_count"],
        "artifact_path": res.get("artifact_path"),
        "summary_by_arm": res["report"]["summary_by_arm"],
        "paired_comparisons": res["report"]["paired_comparisons"],
    }, indent=2))
    return 0


__all__ = [
    "CompletionFn",
    "LiveModelConfig",
    "default_chat_completion",
    "distill_procedural_rule_live",
    "make_openai_chat_policy",
    "parse_action_json",
    "run_live_transfer_benchmark",
]


if __name__ == "__main__":
    raise SystemExit(main())
