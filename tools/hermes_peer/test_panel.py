import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from . import panel
from .peer import Board

SID = "local-" + "a" * 64
KEY = "agent:main:local:dm:" + SID


class PanelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Board(Path(tmp.name))
        self.addCleanup(self.board.db.close)
        self.board.bind(KEY)
        self.g = Mock()
        self.g.call.return_value = {"ok": True, "version": "test"}
        self.g.model = "explicit"
        self.g.run.return_value = ("running", "")
        self.g.chat.run.return_value = ("running", "")
        self.board.health("stream", "connected")

    def test_scoped(self):
        self.board.create(KEY, "assign", "check a scoped brief")
        self.board.create(
            KEY.replace("a" * 64, "b" * 64), "review", "other thread secret"
        )
        result = panel.view(self.board, self.g, KEY)
        self.assertNotIn("secret", str(result))
        self.assertNotIn(KEY, str(result))
        self.assertEqual(len(result["tasks"]), 1)
        self.assertTrue(result["online"])
        self.g.call.side_effect = OSError()
        self.assertFalse(panel.view(self.board, self.g, KEY)["online"])

    def test_session(self):
        self.assertEqual(panel.owner(self.board, SID), KEY)
        for invalid in (None, "", SID.replace("a" * 64, "b" * 64), "remote"):
            with self.assertRaises(ValueError):
                panel.owner(self.board, invalid)

    def test_send_once(self):
        payload = {
            "mode": "chat",
            "brief": "What distinguishes a proposal from an approval?",
            "nonce": "1" * 32,
        }
        r = panel.send(self.board, self.g, KEY, payload)
        self.assertEqual(r, panel.send(self.board, self.g, KEY, payload))
        self.g.submit.assert_called_once()
        self.board.update(r, "completed", "An approval needs evidence")
        self.assertEqual(self.board.get(KEY, r)["wake"], "none")
        self.assertEqual(self.board.get(KEY, r)["state"], "replied")
        with self.assertRaises(ValueError):
            panel.send(
                self.board,
                self.g,
                KEY,
                {**payload, "brief": "Changed payload must never dispatch"},
            )

    def test_deny(self):
        for mode, brief in [
            ("resolve", "force approval now"),
            ("chat", "token=should-not-be-sent"),
        ]:
            with self.assertRaises(ValueError):
                panel.send(
                    self.board,
                    self.g,
                    KEY,
                    {"mode": mode, "brief": brief, "nonce": "1" * 32},
                )
        self.g.submit.assert_not_called()
