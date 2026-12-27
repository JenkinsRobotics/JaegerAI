"""Format assignment inbox items for the parent conversation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _settlement_lines(inbox_items: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for it in inbox_items:
        p = it.get("payload") if isinstance(it.get("payload"), Mapping) else {}
        who = str(p.get("assignee") or "worker")
        title = str(p.get("title") or "")[:90]
        kind = str(it.get("kind") or "child_settled")
        if kind == "child_question":
            lines.append(f"- **@{who} needs an answer** on *{title}*: {str(p.get('question') or '')[:300]}")
        else:
            ev = p.get("evidence") if isinstance(p.get("evidence"), Mapping) else {}
            ok_t = int(ev.get("ok_tool_calls") or 0)
            st = str(p.get("status") or "completed")
            res_txt = str(p.get("result") or p.get("outcome_detail") or "")[:360]
            lines.append(f"- **@{who} ({st}, {ok_t} verified tool calls)** on *{title}*: {res_txt}")
    return lines
