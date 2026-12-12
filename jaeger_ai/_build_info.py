"""Build revision metadata populated by git archive export-subst or wheel staging."""

from __future__ import annotations

import re

# Expanded automatically by `git archive` via `.gitattributes` (`export-subst`),
# or stamped inside temporary wheel staging by `scripts/install-packages.py`
# and `scripts/build-core.py`.
BUILD_COMMIT = "$Format:%H$"

_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def build_commit() -> str | None:
    """Return the embedded commit SHA when populated, or None in an unstamped checkout."""
    raw = str(BUILD_COMMIT or "").strip()
    if _COMMIT_RE.fullmatch(raw):
        return raw.lower()
    return None
