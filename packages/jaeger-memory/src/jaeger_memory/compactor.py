"""Lossy context compaction for long autonomous runs (standalone jaeger-memory module).

At ~80% of the serving context window:
  1. System-role messages and work-ledger blocks stay pinned.
  2. Older completed turns' raw tool JSON is flushed into a compact progress digest
     (or offloaded to disk via :class:`ToolOutputOffloader`).
  3. The most recent turns stay verbatim, with AG2 dangling tool-call closure.

Zero upward imports on ``jaeger_ai``: host applications can optionally register
``ledger_provider``, ``state_root_provider``, and ``ctx_window_provider`` via
:func:`configure_compactor`.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable

from .context_guard import STRUCTURED_COMPACTION_INSTRUCTIONS
from .history import close_dangling_tool_calls
from .store import ToolOutputOffloader

logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}")

DEFAULT_THRESHOLD = 0.80
DEFAULT_KEEP_TURNS = 2
_CHARS_PER_TOKEN = 3.0
DIGEST_TAG = "[Progress digest]"
DEFAULT_LEDGER_TAG = "[Work ledger]"

_ledger_provider: Callable[[], str] | None = None
_state_root_provider: Callable[[], Path] | None = None
_ctx_window_provider: Callable[[], int] | None = None
_ledger_tag: str = DEFAULT_LEDGER_TAG


def configure_compactor(
    *,
    ledger_provider: Callable[[], str] | None = None,
    state_root_provider: Callable[[], Path] | None = None,
    ctx_window_provider: Callable[[], int] | None = None,
    ledger_tag: str | None = None,
) -> None:
    """Register host callbacks for work-ledger text, state root, and ctx window."""
    global _ledger_provider, _state_root_provider, _ctx_window_provider, _ledger_tag
    if ledger_provider is not None:
        _ledger_provider = ledger_provider
    if state_root_provider is not None:
        _state_root_provider = state_root_provider
    if ctx_window_provider is not None:
        _ctx_window_provider = ctx_window_provider
    if ledger_tag:
        _ledger_tag = ledger_tag


def _default_state_root() -> Path:
    if _state_root_provider is not None:
        return Path(_state_root_provider())
    env_root = os.environ.get("JAEGER_STATE_DIR", "").strip()
    return Path(env_root).expanduser() if env_root else (Path.home() / ".jaeger")


def _default_ledger_text() -> str:
    if _ledger_provider is not None:
        try:
            return str(_ledger_provider() or "")
        except Exception as exc:  # noqa: BLE001
            logger.debug("_default_ledger_text: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
            return ""
    return ""


def _flag_threshold() -> float:
    raw = os.environ.get("JAEGER_COMPACT_AT", "").strip()
    if not raw:
        return DEFAULT_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_THRESHOLD
    return min(0.99, max(0.1, value))


def estimate_compactor_tokens(
    messages: list[dict[str, Any]],
    *,
    system_prompt: str = "",
) -> int:
    """Conservative char heuristic (~3 chars/token) matching ContextGuard."""
    total = len(system_prompt or "")
    for message in messages or []:
        total += len(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            total += len(str(call.get("name") or ""))
            args = call.get("arguments")
            if isinstance(args, str):
                total += len(args)
            elif args is not None:
                try:
                    total += len(json.dumps(args, default=str))
                except TypeError:
                    total += len(str(args))
    return int(total / _CHARS_PER_TOKEN)


def _ctx_window_for(agent: Any) -> int:
    guard = getattr(agent, "context_guard", None) if agent is not None else None
    budget = getattr(guard, "budget", None) if guard is not None else None
    window = int(getattr(budget, "ctx_window", 0) or 0)
    if window > 0:
        return window
    if _ctx_window_provider is not None:
        try:
            window = int(_ctx_window_provider() or 0)
            if window > 0:
                return window
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return 0


def _used_tokens_for(agent: Any, messages: list[dict[str, Any]]) -> int:
    guard = getattr(agent, "context_guard", None) if agent is not None else None
    if guard is not None and hasattr(guard, "estimate_messages_tokens"):
        try:
            return int(
                guard.estimate_messages_tokens(
                    messages,
                    system_prompt=getattr(agent, "system_prompt", "") or "",
                    tools=getattr(agent, "tools", None) or [],
                )
            )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return estimate_compactor_tokens(
        messages,
        system_prompt=getattr(agent, "system_prompt", "") or "",
    )


def should_compact(
    messages: list[dict[str, Any]],
    *,
    ctx_window: int,
    used_tokens: int | None = None,
    threshold: float | None = None,
    system_prompt: str = "",
) -> bool:
    if ctx_window <= 0 or not messages:
        return False
    used = (
        used_tokens
        if used_tokens is not None
        else estimate_compactor_tokens(messages, system_prompt=system_prompt)
    )
    return used >= int(
        ctx_window * (threshold if threshold is not None else _flag_threshold())
    )


def _is_ledger(message: dict[str, Any]) -> bool:
    role = str(message.get("role") or "")
    if role not in ("user", "system") or message.get("tool_calls"):
        return False
    text = str(message.get("content") or "")
    return _ledger_tag in text or "[WORK LEDGER" in text.upper()


def _is_digest(message: dict[str, Any]) -> bool:
    role = str(message.get("role") or "")
    if role != "user" or message.get("tool_calls"):
        return False
    return DIGEST_TAG in str(message.get("content") or "")


def _turn_groups(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "")
        if role == "user" and current:
            groups.append(current)
            current = [message]
        else:
            current.append(message)
    if current:
        groups.append(current)
    return groups


def _tool_stats(groups: list[list[dict[str, Any]]]) -> tuple[int, list[str], int]:
    names: list[str] = []
    errors = 0
    for group in groups:
        for message in group:
            if str(message.get("role") or "") != "tool":
                for call in message.get("tool_calls") or []:
                    if isinstance(call, dict) and call.get("name"):
                        names.append(str(call["name"]))
                continue
            name = str(message.get("name") or "tool")
            names.append(name)
            content = str(message.get("content") or "")
            lowered = content[:400].lower()
            if '"ok": false' in lowered or '"error"' in lowered or "traceback" in lowered:
                errors += 1
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return len(names), unique, errors


def _serialize_groups_for_summary(
    old_groups: list[list[dict[str, Any]]],
    *,
    prior_digest: str = "",
    ledger_text: str = "",
) -> str:
    parts: list[str] = []
    if prior_digest:
        parts.append(f"[PRIOR STATE SUMMARY — UPDATE IN PLACE]:\n{prior_digest[:3_000]}")
    if ledger_text.strip():
        parts.append(f"[WORK LEDGER]:\n{ledger_text.strip()[:1_500]}")
    for group in old_groups:
        for message in group:
            role = str(message.get("role") or "?").upper()
            text = str(message.get("content") or "")
            calls = message.get("tool_calls") or []
            if calls:
                call_bits = [
                    f"{c.get('name')}({str(c.get('arguments') or '')[:160]})"
                    for c in calls
                    if isinstance(c, dict) and c.get("name")
                ]
                if call_bits:
                    text = (text + " " + " ".join(f"[called {b}]" for b in call_bits)).strip()
            compact_line = " ".join(text.split())[:700]
            if compact_line:
                parts.append(f"{role}: {compact_line}")
    return "\n".join(parts)[:16_000]


def _extract_mentioned_paths(old_groups: list[list[dict[str, Any]]]) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for group in old_groups:
        for message in group:
            blob = str(message.get("content") or "")
            for call in message.get("tool_calls") or []:
                if isinstance(call, dict):
                    blob += " " + str(call.get("arguments") or "")
            for m in _PATH_RE.findall(blob):
                if m not in seen:
                    seen.add(m)
                    paths.append(m)
                    if len(paths) >= 12:
                        return paths
    return paths


def _progress_digest(
    old_groups: list[list[dict[str, Any]]],
    ledger_text: str,
    *,
    prior_digest: str = "",
    summarizer: Callable[[str], str] | None = None,
) -> str:
    if summarizer is not None and old_groups:
        serialized = _serialize_groups_for_summary(
            old_groups, prior_digest=prior_digest, ledger_text=ledger_text
        )
        try:
            llm_out = str(summarizer(STRUCTURED_COMPACTION_INSTRUCTIONS + serialized) or "").strip()
        except Exception:  # noqa: BLE001
            logger.debug("Compactor summarizer callback failed; using deterministic digest", exc_info=True)
            llm_out = ""
        if llm_out:
            return llm_out if llm_out.startswith(DIGEST_TAG) else f"{DIGEST_TAG}\n{llm_out[:4_800]}"

    n_calls, tools, errors = _tool_stats(old_groups)
    tool_list = ", ".join(tools[:12]) if tools else "none"
    para1 = (
        f"Earlier steps ran {n_calls} tool call(s) across "
        f"{len(old_groups)} turn(s). Tools used: {tool_list}."
    )
    if errors:
        para1 += f" {errors} of those calls returned an error."
    touched = _extract_mentioned_paths(old_groups)
    if touched:
        para1 += "\nReferenced files: " + ", ".join(touched[:10])
    para2 = (ledger_text or "").strip()
    if not para2:
        excerpts: list[str] = []
        for group in old_groups[-6:]:
            for message in group:
                if str(message.get("role") or "") == "user":
                    snippet = " ".join(str(message.get("content") or "").split())[:200]
                    if snippet:
                        excerpts.append(f"- {snippet}")
                    break
        if excerpts:
            para2 = (
                "Earlier user turns summarized:\n"
                + "\n".join(excerpts)
                + "\nContinue from the last two verbatim turns and do not re-do finished work."
            )
        else:
            para2 = (
                "No work ledger was present at compaction time; continue from "
                "the last two verbatim turns and do not re-do finished work."
            )
    if para2.startswith(_ledger_tag) or para2.upper().startswith("[WORK LEDGER"):
        para2 = "Current work ledger:\n" + para2
    if prior_digest:
        prev_body = prior_digest.removeprefix(DIGEST_TAG).strip()
        if prev_body:
            para2 = f"Prior digest:\n{prev_body[:1_600]}\n\n{para2}"
    return f"{DIGEST_TAG}\n{para1}\n\n{para2}"


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    ctx_window: int,
    used_tokens: int | None = None,
    threshold: float | None = None,
    keep_turns: int = DEFAULT_KEEP_TURNS,
    ledger_text: str = "",
    system_prompt: str = "",
    state_root: Path | None = None,
    summarizer: Callable[[str], str] | None = None,
    prune_only_if_sufficient: bool = False,
) -> list[dict[str, Any]]:
    """Return a compacted copy of ``messages``. Never mutates the input list.

    Two-stage compaction:
      1. Proactively prune/offload bulky tool outputs in older turns first (zero LLM cost).
      2. Fold older turns into an iterative structured summary (skipped if ``prune_only_if_sufficient=True``
         and Stage 1 already brought token usage under threshold).
    """
    if not should_compact(
        messages,
        ctx_window=ctx_window,
        used_tokens=used_tokens,
        threshold=threshold,
        system_prompt=system_prompt,
    ):
        return list(messages)

    keep = max(0, int(keep_turns))
    pruned_first = _truncate_old_tool_json(
        list(messages),
        keep_last=keep,
        state_root=state_root,
    )
    if (
        prune_only_if_sufficient
        and pruned_first != messages
        and not should_compact(
            pruned_first,
            ctx_window=ctx_window,
            used_tokens=None,
            threshold=threshold,
            system_prompt=system_prompt,
        )
    ):
        return pruned_first

    pinned: list[dict[str, Any]] = []
    prior_digests: list[str] = []
    rest: list[dict[str, Any]] = []
    for message in pruned_first:
        role = str(message.get("role") or "")
        if _is_digest(message):
            prior_digests.append(str(message.get("content") or ""))
            continue
        if role == "system" or _is_ledger(message):
            pinned.append(message)
        else:
            rest.append(message)

    groups = _turn_groups(rest)
    if len(groups) <= keep:
        compacted = pinned + [item for group in groups for item in group]
        return _truncate_old_tool_json(
            compacted,
            keep_last=keep,
            state_root=state_root,
        )

    if keep == 0:
        old_groups, recent = groups, []
    else:
        old_groups, recent = groups[:-keep], groups[-keep:]
    digest = _progress_digest(
        old_groups,
        ledger_text or _default_ledger_text(),
        prior_digest=prior_digests[-1] if prior_digests else "",
        summarizer=summarizer,
    )
    rebuilt: list[dict[str, Any]] = list(pinned)
    rebuilt.append({"role": "user", "content": digest})
    rebuilt.append({
        "role": "assistant",
        "content": "Acknowledged the progress digest. Continuing from there.",
    })
    for group in recent:
        rebuilt.extend(group)
    return close_dangling_tool_calls(rebuilt)


def _truncate_old_tool_json(
    messages: list[dict[str, Any]],
    *,
    keep_last: int,
    max_chars: int = 400,
    state_root: Path | None = None,
) -> list[dict[str, Any]]:
    groups = _turn_groups(messages)
    if len(groups) <= keep_last:
        return messages
    cutoff = len(groups) - keep_last
    out: list[dict[str, Any]] = []
    for index, group in enumerate(groups):
        if index >= cutoff:
            out.extend(group)
            continue
        for message in group:
            if str(message.get("role") or "") != "tool":
                out.append(message)
                continue
            content = str(message.get("content") or "")
            if len(content) <= max_chars:
                out.append(message)
                continue
            stub = dict(message)
            name = str(message.get("name") or "tool")
            offloaded_text = None
            if os.environ.get("JAEGER_OFFLOAD_COMPACTION", "1").strip() != "0":
                root = Path(state_root) if state_root is not None else _default_state_root()
                offloader = ToolOutputOffloader(
                    root,
                    max_inline_chars=max_chars,
                    preview_chars=max_chars,
                )
                offloaded_text, _ = offloader.maybe_offload(name, content)
            stub["content"] = (
                offloaded_text
                if offloaded_text is not None
                else f"[compacted {name} result, {len(content)} chars] " + content[:max_chars]
            )
            out.append(stub)
    return close_dangling_tool_calls(out)


def compact_agent(
    agent: Any,
    *,
    threshold: float | None = None,
    ledger_text: str | None = None,
    state_root: Path | None = None,
) -> bool:
    """Compact ``agent.messages`` in place when the window is ~80% full."""
    if agent is None:
        return False
    messages = getattr(agent, "messages", None)
    if not isinstance(messages, list) or not messages:
        return False
    try:
        window = _ctx_window_for(agent)
        if window <= 0:
            return False
        used = _used_tokens_for(agent, messages)
        compacted = compact_messages(
            messages,
            ctx_window=window,
            used_tokens=used,
            threshold=threshold,
            ledger_text=ledger_text if ledger_text is not None else _default_ledger_text(),
            system_prompt=getattr(agent, "system_prompt", "") or "",
            state_root=state_root,
        )
        if compacted is messages or compacted == messages:
            return False
        messages[:] = compacted
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("compact_agent: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
        return False


# Preserve module-level alias for callers importing estimate_tokens from compactor
estimate_tokens = estimate_compactor_tokens

__all__ = [
    "DEFAULT_KEEP_TURNS",
    "DEFAULT_THRESHOLD",
    "DIGEST_TAG",
    "_truncate_old_tool_json",
    "compact_agent",
    "compact_messages",
    "configure_compactor",
    "estimate_compactor_tokens",
    "estimate_tokens",
    "should_compact",
]
