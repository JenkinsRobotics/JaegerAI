#!/usr/bin/env python3
"""Build Jaeger-ready ZIPs from allowlisted local transcript sources, without opening app auth stores."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

MAX_FILE = 256 * 1024**2
MAX_LINE = 16 * 1024**2
MAX_SHARD = 96 * 1024**2
SECRET = re.compile(
    r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?-----END [^-\n]*PRIVATE KEY-----"
    r"|\b(?:sk-(?:ant-|proj-)?[\w-]{20,}|AIza[\w-]{32,}|(?:gh[opurs]_|github_pat_|xox[baprs]-)[\w-]{18,}|AKIA[A-Z0-9]{16})\b"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/-]{12,}=*"
    r"|(?im:\b(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret)"
    r"[\"']?[ \t]*[:=][ \t]*[\"']?[^\s\"',;]{6,})",
    re.S,
)
ROLES = {"user": "user", "human": "user", "assistant": "assistant", "gemini": "assistant",
         "model": "assistant", "ai": "assistant", "artifact": "artifact"}
LOCAL = ("codex", "claude-code", "claude-desktop", "gemini-cli", "antigravity", "cursor", "ares", "grok", "opencode")


def stamp(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value / 1000 if value > 10**11 else value
        if isinstance(value, str):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def parts(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(p if isinstance(p, str) else p["text"] for p in value
                         if isinstance(p, str) or isinstance(p, dict) and
                         p.get("type", "text") in ("text", "input_text", "output_text") and isinstance(p.get("text"), str))
    return ""


def permitted(root, file):
    return file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(root.resolve())


class Collection:
    def __init__(self, home, provider):
        self.home, self.provider = home, provider
        self.counts = Counter()
        self.histories = {}

    def files(self, directory, pattern):
        root = self.home / directory
        for f in sorted(root.glob(pattern)):
            if f.resolve().is_relative_to(self.home.resolve()) and permitted(root, f):
                self.counts["files_seen"] += 1
                if f.stat().st_size <= MAX_FILE:
                    yield f
                else:
                    self.counts["files_too_large"] += 1

    def read_json(self, f):
        try:
            return json.loads(f.read_bytes())
        except (OSError, UnicodeError, ValueError, RecursionError):
            self.counts["unreadable"] += 1
            return None

    def lines(self, f):
        try:
            with f.open("rb") as stream:
                while line := stream.readline(MAX_LINE + 1):
                    if len(line) > MAX_LINE:
                        self.counts["oversized_rows"] += 1
                        while line and not line.endswith(b"\n"):
                            line = stream.readline(MAX_LINE + 1)
                        continue
                    try:
                        d = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        self.counts["invalid_rows"] += 1
                        continue
                    if isinstance(d, dict):
                        yield d
        except OSError:
            self.counts["unreadable"] += 1

    def safe(self, s):
        result, hits = SECRET.subn("[credential redacted]", s.replace("\x00", ""))
        self.counts["redactions"] += hits
        return result

    def add(self, sid, records, title="", created=None, updated=None):
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,240}", sid):
            self.counts["invalid_ids"] += 1
            return
        mapping, aliases = {}, {}
        parent = None
        first = last = None
        for raw_id, raw_parent, role, at, text in records:
            if raw_parent is not None:
                parent = aliases.get(raw_parent) if isinstance(raw_parent, str) else None
            if isinstance(raw_id, str):
                aliases[raw_id] = parent
            if not isinstance(role, str):
                continue
            role = ROLES.get(role.lower())
            if role is None or not text.strip():
                continue
            when = stamp(at)
            if when:
                first = min(first or when, when)
                last = max(last or when, when)
            node = raw_id if isinstance(raw_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,240}", raw_id) else str(len(mapping) + 1)
            if node in mapping:
                continue
            text = self.safe(text)
            mapping[node] = {"parent": parent, "children": [], "message": {"author": {"role": role},
                              "create_time": when, "content": {"parts": [text]}}}
            if parent is not None:
                mapping[parent]["children"].append(node)
            if isinstance(raw_id, str):
                aliases[raw_id] = node
            parent = node
        if not mapping:
            return
        name = self.safe(title)[:180] if isinstance(title, str) else ""
        if not name:
            name = next((m["message"]["content"]["parts"][0].strip().split("\n", 1)[0][:120] for m in mapping.values()
                         if m["message"]["author"]["role"] == "user"), self.provider + " conversation")
        current = next(reversed(mapping))
        normalized = {"id": sid, "title": name, "create_time": stamp(created) or first,
                      "update_time": stamp(updated) or last, "current_node": current, "mapping": mapping}
        prior = self.histories.get(sid)
        if prior and (len(prior["mapping"]), prior["update_time"] or 0) >= (len(mapping), normalized["update_time"] or 0):
            return
        self.histories[sid] = normalized

    def codex(self):
        for directory in (".codex/sessions", ".codex/archived_sessions"):
            for f in self.files(directory, "**/rollout-*.jsonl"):
                meta, records = {}, []
                for row in self.lines(f):
                    d = row.get("payload")
                    if not isinstance(d, dict):
                        continue
                    if row.get("type") == "session_meta":
                        meta = d
                    if row.get("type") == "response_item" and d.get("type") == "message":
                        content = parts(d.get("content"))
                        if not content.lstrip().startswith(("<environment_context>", "<INSTRUCTIONS>")):
                            records.append((None, None, d.get("role"), row.get("timestamp"), content))
                self.add(meta.get("id"), records, created=meta.get("timestamp"))

    def _claude(self, directory, pattern):
        for f in self.files(directory, pattern):
            if not re.fullmatch(r"(?:local_)?[a-fA-F0-9-]{36}", f.stem):
                continue
            records, title, sid = [], "", None
            for row in self.lines(f):
                d = row.get("message")
                sid = row.get("sessionId") or sid
                if row.get("type") in ("ai-title", "custom-title"):
                    title = row.get("customTitle") or row.get("aiTitle") or title
                if isinstance(row.get("uuid"), str):
                    records.append((row["uuid"], row.get("parentUuid") or "", row.get("type"), row.get("timestamp"),
                                    parts(d.get("content")) if isinstance(d, dict) and not row.get("isMeta") else ""))
            self.add(sid or f.stem, records, title)

    def claude_code(self):
        self._claude(".claude/projects", "*/*.jsonl")

    def claude_desktop(self):
        self._claude("Library/Application Support/Claude/local-agent-mode-sessions", "**/.claude/projects/*/*.jsonl")

    def antigravity(self):
        for app in ("antigravity", "antigravity-ide"):
            directory = f".gemini/{app}/brain"
            for f in self.files(directory, "*/.system_generated/logs/transcript.jsonl"):
                sid = f.parents[2].name
                self.add(sid, [(str(i), None, "user" if d.get("type") == "USER_INPUT" else "assistant",
                               d.get("created_at"), parts(d.get("content"))) for i, d in enumerate(self.lines(f))
                              if d.get("type") in ("USER_INPUT", "PLANNER_RESPONSE")])
            for name in ("implementation_plan.md", "walkthrough.md", "task.md"):
                for f in self.files(directory, f"*/{name}"):
                    if f.stat().st_size > 2 * 1024**2:
                        self.counts["files_too_large"] += 1
                        continue
                    sid = f"{f.parent.name}_{name.removesuffix('.md')}"
                    try:
                        self.add(sid, [(None, None, "artifact", None, f.read_text(encoding="utf-8"))],
                                 name.removesuffix(".md").replace("_", " ").capitalize())
                    except (OSError, UnicodeDecodeError):
                        self.counts["unreadable"] += 1

    def gemini_cli(self):
        for f in self.files(".gemini/tmp", "*/chats/*.json*"):
            seq = self.lines(f) if f.suffix == ".jsonl" else [self.read_json(f)]
            state = {}
            for row in seq:
                if not isinstance(row, dict):
                    continue
                if "sessionId" in row:
                    # A repeated session header starts another snapshot in the journal.
                    state = dict(row)
                patch = row.get("$set")
                if isinstance(patch, dict):
                    state.update(patch)
                incoming = row.get("$push")
                if isinstance(incoming, dict) and "messages" in incoming:
                    patch = incoming["messages"]
                    values = patch.get("$each", []) if isinstance(patch, dict) and "$each" in patch else [patch]
                    state.setdefault("messages", []).extend(values)
            messages = state.get("messages")
            if isinstance(messages, list):
                self.add(state.get("sessionId"), [(m.get("id"), None, m.get("type"), m.get("timestamp"), parts(m.get("content")))
                         for m in messages if isinstance(m, dict)], state.get("summary", ""), state.get("startTime"), state.get("lastUpdated"))

    def ares(self):
        for f in self.files("Library/Application Support/SAM", "conversations/*/conversation.json"):
            d = self.read_json(f)
            if not isinstance(d, dict) or not isinstance(d.get("messages"), list):
                continue
            self.add(d.get("id"), [(m.get("id"), None, "user" if m.get("isFromUser") is True else "assistant", m.get("timestamp"),
                     parts(m.get("content"))) for m in d["messages"] if isinstance(m, dict)
                     and not (m.get("isToolMessage") or m.get("isSystemGenerated"))],
                     d.get("title"), d.get("created"), d.get("updated"))

    def grok(self):
        for directory in ("Desktop", "Documents", "Downloads", "Documents/Archives/Chat-Exports"):
            for f in self.files(directory, "Grok-Conversation-Export*/raw/*/chat_history.jsonl"):
                summary = f.with_name("summary.json")
                d = self.read_json(summary) if permitted(f.parent, summary) and summary.stat().st_size <= MAX_FILE else {}
                d = d if isinstance(d, dict) else {}
                self.add(f.parent.name, [(None, None, m.get("role") or m.get("type"), m.get("timestamp") or m.get("created_at"),
                                         parts(m.get("content"))) for m in self.lines(f) if not m.get("synthetic_reason")],
                         d.get("title"), d.get("created_at"), d.get("updated_at"))

    def cursor(self):
        for f in self.files(".cursor/projects", "*/agent-transcripts/**/*.jsonl"):
            records = []
            for row in self.lines(f):
                msg = row.get("message")
                if isinstance(msg, dict):
                    records.append((None, None, row.get("role"), row.get("timestamp"), parts(msg.get("content"))))
            self.add(f.stem, records)
        for f in self.files("Library/Application Support/Cursor/User", "globalStorage/state.vscdb"):
            try:
                with sqlite3.connect(f.as_uri() + "?mode=ro", uri=True) as conn:
                    conn.execute("PRAGMA query_only=ON")
                    ids = {key.removeprefix("composerData:") for key, in conn.execute(
                        "SELECT key FROM cursorDiskKV WHERE key GLOB 'composerData:*'")}
                    ids.update(key.split(":")[1] for key, in conn.execute(
                        "SELECT key FROM cursorDiskKV WHERE key GLOB 'bubbleId:*:*'"))
                    for sid in sorted(ids):
                        if not re.fullmatch(r"[\w-]{1,240}", sid):
                            continue
                        match = conn.execute("SELECT value FROM cursorDiskKV WHERE key=?", ("composerData:" + sid,)).fetchone()
                        d = json.loads(match[0]) if match else {}
                        order = {b.get("bubbleId"): i for i, b in enumerate(d.get("fullConversationHeadersOnly") or []) if isinstance(b, dict)}
                        messages = []
                        for _, raw in conn.execute("SELECT key,value FROM cursorDiskKV WHERE key GLOB ?", (f"bubbleId:{sid}:*",)):
                            b = json.loads(raw)
                            if b.get("type") in (1, 2):
                                messages.append((b.get("bubbleId"), None, "user" if b["type"] == 1 else "assistant",
                                                 b.get("createdAt"), parts(b.get("text"))))
                        messages.sort(key=lambda m: (order.get(m[0], len(order)), stamp(m[3]) or 0))
                        self.add(sid, messages, d.get("name"), d.get("createdAt"), d.get("lastUpdatedAt"))
            except (sqlite3.Error, ValueError, TypeError, OSError):
                self.counts["unreadable"] += 1

    def opencode(self):
        for f in self.files(".local/share/opencode", "opencode.db"):
            try:
                with sqlite3.connect(f.as_uri() + "?mode=ro", uri=True) as conn:
                    conn.execute("PRAGMA query_only=ON")
                    for sid, title, created, updated in conn.execute("SELECT id,title,time_created,time_updated FROM session"):
                        messages = []
                        for mid, when, data in conn.execute("SELECT id,time_created,data FROM message WHERE session_id=? ORDER BY time_created,id", (sid,)):
                            msg = json.loads(data)
                            if msg.get("role") not in ("user", "assistant"):
                                continue
                            text = "\n".join(d["text"] for data, in conn.execute(
                                "SELECT data FROM part WHERE message_id=? ORDER BY time_created,id", (mid,))
                                if (d := json.loads(data)).get("type") == "text" and isinstance(d.get("text"), str)
                                and not (d.get("synthetic") or d.get("ignored")))
                            messages.append((mid, None, msg["role"], when, text))
                        self.add(sid, messages, title, created, updated)
            except (sqlite3.Error, ValueError, TypeError, OSError):
                self.counts["unreadable"] += 1

    def write(self, path):
        with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            shard, chunks, size = 0, [], 2
            def flush():
                nonlocal shard, chunks, size
                if chunks:
                    archive.writestr(f"jaeger-local-{self.provider}-{shard:04}.json", b"[" + b",".join(chunks) + b"]")
                    shard += 1
                    chunks, size = [], 2
            for entry in self.histories.values():
                row = json.dumps(entry, ensure_ascii=True, separators=(",", ":")).encode()
                if len(row) + 2 > MAX_SHARD:
                    self.counts["conversations_too_large"] += 1
                    continue
                if size + len(row) + 1 > MAX_SHARD:
                    flush()
                chunks.append(row)
                size += len(row) + 1
            flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Private destination for the history ZIPs and receipt.")
    parser.add_argument("--source", action="append", choices=LOCAL, help="Collect selected providers instead of all supported local sources.")
    parser.add_argument("--index", action="store_true", help="Also index ZIPs in a separate Gateway database inside the output directory.")
    args = parser.parse_args()
    os.umask(0o077)
    output = args.output.expanduser().resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if output.stat().st_mode & 0o077:
        parser.error("output directory must not permit group or public access")
    receipts = {}
    if args.index:
        from jaeger_gateway import GatewayStore
        from jaeger_gateway.conversation_archive import ConversationArchive
        db = output / "history.sqlite3"
        if db.is_symlink() or db.exists() and db.stat().st_nlink != 1:
            parser.error("refusing to index through a linked database")
        index = ConversationArchive(GatewayStore(db))
    for name in args.source or LOCAL:
        collector = Collection(Path.home(), name)
        getattr(collector, name.replace("-", "_"))()
        if not collector.histories:
            receipts[name] = {"conversations": 0, "messages": 0, **collector.counts}
            continue
        path = output / f"{name}.zip"
        temporary = output / f".{name}.zip.tmp"
        temporary.touch(exist_ok=False)
        try:
            collector.write(temporary)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        receipts[name] = {"file": path.name, "sha256": sha, "conversations": len(collector.histories),
                          "messages": sum(len(x["mapping"]) for x in collector.histories.values()), **collector.counts}
        if args.index:
            audit = index.reconcile(path, preview=True)
            result = index.reconcile(path, preview=False, expected_sha256=audit["sha256"])
            receipts[name].update({k: result[k] for k in ("conversations", "messages", "batch", "added", "revised", "unchanged")})
    report = json.dumps(receipts, indent=2)
    (output / "collection-report.json").write_text(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
