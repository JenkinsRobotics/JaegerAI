"""Passive intake of explicit durable task requests.

Listens only to the documented Hermes plugin hook ``post_gateway_admission``
(inbound user text after auth; the agent turn has NOT run). An explicit,
opt-in-marked request is recorded in the peer ledger as a *proposal draft* —
never dispatched, never executed, never interpreted as an instruction.
Everything else is ignored. No chat scraping, no transcript reads, no
interpretation of peer text or quoted instructions.
"""

import hashlib
import json
import re
import time

from .peer import safe

# Exact opt-in marker a durable task request must start with. Anything else is
# not a request, however imperative it sounds.
REQUEST_PREFIX = "[durable-task]"

# Stable origin id kind for intake rows; never reuses req_/amsg_/local_ shapes.
_ID_RE = re.compile(r"^intake_[0-9a-f]{24}$")


def _origin_digest(session_key, message_id, text):
    """Stable id for one admitted message: replays of the same message map to
    the same row; an edit changes the digest and creates a new draft, never a
    silent overwrite."""
    return "intake_" + hashlib.sha256(
        json.dumps([session_key, message_id or "", text], sort_keys=True).encode()
    ).hexdigest()[:24]


def parse_request(text):
    """Return (title, criteria) for an explicit opt-in request, else None.

    Only leading-marker messages with two non-empty plain-text fields count.
    No other phrasing — including quoted or forwarded instructions — is a
    request.
    """
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped.startswith(REQUEST_PREFIX):
        return None
    body = stripped[len(REQUEST_PREFIX):].strip()
    parts = body.split("|", 1)
    if len(parts) != 2:
        return None
    title, criteria = (p.strip() for p in parts)
    if not title or not criteria:
        return None
    try:
        safe(title, minimum=1)
        safe(criteria, minimum=1)
    except ValueError:
        return None
    return title, criteria


def intake(board, session_key, message_id, text):
    """Record one explicit durable-task request as a passive draft.

    Returns 'recorded', 'duplicate' (same origin id already present) or
    'ignored' (not an explicit opt-in request). Never dispatches: the row is
    created with wake='none' and no dispatch event is written.
    """
    parsed = parse_request(text)
    if parsed is None:
        return "ignored"
    rid = _origin_digest(session_key, message_id, text)
    if not _ID_RE.match(rid):
        return "ignored"
    title, criteria = parsed
    with board.db:
        board.db.execute("BEGIN IMMEDIATE")
        if board.db.execute(
            "SELECT 1 FROM task WHERE id=?", (rid,)
        ).fetchone():
            return "duplicate"
        board.db.execute(
            "INSERT INTO task(id,origin,mode,brief,created,state,result,evidence,wake)"
            " VALUES(?,?,'intake',?,?,'draft','','','none')",
            (rid, session_key, title + " | " + criteria, time.time()),
        )
        board.event(rid, "intake:draft")
    return "recorded"


def on_post_admission(board, *, session_key, message_id=None, text="", **_kw):
    """``post_gateway_admission`` plugin callback: passive intake only.

    Observer shape: returns None always. The hook fires per admitted inbound
    message; drafts are keyed by content digest so replays and edits are
    deduplicated or versioned, never replayed as new work.
    """
    if not isinstance(session_key, str) or not session_key:
        return None
    intake(board, session_key, message_id, text)
    return None


def make_handler(root):
    """Build the ``post_gateway_admission`` callback bound to this profile's
    peer ledger root. Opt-in only: without an explicit marker the message is
    ignored, and a hook failure must never break message admission."""
    from .peer import Board

    def handler(*, session_key, message_id=None, text="", **kw):
        try:
            board = Board(root)
            try:
                return on_post_admission(
                    board, session_key=session_key, message_id=message_id, text=text, **kw
                )
            finally:
                board.db.close()
        except Exception:
            return None

    return handler
