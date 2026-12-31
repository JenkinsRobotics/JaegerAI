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


def test_main_chat_replaces_retired_or_archived_home_and_persists_choice(tmp_path: Path) -> None:
    db = tmp_path / "gw.sqlite3"
    store = GatewayStore(db)
    home = store.main_chat_session()["session_id"]
    store.append_message(home, "user", "RETIRED_CANARY")
    private = store.create_session(title="Private", metadata={"private": True})["session_id"]

    retire_session(store, home)
    replacement = store.main_chat_session()
    assert replacement["session_id"] not in (home, private)
    assert replacement["lifecycle"] == "active"
    assert replacement["is_dispatch"] is True
    assert store.dispatch_id == replacement["session_id"]
    assert store.list_messages(replacement["session_id"]) == []

    reopened = GatewayStore(db)
    assert reopened.main_chat_session()["session_id"] == replacement["session_id"]
    archive_session(reopened, replacement["session_id"])
    after_archive = reopened.main_chat_session()
    assert after_archive["session_id"] not in (home, private, replacement["session_id"])
    assert after_archive["lifecycle"] == "active"
    assert reopened.get_session(home)["lifecycle"] == "retired"
