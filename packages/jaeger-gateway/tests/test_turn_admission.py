"""Hermes-style acceptance invariants on Jaeger's real Gateway and SQLite store."""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RequestConflictError, RunCoordinator, SessionEventHub, create_gateway_app


@pytest.mark.asyncio
async def test_gateway_retries_run_active_and_queued_requests_once(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sid = store.create_session(title="Chat")["session_id"]
    started, release = threading.Event(), threading.Event()
    executed: list[str] = []

    def execute(_sid, prompt, _generation, _hub):
        executed.append(prompt)
        if prompt == "first":
            started.set()
            assert release.wait(5)
        return {"ok": True, "content": prompt}

    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            base = f"/v1/sessions/{sid}"
            assert (await client.post(base + "/runs", json={"prompt": "first", "request_id": "first"})).status == 202
            assert await asyncio.to_thread(started.wait, 3)
            assert (await client.post(base + "/runs", json={"prompt": "second", "request_id": "second"})).status == 202
            for request_id in ("first", "second"):
                replay = await client.post(base + "/runs", json={"prompt": request_id, "request_id": request_id})
                assert replay.status == 202
            queue = await (await client.get(base + "/queue")).json()
            assert [item["request_id"] for item in queue["queue"]] == ["second"]
            release.set()
            _, second = coordinator.submit(sid, "second", request_id="second")
            assert (await asyncio.wrap_future(second)) == {"ok": True, "content": "second"}
            assert executed == ["first", "second"]
            assert [row["content"] for row in store.list_messages(sid) if row["role"] == "user"] == executed
    finally:
        release.set()
        coordinator.close()


def test_replay_or_conflict_does_not_apply_busy_strategy(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sid = store.create_session(title="Chat")["session_id"]
    another = store.create_session(title="Another chat")["session_id"]
    started, release = threading.Event(), threading.Event()

    def execute(_sid, prompt, _generation, _hub):
        if prompt == "first":
            started.set()
            assert release.wait(5)
        return {"ok": True, "content": prompt}

    coordinator = RunCoordinator(store=store, hub=SessionEventHub(), executor=execute)
    try:
        _, active = coordinator.submit(sid, "first", request_id="first")
        assert started.wait(3)
        _, queued = coordinator.submit(sid, "second", request_id="second")
        _, retry = coordinator.submit(sid, "first", request_id="first", multitask_strategy="interrupt")
        assert retry is active
        _, retry = coordinator.submit(sid, "second", request_id="second", multitask_strategy="reject")
        assert retry is queued
        assert not coordinator.get_active_mailbox(sid).abort_event.is_set()
        with pytest.raises(RequestConflictError):
            coordinator.submit(sid, "different", request_id="first", multitask_strategy="interrupt")
        with pytest.raises(RequestConflictError):
            coordinator.submit(another, "first", request_id="first")
        assert not coordinator.get_active_mailbox(sid).abort_event.is_set()
        release.set()
        assert active.result(3)["content"] == "first"
        assert queued.result(3)["content"] == "second"
    finally:
        release.set()
        coordinator.close()


def test_interrupted_admission_retains_input_without_reexecuting(tmp_path: Path) -> None:
    path = tmp_path / "gateway.sqlite3"
    initial = GatewayStore(path)
    sid = initial.create_session(title="Chat")["session_id"]
    subprocess.run(
        [sys.executable, "-B", "-c", """
import os
import sys
from jaeger_gateway import GatewayStore

store = GatewayStore(sys.argv[1])
store.admit_request(sys.argv[2], 'Keep this accepted input', request_id='pending')
os._exit(0)
""", str(path), sid],
        check=True, timeout=10,
    )

    reopened = GatewayStore(path)
    executed: list[str] = []

    def execute(_sid, prompt, _generation, _hub):
        executed.append(prompt)
        return {"ok": True}

    coordinator = RunCoordinator(store=reopened, hub=SessionEventHub(), executor=execute)
    try:
        assert reopened.list_chat_work(sid)[0]["title"] == "Keep this accepted input"
        _, result = coordinator.submit(sid, "Keep this accepted input", request_id="pending")
        assert result.result(3)["verdict"] == "interrupted"
        assert executed == []
    finally:
        coordinator.close()


def test_existing_database_keeps_old_receipts_and_records_new_input(tmp_path: Path) -> None:
    path = tmp_path / "gateway.sqlite3"
    initial = GatewayStore(path)
    sid = initial.create_session(title="Chat")["session_id"]
    initial.admit_request(sid, "Older input", request_id="older")
    initial.settle_request("older", "completed", {"content": "Older answer"})
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE requests DROP COLUMN admitted_prompt")

    upgraded = GatewayStore(path)
    receipt, is_replay = upgraded.admit_request(sid, "Older input", request_id="older")
    assert is_replay and receipt["result"] == {"content": "Older answer"}
    upgraded.admit_request(sid, "New input", request_id="new")
    assert upgraded.list_chat_work(sid)[0]["title"] == "New input"


@pytest.mark.asyncio
async def test_offline_turn_cannot_replay_online_or_be_promoted_into_ordinary_turn(tmp_path: Path) -> None:
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    sid = store.create_session(title="Chat")["session_id"]
    started, release = threading.Event(), threading.Event()
    observed = []

    def execute(_sid, prompt, _generation, _hub):
        observed.append((prompt, (ACTIVE_RUN_CONTEXT.get() or {}).get("client_controls")))
        if prompt == "first":
            started.set()
            assert release.wait(8)
        return {"ok": True, "content": prompt}

    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            base = f"/v1/sessions/{sid}"
            first = {"prompt": "first", "request_id": "first"}
            offline = {"client_controls": {"offline_only": True}}
            assert (await client.post(base + "/runs", json=first)).status == 202
            assert await asyncio.to_thread(started.wait, 3)
            assert (await client.post(base + "/runs", json={**first, **offline})).status == 409
            strict = {"prompt": "private", "request_id": "second", **offline}
            assert (await client.post(base + "/steer", json=strict)).status == 409
            steer = {**strict, "multitask_strategy": "steer"}
            assert (await client.post(base + "/runs", json=steer)).status == 409
            assert (await client.post(base + "/runs", json=strict)).status == 202
            assert (await client.post(base + "/queue/second/steer")).status == 409
            _, second = coordinator.submit(sid, "private", request_id="second", **offline)
            release.set()
            assert (await asyncio.wrap_future(second))["content"] == "private"
            assert observed == [("first", {}), ("private", {"offline_only": True})]
    finally:
        release.set()
        coordinator.close()
