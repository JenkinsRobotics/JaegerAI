"""File-store adapters for the AI-chat reader: each yields ``RawChat`` objects from one tool's on-disk logs.

``evidence`` records how the format is known: "repo" means the same paths and shapes are
already parsed and tested by scripts/collect_local_ai_history.py; "public-docs" means the
layout comes from the vendor's public documentation/upstream source and still needs a
read-only check on the real Mac before the format is trusted.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

from .ai_chat_model import RawChat, Record, ScanContext
from .base import file_link, iter_json_lines, read_bytes, read_json, text_of, walk_files

APPS = "Library/Application Support"
SKIP_MARKS = ("<environment_context>", "<INSTRUCTIONS>")


def read_codex(ctx: ScanContext) -> Iterator[RawChat]:
    """~/.codex/{sessions,archived_sessions}/**/rollout-*.jsonl: session_meta + response_item messages."""
    for directory in (".codex/sessions", ".codex/archived_sessions"):
        for path in walk_files(ctx.home / directory, "**/rollout-*.jsonl*", ctx.stats):
            if path.suffix == ".zst":
                ctx.stats.skipped("compressed_rollouts_skipped")
                continue
            if not ctx.use(path):
                continue
            meta: dict = {}
            records: list[Record] = []
            for row in iter_json_lines(path, ctx.stats):
                payload = row.get("payload")
                if not isinstance(payload, dict):
                    continue
                if row.get("type") == "session_meta":
                    meta = payload
                elif row.get("type") == "response_item" and payload.get("type") == "message":
                    content = text_of(payload.get("content"))
                    if content.lstrip().startswith(SKIP_MARKS):
                        continue
                    records.append(Record(None, None, payload.get("role"), row.get("timestamp"), content))
            sid = str(meta.get("id") or path.stem)
            yield RawChat(sid, created=meta.get("timestamp"), records=records, link=_link(path, sid), path=path)


def _link(path: Path, anchor: str) -> str:
    return file_link(path, anchor)


def _claude(ctx: ScanContext, directory: str, pattern: str, *, subagent: bool = False) -> Iterator[RawChat]:
    for path in walk_files(ctx.home / directory, pattern, ctx.stats):
        if not ctx.use(path):
            continue
        records: list[Record] = []
        title, sid = "", None
        for row in iter_json_lines(path, ctx.stats):
            message = row.get("message")
            sid = row.get("sessionId") or sid
            if row.get("type") in ("ai-title", "custom-title"):
                title = row.get("customTitle") or row.get("aiTitle") or title
            if isinstance(row.get("uuid"), str):
                text = text_of(message.get("content")) if isinstance(message, dict) and not row.get("isMeta") else ""
                records.append(Record(row["uuid"], row.get("parentUuid") or "", row.get("type"), row.get("timestamp"), text))
        if subagent:
            yield RawChat(f"{sid or path.stem}#{path.stem}", title=title, records=records, link=_link(path, path.stem), path=path,
                          extra={"subagent": True})
        else:
            yield RawChat(sid or path.stem, title=title, records=records, link=_link(path, sid or path.stem), path=path)


def read_claude_code(ctx: ScanContext) -> Iterator[RawChat]:
    """~/.claude/projects/<slug>/<uuid>.jsonl plus <uuid>/subagents/*.jsonl (credential files sit beside them and are skipped)."""
    yield from _claude(ctx, ".claude/projects", "*/*.jsonl")
    yield from _claude(ctx, ".claude/projects", "*/*/subagents/*.jsonl", subagent=True)


def read_claude_desktop(ctx: ScanContext) -> Iterator[RawChat]:
    """Claude Desktop Cowork/Code tab: Claude Code transcripts under local-agent-mode-sessions (and siblings)."""
    for folder in ("local-agent-mode-sessions", "claude-code-sessions", "Claude-3p"):
        base = f"{APPS}/Claude/{folder}"
        yield from _claude(ctx, base, "**/.claude/projects/*/*.jsonl")
        yield from _claude(ctx, base, "**/.claude/projects/*/*/subagents/*.jsonl", subagent=True)


def read_gemini_cli(ctx: ScanContext) -> Iterator[RawChat]:
    """~/.gemini/tmp/<project>/chats/*.json (snapshot) or *.jsonl (journal with $set/$push patches)."""
    for path in walk_files(ctx.home / ".gemini/tmp", "*/chats/*.json*", ctx.stats):
        if not ctx.use(path):
            continue
        seq = iter_json_lines(path, ctx.stats) if path.suffix == ".jsonl" else iter([read_json(path, ctx.stats)])
        state: dict = {}
        for row in seq:
            if not isinstance(row, dict):
                continue
            if "sessionId" in row:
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
        if not isinstance(messages, list):
            continue
        sid = str(state.get("sessionId") or path.stem)
        yield RawChat(sid, title=str(state.get("summary") or ""), created=state.get("startTime"), updated=state.get("lastUpdated"),
                      records=[Record(m.get("id"), None, m.get("type"), m.get("timestamp"), text_of(m.get("content")))
                               for m in messages if isinstance(m, dict)], link=_link(path, sid), path=path)


def read_antigravity(ctx: ScanContext) -> Iterator[RawChat]:
    """~/.gemini/{antigravity,antigravity-ide,antigravity-cli,antigravity-acp}/brain/<id>/ transcripts + plan artifacts."""
    for app in ("antigravity", "antigravity-ide", "antigravity-cli", "antigravity-acp"):
        brain = ctx.home / ".gemini" / app / "brain"
        logs: dict[Path, Path] = {}
        for path in walk_files(brain, "*/.system_generated/logs/transcript.jsonl", ctx.stats):
            logs.setdefault(path.parents[2], path)
        for path in walk_files(brain, "*/.system_generated/logs/transcript_full.jsonl", ctx.stats):
            logs[path.parents[2]] = path
        for path in logs.values():
            if not ctx.use(path):
                continue
            sid = path.parents[2].name
            records = [Record(str(i), None, "user" if row.get("type") == "USER_INPUT" else "assistant", row.get("created_at"),
                             text_of(row.get("content")))
                       for i, row in enumerate(iter_json_lines(path, ctx.stats)) if row.get("type") in ("USER_INPUT", "PLANNER_RESPONSE")]
            yield RawChat(sid, records=records, link=_link(path, sid), path=path)
        for name in ("implementation_plan.md", "walkthrough.md", "task.md"):
            for path in walk_files(brain, f"*/{name}", ctx.stats):
                if not ctx.use(path):
                    continue
                data = read_bytes(path, ctx.stats, cap=2 * 1024**2)
                if data is None:
                    continue
                sid = f"{path.parent.name}_{name.removesuffix('.md')}"
                label = name.removesuffix(".md").replace("_", " ").capitalize()
                yield RawChat(sid, title=label, records=[Record(None, None, "artifact", None, data.decode("utf-8", "replace"))],
                              link=_link(path, sid), path=path, kind="artifact")


def read_grok(ctx: ScanContext) -> Iterator[RawChat]:
    """Grok conversation exports: Grok-Conversation-Export*/raw/<id>/chat_history.jsonl (+ summary.json)."""
    for folder in ("Desktop", "Documents", "Downloads", "Documents/Archives/Chat-Exports"):
        for path in walk_files(ctx.home / folder, "Grok-Conversation-Export*/raw/*/chat_history.jsonl", ctx.stats):
            if not ctx.use(path):
                continue
            summary = read_json(path.with_name("summary.json"), ctx.stats)
            summary = summary if isinstance(summary, dict) else {}
            sid = path.parent.name
            yield RawChat(sid, title=str(summary.get("title") or ""), created=summary.get("created_at"), updated=summary.get("updated_at"),
                          records=[Record(None, None, row.get("role") or row.get("type"), row.get("timestamp") or row.get("created_at"),
                                          text_of(row.get("content"))) for row in iter_json_lines(path, ctx.stats)
                                   if not row.get("synthetic_reason")], link=_link(path, sid), path=path)


def read_ares(ctx: ScanContext) -> Iterator[RawChat]:
    """~/Library/Application Support/{SAM,ARES}/conversations/<uuid>/conversation.json."""
    for app in ("SAM", "ARES"):
        for path in walk_files(ctx.home / APPS / app, "conversations/*/conversation.json", ctx.stats):
            if not ctx.use(path):
                continue
            data = read_json(path, ctx.stats)
            if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
                continue
            sid = str(data.get("id") or path.parent.name)
            yield RawChat(sid, title=str(data.get("title") or ""), created=data.get("created"), updated=data.get("updated"),
                          records=[Record(m.get("id"), None, "user" if m.get("isFromUser") is True else "assistant", m.get("timestamp"),
                                          text_of(m.get("content"))) for m in data["messages"] if isinstance(m, dict)
                                   and not (m.get("isToolMessage") or m.get("isSystemGenerated"))],
                          link=_link(path, sid), path=path)


def _mutate(state: dict, line: dict) -> dict:
    """VS Code chatSessions mutation log: kind 0 full state, 1 set, 2 array push/splice, 3 delete."""
    kind = line.get("kind")
    if kind == 0:
        for key in ("v", "state", "data", "value", "snapshot", "session"):
            if isinstance(line.get(key), dict):
                return dict(line[key])
        return {k: v for k, v in line.items() if k != "kind"}
    keys = line.get("k") or line.get("path") or line.get("key") or []
    keys = keys if isinstance(keys, list) else [keys]
    if not keys or any(type(k) not in (str, int) for k in keys):
        return state
    value = line.get("v", line.get("value"))
    target = state
    for key in keys[:-1]:
        if isinstance(target, list):
            if type(key) is not int or not 0 <= key < len(target):
                return state
            target = target[key]
        elif isinstance(target, dict):
            target = target.setdefault(key, {})
        else:
            return state
    last = keys[-1]
    if isinstance(target, list):
        if type(last) is not int or not 0 <= last < len(target):
            return state
        current = target[last]
    elif isinstance(target, dict):
        current = target.get(last)
    else:
        return state
    if kind == 1:
        target[last] = value
    elif kind == 2:
        items = [] if "v" not in line and "value" not in line else (value if isinstance(value, list) else [value])
        bucket = current if isinstance(current, list) else []
        start = line.get("i", line.get("start", line.get("index", len(bucket))))
        # Compact journals replace the tail at i, including truncation without v.
        count = len(bucket) if "i" in line else line.get("deleteCount", 0)
        if type(start) is int and 0 <= start <= len(bucket) and type(count) is int and count >= 0:
            bucket[start:start + count] = items
            target[last] = bucket
    elif kind == 3 and isinstance(target, dict):
        target.pop(last, None)
    return state


def _vscode_state(path: Path, ctx: ScanContext) -> dict:
    if path.suffix == ".jsonl":
        state: dict = {}
        for line in iter_json_lines(path, ctx.stats):
            state = _mutate(state, line)
        return state
    state = read_json(path, ctx.stats)
    return state if isinstance(state, dict) else {}


def _vscode_records(state: dict) -> list[Record]:
    records: list[Record] = []
    requests = state.get("requests")
    if not isinstance(requests, list):
        return records
    for i, request in enumerate(requests):
        if not isinstance(request, dict):
            continue
        message = request.get("message")
        question = ""
        if isinstance(message, dict):
            question = text_of(message.get("text")) or text_of(message.get("content"))
        answers = []
        for part in request.get("response") or []:
            if isinstance(part, dict):
                answers.append(text_of(part.get("content")) or text_of(part.get("value")) or text_of(part.get("text")))
        at = request.get("timestamp") or request.get("createdAt")
        records.append(Record(f"{i}-user", None, "user", at, question))
        answer = "\n".join(a for a in answers if a)
        if answer:
            records.append(Record(f"{i}-assistant", None, "assistant", at, answer))
    return records


def read_vscode_copilot(ctx: ScanContext) -> Iterator[RawChat]:
    """VS Code Copilot Chat: workspaceStorage chatSessions, copilot-chat transcripts, empty-window and transferred sessions."""
    for edition in ("Code", "Code - Insiders"):
        root = ctx.home / APPS / edition / "User"
        patterns = ("workspaceStorage/*/chatSessions/*.json*", "workspaceStorage/*/GitHub.copilot-chat/transcripts/*.jsonl",
                    "globalStorage/emptyWindowChatSessions/*.json*", "globalStorage/transferredChatSessions/*.json*")
        for pattern in patterns:
            paths = list(walk_files(root, pattern, ctx.stats))
            journals = {path.with_suffix(".jsonl").stem for path in paths if path.suffix == ".jsonl"}
            for path in paths:
                if path.suffix == ".json" and path.stem in journals:
                    ctx.stats["snapshots_shadowed_by_journal"] += 1
                    continue
                if not ctx.use(path):
                    continue
                if path.parent.name == "transcripts" and path.suffix == ".jsonl":
                    records = []
                    for event in iter_json_lines(path, ctx.stats):
                        role = {"user.message": "user", "assistant.message": "assistant"}.get(event.get("type"))
                        data = event.get("data")
                        if role and isinstance(data, dict) and (text := text_of(data.get("content"))):
                            records.append(Record(str(event.get("id") or len(records)), None, role,
                                                  event.get("timestamp"), text))
                    if records:
                        yield RawChat(path.stem, records=records, link=_link(path, path.stem), path=path)
                    continue
                state = _vscode_state(path, ctx)
                sid = str(state.get("sessionId") or path.stem)
                yield RawChat(sid, title=str(state.get("title") or state.get("customTitle") or ""),
                              created=state.get("creationDate") or state.get("createdAt"), records=_vscode_records(state),
                              link=_link(path, sid), path=path)


FILE_TOOLS = (
    ("codex", "repo", read_codex),
    ("claude-code", "repo", read_claude_code),
    ("claude-desktop", "repo", read_claude_desktop),
    ("gemini-cli", "repo", read_gemini_cli),
    ("antigravity", "repo", read_antigravity),
    ("grok", "repo", read_grok),
    ("ares", "repo", read_ares),
    ("vscode-copilot", "public-docs (host format check pending)", read_vscode_copilot),
)

__all__ = ["FILE_TOOLS"]
