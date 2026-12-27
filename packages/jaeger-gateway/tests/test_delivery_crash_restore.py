"""Exercise delivery receipt recovery across abrupt SQLite process exits."""

import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
from jaeger_gateway import delivery_ledger
from jaeger_gateway.delivery_ledger import DeliveryLedger

# Load the same stdlib-only ledger file without bootstrapping the entire gateway.
_WRITER = """
import os, runpy, sys
DeliveryLedger = runpy.run_path(sys.argv[3])["DeliveryLedger"]
ledger = DeliveryLedger(sys.argv[1])
for key in ('a', 'b'):
    ledger.enqueue('local', 'sink', {}, dedupe_key=key, now=1)
first, second = ledger.claim_due(owner='lost', now=2)
if sys.argv[2] == 'before':
    def crash(stmt):
        if stmt == 'COMMIT':
            os._exit(41)
    ledger._db().set_trace_callback(crash)
ledger.mark_delivered(first.obligation_id, now=3)
os._exit(42)
"""


@pytest.mark.parametrize("phase", ["before", "after"])
def test_delivery_receipt_survives_recovery_and_backup(tmp_path, phase):
    live = tmp_path / "live.db"
    restored = tmp_path / "restored.db"
    writer = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            _WRITER,
            str(live),
            phase,
            delivery_ledger.__file__,
        ],
        timeout=15,
        check=False,
    )
    assert writer.returncode == (41 if phase == "before" else 42)
    with (
        closing(sqlite3.connect(live)) as src,
        closing(sqlite3.connect(restored)) as dst,
    ):
        src.backup(dst)
    pending = ["a", "b"] if phase == "before" else ["b"]
    for path in (live, restored):
        with DeliveryLedger(path) as ledger:
            assert ledger.recover_in_flight(owner="lost", now=4) == len(pending)
            claimed = ledger.claim_due(owner="retry", now=5)
            assert [row.dedupe_key for row in claimed] == pending
            for row in claimed:
                ledger.mark_delivered(row.obligation_id, now=6)
        with DeliveryLedger(path) as ledger:
            assert ledger.recover_in_flight(now=7) == 0
            assert ledger.claim_due(now=7) == []
            rows = ledger.list_obligations()
            assert [r.dedupe_key for r in rows] == ["a", "b"]
            assert [r.delivered_at for r in rows] == (
                [6, 6] if phase == "before" else [3, 6]
            )
            for row in rows:
                assert row.status == "delivered" and row.claimed_by is None
                assert row.attempt_count == (2 if row.dedupe_key in pending else 1)
                # A replayed acknowledgement must preserve the original receipt.
                assert ledger.mark_delivered(row.obligation_id, now=8) == row
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
