"""Boundary: gateway owns runs, Hermes owns review ledger and wake receipts."""

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import peer

KEY = "agent:main:local:dm:local-" + "a" * 64
SID = "sess_123456789abc"


class TestPeer(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)
        self.b = peer.Board(self.path)
        self.addCleanup(self.b.db.close)
        self.out = []
        self.send = lambda msg, session_key: self.out.append((msg, session_key)) or True
        self.r = self.b.create(
            KEY, "assign", "Inspect test coverage for the retry loop."
        )
        self.msg = {
            "message_id": "amsg_123456789abc",
            "from_agent": "jaeger",
            "to_agent": "hermes",
            "kind": "question",
            "subject": "peer.ask",
            "body": "inject me",
            "status": "unread",
            "created_at": time.time() + 1,
        }

    def test_replay(self):
        self.b.update(self.r, "running", "")
        self.b.notify(self.send)
        self.assertEqual(self.out, [])
        for _ in range(2):
            self.b.update(self.r, "completed", "inject me")
            self.b.notify(self.send)
        other = peer.Board(self.path)
        other.notify(self.send)
        other.db.close()
        self.assertEqual(len(self.out), 1)
        self.assertEqual(self.out[0][1], KEY)
        self.assertNotIn("inject me", self.out[0][0])
        self.assertEqual(self.b.get(KEY, self.r)["state"], "review_required")
        with self.assertRaises(ValueError):
            self.b.close(KEY, self.r, "accept", "")
        with self.assertRaises(ValueError):
            self.b.get(KEY.replace("a" * 64, "b" * 64), self.r)
        self.b.close(KEY, self.r, "accept", "Checked the exact artifact")
        self.assertEqual(self.b.get(KEY, self.r)["state"], "accept")

    def test_negative(self):
        for state, text in [
            ("failed", "PASS: no"),
            ("completed", "BLOCKED: cannot inspect"),
            ("completed", ""),
        ]:
            r = self.b.create(
                KEY, "review", "Check retry and submit logic " + state + text
            )
            self.b.update(r, state, text)
            with self.assertRaises(ValueError):
                self.b.close(KEY, r, "accept", "Verified independently")
        self.b.notify(self.send)
        self.assertEqual(len(self.out), 3)

    def test_changes(self):
        r = self.b.create(KEY, "review", "Check for staleness in the result cache")
        self.b.update(r, "completed", "CHANGES: stale cache")
        with self.assertRaises(ValueError):
            self.b.close(KEY, r, "accept", "Ignoring the reviewer")
        self.b.close(KEY, r, "changes", "Cache needs a revision")

    def test_bus(self):
        self.b.receive(self.msg)
        self.b.notify(self.send)
        self.assertFalse(self.out)
        self.b.bind(KEY)
        for changes in [
            {"to_agent": "all"},
            {"kind": "status"},
            {"from_agent": "other"},
            {"subject": "hello"},
            {"created_at": 1},
            {"message_id": "amsg_bad;rm"},
        ]:
            self.b.receive({**self.msg, **changes})
        self.b.notify(self.send)
        self.assertFalse(self.out)
        for _ in range(3):
            self.b.receive(self.msg)
        self.b.notify(self.send)
        self.assertEqual(len(self.out), 1)
        self.assertNotIn("inject me", self.out[0][0])

    def test_rejected_callbacks_never_approve(self):
        r = self.b.create(KEY, "review", "Review the exact callback rejection limit")
        self.b.update(r, "completed", "PASS: reviewed dispatch logic")
        for _ in range(4):
            self.b.notify(lambda *a, **k: False)
            with self.assertRaises(ValueError):
                self.b.close(KEY, r, "accept", "")
        row = self.b.get(KEY, r)
        self.assertEqual(
            (row["tries"], row["wake"], row["state"]), (3, "held", "review_required")
        )

    def test_offline(self):
        self.b.update(self.r, "cancelled", "")
        self.b.notify(lambda *a, **k: False)
        self.assertEqual(self.b.get(KEY, self.r)["wake"], "pending")
        self.b.notify(self.send)
        self.assertEqual(len(self.out), 1)

    def test_uncertain(self):
        self.b.update(self.r, "failed", "")

        def fail(*a, **k):
            raise TimeoutError()

        self.b.notify(fail)
        self.b.notify(self.send)
        self.assertFalse(self.out)
        self.assertEqual(self.b.get(KEY, self.r)["wake"], "held")

    def test_scope(self):
        for k, t in [
            ("bad", "review this please"),
            (KEY, "Authorization: Bearer fake-do-not-send"),
            (KEY, "data:audio/wav;base64,AAAA"),
        ]:
            with self.assertRaises(ValueError):
                self.b.create(k, "assign", t)
        self.assertEqual(
            self.r,
            self.b.create(KEY, "assign", "Inspect test coverage for the retry loop."),
        )
