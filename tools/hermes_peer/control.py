"""Local peer review controls. Only explicit assign/review spends model quota."""

import argparse
import json
import os
import time
from pathlib import Path

if __package__:
    from . import link, peer
else:
    import link
    import peer


def main():
    p = argparse.ArgumentParser()
    subs = p.add_subparsers(dest="action", required=True)
    for name in ("bind", "unbind", "status"):
        subs.add_parser(name)
    for name in ("assign", "review"):
        subs.add_parser(name).add_argument("brief")
    for name in ("show", "resolve", "reply", "sync"):
        parser = subs.add_parser(name)
        parser.add_argument("id")
        if name == "resolve":
            parser.add_argument("verdict", choices=["accept", "changes"])
        if name in ("resolve", "reply"):
            parser.add_argument("evidence")
    args = p.parse_args()
    root = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes")) / "jaeger-peer"
    key = peer.route(os.environ.get("HERMES_SESSION_KEY", ""))
    g = link.Gateway(json.loads((root / "settings.json").read_text()))
    b = peer.Board(root)
    act = args.action
    if act == "bind":
        b.bind(key)
    if act == "unbind":
        with b.db:
            b.db.execute("DELETE FROM binding WHERE origin=?", (key,))
    if act in ("status", "bind", "unbind"):
        print(
            json.dumps(
                {
                    "health": [dict(x) for x in b.db.execute("SELECT * FROM health")],
                    "inbox_bound": bool(
                        b.db.execute(
                            "SELECT 1 FROM binding WHERE origin=? AND since>?",
                            (key, time.time() - 604800),
                        ).fetchone()
                    ),
                    "tasks": [
                        dict(x)
                        for x in b.db.execute(
                            "SELECT id,mode,state,wake,created FROM task WHERE origin=? ORDER BY created DESC LIMIT 30",
                            (key,),
                        )
                    ],
                }
            )
        )
        return
    if act in ("assign", "review"):
        r = b.create(key, act, args.brief)
        with b.db:
            b.db.execute("BEGIN IMMEDIATE")
            send = not b.db.execute(
                "SELECT 1 FROM log WHERE id=? AND event='dispatch'", (r,)
            ).fetchone()
            if send:
                b.event(r, "dispatch")
        if send:
            print("Review record:", r, flush=True)
            g.submit(b.get(key, r))
            b.update(r, *g.run(r))
    else:
        r = args.id
        row = b.get(key, r)
        if act == "sync":
            target = g.chat if row["mode"] == "chat" else g
            if not target:
                raise ValueError("No route")
            b.update(r, *target.run(r))
        if act == "reply":
            g.reply(b, key, r, args.evidence)
        if act == "resolve":
            status, text = g.run(r)
            if text.strip()[:5000] != row["result"] or (
                args.verdict == "accept" and status != "completed"
            ):
                raise ValueError("Stale result or run did not complete")
            b.close(key, r, args.verdict, args.evidence)
    row = b.get(key, r)
    del row["origin"]
    row["history"] = [
        dict(x)
        for x in b.db.execute(
            "SELECT event,at FROM log WHERE id=? ORDER BY rowid", (r,)
        )
    ]
    print(json.dumps(row))


if __name__ == "__main__":
    main()
