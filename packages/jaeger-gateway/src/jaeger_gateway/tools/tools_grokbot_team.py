"""Platform tools for Grok Bot team workflows: per-bot Routines, Progress Notes, Follow-Ups, Async Bot DMs & Live Pages."""

from __future__ import annotations

import logging
from typing import Any, Mapping

from ..runtime_modules.grokbot_team_service import (
    get_active_bot_hop_chain,
    send_async_bot_message,
)

logger = logging.getLogger(__name__)


def register_grokbot_team_tools(runtime: Any, reg: Any) -> None:
    """Register Wave 1 & Wave 2 team/routine/page tools onto runtime.tools."""

    def _owner_autonomy_enabled() -> bool:
        from jaeger_contracts import AutonomyMode

        raw_dict = getattr(runtime, "__dict__", None)
        grants = raw_dict.get("authorized_grants") if isinstance(raw_dict, dict) else None
        get_settings = getattr(grants, "get_settings", None)
        if not callable(get_settings):
            return False
        try:
            settings = get_settings()
        except Exception:  # noqa: BLE001
            logger.debug("Could not read authorized_grants in tools_grokbot_team", exc_info=True)
            return False
        owner_auto = getattr(settings, "owner_autonomy", False)
        mode = raw_dict.get("_autonomy_mode", AutonomyMode.WORKSPACE_SANDBOX) if isinstance(raw_dict, dict) else AutonomyMode.WORKSPACE_SANDBOX
        return (owner_auto is True) and mode != AutonomyMode.ASK_ON_WRITE

    def _save_routine(args: Mapping[str, Any]) -> dict[str, Any]:
        auto_ok = _owner_autonomy_enabled()
        if not auto_ok and (args.get('enabled', False) is not False or 'routine_id' in args):
            return {'ok': False, 'error': 'Owner review required for activation or edits'}
        if args.get('deliver_to', 'bot_dm') not in ('main_chat', 'bot_dm', 'silent', 'channel'):
            return {'ok': False, 'error': 'Unsupported delivery'}
        enabled = bool(args.get('enabled', False)) if auto_ok else False
        r = runtime.routines.save_routine(
            bot_id=str(args.get("bot_id") or "chief"),
            name=str(args.get("name") or ""),
            instruction=str(args.get("instruction") or ""),
            trigger_type=str(args.get("trigger_type") or "cron"),
            cron_expr=str(args.get("cron_expr") or ""),
            interval_s=args.get("interval_s"),
            timezone=str(args.get("timezone") or "local"),
            deliver_to=args.get("deliver_to", "bot_dm"),
            delivery_channel=str(args.get("delivery_channel") or ""),
            delivery_recipient=str(args.get("delivery_recipient") or ""),
            folder=str(args.get("folder") or ""),
            enabled=enabled,
            routine_id=str(args.get("routine_id") or ""),
        )
        return {"ok": True, "routine": r.to_dict()}

    def _list_routines(args: Mapping[str, Any]) -> dict[str, Any]:
        bot_id = str(args.get("bot_id") or "").strip() or None
        items = [r.to_dict() for r in runtime.routines.list_routines(bot_id=bot_id)]
        return {"ok": True, "routines": items, "count": len(items)}

    def _run_routine_now(args: Mapping[str, Any]) -> dict[str, Any]:
        if not _owner_autonomy_enabled():
            return {"ok": False, "error": "Immediate execution requires owner review in Routines."}
        from ..runtime_modules.grokbot_team_service import run_routine_now

        rid = str(args.get("routine_id") or "").strip()
        if not rid:
            return {"ok": False, "error": "routine_id is required"}
        return run_routine_now(runtime, rid, payload=args.get("payload") if isinstance(args.get("payload"), Mapping) else None)

    def _save_progress(args: Mapping[str, Any]) -> dict[str, Any]:
        return runtime.routines.save_progress(
            str(args.get("routine_id") or ""),
            bot_id=str(args.get("bot_id") or "chief"),
            content=str(args.get("content") or ""),
        )

    def _read_progress(args: Mapping[str, Any]) -> dict[str, Any]:
        rid = str(args.get("routine_id") or "")
        note = runtime.routines.read_progress(rid, bot_id=str(args.get("bot_id") or "chief"))
        return {"ok": True, "routine_id": rid, "content": note}

    def _follow_up(args: Mapping[str, Any]) -> dict[str, Any]:
        item = runtime.follow_ups.schedule(
            bot_id=str(args.get("bot_id") or "chief"),
            minutes=float(args.get("minutes") or 15.0),
            note=str(args.get("note") or ""),
            chain=int(args.get("chain") or 0),
        )
        return {"ok": True, "follow_up": item.to_dict()}

    def _cancel_follow_up(args: Mapping[str, Any]) -> dict[str, Any]:
        fid = str(args.get("follow_up_id") or "")
        return {"ok": runtime.follow_ups.cancel(fid), "follow_up_id": fid}

    def _message_bot(args: Mapping[str, Any]) -> dict[str, Any]:
        active_chain = get_active_bot_hop_chain()
        src = str(args.get("source_bot_id") or (active_chain[-1] if active_chain else "chief")).strip().lower()
        revision = str(args.get("reply_to_exchange_id") or "").strip()
        if (revision or args.get("assignment_key")) and active_chain:
            raise ValueError("Only the coordinator can resume a handoff.")
        return send_async_bot_message(
            runtime,
            source_bot_id=src,
            reply_to_exchange_id=revision,
            assignment_key=str(args.get("assignment_key") or "").strip(),
            target_bot_id=str(args.get("target_bot_id") or ""),
            text=str(args.get("text") or ""),
            hop_chain=active_chain if active_chain else None,
            max_hops=int(args["max_hops"]) if args.get("max_hops") is not None else None,
            dispatch=bool(args.get("dispatch", True)),
            wait=bool(args.get("wait", False)),
            origin_session=str(args.get("origin_session") or "").strip(),
            chain_id=str(args.get("chain_id") or "").strip(),
            priority=args.get("priority", True),
        )

    def _upsert_live_page(args: Mapping[str, Any]) -> dict[str, Any]:
        page = runtime.live_pages.upsert_page(
            title=str(args.get("title") or ""),
            content=str(args.get("content") or ""),
            slug=str(args.get("slug") or ""),
            bot_id=str(args.get("bot_id") or "chief"),
            fmt=str(args.get("format") or "markdown"),
            summary=str(args.get("summary") or ""),
            pinned=args.get("pinned") if "pinned" in args else None,
        )
        runtime.global_bus.publish("page.updated", {"page_id": page.page_id, "slug": page.slug, "bot_id": page.bot_id})
        return {"ok": True, "page": page.to_dict()}

    def _list_live_pages(args: Mapping[str, Any]) -> dict[str, Any]:
        bot_id = str(args.get("bot_id") or "").strip() or None
        pages = [p.to_dict() for p in runtime.live_pages.list_pages(bot_id=bot_id)]
        return {"ok": True, "pages": pages, "count": len(pages)}

    def _import_team_pack(args: Mapping[str, Any]) -> dict[str, Any]:
        if not _owner_autonomy_enabled():
            return {'ok': False, 'error': 'Team pack import requires owner review in the gateway'}
        from ..runtime_modules.team_pack_service import import_team_pack_markdown

        markdown = str(args.get("markdown") or "").strip()
        if not markdown:
            return {"ok": False, "error": "markdown is required"}
        return import_team_pack_markdown(runtime, markdown)

    def _acp_agents_list(_args: Mapping[str, Any]) -> dict[str, Any]:
        bridge = getattr(runtime, "acp_bridge", None)
        if bridge is None:
            return {"ok": False, "agents": [], "error": "ACP bridge unavailable"}
        agents = bridge.discover(force=False)
        return {"ok": True, "agents": agents, "count": len(agents)}

    def _acp_delegate(args: Mapping[str, Any]) -> dict[str, Any]:
        if runtime.governor.snapshot().get("estop_active"):
            return {"ok": False, "error": "ACP delegation blocked while E-Stop is active."}
        bridge = getattr(runtime, "acp_bridge", None)
        if bridge is None:
            return {"ok": False, "error": "ACP bridge unavailable"}
        prompt_text = str(args.get("prompt") or "").strip()
        if not prompt_text:
            return {"ok": False, "error": "prompt is required"}
        agent_id = str(args.get("agent_id") or "").strip().lower()
        agent_ids = [agent_id] if agent_id else None
        cwd = str(args.get("folder") or args.get("cwd") or "").strip() or None
        thread_id = str(args.get("thread_id") or "").strip()
        use_worktree = bool(args.get("use_worktree", False))
        timeout_s = max(10.0, min(float(args.get("timeout_s") or 180.0), 600.0))
        return bridge.run_prompt(
            prompt=prompt_text,
            agent_ids=agent_ids,
            cwd=cwd,
            thread_id=thread_id,
            use_worktree=use_worktree,
            timeout_s=timeout_s,
        )

    reg(
        "save_routine",
        "Create or update a per-bot routine (cron, interval, webhook, or event) with durable progress note. Saves as paused draft unless owner autonomy is active.",
        {
            "type": "object",
            "properties": {
                "bot_id": {"type": "string", "description": "Owning bot ID (e.g. chief, coder, ops, researcher)"},
                "name": {"type": "string"},
                "instruction": {"type": "string"},
                "trigger_type": {"type": "string", "enum": ["cron", "interval", "webhook", "event"]},
                "cron_expr": {"type": "string"},
                "interval_s": {"type": "number"},
                "deliver_to": {"type": "string", "enum": ["main_chat", "bot_dm", "silent", "channel"], "default": "bot_dm"},
                "delivery_channel": {"type": "string", "description": "Messaging channel when deliver_to is channel (local_log, imessage, telegram, discord, slack, matrix, webhook, email)"},
                "delivery_recipient": {"type": "string", "description": "Recipient target when deliver_to is channel"},
                "folder": {"type": "string"},
                "enabled": {"type": "boolean"},
                "routine_id": {"type": "string"},
            },
            "required": ["name", "instruction"],
        },
        _save_routine,
    )
    reg(
        "list_routines",
        "List stateful per-bot routines and their next run times.",
        {"type": "object", "properties": {"bot_id": {"type": "string"}}},
        _list_routines,
        read_only=True,
    )
    reg(
        "run_routine_now",
        "Run a saved per-bot routine immediately when owner autonomy is active (otherwise requires owner review in Routines).",
        {"type": "object", "properties": {"routine_id": {"type": "string"}}, "required": ["routine_id"]},
        _run_routine_now,
    )
    reg(
        "save_progress",
        "Replace a routine's durable Progress Note (<= 2000 tokens, cursor/state only; no secrets).",
        {
            "type": "object",
            "properties": {
                "routine_id": {"type": "string"},
                "bot_id": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["routine_id", "content"],
        },
        _save_progress,
    )
    reg(
        "read_progress",
        "Read the owning bot's current Progress Note for a routine.",
        {
            "type": "object",
            "properties": {"routine_id": {"type": "string"}, "bot_id": {"type": "string"}},
            "required": ["routine_id"],
        },
        _read_progress,
        read_only=True,
    )
    reg(
        "follow_up",
        "Schedule a one-shot silent-capable follow-up check (reply '(pass)' when firing if nothing changed).",
        {
            "type": "object",
            "properties": {
                "bot_id": {"type": "string"},
                "minutes": {"type": "number", "description": "Delay in minutes (1 to 43200)"},
                "note": {"type": "string"},
            },
            "required": ["minutes", "note"],
        },
        _follow_up,
    )
    reg(
        "cancel_follow_up",
        "Cancel a pending one-shot follow-up by ID.",
        {"type": "object", "properties": {"follow_up_id": {"type": "string"}}, "required": ["follow_up_id"]},
        _cancel_follow_up,
    )
    reg(
        "message_bot",
        "Send a hop-capped, cycle-checked message or handoff to another specialist bot (supports local oMLX/Ollama and ACP @gemini/@codex bots). Set wait=true to wait for its reply.",
        {
            "type": "object",
            "properties": {
                "source_bot_id": {"type": "string"},
                "assignment_key": {
                    "type": "string", "minLength": 1, "maxLength": 128,
                    "description": "Coordinator: reuse the same unique task board ID for every handoff on one assignment to automatically include its last completed result. Never reuse across tasks. Omit reply_to_exchange_id.",
                },
                "reply_to_exchange_id": {
                    "type": "string",
                    "description": "For coordinator revisions, supply the completed chief-to-agent exchange ID and same canonical target ID. Omit for unrelated work.",
                },
                "target_bot_id": {"type": "string"},
                "text": {"type": "string"},
                "wait": {"type": "boolean", "default": False},
                "max_hops": {"type": "integer"},
                "origin_session": {"type": "string"},
                "chain_id": {"type": "string"},
                "priority": {
                    "oneOf": [
                        {"type": "boolean"},
                        {"type": "string", "enum": ["normal", "high", "low"]},
                    ],
                    "default": True,
                },
            },
            "required": ["target_bot_id", "text"],
        },
        _message_bot,
    )
    reg(
        "upsert_live_page",
        "Create or update a persistent Live Page dashboard (Markdown or sandboxed HTML) in Studio.",
        {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "slug": {"type": "string"},
                "bot_id": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown", "html"]},
                "summary": {"type": "string"},
                "pinned": {"type": "boolean"},
            },
            "required": ["title", "content"],
        },
        _upsert_live_page,
    )
    reg(
        "list_live_pages",
        "List persistent bot-built Live Pages and dashboards.",
        {"type": "object", "properties": {"bot_id": {"type": "string"}}},
        _list_live_pages,
        read_only=True,
    )
    reg(
        "import_team_pack",
        "Import a markdown team pack into the bot roster and routines when owner autonomy is active (otherwise requires owner review in the gateway).",
        {"type": "object", "properties": {"markdown": {"type": "string"}}, "required": ["markdown"]},
        _import_team_pack,
    )
    reg(
        "acp_agents_list",
        "List installed external Tier-3 ACP coding CLI runners (claude, codex, gemini, cursor) available as explicit or quota-fallback delegation targets.",
        {"type": "object", "properties": {}},
        _acp_agents_list,
        read_only=True,
    )
    reg(
        "acp_delegate",
        "Tier-3 fallback / explicit-only external CLI delegation (claude, codex, gemini, cursor). "
        "Prefer native `delegate_task` with Tier 1 built-in Jaeger agents first; use `acp_delegate` only when the owner explicitly asks for an external CLI runner or native provider quotas are exhausted.",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Clear engineering task prompt."},
                "agent_id": {"type": "string", "enum": ["claude", "codex", "gemini", "cursor"], "description": "Optional preferred CLI agent; auto-selects with fallback if omitted."},
                "folder": {"type": "string", "description": "Optional workspace path."},
                "thread_id": {"type": "string", "description": "Optional thread id for git worktree isolation."},
                "use_worktree": {"type": "boolean", "default": False},
                "timeout_s": {"type": "number", "default": 180},
            },
            "required": ["prompt"],
        },
        _acp_delegate,
    )


__all__ = ["register_grokbot_team_tools"]
