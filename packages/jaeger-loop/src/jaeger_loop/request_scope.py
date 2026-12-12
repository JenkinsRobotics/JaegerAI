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
    r"|treat (?:the |all )?(?:project |workspace )?files as data"
    r"|(?:do not|don't) (?:use|access) (?:the internet|external services|the network)"
    r"(?: or other workspaces)?"
)


_SEP = re.compile(r"[.!?;]+(?:\s+|$)|\n+")


def is_scope_clause(clause: str) -> bool:
    return _SCOPE.fullmatch(" ".join(clause.lower().split())) is not None


def after_scope(request: str) -> str:
    start = 0
    for end in _SEP.finditer(request):
        if not is_scope_clause(request[start : end.start()]):
            break
        start = end.end()
    return request[start:].lstrip()
