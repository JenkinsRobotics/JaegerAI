import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import Mock

from . import panel, peer
from .test_panel import KEY, SID


def test_bound_feed(tmp_path):
    root = tmp_path / "jaeger-peer"
    root.mkdir()
    b = peer.Board(root)
    b.bind(KEY)
    with b.db:
        b.health("stream", "connected")
    assert hasattr(peer, "publish_local"), (
        "completed local work currently never reaches the peer panel"
    )
    src = sqlite3.connect(":memory:")
    src.executescript(
        "CREATE TABLE drafts(video_id,digest,answer,stamp); CREATE TABLE library(video_id,digest,body);"
    )
    v = "abcdefghijk"
    body = "Use an adjustable jaw control for speech."
    digest = hashlib.sha256(body.encode()).hexdigest()
    src.execute("INSERT INTO library VALUES(?,?,?)", (v, digest, body))
    data = {
        "video_id": v,
        "digest": digest,
        "cleared": False,
        "model": "local-test",
        "proposal": {
            "quote": body,
            "technique": "Adjustable jaw",
            "test": "Compare mouth movement",
            "limitation": "No video",
        },
    }
    src.execute(
        "INSERT INTO drafts VALUES(?,?,?,?)",
        (v, digest, json.dumps(data), int(time.time())),
    )

    def publish():
        return peer.publish_local(b, src, v, digest, KEY, "local-test")

    assert publish() == "checked"
    assert publish() == "duplicate"
    task = panel.view(b, SimpleNamespace(call=lambda p: {}, model="test"), KEY)[
        "tasks"
    ][0]
    assert (
        task["mode"] == "local"
        and task["wake"] == "none"
        and "Compare mouth movement" in task["result"]
    )
    assert task["state"] == "checked" and "not approved" in task["evidence"]
    assert b.db.execute("select count(*) from task").fetchone()[0] == 1
    b.notify(Mock(side_effect=AssertionError("no recursive wake")))
    b.bind(KEY.replace("a" * 64, "b" * 64))
    assert publish() == "unbound"
    b.bind(KEY)
    with b.db:
        b.db.execute("UPDATE binding SET since=?", (time.time() - 605000,))
    assert publish() == "unbound"
    b.bind(KEY)
    src.execute("UPDATE library SET body=?", ("changed",))
    assert publish() == "withheld"
    src.close()
    b.db.close()


def test_configured_backlog(tmp_path, monkeypatch):
    b = peer.Board(tmp_path)
    b.bind(KEY)
    b.db.close()
    ctx = Mock()
    panel.register_panel(ctx, tmp_path)
    handle = ctx.register_rpc.call_args.args[1]
    monkeypatch.setattr(panel.Gateway, "call", lambda self, p: {})
    for flag in (False, "yes", True):
        (tmp_path / "settings.json").write_text(
            json.dumps(
                {
                    "port": 1,
                    "model": "test",
                    "session": "sess_0123456789ab",
                    "shared_backlog": flag,
                }
            )
        )
        assert handle({"action": "view"}, session_id=SID).get("shared_backlog") is (
            flag is True
        )


def test_followup_is_bounded_and_never_an_instruction(tmp_path):
    b = peer.Board(tmp_path)
    b.bind(KEY)
    assert hasattr(peer, "report_hold"), (
        "invalid local outputs have no visible feedback"
    )
    assert peer.report_hold(b, KEY, "abcdefghijk", "a" * 64, 1) == "retry"
    assert peer.report_hold(b, KEY, "abcdefghijk", "a" * 64, 1) == "duplicate"
    assert peer.report_hold(b, KEY, "abcdefghijk", "a" * 64, 2) == "held"
    assert peer.report_hold(b, KEY, "abcdefghijk", "a" * 64, 3) == "withheld"
    assert [x[0] for x in b.db.execute("select state from task")] == ["held"]
    assert (
        b.db.execute("select count(*) from task where wake!='none'").fetchone()[0] == 0
    )
    b.db.close()
