"""Workspace-scoped tool registry resolution and misc platform tool handlers."""

from __future__ import annotations

from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Mapping

from jaeger_skills import discover_external_agents, import_external_agent
from jaeger_tools import PtySessionManager, ToolRegistry, register_builtin_tools

from ..platform_tools import register_platform_tools
from .avatar_expression_bridge import avatar_hud_tool
from .predictive_synthesis import predictive_synthesis_context

logger = logging.getLogger(__name__)

_PLUGIN_SENSITIVE_KEY_RE = re.compile(
    r"password|secret|token|credential|api[_-]?key|private[_-]?key|authorization",
    re.IGNORECASE,
)
_DEFAULT_PLUGIN_HOOK_TIMEOUT_S = 2.0


def _attached_plugin_runtime(rt: Any) -> Any:
    """Return an attached PluginRuntime without triggering lazy runtime initialization."""
    if rt is None:
        return None
    inst_dict = getattr(rt, "__dict__", None)
    if isinstance(inst_dict, dict):
        for attr in ("plugin_runtime", "plugins"):
            val = inst_dict.get(attr)
            if val is not None and callable(getattr(val, "dispatch_hook", None)):
                return val
        if type(rt).__name__ == "ModularGatewayRuntime":
            return None
    for attr in ("plugin_runtime", "plugins"):
        val = getattr(rt, attr, None)
        if val is not None and callable(getattr(val, "dispatch_hook", None)):
            return val
    return None


def _sanitize_hook_payload(payload: Mapping[str, Any] | None, *, _depth: int = 0) -> dict[str, Any]:
    """Bound and scrub plugin hook payloads so secrets and oversized blobs never cross the boundary."""
    if not isinstance(payload, Mapping) or _depth > 3:
        return {}
    clean: dict[str, Any] = {}
    for idx, (k, v) in enumerate(payload.items()):
        if idx >= 32:
            break
        key = str(k)
        if _PLUGIN_SENSITIVE_KEY_RE.search(key):
            continue
        if isinstance(v, str):
            clean[key] = v[:512]
        elif isinstance(v, (bool, int, float)) or v is None:
            clean[key] = v
        elif isinstance(v, Mapping):
            clean[key] = _sanitize_hook_payload(v, _depth=_depth + 1)
        elif isinstance(v, (list, tuple)):
            clean[key] = [str(item)[:160] for item in v[:32]]
        else:
            clean[key] = str(v)[:256]
    return clean


def dispatch_plugin_hook_safe(
    rt: Any,
    hook_name: str,
    payload: Mapping[str, Any] | None = None,
    *,
    timeout_s: float = _DEFAULT_PLUGIN_HOOK_TIMEOUT_S,
) -> dict[str, Any] | None:
    """Invoke PluginRuntime.dispatch_hook() with bounded payload, timeout, and fault isolation."""
    plugin_runtime = _attached_plugin_runtime(rt)
    if plugin_runtime is None:
        return None
    loaded = getattr(plugin_runtime, "_loaded", None)
    if isinstance(loaded, dict):
        has_listener = any(
            hook_name in getattr(getattr(lp, "context", None), "hooks", {})
            for lp in loaded.values()
        )
        if not has_listener:
            return {"hook": hook_name, "invoked": 0, "results": []}

    safe_payload = _sanitize_hook_payload(payload)
    box: dict[str, Any] = {}
    done = threading.Event()

    def _run() -> None:
        try:
            box["result"] = plugin_runtime.dispatch_hook(hook_name, safe_payload)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            box["error"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=_run, name=f"jaeger-hook-{hook_name}", daemon=True)
    worker.start()
    if not done.wait(timeout=max(0.05, float(timeout_s))):
        logger.warning("Plugin hook %s exceeded %.2fs timeout; isolated safely", hook_name, timeout_s)
        return {"hook": hook_name, "invoked": 0, "results": [], "timed_out": True}
    if "error" in box:
        logger.warning("Plugin hook %s failed safely: %s", hook_name, box["error"])
        return {"hook": hook_name, "invoked": 0, "results": [], "error": str(box["error"])}
    res = box.get("result")
    return res if isinstance(res, dict) else {"hook": hook_name, "invoked": 0, "results": []}


def attach_tool_plugin_hooks(rt: Any, registry: ToolRegistry) -> ToolRegistry:
    """Wrap ToolRegistry.execute once so every tool invocation safely fires `on_tool_call`."""
    if registry is None or getattr(registry, "_plugin_hook_wrapped", False):
        return registry
    raw_execute = registry.execute

    def _hooked_execute(
        tool_name: str,
        arguments: Mapping[str, Any],
        *,
        actor: str = "owner:local",
        session_id: str = "default",
    ) -> Any:
        t0 = time.monotonic()
        result = raw_execute(tool_name, arguments, actor=actor, session_id=session_id)
        elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))
        arg_keys = (
            sorted(str(k) for k in arguments.keys() if not _PLUGIN_SENSITIVE_KEY_RE.search(str(k)))[:32]
            if isinstance(arguments, Mapping)
            else []
        )
        dispatch_plugin_hook_safe(
            rt,
            "on_tool_call",
            {
                "tool_name": str(tool_name),
                "ok": bool(getattr(result, "ok", False)),
                "actor": str(actor),
                "session_id": str(session_id),
                "argument_keys": arg_keys,
                "duration_ms": elapsed_ms,
                "error": str(getattr(result, "error", "") or "")[:240],
            },
        )
        return result

    registry.execute = _hooked_execute  # type: ignore[method-assign]
    registry._plugin_hook_wrapped = True
    return registry


def workspace_for_session(rt: Any, session_id: str, *, require_bound: bool = False) -> Path:
    """Resolve the IDE/client-selected workspace for this session, falling back safely."""
    session = rt.store.get_session(session_id)
    if require_bound and not session:
        raise RuntimeError("Session workspace no longer available")
    raw = str((session or {}).get("workspace") or "").strip()
    if not raw:
        return rt.workspace
    candidate = Path(raw).expanduser().resolve()
    if candidate.is_dir():
        return candidate
    if require_bound:
        raise RuntimeError("Session workspace is no longer a directory")
    return rt.workspace


def tools_for_workspace(rt: Any, workspace: Path) -> ToolRegistry:
    """Return a registry whose filesystem and shell handlers are bound to one workspace."""
    resolved = workspace.expanduser().resolve()
    if resolved == rt.workspace:
        return attach_tool_plugin_hooks(rt, rt.tools)
    with rt._session_tool_registries_lock:
        cached = rt._session_tool_registries.get(resolved)
        if cached is not None:
            return attach_tool_plugin_hooks(rt, cached)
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
        from ..tools import make_tool_registrar
        from ..tools.tools_coding_workspace import register_workspace_skills

        register = make_tool_registrar(rt, registry=scoped)

        def register_available(name: str, *args: Any, **kwargs: Any) -> None:
            if rt.tools.get_spec(name) is not None:
                register(name, *args, **kwargs)

        register_workspace_skills(rt, register_available, resolved)
        for name, spec in rt.tools._tools.items():  # noqa: SLF001
            if name not in scoped._tools and not name.startswith("pty_"):  # noqa: SLF001
                scoped.register(spec)
        if not rt.portable_core:
            pty = PtySessionManager(resolved, sandbox=rt.sandbox)
            rt._session_pty_managers[resolved] = pty

            from .worker_terminal import register_project_terminal

            register_project_terminal(scoped, pty)
        attach_tool_plugin_hooks(rt, scoped)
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
    if getattr(rt, "tools", None) is not None:
        attach_tool_plugin_hooks(rt, rt.tools)


def task_board_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    act = str(args.get("action") or "summary").strip().lower()
    if act == "summary":
        base = dict(rt.board.summary())
        active_items = [it.to_dict() for it in rt.task_board.list_items(limit=100)]
        base["active_items"] = active_items
        base["active_count"] = len(active_items)
        return base
    if act == "markdown":
        md_parts: list[str] = []
        active_items = rt.task_board.list_items(limit=60)
        if active_items:
            md_parts.append("# Active Execution Tasks (DAG Task Board)\n")
            for it in active_items:
                who = f" @{it.holder or it.for_bot}" if (it.holder or it.for_bot) else ""
                md_parts.append(f"- [{it.human_status()}] [P{it.priority}] **{it.title}** (`{it.item_id}`){who}")
            md_parts.append("")
        md_parts.append(rt.board.render_markdown())
        return {"ok": True, "markdown": "\n".join(md_parts).strip()}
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
        cid = str(args.get("card_id") or "").strip()
        if cid.startswith("tb_"):
            from .board_worker_coordinator import task_board_update

            col_to_move = {
                "done": "done",
                "backlog": "cancel",
                "todo": "reopen",
                "in_progress": "reopen",
                "review": "ask",
            }
            mv = col_to_move.get(str(args.get("column") or "done").strip().lower(), "done")
            return task_board_update(
                rt,
                item_id=cid,
                move=mv,
                text=str(args.get("notes") or ""),
                actor_kind="owner",
            )
        card = rt.board.move_card(
            cid,
            str(args.get("column") or "in_progress"),
            notes=str(args["notes"]) if args.get("notes") is not None else None,
        )
        return {"ok": True, "card": card.to_dict()}
    if act == "delete":
        cid = str(args.get("card_id") or "").strip()
        if cid.startswith("tb_"):
            from .board_worker_coordinator import task_board_update

            res = task_board_update(rt, item_id=cid, move="cancel", text="Deleted via task_board tool", actor_kind="owner")
            return {"ok": bool(res.get("ok")), **res}
        return {"ok": rt.board.delete_card(cid)}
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
    repo_root = rt.workspace
    script = repo_root / "scripts" / "jaeger-build.py"
    src_root = getattr(rt, "_runtime_source_root", None)
    if not script.is_file() and isinstance(src_root, Path):
        cand = src_root / "scripts" / "jaeger-build.py"
        if cand.is_file():
            repo_root = src_root
            script = cand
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
        cwd=str(repo_root),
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
        logger.debug("Handled exception", exc_info=True)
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
