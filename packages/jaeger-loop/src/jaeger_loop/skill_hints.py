"""Non-invasive per-turn request-aware skill hint attachment for AgentLoop.

Zero imports from ``jaeger_skills`` or ``jaeger_gateway`` — interacts strictly
through ``loop._tools`` to preserve package layering and KV prompt-cache stability.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .loop import AgentLoop
    from .turn import TurnContext

logger = logging.getLogger(__name__)

_MIN_REQUEST_CHARS = 12
_MAX_QUERY_CHARS = 500
_MAX_HINT_CHARS = 600


def attach_request_skill_hints(
    loop: AgentLoop,
    ctx: TurnContext,
    user_request: str,
    available_tool_names: set[str],
) -> bool:
    """Append a bounded ``<relevant_skills>`` hint to the trailing user message when warranted.

    Never mutates ``ctx.messages[0]`` (static system prompt), never emits noisy tool-call UI
    steps, and fails open on any error or empty/irrelevant match.
    """
    if "search_workspace_skills" not in available_tool_names or "load_workspace_skill" not in available_tool_names:
        return False

    query = (user_request or "").strip()
    if len(query) < _MIN_REQUEST_CHARS:
        return False

    if not ctx.messages:
        return False
    tail = ctx.messages[-1]
    if not isinstance(tail, dict) or tail.get("role") != "user":
        return False
    tail_content = tail.get("content")
    if not isinstance(tail_content, str) or "<relevant_skills>" in tail_content:
        return False

    try:
        res = loop._tools.execute(  # noqa: SLF001
            "search_workspace_skills",
            {"query": query[:_MAX_QUERY_CHARS], "limit": 3},
        )
    except Exception:  # noqa: BLE001
        logger.debug("Request-aware skill search failed; continuing without hint", exc_info=True)
        return False

    if res is None or not getattr(res, "ok", False):
        return False

    raw_output = str(getattr(res, "output", "") or "").strip()
    if not raw_output:
        return False

    try:
        payload = json.loads(raw_output)
    except (ValueError, TypeError):
        logger.debug("Non-JSON output from search_workspace_skills; skipping hint", exc_info=True)
        return False

    if not isinstance(payload, Mapping):
        return False
    hint = str(payload.get("hint") or "").strip()
    if not hint:
        return False

    if len(hint) > _MAX_HINT_CHARS:
        hint = hint[: _MAX_HINT_CHARS - 3].rstrip() + "..."
    tail["content"] = f"{tail_content}\n\n{hint}"
    # Only record IDs actually included in this bounded hint. A retrieved
    # candidate may have been trimmed. Never record source text or paths.
    candidates = payload.get("matches")
    if isinstance(candidates, list):
        names = {m.get("name") for m in candidates[:10]
                 if isinstance(m, Mapping) and isinstance(m.get("name"), str)}
        ids = re.findall(r"^- ([A-Za-z0-9_-]{1,100})(?= |$)", hint, re.MULTILINE)
        ctx.metadata["hinted_skills"] = list(dict.fromkeys(name for name in ids if name in names))[:3]
    promote = getattr(loop, "_promote_tools", None)
    active_set = getattr(loop, "_active_tool_names", None)
    if callable(promote) and (not isinstance(active_set, set) or len(active_set) < 16):
        promote(["load_workspace_skill"], max_total=16)
    return True


__all__ = ["attach_request_skill_hints"]
