"""Passive intake regression tests (synthetic fixtures only, no live gateway).

RED target for slice 2: without ``intake`` the plugin has no sanctioned way to
record an explicit durable task request — the only ingestion path is the live
bus mailbox (``Board.receive``), which keys on Jaeger-originated ``amsg_``
pings, so an explicit owner request in chat is never captured as a durable
draft. These tests pin the required behavior of the new intake module.
"""

import time

from . import intake, panel, peer
from .test_panel import KEY, SID


def test_intake_module_exists():
    assert hasattr(intake, "on_post_admission"), (
        "no documented plugin-event intake path exists for explicit requests"
    )
    assert hasattr(intake, "parse_request")


def test_opt_in_only_and_dedup(tmp_path):
    b = peer.Board(tmp_path)
    b.bind(KEY)
    # Non-marked text is never a request, however imperative.
    for text in (
        "please add a task to the backlog for me",
        "[ARES] add this: fix the deck light | test mute",
        "durable-task without brackets | criteria",
        "[durable-task] only-one-field",
        "[durable-task] | ",
        "[durable-task] ok | sk-abcdefghijklmnop1234",
        "",
        None,
    ):
        assert intake.intake(b, KEY, "m1", text) == "ignored", text
    assert b.db.execute("SELECT count(*) FROM task").fetchone()[0] == 0

    # Explicit opt-in records one draft, wake none, no dispatch event.
    text = "[durable-task] Fix deck light | unit test mute and outage"
    assert intake.intake(b, KEY, "m2", text) == "recorded"
    row = b.db.execute("SELECT * FROM task").fetchone()
    assert row["mode"] == "intake" and row["state"] == "draft" and row["wake"] == "none"
    assert "Fix deck light" in row["brief"] and "unit test mute" in row["brief"]
    assert not b.db.execute(
        "SELECT 1 FROM log WHERE event LIKE 'dispatch%'"
    ).fetchone()

    # Replay of the identical message dedups; an edit is a new draft (stable
    # origin id changes with content, never silently overwrites the old one).
    assert intake.intake(b, KEY, "m2", text) == "duplicate"
    edited = "[durable-task] Fix deck light | unit test mute and outage, revised"
    assert intake.intake(b, KEY, "m2", edited) == "recorded"
    assert b.db.execute("SELECT count(*) FROM task").fetchone()[0] == 2
    b.db.close()


def test_hook_callback_shape(tmp_path):
    """The post_gateway_admission callback is an observer: returns None, never
    consumes the message, ignores empty sessions, and never dispatches."""
    b = peer.Board(tmp_path)
    b.bind(KEY)
    assert intake.on_post_admission(b, session_key=KEY, message_id="m", text="[durable-task] T | C") is None
    assert intake.on_post_admission(b, session_key=KEY, message_id="x", text="hello there") is None
    assert intake.on_post_admission(b, session_key="", message_id="x", text="[durable-task] T | C") is None
    rows = b.db.execute("SELECT count(*), max(wake) FROM task").fetchone()
    assert rows[0] == 1 and rows[1] == "none"
    assert not b.db.execute("SELECT 1 FROM log WHERE event='dispatch'").fetchone()
    b.db.close()


def test_intake_drafts_are_not_sendable(tmp_path):
    """Intake drafts are passive: sending the intake id as a brief creates a
    separate req_ record; the intake draft itself is never dispatched."""
    from unittest.mock import Mock

    b = peer.Board(tmp_path)
    b.bind(KEY)
    intake.intake(b, KEY, "m1", "[durable-task] T | C")
    rid = b.db.execute("SELECT id FROM task").fetchone()[0]
    g = Mock()
    g.run.return_value = ("completed", "ok")
    r = panel.send(b, g, KEY, {"mode": "assign", "brief": rid, "nonce": "0" * 32})
    # The intake row was not reused as a dispatch record: a NEW req_ row was
    # created from the brief text, the intake draft is untouched, and the
    # intake id never appears in any dispatch.
    assert r != rid and r.startswith("req_")
    row = b.db.execute("SELECT * FROM task WHERE id=?", (rid,)).fetchone()
    assert row["mode"] == "intake" and row["state"] == "draft" and row["wake"] == "none"
    assert b.db.execute(
        "SELECT count(*) FROM log WHERE id=? AND event='dispatch'", (rid,)
    ).fetchone()[0] == 0
    b.db.close()
