"""Acceptance tests for deterministic startup session selection."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway import GatewayStore
from jaeger_gateway.runtime_modules.session_lifecycle import (
    archive_session,
    new_conversation,
    retire_session,
    select_startup_session,
)


def test_startup_selection_is_deterministic_and_never_picks_retired_or_ended(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    home = store.main_chat_session()
    assert select_startup_session(store)["session_id"] == home["session_id"]

    # After new-conversation, startup picks the successor (never the ended parent)
    res = new_conversation(store, home["session_id"], title="Next Chat")
    next_sid = res["session_id"]
    assert select_startup_session(store)["session_id"] == next_sid

    # Retiring the active home causes startup selection to skip retired/archived chats
    other_active = store.create_session(title="Active Backup")["session_id"]
    archived = store.create_session(title="Archived Chat")["session_id"]
    archive_session(store, archived)
    retire_session(store, next_sid)

    picked = select_startup_session(store)
    assert picked["session_id"] == other_active
    assert picked["lifecycle"] == "active"

    # If all owner sessions are retired, startup creates a fresh active session
    retire_session(store, other_active)
    fresh = select_startup_session(store)
    assert fresh["session_id"] not in (home["session_id"], next_sid, other_active, archived)
    assert fresh["lifecycle"] == "active"
