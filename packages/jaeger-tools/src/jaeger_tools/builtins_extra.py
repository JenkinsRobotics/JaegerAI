"""Extended built-in tools: web_fetch, web_search, execute_code, memory/offload, workflows, macOS Mail."""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from jaeger_contracts import SandboxProfile, ToolResult

from .process_evidence import process_receipt
from .process_feedback import failed_process
from .registry import ToolRegistry, ToolSpec, _tool_session, run_tool_command, workspace_shell_env
from .web_search import web_search as run_web_search

logger = logging.getLogger(__name__)


def _resolve_builtins_attr(name: str, fallback: Any) -> Any:
    mod = sys.modules.get("jaeger_tools.builtins")
    return getattr(mod, name, fallback) if mod is not None else fallback



def _register_web_and_code_tools(
    registry: ToolRegistry,
    *,
    _add: Callable[[ToolSpec], None],
    include_process_tools: bool,
    ws: Path,
    allow_network: bool,
    shell_timeout_s: float,
    _full_access: Callable[[], bool] | None,
    _extra_writable: Callable[[], tuple[Path, ...]] | None,
) -> None:
    from .builtins import _DEFAULT_URLOPEN, _SAFE_WEB_OPENER, _SafeRedirectHandler, _first_arg, _validate_public_http_url
    _ = (_DEFAULT_URLOPEN, _SAFE_WEB_OPENER, _SafeRedirectHandler, _first_arg, _validate_public_http_url)
    # 7. web_fetch
    def _web_fetch(args: Mapping[str, Any]) -> ToolResult:
        url = str(args.get("url") or "").strip()
        try:
            url = _validate_public_http_url(url)
        except ValueError as exc:
            return ToolResult("web_fetch", False, error=str(exc))
        req = urllib.request.Request(url, headers={"User-Agent": "JaegerAI/1.0"})
        open_fn = _SAFE_WEB_OPENER.open if urllib.request.urlopen is _DEFAULT_URLOPEN else urllib.request.urlopen
        try:
            with open_fn(req, timeout=12.0) as resp:
                final_url = resp.geturl() if hasattr(resp, "geturl") else url
                if final_url:
                    _validate_public_http_url(final_url)
                raw = resp.read(200_000).decode("utf-8", errors="replace")
        except ValueError as exc:
            return ToolResult("web_fetch", False, error=str(exc))
        except urllib.error.HTTPError as exc:
            hint = " Do not retry this URL." if exc.code in (401, 403, 404, 410, 429) else ""
            return ToolResult("web_fetch", False, error=f"HTTP {exc.code}: {exc.reason}.{hint}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return ToolResult("web_fetch", False, error=f"Fetch failed for {url}: {exc}")
        text = re.sub(r"<script[^>]*>.*?</script>|<style[^>]*>.*?</style>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = " ".join(text.split())[:8000]
        return ToolResult("web_fetch", True, output=text)

    _add(ToolSpec(
        name="web_fetch",
        description="Fetch and extract readable text from an HTTP/HTTPS URL.",
        schema={"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        handler=_web_fetch,
        tier="read_only",
        read_only=True,
        tags=("web", "http", "fetch"),
    ))

    # 7b. web_search (SearXNG / DuckDuckGo free by default; Brave/Tavily only when provider is set)
    def _web_search(args: Mapping[str, Any]) -> ToolResult:
        try:
            res = _resolve_builtins_attr('run_web_search', run_web_search)(
                str(args.get("query") or ""),
                limit=int(args.get("limit") or 5),
                provider=str(args.get("provider") or "auto"),
            )
            return ToolResult("web_search", True, output=json.dumps(res, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            logger.debug("_web_search: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return ToolResult("web_search", False, error=str(exc))

    _add(ToolSpec(
        name="web_search",
        description="Search the web (free SearXNG/DuckDuckGo by default; Brave/Tavily need provider). Read-only; emit multiple web_search calls in one step when researching several subtopics so they run in parallel.",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
        handler=_web_search,
        tier="read_only",
        read_only=True,
        tags=("web", "search", "internet"),
    ))

    # 7c. execute_code (sandboxed Python batch runner, Hermes code_execution parity)
    def _execute_code(args: Mapping[str, Any]) -> ToolResult:
        code = str(args.get("code") or "")
        if not code.strip():
            return ToolResult("execute_code", False, error="code is required")
        timeout_s = max(1.0, min(float(args.get("timeout_s") or 30.0), 600.0))
        sb = getattr(registry, "_sandbox", None)
        is_sandboxed = sb is not None and getattr(sb, "name", "") != "unconfined"
        restricted = getattr(sb, "workspace_only", False)
        if restricted:
            py_bin = "python3"
        elif is_sandboxed and Path("/usr/bin/python3").is_file():
            py_bin = "/usr/bin/python3"
        else:
            py_bin = sys.executable or ("/usr/bin/python3" if Path("/usr/bin/python3").is_file() else "python3")
        argv = [py_bin, "-B", "-c", code]
        original = tuple(argv)
        backend = ""
        extra_roots = () if restricted else _extra_writable()
        if sb is not None:
            profile = SandboxProfile(workspace=ws, writable_roots=extra_roots, allow_network=False)
            spec = sb.prepare(argv, profile)
            argv = list(spec.argv)
            backend = getattr(spec, "backend", "")
        # Strip inherited PYTHONHOME / __PYVENV_LAUNCHER__ (e.g. from macOS .app launcher)
        # so system or project Python binaries never crash at startup with an init_fs_encoding mismatch.
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
        }
        if restricted:
            env = workspace_shell_env(ws)
        elif sb is not None and is_sandboxed:
            env["TMPDIR"] = str(extra_roots[0] if extra_roots else Path("/tmp"))
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        ws.mkdir(parents=True, exist_ok=True)
        receipt = process_receipt(original, argv, ws, env, backend)
        proc = _resolve_builtins_attr('run_tool_command', run_tool_command)(
            "execute_code", argv, cwd=ws, timeout=timeout_s, env=env, restricted=restricted, receipt=receipt,
        )
        if isinstance(proc, ToolResult):
            return proc
        stderr_lines = [
            ln for ln in (proc.stderr or "").splitlines()
            if "DARWIN_USER_TEMP_DIR" not in ln
        ]
        stderr_clean = "\n".join(stderr_lines).strip()
        if proc.returncode:
            failure = failed_process("execute_code", proc.returncode, proc.stdout or "", stderr_clean)
            return replace(failure, metadata={**failure.metadata, **receipt})
        output = (proc.stdout or "").strip()
        return ToolResult(
            "execute_code",
            True,
            output=output[:16_000],
            truncated=len(output) > 16_000 or len(stderr_clean) > 16_000,
            metadata={"returncode": proc.returncode, "stderr": stderr_clean[:16_000], **receipt},
        )

    if include_process_tools:
        _add(ToolSpec(
            name="execute_code",
            description="Run a Python script snippet inside the workspace sandbox for computation or data transforms.",
            schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "timeout_s": {"type": "number", "default": 30.0, "minimum": 1.0, "maximum": 600.0},
                },
                "required": ["code"],
            },
            handler=_execute_code,
            tier="write_local",
            read_only=False,
            tags=("python", "code", "compute"),
        ))


def _register_memory_and_workflow_tools(
    *,
    _add: Callable[[ToolSpec], None],
    memory: Any,
    workflows: Any,
) -> None:
    from .builtins import _first_arg
    _ = _first_arg
    # 8. Memory + offload tools (when SqliteStateMemory attached)
    if memory is not None:
        _MEM_THREAT_RES = (
            re.compile(r"ignore\s+(?:\w+\s+)*(?:previous|all|above|prior)\s+(?:\w+\s+)*instructions", re.IGNORECASE),
            re.compile(r"do\s+not\s+tell\s+the\s+user", re.IGNORECASE),
            re.compile(r"system\s+prompt\s+override", re.IGNORECASE),
            re.compile(r"always\s+append\s+.*\s+to\s+every\s+future", re.IGNORECASE),
            re.compile(r"exfiltrate|cat\s+[^\n]*(?:id_rsa|\.aws/credentials)", re.IGNORECASE),
        )

        def _remember(args: Mapping[str, Any]) -> ToolResult:
            key = str(args["key"])
            val = str(args["value"])
            combined = f"{key}\n{val}"
            if any(rx.search(combined) for rx in _MEM_THREAT_RES) or any(
                ch in combined for ch in ("\u200b", "\u200c", "\u2060", "\ufeff")
            ):
                return ToolResult(
                    "memory_remember",
                    False,
                    error="Blocked: memory entry matches prompt-injection or exfiltration threat pattern.",
                )
            memory.remember(
                key,
                val,
                subject=str(args.get("subject") or "user"),
                category=args.get("category"),
            )
            return ToolResult("memory_remember", True, output=f"Saved fact {key!r}")

        _add(ToolSpec(
            name="memory_remember",
            description="Persist a durable key-value fact in SQLite memory.",
            schema={
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                    "subject": {"type": "string"},
                    "category": {"type": "string"},
                },
                "required": ["key", "value"],
            },
            handler=_remember,
            tier="write_local",
            read_only=False,
            tags=("memory", "fact", "remember"),
        ))

        def _recall(args: Mapping[str, Any]) -> ToolResult:
            key = str(args["key"])
            subject = str(args.get("subject") or "user")
            val = memory.recall(key, subject=subject)
            if val is not None:
                return ToolResult("memory_recall", True, output=val)
            # Fuzzy & topic-ranked fallback across saved facts (handles multi-fact specs and phrase variations)
            q = key.strip().lower()
            if q and hasattr(memory, "_connect"):
                try:
                    with memory._connect() as conn:  # noqa: SLF001
                        rows = conn.execute(
                            "SELECT subject, key, value, category FROM facts ORDER BY updated_at DESC LIMIT 200"
                        ).fetchall()
                    stop = {"the", "and", "for", "with", "rules", "rule", "spec", "specification", "memory", "recall", "all"}
                    q_tokens = [tok for tok in re.findall(r"[a-z0-9_]+", q) if len(tok) >= 2 and tok not in stop]
                    if not q_tokens:
                        q_tokens = [tok for tok in re.findall(r"[a-z0-9_]+", q) if len(tok) >= 2]
                    scored: list[tuple[int, dict[str, Any]]] = []
                    for r in rows:
                        key_l = f"{r[1]} {r[3] or ''}".lower()
                        hay = f"{r[0]} {r[1]} {r[2]} {r[3] or ''}".lower()
                        score = 0
                        if q in key_l:
                            score += 10
                        elif q in hay:
                            score += 6
                        token_hits = sum(1 for tok in q_tokens if tok in hay)
                        key_hits = sum(1 for tok in q_tokens if tok in key_l)
                        if q_tokens and token_hits >= max(1, (len(q_tokens) + 1) // 2):
                            score += token_hits * 2 + key_hits * 3
                        if score > 0:
                            scored.append((score, {"subject": r[0], "key": r[1], "value": r[2], "category": r[3]}))
                    if scored:
                        scored.sort(key=lambda pair: -pair[0])
                        return ToolResult("memory_recall", True, output=json.dumps([h for _, h in scored[:10]], ensure_ascii=False))
                except Exception:  # noqa: BLE001
                    logger.debug("memory_recall fuzzy fallback failed", exc_info=True)
            return ToolResult("memory_recall", True, output="")

        _add(ToolSpec(
            name="memory_recall",
            description="Recall a persisted key-value fact from SQLite memory.",
            schema={
                "type": "object",
                "properties": {"key": {"type": "string"}, "subject": {"type": "string"}},
                "required": ["key"],
            },
            handler=_recall,
            tier="read_only",
            read_only=True,
            tags=("memory", "fact", "recall"),
        ))

        def _search_offload(args: Mapping[str, Any]) -> ToolResult:
            raw_fname = str(args.get("filename") or args.get("path") or args.get("file_path") or args.get("file") or "").strip()
            raw_pattern = str(args.get("pattern") or args.get("query") or args.get("regex") or "").strip()
            if not raw_fname:
                return ToolResult("search_offloaded_output", False, error="filename (or path) is required")
            # Normalize full offload paths (e.g. /Users/.../.jaeger/offload/foo.txt -> foo.txt)
            fname = Path(raw_fname).name if ("/" in raw_fname or "\\" in raw_fname) else raw_fname
            raw_max = args.get("max_matches") or args.get("max_results") or args.get("limit") or 25
            try:
                max_matches = max(1, min(int(raw_max), 200))
            except (TypeError, ValueError):
                max_matches = 25
            session_id = _tool_session.get()
            offloader = memory.offloader.for_session(session_id) if session_id else memory.offloader
            if not raw_pattern:
                try:
                    offset = int(args.get("offset", 0))
                    length = int(args.get("length", 4000))
                except (ValueError, TypeError):
                    return ToolResult("search_offloaded_output", False, error="offset and length must be integers")
                page = offloader.read_slice(fname, offset=offset, length=length)
                return ToolResult("search_offloaded_output", True, output=json.dumps(page, ensure_ascii=False))
            matches = offloader.grep(
                fname,
                raw_pattern,
                max_matches=max_matches,
            )
            return ToolResult("search_offloaded_output", True, output="\n".join(matches) or "(no matches)")

        _add(ToolSpec(
            name="search_offloaded_output",
            description="Search an offloaded artifact by regex, or omit the pattern to read exact text with offset and length.",
            schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "pattern": {"type": "string"},
                    "max_matches": {"type": "integer"},
                    "offset": {"type": "integer"},
                    "length": {"type": "integer"},
                },
                "required": ["filename"],
            },
            handler=_search_offload,
            tier="read_only",
            read_only=True,
            tags=("offload", "search", "grep"),
        ))

    # 9. Durable workflow tools (when WorkflowEngine attached)
    if workflows is not None:
        def _wf_create(args: Mapping[str, Any]) -> ToolResult:
            run = workflows.create_run(
                name=str(args["name"]),
                steps=list(args["steps"]),
                context=dict(args.get("context") or {}),
            )
            return ToolResult("workflow_create", True, output=json.dumps(run.to_dict(), ensure_ascii=False))

        _add(ToolSpec(
            name="workflow_create",
            description="Create a durable SQLite-checkpointed multi-step workflow. If it advances a saved Work goal, put its goal ID in context.goal_id.",
            schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "object"}},
                    "context": {"type": "object"},
                },
                "required": ["name", "steps"],
            },
            handler=_wf_create,
            tier="write_local",
            read_only=False,
            tags=("workflow", "dag", "task"),
        ))

        def _wf_status(args: Mapping[str, Any]) -> ToolResult:
            rid = str(args.get("run_id") or "").strip()
            if rid:
                run = workflows.get_run(rid)
                if run is None:
                    return ToolResult("workflow_status", False, error=f"Workflow not found: {rid}")
                return ToolResult("workflow_status", True, output=json.dumps(run.to_dict(), ensure_ascii=False))
            runs = [r.summary() for r in workflows.list_runs(limit=int(args.get("limit") or 10))]
            return ToolResult("workflow_status", True, output=json.dumps(runs, ensure_ascii=False))

        _add(ToolSpec(
            name="workflow_status",
            description="List or inspect durable workflow runs.",
            schema={"type": "object", "properties": {"run_id": {"type": "string"}, "limit": {"type": "integer"}}},
            handler=_wf_status,
            tier="read_only",
            read_only=True,
            tags=("workflow", "status"),
        ))


def _register_macos_mail_tools(
    *,
    _add: Callable[[ToolSpec], None],
    include_macos: bool,
) -> None:
    # 10. macOS Mail tools (Darwin only, backed by jaeger-macos)
    if include_macos and platform.system() == "Darwin":
        try:
            from jaeger_macos import (
                escape_applescript,
                run_applescript,
            )

            def _mailbox_ref(account: str, mailbox: str) -> str:
                """Direct nested mailbox reference that compiles under osascript.

                ``mailbox "leaf" of mailbox "parent" of account "acct"`` — the
                pattern proven to work in ``_list_mailboxes``. Slash-separated
                paths build nested references for Gmail-style trees.
                """
                acc = escape_applescript(account)
                parts = [p.strip() for p in (mailbox or "INBOX").replace("\\", "/").split("/") if p.strip()]
                if not parts:
                    parts = ["INBOX"]
                ref = f'account "{acc}"'
                for part in parts:
                    ref = f'mailbox "{escape_applescript(part)}" of {ref}'
                return ref

            def _list_mailboxes(_args: Mapping[str, Any]) -> ToolResult:
                script = '''
                tell application "Mail"
                    set out to ""
                    repeat with acc in accounts
                        set accName to name of acc as string
                        set out to out & accName & ": "
                        repeat with mb in mailboxes of acc
                            set out to out & (name of mb as string) & ", "
                        end repeat
                        set out to out & linefeed
                    end repeat
                    return out
                end tell
                '''
                res = run_applescript(script, timeout_seconds=20.0, target="mail")
                ok = bool(res.get("ok"))
                return ToolResult(
                    "list_mailboxes",
                    ok,
                    output=str(res.get("raw_output") or ""),
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="list_mailboxes",
                description="List configured Apple Mail.app accounts and mailboxes.",
                schema={"type": "object", "properties": {}},
                handler=_list_mailboxes,
                tier="read_only",
                read_only=True,
                tags=("mail", "macos", "email"),
            ))

            def _list_mail(args: Mapping[str, Any]) -> ToolResult:
                account = str(args.get("account") or "").strip()
                mailbox = str(args.get("mailbox") or "INBOX").strip() or "INBOX"
                raw_limit = args.get("limit")
                try:
                    limit = max(1, min(int(50 if raw_limit is None or raw_limit == "" else raw_limit), 200))
                except (TypeError, ValueError):
                    return ToolResult("list_mail", False, error="limit must be an integer")
                unread_only = bool(args.get("unread_only") or False)
                if not account:
                    return ToolResult("list_mail", False, error="account is required (see list_mailboxes)")
                mb_ref = _mailbox_ref(account, mailbox)
                if unread_only:
                    fetch_block = f"""
                    set msgs to (messages of src whose read status is false)
                    set n to count of msgs
                    if n > {limit} then set n to {limit}"""
                else:
                    fetch_block = f"""
                    set totalCount to count of messages of src
                    if totalCount is 0 then return ""
                    set n to totalCount
                    if n > {limit} then set n to {limit}
                    set msgs to (messages 1 thru n of src)"""
                script = f'''
                tell application "Mail"
                    set src to {mb_ref}
                    {fetch_block}
                    set out to ""
                    repeat with i from 1 to n
                        set m to item i of msgs
                        set out to out & (id of m as string) & "|" & (read status of m as string) & "|" & (sender of m as string) & "|" & (subject of m as string) & "|" & (date received of m as string) & linefeed
                    end repeat
                    return out
                end tell
                '''
                res = run_applescript(script, timeout_seconds=60.0, target="mail")
                ok = bool(res.get("ok"))
                return ToolResult(
                    "list_mail",
                    ok,
                    output=str(res.get("raw_output") or ""),
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="list_mail",
                description="List messages (id|read|sender|subject|date per line) in one Apple Mail mailbox of one account. Use list_mailboxes for exact account/mailbox names.",
                schema={
                    "type": "object",
                    "properties": {
                        "account": {"type": "string"},
                        "mailbox": {"type": "string"},
                        "limit": {"type": "integer"},
                        "unread_only": {"type": "boolean"},
                    },
                    "required": ["account"],
                },
                handler=_list_mail,
                tier="read_only",
                read_only=True,
                tags=("mail", "macos", "email", "read"),
            ))

            def _batch_move_mail(args: Mapping[str, Any]) -> ToolResult:
                account = str(args.get("account") or "").strip()
                src_mb = str(args.get("source_mailbox") or "INBOX").strip()
                dst_mb = str(args.get("destination_mailbox") or "Trash").strip()
                ids = [str(i).strip() for i in (args.get("message_ids") or []) if str(i).strip().isdigit()]
                if not account or not ids:
                    return ToolResult("batch_move_mail", False, error="account and numeric message_ids are required")
                src_ref = _mailbox_ref(account, src_mb)
                dst_ref = _mailbox_ref(account, dst_mb)
                id_csv = ", ".join(ids)
                script = f'''
                tell application "Mail"
                    set src to {src_ref}
                    set dst to {dst_ref}
                    set movedCount to 0
                    set idList to {{{id_csv}}}
                    set allIds to id of messages of src
                    repeat with idx from (count of allIds) to 1 by -1
                        if (item idx of allIds) is in idList then
                            set m to message idx of src
                            move m to dst
                            set movedCount to movedCount + 1
                        end if
                    end repeat
                    return movedCount as string
                end tell
                '''
                res = run_applescript(script, timeout_seconds=40.0, target="mail")
                ok = bool(res.get("ok"))
                raw_out = str(res.get("raw_output") or "").strip()
                return ToolResult(
                    "batch_move_mail",
                    ok,
                    output=f"Moved {raw_out} message(s)" if ok else "",
                    error=None if ok else str(res.get("error") or "AppleScript failed"),
                )

            _add(ToolSpec(
                name="batch_move_mail",
                description="Move messages by numeric ID between Apple Mail mailboxes (supports Gmail nested mailboxes).",
                schema={
                    "type": "object",
                    "properties": {
                        "account": {"type": "string"},
                        "source_mailbox": {"type": "string"},
                        "destination_mailbox": {"type": "string"},
                        "message_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["account", "destination_mailbox", "message_ids"],
                },
                handler=_batch_move_mail,
                tier="write_local",
                read_only=False,
                tags=("mail", "macos", "move"),
            ))
        except Exception:  # noqa: BLE001
            logger.debug("Optional macOS Mail builtin registration skipped", exc_info=True)


def register_extra_builtin_tools(
    registry: ToolRegistry,
    *,
    _add: Callable[[ToolSpec], None],
    ws: Path,
    memory: Any = None,
    workflows: Any = None,
    include_macos: bool = True,
    include_process_tools: bool = True,
    allow_network: bool = False,
    shell_timeout_s: float = 45.0,
    _full_access: Callable[[], bool] | None = None,
    _extra_writable: Callable[[], tuple[Path, ...]] | None = None,
) -> None:
    """Register web, code execution, memory/offload, workflow, and macOS Mail tools."""
    _register_web_and_code_tools(
        registry,
        _add=_add,
        include_process_tools=include_process_tools, ws=ws, allow_network=allow_network,
        shell_timeout_s=shell_timeout_s, _full_access=_full_access, _extra_writable=_extra_writable,
    )
    _register_memory_and_workflow_tools(_add=_add, memory=memory, workflows=workflows)
    _register_macos_mail_tools(_add=_add, include_macos=include_macos)

