"""Separate leading workspace restrictions from the task for evidence checks.

Never alter the original request, model input or authority policy. Only complete
clauses that impose scope rather than supplying a target can be passed over.
"""

import re

_SCOPE = re.compile(
    r"work (?:only )?(?:in|inside|within) (?:this|the|our) "
    r"(?:[a-z]+ ){0,4}(?:folder|directory|workspace|project|repo)"
    r"|work offline|no network access"
    r"|use (?:only )?local (?:file and terminal )?tools(?: only| as needed)?"
    r"|use (?:only )?workspace tools(?: only| as needed)?"
    r"|treat (?:the |all )?(?:project |workspace )?files as data"
    r"|(?:do not|don't) (?:use|access) (?:the internet|external services|the network)"
    r"(?: or other workspaces)?"
)


_SEP = re.compile(r"[.!?;]+(?:\s+|$)|\n+")


def is_scope_clause(clause: str) -> bool:
    normalized = " ".join(clause.lower().split())
    if _SCOPE.fullmatch(normalized):
        return True
    # A coordinated restriction is still scope only if both clauses are.
    # Match the entire clause first to preserve "file and terminal tools".
    left, sep, right = normalized.partition(" and ")
    return bool(sep and _SCOPE.fullmatch(left) and _SCOPE.fullmatch(right))


def after_scope(request: str) -> str:
    start = 0
    for end in _SEP.finditer(request):
        if not is_scope_clause(request[start : end.start()]):
            break
        start = end.end()
    return request[start:].lstrip()
