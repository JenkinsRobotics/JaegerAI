"""Workspace-scoped tool registry resolution and misc platform tool handlers."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping

from jaeger_contracts import ToolResult
from jaeger_skills import discover_external_agents, import_external_agent
from jaeger_tools import PtySessionManager, ToolRegistry, ToolSpec, register_builtin_tools

from ..platform_tools import register_platform_tools
from .avatar_expression_bridge import avatar_hud_tool
from .predictive_synthesis import predictive_synthesis_context


def workspace_for_session(rt: Any, session_id: str) -> Path:
    """Resolve the IDE/client-selected workspace for this session, falling back safely."""
    session = rt.store.get_session(session_id)
    raw = str((session or {}).get("workspace") or "").strip()
    if not raw:
        return rt.workspace
    candidate = Path(raw).expanduser().resolve()
    return candidate if candidate.is_dir() else rt.workspace


def tools_for_workspace(rt: Any, workspace: Path) -> ToolRegistry:
    """Return a registry whose filesystem and shell handlers are bound to one workspace."""
    resolved = workspace.expanduser().resolve()
    if resolved == rt.workspace:
        return rt.tools
    with rt._session_tool_registries_lock:
        cached = rt._session_tool_registries.get(resolved)
        if cached is not None:
            return cached
        scoped = ToolRegistry(
            workspace=resolved,
            policy=rt.policy,
            sandbox=rt.sandbox,
            autonomy_mode=rt._autonomy_mode,
            approval_handler=rt._request_tool_approval,
            name=f"jaeger_tools:{resolved.name}",
        )
        register_builtin_tools(
            scoped,
            workspace=resolved,
            memory=rt.memory,
            workflows=rt.workflows,
            extra_read_roots=rt._safe_read_roots,
            include_macos=not rt.portable_core,
            include_process_tools=not rt.portable_core,
            allow_network=rt._elevated_mode,
            shell_timeout_s=120.0 if rt._elevated_mode else 45.0,
        )
        for name, spec in rt.tools._tools.items():  # noqa: SLF001
            if name not in scoped._tools and not name.startswith("pty_"):  # noqa: SLF001
                scoped.register(spec)
        if not rt.portable_core:
            pty = PtySessionManager(resolved, sandbox=rt.sandbox)
            rt._session_pty_managers[resolved] = pty

            def _pty_spec(
                name: str,
                description: str,
                schema: Mapping[str, Any],
                handler: Any,
                *,
                read_only: bool = False,
            ) -> None:
                def _wrapped(args: Mapping[str, Any]) -> ToolResult:
                    try:
                        return ToolResult(name, True, output=json.dumps(handler(args), ensure_ascii=False, indent=2))
                    except Exception as exc:  # noqa: BLE001
                        return ToolResult(name, False, error=str(exc))

                scoped.register(ToolSpec(
                    name=name, description=description, schema=schema, handler=_wrapped,
                    read_only=read_only, tier="read_only" if read_only else "write_local", source="jaeger-tools",
                ))

            _pty_spec(
                "pty_start", "Start an interactive PTY command or local background server inside the workspace.",
                {"type": "object", "properties": {"command": {"type": "string"}, "cwd": {"type": "string"},
                 "initial_wait_s": {"type": "number", "default": 0.25}}, "required": ["command"]},
                lambda args: pty.start(str(args["command"]), cwd=args.get("cwd"),
                                       initial_wait_s=float(args.get("initial_wait_s") or 0.25)),
            )
            _pty_spec(
                "pty_send", "Send stdin input to a live interactive PTY session and read new output.",
                {"type": "object", "properties": {"pty_id": {"type": "string"}, "data": {"type": "string"},
                 "enter": {"type": "boolean", "default": True}, "wait_s": {"type": "number", "default": 0.25}},
                 "required": ["pty_id", "data"]},
                lambda args: pty.send(str(args["pty_id"]), str(args["data"]),
                                      enter=bool(args.get("enter", True)), wait_s=float(args.get("wait_s") or 0.25)),
            )
            _pty_spec(
                "pty_read", "Read unread output and status from a live PTY session. Read-only.",
                {"type": "object", "properties": {"pty_id": {"type": "string"},
                 "wait_s": {"type": "number", "default": 0.1}}, "required": ["pty_id"]},
                lambda args: pty.read(str(args["pty_id"]), wait_s=float(args.get("wait_s") or 0.1)),
                read_only=True,
            )
            _pty_spec(
                "pty_stop", "Stop a PTY session cleanly and return final output and exit code.",
                {"type": "object", "properties": {"pty_id": {"type": "string"}}, "required": ["pty_id"]},
                lambda args: pty.stop(str(args["pty_id"])),
            )
        rt._session_tool_registries[resolved] = scoped
        return scoped


def invalidate_session_tool_registries(rt: Any) -> int:
    """Clear cached per-workspace ToolRegistries after execution-mode or MCP changes and sync live PTY sandboxes."""
    with rt._session_tool_registries_lock:
        cleared = len(rt._session_tool_registries)
        rt._session_tool_registries.clear()
        for pty_mgr in rt._session_pty_managers.values():
            if hasattr(pty_mgr, "_sandbox"):
                pty_mgr._sandbox = rt.sandbox  # noqa: SLF001
    return cleared


def register_platform_tools_on(rt: Any) -> None:
    register_platform_tools(rt)


def task_board_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "summary").strip().lower()
    if act == "summary":
        return rt.board.summary()
    if act == "markdown":
        return {"ok": True, "markdown": rt.board.render_markdown()}
    if act == "create":
        card = rt.board.create_card(
            str(args.get("title") or ""),
            column=str(args.get("column") or "todo"),
            priority=int(args.get("priority") or 2),
            tags=args.get("tags") if isinstance(args.get("tags"), list) else (),
            notes=str(args.get("notes") or ""),
        )
        return {"ok": True, "card": card.to_dict()}
    if act == "move":
        card = rt.board.move_card(
            str(args.get("card_id") or ""),
            str(args.get("column") or "in_progress"),
            notes=str(args["notes"]) if args.get("notes") is not None else None,
        )
        return {"ok": True, "card": card.to_dict()}
    if act == "delete":
        return {"ok": rt.board.delete_card(str(args.get("card_id") or ""))}
    raise ValueError(f"unsupported task_board action: {act!r}")


def quick_reminder_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "list").strip().lower()
    if act == "list":
        rows = [r.to_dict() for r in rt.reminders.list_reminders(status="pending")]
        return {"ok": True, "reminders": rows, "count": len(rows)}
    if act == "schedule":
        rem = rt.reminders.schedule(
            str(args.get("message") or ""),
            in_minutes=float(args["in_minutes"]) if args.get("in_minutes") is not None else None,
            at_iso=str(args["at_iso"]) if args.get("at_iso") else None,
        )
        return {"ok": True, "reminder": rem.to_dict()}
    if act == "cancel":
        return {"ok": rt.reminders.cancel(str(args.get("reminder_id") or ""))}
    raise ValueError(f"unsupported quick_reminder action: {act!r}")


def get_current_time_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    now = datetime.now().astimezone()
    tz = now.tzname() or "local"
    time_12h = now.strftime("%I:%M %p").lstrip("0")
    date_str = now.strftime("%A, %B %d, %Y").replace(" 0", " ")
    show_on_avatar = args.get("show_on_avatar", True) is not False
    hud_shown = False
    if show_on_avatar:
        res = avatar_hud_tool(rt, {
            "kind": "clock",
            "duration_ms": args.get("duration_ms") or 5200,
            "session_id": args.get("session_id") or "",
        })
        hud_shown = bool(res.get("ok"))
    return {
        "ok": True,
        "local_time": time_12h,
        "local_date": date_str,
        "timezone": tz,
        "iso": now.isoformat(timespec="seconds"),
        "unix": round(now.timestamp(), 3),
        "hud_shown": hud_shown,
    }


def browser_gotchas_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "list").strip().lower()
    domain = str(args.get("domain") or "").strip()
    if act == "list":
        lessons = rt.site_gotchas.list_for_domain(domain)
        return {"ok": True, "domain": domain, "lessons": lessons, "count": len(lessons)}
    if act == "record":
        raw_lessons = args.get("lessons") if isinstance(args.get("lessons"), list) else []
        saved = rt.site_gotchas.record(domain, [str(x) for x in raw_lessons])
        return {"ok": True, "domain": domain, "lessons": saved, "count": len(saved)}
    if act == "judge":
        res = rt.browser_judge.evaluate(
            task=str(args.get("task") or "browser task"),
            url=domain if "://" in domain else f"https://{domain}",
            trace_text=str(args.get("trace_text") or ""),
        )
        return {"ok": True, "judgement": res.to_dict()}
    raise ValueError(f"unsupported browser_gotchas action: {act!r}")


def import_external_agent_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "discover").strip().lower()
    if act == "discover":
        found = discover_external_agents()
        return {"ok": True, "sources": found, "count": len(found)}
    if act == "import":
        source = str(args.get("source") or "").strip()
        dry_run = bool(args.get("dry_run", True))
        return import_external_agent(
            source,
            target_state_dir=rt.state_dir,
            dry_run=dry_run,
        ).to_dict()
    raise ValueError(f"unsupported import_external_agent action: {act!r}")


def jaeger_build_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    """Invoke the unified 4-tier self-builder script (`scripts/jaeger-build.py`)."""
    if rt.portable_core:
        return {"ok": False, "error": "jaeger_build is disabled in portable core mode."}
    script = rt.workspace / "scripts" / "jaeger-build.py"
    if not script.is_file():
        return {"ok": False, "error": f"Builder script not found: {script}"}
    target = str(args.get("target") or "all").strip().lower()
    if target not in ("ui", "backend", "mac-app", "all"):
        raise ValueError(f"Unsupported build target: {target!r}")
    cmd = [sys.executable, "-B", str(script), target, "--json"]
    if bool(args.get("full", False)):
        cmd.append("--full")
    if bool(args.get("skip_tests", False)):
        cmd.append("--skip-tests")
    proc = subprocess.run(
        cmd,
        cwd=str(rt.workspace),
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=240.0,
        check=False,
    )
    stdout = (proc.stdout or "").strip()
    try:
        return json.loads(stdout)
    except Exception:  # noqa: BLE001
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": stdout[-1200:],
            "stderr": (proc.stderr or "").strip()[-800:],
        }


def cognition_graph_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "predictions").strip().lower()
    if action == "upsert_node":
        return {
            "ok": True,
            "node": rt.cognition_graph.upsert_node(
                node_id=str(args.get("node_id") or ""),
                kind=str(args.get("kind") or "concept"),
                label=str(args.get("label") or ""),
                salience=float(args.get("salience") or 0.65),
                attributes=dict(args.get("attributes") or {}) if isinstance(args.get("attributes"), Mapping) else None,
            ),
        }
    if action == "link":
        return {
            "ok": True,
            "edge": rt.cognition_graph.link(
                src_id=str(args.get("src_id") or ""),
                relation=str(args.get("relation") or "relates_to"),
                dst_id=str(args.get("dst_id") or ""),
                weight=float(args.get("weight") or 0.7),
                evidence=str(args.get("evidence") or ""),
            ),
        }
    if action == "query":
        return rt.cognition_graph.query_graph(
            query=str(args.get("query") or ""),
            kind=str(args.get("kind") or "").strip() or None,
            limit=int(args.get("limit") or 20),
        )
    if action == "think":
        preds = rt.cognition_graph.synthesize_predictions(context=predictive_synthesis_context(rt))
        return {"ok": True, "count": len(preds), "predictions": preds}
    if action == "predictions":
        preds = rt.cognition_graph.list_predictions(
            status=str(args.get("status") or "active"),
            limit=int(args.get("limit") or 15),
        )
        return {"ok": True, "count": len(preds), "predictions": preds}
    if action == "resolve":
        res = rt.cognition_graph.resolve_thought(
            str(args.get("thought_id") or ""),
            status=str(args.get("status") or "acted"),
        )
        return {"ok": res is not None, "thought": res}
    raise ValueError(f"Unsupported cognition_graph action: {action!r}")
