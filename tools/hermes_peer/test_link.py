import sys
import time
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from link import Gateway, signals, sweep
from test_peer import KEY, SID
from test_peer import TestPeer as _Base


class TestLink(TestCase):
    setUp = _Base.setUp

    def gateway(self):
        g = Gateway({"session": SID, "port": 33418, "model": "model:cloud"})
        g.call = Mock()
        return g

    def test_payload(self):
        g = self.gateway()
        g.call.return_value = {"ok": True, "request_id": self.r}
        g.submit(self.b.get(KEY, self.r))
        body = g.call.call_args.args[1]
        self.assertFalse(
            body["wait"]
            or body["voice_mode"]
            or body["client_controls"]["tools_enabled"]
            or body["client_controls"]["helpers_enabled"]
        )
        self.assertEqual(body["client_controls"]["model"], "model:cloud")
        self.assertNotIn(KEY, str(body))

    def test_identity(self):
        g = self.gateway()
        g.call.return_value = {
            "ok": True,
            "session_id": SID,
            "request_id": "other",
            "status": "completed",
            "result": {"content": "fake"},
        }
        with self.assertRaises(ValueError):
            g.run(self.r)

    def test_stream(self):
        import io

        stream = io.BytesIO(
            b'event: progress\ndata: chat.turn_completed\n\nevent: chat.turn_completed\ndata: {"secret":1}\n\n'
        )
        self.assertEqual(list(signals(stream)), ["chat.turn_completed"])

    def test_recovery(self):
        g = self.gateway()
        g.run = Mock(side_effect=[OSError(), ("completed", "finished")])
        self.b.db.execute("UPDATE task SET created=?", (time.time() - 660,))
        self.b.db.commit()
        sweep(self.b, g, self.send)
        self.assertIn("overdue", self.out[0][0])
        sweep(self.b, g, self.send)
        self.assertIn("review_required", self.out[1][0])
        self.assertEqual(len(self.out), 2)

    def test_ack(self):
        g = self.gateway()
        self.b.bind(KEY)
        self.b.receive(self.msg)
        r = self.msg["message_id"]
        g.call.side_effect = [
            {"messages": [self.msg]},
            {"ok": True},
            {"messages": [self.msg]},
        ]
        with self.assertRaises(ValueError):
            g.reply(self.b, KEY, r, "The test needs evidence")
        self.assertEqual(self.b.get(KEY, r)["state"], "reply_required")
        g.call.side_effect = [
            {
                "messages": [
                    dict(
                        self.msg,
                        status="acked",
                        acked_by="hermes",
                        reply_body="The test needs evidence",
                    )
                ]
            }
        ]
        g.reply(self.b, KEY, r, "The test needs evidence")
        self.assertEqual(self.b.get(KEY, r)["state"], "answered")


del _Base
