"""Regression tests for Wave 1B: BUG-014 (live steer), BUG-016 (tool_call arg deltas), BUG-021 (messages_fts)."""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from jaeger_contracts import ToolResult
from jaeger_gateway.awake import AwakeRepository
from jaeger_gateway.canonical_ws_helpers import translate_hub_event
from jaeger_gateway.clarifications import Clarifications
from jaeger_gateway.contracts import validate_event_payload
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.runtime_modules.bot_dm_service import append_bot_dm_message
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_loop import TurnContext
from jaeger_models.providers import _emit_delta


def test_bug014_translate_steer_applied_and_run_steered() -> None:
    """Both steer.applied and run.steered translate to canonical validated run.steered events."""
    for raw_name in ("steer.applied", "run.steered"):
        rec = {
            "event": raw_name,
            "session_id": "sess_1",
            "generation": 3,
            "ts": 1700000005.0,
            "payload": {
                "request_id": "req_1",
                "prompt": "Pivot to regression tests",
                "message_id": 19,
                "receipt_id": "rcpt_abc",
                "created_at": 1700000005.5,
            },
        }
        mapped = translate_hub_event(rec)
        assert mapped is not None
        ev_name, payload, gen = mapped
        assert ev_name == "run.steered"
        assert gen == 3
        validated = validate_event_payload(ev_name, payload)
        assert validated.model_dump(mode="json") == {
            "session_id": "sess_1",
            "request_id": "req_1",
            "execution_generation": 3,
            "prompt": "Pivot to regression tests",
            "message_id": 19,
            "receipt_id": "rcpt_abc",
            "created_at": 1700000005.5,
        }

    # Empty prompt or missing session_id is dropped cleanly.
    assert translate_hub_event({"event": "run.steered", "session_id": "sess_1", "payload": {"prompt": "   "}}) is None
    assert translate_hub_event({"event": "steer.applied", "session_id": "", "payload": {"prompt": "hi"}}) is None


def test_bug014_coordinator_steer_applied_includes_message_id_and_created_at(tmp_path: Path) -> None:
    """existing_only steer publishes steer.applied with message_id and created_at for live deduplication."""
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="sess_steer", title="Steer Test")
    hub = SessionEventHub()
    entered = threading.Event()
    proceed = threading.Event()

    def runner(session_id: str, prompt: str, generation: int, _hub: SessionEventHub) -> dict[str, Any]:
        mailbox = coord.get_active_mailbox(session_id)
        entered.set()
        assert proceed.wait(timeout=5.0)
        assert mailbox is not None
        for msg in mailbox.drain():
            msg.acknowledge()
        return {"ok": True, "verdict": "complete", "content": "steered done"}

    coord = RunCoordinator(store=store, hub=hub, executor=runner)
    try:
        _rid, fut = coord.submit("sess_steer", "Initial work")
        assert entered.wait(timeout=3.0)
        res = coord.steer("sess_steer", "Check edge cases", existing_only=True)
        assert res["ok"] is True
        assert res["steered"] is True
        proceed.set()
        assert fut.result(timeout=5.0)["ok"] is True
        events = [e for e in hub.replay_after("sess_steer", after_seq=0) if e["event"] == "steer.applied"]
        assert len(events) == 1
        p = events[0]["payload"]
        assert p["prompt"] == "Check edge cases"
        assert p["receipt_id"] == res["receipt_id"]
        assert isinstance(p["message_id"], int) and p["message_id"] >= 1
        assert isinstance(p["created_at"], float)
    finally:
        proceed.set()
        coord.close()


def test_bug016_sse_middleware_publishes_tool_delta_and_preserves_tool_lifecycle() -> None:
    """Streaming tool_call arg deltas publish tool.delta without setting _streamed_answer_on_call or breaking tool.started/completed."""
    hub = SessionEventHub()
    gen = hub.open_generation("sess_td")
    mw = _SseLoopMiddleware("sess_td", gen, hub)
    ctx = TurnContext(session_id="sess_td", step=1, messages=[], metadata={})

    def fake_model_call(_ctx: TurnContext) -> dict[str, Any]:
        _emit_delta("tool_call", '{"path":')
        _emit_delta("tool_call", '"README.md"}')
        return {"content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "README.md"}}], "streamed": True}

    mw.on_model_call(ctx, fake_model_call)
    assert not ctx.metadata.get("_streamed_answer_on_call")

    mw.on_tool_call(ctx, "read_file", {"path": "README.md"}, lambda _name, _args: ToolResult(tool_name="read_file", ok=True, output="hello world"))

    events = hub.replay_after("sess_td", after_seq=0)
    names = [e["event"] for e in events]
    assert names == ["tool.delta", "tool.delta", "tool.started", "tool.completed"]
    assert "".join(e["payload"]["delta"] for e in events[:2]) == '{"path":"README.md"}'

    # Canonical translation & schema validation for tool.delta.
    mapped = translate_hub_event(events[0])
    assert mapped is not None
    ev_name, payload, ev_gen = mapped
    assert ev_name == "tool.delta"
    assert ev_gen == gen
    validated = validate_event_payload(ev_name, payload)
    assert validated.delta == '{"path":'
    assert validated.step == 1


def test_bug021_store_connect_skips_per_connection_wal_pragma_and_survives_concurrent_fts_writes(tmp_path: Path) -> None:
    """connect() must not execute PRAGMA journal_mode=WAL on every open, and concurrent writers must not fail messages_fts."""
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="sess_fts", title="FTS Stress")
    awake = AwakeRepository(store._db)
    clar = Clarifications(store._db)

    traced: list[str] = []
    with store._db.connect() as conn:
        conn.set_trace_callback(traced.append)
        conn.execute("SELECT 1").fetchone()
    assert not any("journal_mode" in sql.lower() for sql in traced)

    errors: list[Exception] = []

    def msg_worker(idx: int) -> None:
        try:
            for i in range(25):
                store.append_message("sess_fts", "assistant", f"worker {idx} message {i} alpha_token_{idx}_{i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def other_worker() -> None:
        try:
            for _ in range(20):
                awake.snapshot()
                awake.finish_check(0.0, "skipped")
                clar.recover()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=msg_worker, args=(w,)) for w in range(4)]
    threads.append(threading.Thread(target=other_worker))
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)

    assert not errors
    msgs = store.list_messages("sess_fts", limit=200)
    assert len(msgs) == 100


def test_bug021_append_message_retries_transient_vtable_constructor_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Transient messages_fts vtable constructor OperationalError is retried and succeeds cleanly."""
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="sess_retry", title="Retry Test")
    repo = store._sessions
    real_once = repo._append_message_once
    calls = {"n": 0}

    def flaky_once(*args: Any, **kwargs: Any) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("vtable constructor failed: messages_fts")
        return real_once(*args, **kwargs)

    monkeypatch.setattr(repo, "_append_message_once", flaky_once)
    msg_id = store.append_message("sess_retry", "user", "delegated mirror line")
    assert isinstance(msg_id, int) and msg_id >= 1
    assert calls["n"] == 2
    assert any(m["content"] == "delegated mirror line" for m in store.list_messages("sess_retry", limit=10))


def test_bug021_append_bot_dm_message_logs_warning_on_failure(caplog: pytest.LogCaptureFixture) -> None:
    """append_bot_dm_message must log a warning instead of silently dropping errors."""

    class _BrokenRuntime:
        store = None
        bot_roster = None

    with caplog.at_level(logging.WARNING, logger="jaeger_gateway.runtime_modules.bot_dm_service"):
        res = append_bot_dm_message(_BrokenRuntime(), "coder", "user", "hello")
    assert res is None
    assert any("append_bot_dm_message failed for bot=coder" in r.message for r in caplog.records)
