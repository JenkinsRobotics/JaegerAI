"""Keep a targetless first request conversational, even if a model proposes tools."""

from __future__ import annotations

import re

from jaeger_loop.request_scope import is_scope_clause

# Only classify complete clauses. A filename, quoted request, symptom or other
# substantive clause leaves the decision with the normal model and tool loop.
_UNBOUND = re.compile(
    r"(?:please )?(?:(?:can|could|would|will) you (?:please )?)?"
    r"(?:(?:fix|repair|resolve|change|edit|update|rewrite|finish|do) "
    r"(?:it|(?:this|that)(?: (?:issue|problem|bug))?|the (?:issue|problem|bug))"
    r"|make (?:it|this|that) work|go(?: ahead)?|continue|proceed)(?: please)?"
)


def missing_target(prompt: str) -> bool:
    """A scope limits *where* to act. It cannot supply the missing objective."""
    if len(prompt) > 1024:
        return False
    clauses = [
        " ".join(part.lower().split())
        for part in re.split(r"[.!?;]+(?:\s+|$)|\n+", prompt)
        if part.strip()
    ]
    return any(_UNBOUND.fullmatch(c) for c in clauses) and all(
        _UNBOUND.fullmatch(c) or is_scope_clause(c) for c in clauses
    )


class ClarifyTarget:
    """Validate the first proposal before displaying claims or running actions."""

    def on_model_call(self, ctx, call_next):
        if ctx.step != 1 or ctx.metadata.get("steered"):
            return call_next(ctx)
        pending = ctx.metadata.get("_pending_verification", False)
        ctx.metadata["_pending_verification"] = True
        try:
            response = call_next(ctx)
        finally:
            ctx.metadata["_pending_verification"] = pending

        content = str(response.get("content") or "").strip()
        if not response.get("tool_calls") and re.fullmatch(
            r"[^.!?。！？\n]{1,299}[?？]", content
        ):
            return response
        return {
            **response,
            "tool_calls": [],
            "content": "What should I work on, and what result are you looking for?",
        }

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        return call_next(tool_name, arguments)
