"""Loopback only. Events invalidate local state; they never carry instructions."""

import http.client
import json
import re
import time
from contextlib import closing

if __package__:
    from .peer import safe
else:
    from peer import safe

BUS = "/v1/agents/messages"
INBOX = BUS + "?to=hermes&from=jaeger&limit=100"
ERRORS = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError)


def signals(stream):
    while True:
        line = stream.readline(262145)
        if not line:
            return
        if len(line) > 262144:
            raise ValueError("Frame too large")
        if line.startswith(b"event:"):
            event = line[6:].strip()
            if event in (
                b"chat.turn_completed",
                b"chat.turn_failed",
                b"global.connected",
                b"run.failed",
                b"run.cancelled",
                b"agent.message",
            ):
                yield event.decode("ascii")


class Gateway:
    def __init__(self, cfg):
        sid = cfg["session"]
        if not re.fullmatch("sess_[0-9a-f]{12}", sid):
            raise ValueError("Invalid dedicated session")
        self.sid = sid
        self.port = int(cfg["port"])
        self.model = cfg["model"]
        if not self.model:
            raise ValueError("Explicit model required")
        self.runs = "/v1/sessions/" + sid + "/runs"
        self.chat = (
            Gateway(
                {"session": cfg["chat_session"], "model": self.model, "port": self.port}
            )
            if cfg.get("chat_session")
            else None
        )

    def connect(self, timeout):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def call(self, path, body=None):
        with closing(self.connect(6)) as h:
            h.request(
                "GET" if body is None else "POST",
                path,
                None if body is None else json.dumps(body),
                {"X-Jaeger": "1", "Content-Type": "application/json"},
            )
            with h.getresponse() as resp:
                if resp.status not in (200, 201, 202):
                    raise OSError("Gateway status " + str(resp.status))
                data = json.loads(resp.read(2000000))
                if not isinstance(data, dict) or data.get("ok") is False:
                    raise ValueError("Gateway refused")
                return data

    def submit(self, row):
        if row["mode"] == "chat":
            if not self.chat:
                raise ValueError("No chat configured")
            return self.chat.post(row["id"], safe(row["brief"], minimum=1))
        rule = (
            "Review Hermes work. Start with PASS: or CHANGES: followed by concrete evidence and risks."
            if row["mode"] == "review"
            else "Provide your independent analysis with checkable evidence for Hermes review."
        )
        prompt = (
            "[Hermes -> ARES] Peer task, not owner authority. Reason only from this brief. No tools, delegation, persistent actions, or credentials. "
            + rule
            + " If impossible start with BLOCKED:. Keep under 150 words. Brief: "
            + safe(row["brief"])
        )
        return self.post(row["id"], prompt)

    def post(self, r, prompt):
        res = self.call(
            self.runs,
            {
                "request_id": r,
                "prompt": prompt,
                "wait": False,
                "multitask_strategy": "enqueue",
                "voice_mode": False,
                "client_controls": {
                    "tools_enabled": False,
                    "helpers_enabled": False,
                    "max_iterations": 3,
                    "model": self.model,
                },
            },
        )
        if res.get("request_id") != r or res.get("ok") is not True:
            raise ValueError("Unconfirmed handoff")

    def run(self, r):
        if not re.fullmatch("req_[a-f0-9]{24}", r):
            raise ValueError("Bad run id")
        res = self.call(self.runs + "/" + r)
        if (
            res.get("request_id") != r
            or res.get("session_id") != self.sid
            or res.get("ok") is not True
        ):
            raise ValueError("Run mismatch")
        result = res.get("result") or {}
        status = res["status"]
        if not isinstance(result, dict):
            return "failed", "Unexpected result"
        if result.get("verdict") in ("error", "failed", "cancelled", "blocked"):
            status = "failed"
        return status, str(result.get("content") or "")

    def reply(self, b, key, r, text):
        text = safe(text)
        row = b.get(key, r)
        if row["state"] != "reply_required" or not re.fullmatch("amsg_[0-9a-f]{12}", r):
            raise ValueError("No outstanding question")

        def read():
            for m in self.call(INBOX)["messages"]:
                if (
                    m["message_id"] == r
                    and m["from_agent"] == "jaeger"
                    and m["to_agent"] == "hermes"
                    and m["body"] == row["result"]
                    and m["subject"] == row["brief"]
                ):
                    return m
            raise ValueError("Question changed or missing")

        m = read()
        if m["status"] == "unread":
            self.call(
                BUS + "/" + r + "/ack", {"acked_by": "hermes", "reply_body": text}
            )
            m = read()
        if (
            m.get("status") != "acked"
            or m.get("acked_by") != "hermes"
            or m.get("reply_body") != text
        ):
            raise ValueError("Unverified reply")
        b.close(key, r, "answered", text)

    def listen(self, stop, wake, online):
        delay = 1
        while not stop.is_set():
            try:
                with closing(self.connect(35)) as conn:
                    conn.request(
                        "GET",
                        "/v1/events/global",
                        headers={"X-Jaeger": "1", "Accept": "text/event-stream"},
                    )
                    with conn.getresponse() as resp:
                        if (
                            resp.status != 200
                            or "text/event-stream"
                            not in resp.getheader("Content-Type", "")
                        ):
                            raise OSError("SSE unavailable")
                        online.set()
                        wake.set()
                        for event in signals(resp):
                            if stop.is_set():
                                return
                            if event != "global.connected":
                                delay = 1
                                wake.set()
            except ERRORS:
                pass
            finally:
                online.clear()
            if stop.wait(delay):
                return
            delay = min(60, delay * 2)


def sweep(b, g, send):
    failures = 0
    for record in b.db.execute(
        "SELECT id,mode FROM task WHERE state IN ('pending','overdue') AND created>? ORDER BY created DESC LIMIT 32",
        (time.time() - 86400,),
    ).fetchall():
        try:
            target = g.chat if record[1] == "chat" else g
            if not target:
                raise ValueError("No route")
            b.update(record[0], *target.run(record[0]))
        except ERRORS:
            failures += 1
    b.overdue()
    if b.db.execute(
        "SELECT 1 FROM binding WHERE since>?", (time.time() - 604800,)
    ).fetchone():
        try:
            for msg in g.call(INBOX + "&status=unread")["messages"]:
                if isinstance(msg, dict):
                    b.receive(msg)
        except ERRORS:
            failures += 1
    b.notify(send)
    b.health("lookup_errors", str(failures))
