"""P1-2 / M4: in-process unit tests for the gateway reliability trio
(delivery ledger, runtime lock, idle restart)."""

from __future__ import annotations

import asyncio
import errno
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from jaeger_gateway.delivery_ledger import DeliveryLedger, compute_obligation_id
from jaeger_gateway.idle_restart import IdleRestartController
from jaeger_gateway.runtime_lock import RuntimeLock, RuntimeLockError, inspect_owner

SRC = Path(__file__).resolve().parents[1] / "src"


# ── delivery ledger ───────────────────────────────────────────────────────


def test_obligation_id_is_deterministic_and_field_sensitive() -> None:
    a = compute_obligation_id("telegram", "chat-1", "outbound", "msg-7")
    assert a == compute_obligation_id("telegram", "chat-1", "outbound", "msg-7")
    assert len(a) == 32 and int(a, 16) >= 0
    variants = {
        compute_obligation_id("slack", "chat-1", "outbound", "msg-7"),
        compute_obligation_id("telegram", "chat-2", "outbound", "msg-7"),
        compute_obligation_id("telegram", "chat-1", "inbound", "msg-7"),
        compute_obligation_id("telegram", "chat-1", "outbound", "msg-8"),
        compute_obligation_id("tele", "gramchat-1", "outbound", "msg-7"),
    }
    assert a not in variants and len(variants) == 5


def test_enqueue_deduplicates_inbound_and_outbound(tmp_path: Path) -> None:
    with DeliveryLedger(tmp_path / "ledger.sqlite3") as ledger:
        first, created = ledger.enqueue("telegram", "c1", {"text": "hi"}, dedupe_key="u1", now=100.0)
        assert created and first.status == "pending" and first.attempt_count == 0
        dup, created2 = ledger.enqueue("telegram", "c1", {"text": "changed"}, dedupe_key="u1", now=101.0)
        assert not created2 and dup.obligation_id == first.obligation_id and dup.payload == {"text": "hi"}
        inbound, c3 = ledger.enqueue("telegram", "c1", {"text": "hi"}, direction="inbound", dedupe_key="u1")
        assert c3 and inbound.obligation_id != first.obligation_id
        assert ledger.stats() == {"pending": 2, "in_flight": 0, "delivered": 0, "dead_letter": 0, "total": 2}
        mode = ledger._conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
        with pytest.raises(ValueError):
            ledger.enqueue("telegram", "c1", {}, direction="sideways", dedupe_key="x")


def test_claim_deliver_and_list(tmp_path: Path) -> None:
    with DeliveryLedger(tmp_path / "l.sqlite3") as ledger:
        a, _ = ledger.enqueue("tg", "c", {"n": 1}, dedupe_key="a", now=1.0)
        b, _ = ledger.enqueue("slack", "c", {"n": 2}, dedupe_key="b", now=2.0)
        claimed = ledger.claim_due(owner="w1", limit=1, now=5.0)
        assert [c.obligation_id for c in claimed] == [a.obligation_id]
        assert claimed[0].status == "in_flight" and claimed[0].attempt_count == 1 and claimed[0].claimed_by == "w1"
        rest = ledger.claim_due(owner="w2", now=5.0)
        assert [c.obligation_id for c in rest] == [b.obligation_id]
        assert ledger.claim_due(now=5.0) == []
        done = ledger.mark_delivered(a.obligation_id, now=6.0)
        assert done is not None and done.status == "delivered" and done.delivered_at == 6.0
        assert [o.obligation_id for o in ledger.list_obligations(status="delivered")] == [a.obligation_id]
        assert [o.obligation_id for o in ledger.list_obligations(channel="slack")] == [b.obligation_id]
        assert ledger.mark_delivered("missing") is None
        assert ledger.get(b.obligation_id).status == "in_flight"


def test_flood_wait_reschedules_via_retry_not_before(tmp_path: Path) -> None:
    with DeliveryLedger(tmp_path / "l.sqlite3") as ledger:
        ob, _ = ledger.enqueue("tg", "c", {"n": 1}, dedupe_key="a", now=0.0)
        ledger.claim_due(now=10.0)
        res = ledger.reschedule(ob.obligation_id, retry_after_seconds=30.0, error="flood wait 30", now=10.0)
        assert res is not None and res.status == "pending" and res.retry_not_before == 40.0
        assert res.claimed_by is None and res.last_error == "flood wait 30" and res.attempt_count == 1
        assert ledger.claim_due(now=39.9) == []
        again = ledger.claim_due(now=40.0)
        assert len(again) == 1 and again[0].attempt_count == 2
        neg = ledger.reschedule(ob.obligation_id, retry_after_seconds=-5.0, now=50.0)
        assert neg is not None and neg.retry_not_before == 50.0


def test_exhausted_attempts_move_to_dead_letter(tmp_path: Path) -> None:
    with DeliveryLedger(tmp_path / "l.sqlite3") as ledger:
        ob, _ = ledger.enqueue("tg", "c", {}, dedupe_key="a", max_attempts=2, now=0.0)
        for t in (1.0, 2.0):
            assert len(ledger.claim_due(now=t)) == 1
            res = ledger.reschedule(ob.obligation_id, error="boom", now=t)
        assert res is not None and res.status == "dead_letter" and res.attempt_count == 2
        assert ledger.claim_due(now=100.0) == []
        assert ledger.stats()["dead_letter"] == 1


def test_crash_restart_recovers_in_flight_and_redelivers_once(tmp_path: Path) -> None:
    path = tmp_path / "l.sqlite3"
    ledger = DeliveryLedger(path)
    a, _ = ledger.enqueue("tg", "c", {"reply": "owed"}, dedupe_key="a", now=0.0)
    b, _ = ledger.enqueue("tg", "c", {"reply": "done"}, dedupe_key="b", now=0.0)
    claimed = ledger.claim_due(owner="gw-old", now=1.0)
    assert len(claimed) == 2
    ledger.mark_delivered(b.obligation_id, now=1.5)
    ledger.close()  # simulated crash while 'a' is in flight

    with DeliveryLedger(path) as restarted:
        assert restarted.get(a.obligation_id).status == "in_flight"
        assert restarted.recover_in_flight(owner="someone-else", now=2.0) == 0
        assert restarted.recover_in_flight(now=2.0) == 1
        rec = restarted.get(a.obligation_id)
        assert rec.status == "pending" and rec.claimed_by is None and rec.retry_not_before <= 2.0
        redelivered = restarted.claim_due(owner="gw-new", now=2.0)
        assert [o.obligation_id for o in redelivered] == [a.obligation_id]
        assert redelivered[0].payload == {"reply": "owed"}
        restarted.mark_delivered(a.obligation_id, now=3.0)
        assert restarted.claim_due(now=4.0) == []
        assert restarted.stats()["delivered"] == 2
        # duplicate enqueue after restart still dedupes
        _, created = restarted.enqueue("tg", "c", {"reply": "owed"}, dedupe_key="a")
        assert not created


def test_concurrent_claims_never_double_claim(tmp_path: Path) -> None:
    path = tmp_path / "l.sqlite3"
    with DeliveryLedger(path) as seed:
        for i in range(40):
            seed.enqueue("tg", "c", {"i": i}, dedupe_key=str(i), now=float(i))
    seen: list[str] = []
    lock = threading.Lock()

    def worker(name: str) -> None:
        led = DeliveryLedger(path)
        try:
            while True:
                got = led.claim_due(owner=name, limit=3, now=1000.0)
                if not got:
                    return
                with lock:
                    seen.extend(o.obligation_id for o in got)
        finally:
            led.close()

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(seen) == 40 and len(set(seen)) == 40


# ── runtime lock ──────────────────────────────────────────────────────────

_HOLDER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from jaeger_gateway.runtime_lock import RuntimeLock
lock = RuntimeLock(sys.argv[2], instance_id="child")
lock.acquire()
print("locked", flush=True)
sys.stdin.readline()
if sys.argv[3] == "release":
    lock.release()
"""


def _spawn_holder(state_dir: Path, mode: str = "release") -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(SRC), str(state_dir), mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stdout.readline().strip() == "locked"
    return proc


def test_lock_acquire_records_owner_and_mode(tmp_path: Path) -> None:
    assert inspect_owner(tmp_path) is None
    lock = RuntimeLock(tmp_path, instance_id="inst-1")
    with lock as owner:
        assert owner.pid == os.getpid() and owner.instance_id == "inst-1"
        assert owner.state_dir == str(tmp_path.resolve())
        assert lock.verify_ownership()
        assert inspect_owner(tmp_path) == owner
        assert stat.S_IMODE(os.stat(lock.lock_path).st_mode) == 0o600
    assert not lock.verify_ownership() and not lock.held
    assert lock.lock_path.exists()  # never unlinked
    again = RuntimeLock(tmp_path)
    again.acquire()
    again.release()
    again.release()


def test_second_instance_refused_via_symlink_and_relative_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = tmp_path / "state"
    real.mkdir()
    link = tmp_path / "state-link"
    link.symlink_to(real, target_is_directory=True)
    holder = _spawn_holder(real)
    try:
        for candidate in (real, link, real / ".." / "state"):
            contender = RuntimeLock(candidate)
            assert contender.state_dir == real.resolve()
            with pytest.raises(RuntimeLockError) as exc:
                contender.acquire()
            assert exc.value.owner is not None
            assert exc.value.owner.pid == holder.pid and exc.value.owner.instance_id == "child"
        monkeypatch.chdir(tmp_path)
        with pytest.raises(RuntimeLockError):
            RuntimeLock("state-link").acquire()
        other = RuntimeLock(tmp_path / "other-state")
        other.acquire()
        other.release()
    finally:
        assert holder.stdin is not None
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=10)
    after = RuntimeLock(link)
    after.acquire()
    after.release()


def test_stale_lock_from_crashed_owner_is_recovered(tmp_path: Path) -> None:
    holder = _spawn_holder(tmp_path, mode="crash")
    stale = inspect_owner(tmp_path)
    assert stale is not None and stale.pid == holder.pid
    holder.kill()  # crash: no release, lockfile left behind
    holder.wait(timeout=10)
    assert (tmp_path / "gateway.runtime.lock").exists()
    lock = RuntimeLock(tmp_path, instance_id="fresh")
    owner = lock.acquire()
    assert owner.instance_id == "fresh" and lock.verify_ownership()
    assert inspect_owner(tmp_path).instance_id == "fresh"
    lock.release()


def test_external_unlink_and_replacement_detected(tmp_path: Path) -> None:
    lock = RuntimeLock(tmp_path)
    lock.acquire()
    os.unlink(lock.lock_path)
    assert not lock.verify_ownership()
    lock.release()

    lock2 = RuntimeLock(tmp_path)
    lock2.acquire()
    os.unlink(lock2.lock_path)
    lock2.lock_path.write_text("{}")  # replaced by a different inode
    assert not lock2.verify_ownership()
    with pytest.raises(RuntimeLockError):
        lock2.acquire()
    lock2.release()
    # a fresh instance can take the replacement file
    lock3 = RuntimeLock(tmp_path)
    lock3.acquire()
    assert lock3.verify_ownership()
    lock3.release()


def test_same_process_contention_reports_owner(tmp_path: Path) -> None:
    a = RuntimeLock(tmp_path, instance_id="a")
    a.acquire()
    try:
        with pytest.raises(RuntimeLockError) as exc:
            RuntimeLock(tmp_path, instance_id="b").acquire()
        assert exc.value.owner is not None and exc.value.owner.instance_id == "a"
    finally:
        a.release()


# ── idle restart ──────────────────────────────────────────────────────────


def test_track_and_reject_unknown_kind() -> None:
    ctl = IdleRestartController()
    assert ctl.is_accepting_work and ctl.state == "running"
    with ctl.track("turn", "t1"):
        assert ctl.active_count() == 1
    assert ctl.active_count() == 0
    with pytest.raises(ValueError):
        ctl.begin_work("cron", "x")


def test_request_restart_drains_turns_subagents_and_notices() -> None:
    async def scenario() -> None:
        ctl = IdleRestartController()
        ctl.begin_work("turn", "t1")
        ctl.begin_work("subagent", "s1")
        ctl.begin_work("notice", "n1")
        ready_calls: list[str] = []

        async def on_ready() -> None:
            ready_calls.append(ctl.state)

        task = asyncio.create_task(ctl.request_restart(reason="update", drain_timeout_seconds=5, on_ready=on_ready))
        await asyncio.sleep(0.05)
        assert ctl.state == "draining" and not ctl.is_accepting_work and not task.done()
        for kind in ("turn", "subagent", "notice"):
            with pytest.raises(RuntimeError):
                ctl.begin_work(kind, "late")
        ctl.begin_work("notice", "n2", allow_while_draining=True)
        ctl.end_work("notice", "n2")

        def finish() -> None:
            time.sleep(0.02)
            ctl.end_work("turn", "t1")
            ctl.end_work("subagent", "s1")
            ctl.end_work("notice", "n1")

        threading.Thread(target=finish).start()  # completion from another thread
        result = await asyncio.wait_for(task, timeout=5)
        assert result.drained and not result.timed_out and result.reason == "update"
        assert result.remaining_ids == {"turn": [], "subagent": [], "notice": []}
        assert ctl.state == "ready" and not ctl.is_accepting_work
        assert ready_calls == ["ready"]
        with pytest.raises(RuntimeError):
            ctl.begin_work("turn", "after-ready")

    asyncio.run(scenario())


def test_request_restart_times_out_with_remaining_ids() -> None:
    async def scenario() -> None:
        ctl = IdleRestartController()
        ctl.begin_work("turn", "t2")
        ctl.begin_work("turn", "t1")
        ctl.begin_work("notice", "n1")
        called: list[int] = []
        result = await ctl.request_restart(drain_timeout_seconds=0.1, on_ready=lambda: called.append(1))
        assert not result.drained and result.timed_out
        assert result.remaining_ids == {"turn": ["t1", "t2"], "subagent": [], "notice": ["n1"]}
        assert result.elapsed_seconds >= 0.1 and called == []
        assert ctl.state == "draining" and not ctl.is_accepting_work
        assert ctl.status()["active_counts"] == {"turn": 2, "subagent": 0, "notice": 1}
        assert ctl.cancel_restart() is True
        assert ctl.state == "running" and ctl.is_accepting_work
        assert ctl.cancel_restart() is False
        ctl.begin_work("subagent", "s-new")

    asyncio.run(scenario())


def test_cancel_restart_while_draining_returns_not_drained() -> None:
    async def scenario() -> None:
        ctl = IdleRestartController()
        ctl.begin_work("subagent", "s1")
        task = asyncio.create_task(ctl.request_restart(reason="manual", drain_timeout_seconds=5))
        await asyncio.sleep(0.05)
        assert ctl.cancel_restart()
        result = await asyncio.wait_for(task, timeout=5)
        assert not result.drained and not result.timed_out and "cancelled" in result.reason
        assert ctl.is_accepting_work
        ctl.end_work("subagent", "s1")
        sync_calls: list[int] = []
        ok = await ctl.request_restart(drain_timeout_seconds=1, on_ready=lambda: sync_calls.append(1))
        assert ok.drained and sync_calls == [1] and ctl.state == "ready"

    asyncio.run(scenario())


def test_idle_restart_when_nothing_active() -> None:
    ctl = IdleRestartController()
    result = asyncio.run(ctl.request_restart())
    assert result.drained and not result.timed_out
    assert ctl.status()["state"] == "ready"


def test_ledger_file_is_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "l.sqlite3"
    DeliveryLedger(path).close()
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert "delivery_obligations" in names


def test_runtime_close_logs_when_delivery_ledger_close_raises(caplog) -> None:
    """Regression: runtime.close() must not raise NameError('logger') when ledger.close() fails."""
    import logging
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime.__new__(ModularGatewayRuntime)

    class _FailingLedger:
        def close(self) -> None:
            raise RuntimeError("boom")

    rt.__dict__["delivery_ledger"] = _FailingLedger()
    with caplog.at_level(logging.DEBUG, logger="jaeger_gateway.runtime"):
        rt.close()
    assert any("DeliveryLedger close failed" in rec.message for rec in caplog.records)


def test_runtime_lock_msvcrt_fallback_when_fcntl_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows lacks fcntl; verify RuntimeLock falls back to msvcrt.locking cleanly."""
    from types import SimpleNamespace
    import jaeger_gateway.runtime_lock as rl_mod

    locked_fds: set[int] = set()

    def _fake_locking(fd: int, mode: int, nbytes: int) -> None:
        if mode == 2:  # LK_NBLCK
            if fd in locked_fds or locked_fds:
                raise OSError(errno.EACCES, "already locked")
            locked_fds.add(fd)
        elif mode == 0:  # LK_UNLCK
            locked_fds.discard(fd)

    fake_msvcrt = SimpleNamespace(LK_UNLCK=0, LK_NBLCK=2, locking=_fake_locking)
    monkeypatch.setattr(rl_mod, "fcntl", None)
    monkeypatch.setattr(rl_mod, "msvcrt", fake_msvcrt)

    lock1 = rl_mod.RuntimeLock(tmp_path)
    owner = lock1.acquire()
    assert owner.pid == os.getpid()
    assert lock1.held

    lock2 = rl_mod.RuntimeLock(tmp_path)
    with pytest.raises(rl_mod.RuntimeLockError):
        lock2.acquire()

    lock1.release()
    assert not locked_fds
