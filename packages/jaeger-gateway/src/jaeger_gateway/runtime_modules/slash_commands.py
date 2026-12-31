"""Shared model-free slash command handlers for Gateway chat turns and Phone WS RPC."""

from __future__ import annotations

import logging
import os
import sys
import time
from typing import Any, Callable, Mapping

from ..store import MAIN_CHAT_SESSION_ID
from ..stream import SessionEventHub
from .slash_catalog import (
    SLASH_COMMAND_HELP,
    SLASH_COMMAND_SPECS,
    VALID_EFFORT_LEVELS,
    WORKFLOW_SLASH_VERBS,
    expand_workflow_slash_command,
    extract_inline_slash_commands,
    list_slash_commands,
)

logger = logging.getLogger(__name__)


def _format_help() -> str:
    return "\n".join(["**Available JaegerAI slash commands:**", *(f"- `{c}` — {d}" for c, d in SLASH_COMMAND_HELP)])


def _routing_attr(rt: Any, attr: str, default: str = "") -> str:
    try:
        return str(getattr(rt.routing.load(), attr, "") or default)
    except Exception:  # noqa: BLE001
        logger.debug("Unable to read routing attribute %s", attr, exc_info=True)
        return default


def _handle_status(*, rt: Any = None, store: Any = None, session_id: str = MAIN_CHAT_SESSION_ID) -> tuple[str, dict[str, Any]]:
    active_store = store or (getattr(rt, "store", None) if rt is not None else None)
    sessions_count = 0
    if active_store is not None and hasattr(active_store, "list_sessions"):
        try:
            sessions_count = len(active_store.list_sessions(limit=100))
        except Exception:  # noqa: BLE001
            logger.debug("Unable to count sessions for /status", exc_info=True)
            sessions_count = 0
    if rt is None:
        info = {"backend": "jaeger", "sessions_count": sessions_count, "pid": os.getpid()}
        return f"JaegerAI Gateway is online (modular-standalone, 0.1.0, pid `{os.getpid()}`) · {sessions_count} session(s) stored.", {"status": info}
    autonomy = getattr(getattr(rt, "_autonomy_mode", None), "value", str(getattr(rt, "_autonomy_mode", "unknown")))
    sandbox = getattr(getattr(rt, "sandbox", None), "name", "unknown")
    uptime_s = max(0, int(time.time() - float(getattr(rt, "_started_at", time.time()))))
    mdl = getattr(rt, "model", None)
    active_model = _routing_attr(rt, "primary") or str(getattr(mdl, "model_id", getattr(mdl, "name", "unconfigured")) or "unconfigured")
    effort = _routing_attr(rt, "reasoning_effort", "medium")
    estop = False
    try:
        gov = getattr(rt, "governor", None)
        if gov is not None:
            estop = bool(gov.snapshot().get("estop_active", False))
    except Exception:  # noqa: BLE001
        logger.debug("Unable to read governor snapshot for /status", exc_info=True)
    info = {
        "pid": os.getpid(), "uptime_s": uptime_s, "session_id": session_id,
        "autonomy_mode": autonomy, "sandbox": sandbox, "model": active_model,
        "reasoning_effort": effort, "estop_active": estop, "sessions_count": sessions_count,
    }
    text = (
        f"**JaegerAI Gateway Status:** online (pid `{info['pid']}`, uptime `{uptime_s}s`)\n"
        f"- **Model:** `{active_model}` (effort=`{effort}`)\n"
        f"- **Execution:** mode=`{autonomy}`, sandbox=`{sandbox}`, estop=`{str(estop).lower()}`\n"
        f"- **Sessions:** {sessions_count} stored (active=`{session_id}`)"
    )
    return text, {"status": info}


def _handle_model(arg: str, *, rt: Any = None, models_provider: Callable[[], dict[str, Any]] | None = None) -> tuple[str, dict[str, Any]]:
    target = arg.strip()
    if target:
        if rt is None:
            return "Model switching requires a live Gateway runtime; use `/v1/models/select` or `model.options`.", {"switched": False, "requested": target}
        from .model_catalog_service import select_model

        try:
            res = select_model(rt, target)
            active = str(res.get("active") or target)
            return f"Switched active model to `{active}`.", {"model": res, "active": active}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Slash /model switch failed for %s", target, exc_info=True)
            return f"Could not switch model to `{target}`: {exc}", {"switched": False, "error": str(exc)}
    mdl = getattr(rt, "model", None) if rt is not None else None
    active = (_routing_attr(rt, "primary") or str(getattr(mdl, "model_id", getattr(mdl, "name", "")) or "")) if rt is not None else ""
    fallback = _routing_attr(rt, "fallback") if rt is not None else ""
    available_ids: list[str] = []
    if callable(models_provider):
        try:
            info = models_provider() or {}
            active = active or str(info.get("active") or "")
            available_ids = [str(m["id"]) for m in (info.get("models") or []) if isinstance(m, Mapping) and m.get("id")][:12]
        except Exception:  # noqa: BLE001
            logger.debug("models_provider failed during /model", exc_info=True)
    lines = [f"**Active model:** `{active or 'unconfigured'}`"]
    if fallback:
        lines.append(f"- **Fallback:** `{fallback}`")
    if available_ids:
        lines.append(f"- **Available ({len(available_ids)} shown):** " + ", ".join(f"`{m}`" for m in available_ids))
    lines.append("Usage: `/model <model_id>` to switch.")
    return "\n".join(lines), {"active": active, "fallback": fallback, "models": available_ids}


def _handle_effort(arg: str, *, rt: Any = None, state: Any = None) -> tuple[str, dict[str, Any]]:
    requested = "none" if arg.strip().lower() == "off" else arg.strip().lower()
    if not requested:
        current = _routing_attr(rt, "reasoning_effort", "medium") if rt is not None else str(
            ((state.get_section("config_overrides") or {}) if state is not None and hasattr(state, "get_section") else {}).get("reasoning_effort") or "medium"
        )
        return f"**Reasoning effort:** `{current}`\nUsage: `/effort <{'|'.join(VALID_EFFORT_LEVELS)}>`", {"reasoning_effort": current, "valid_levels": list(VALID_EFFORT_LEVELS)}
    if requested not in VALID_EFFORT_LEVELS:
        return f"Invalid reasoning effort `{requested}`. Valid levels: {', '.join(VALID_EFFORT_LEVELS)}.", {"ok": False, "valid_levels": list(VALID_EFFORT_LEVELS)}
    if rt is not None:
        from .model_catalog_service import update_routing

        try:
            res = update_routing(rt, {"reasoning_effort": requested})
            return f"Updated reasoning effort to `{requested}`.", {"reasoning_effort": requested, "routing": res}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Slash /effort update failed for %s", requested, exc_info=True)
            return f"Could not update reasoning effort: {exc}", {"ok": False, "error": str(exc)}
    if state is not None and hasattr(state, "update_section"):
        state.update_section("config_overrides", lambda s: {**s, "reasoning_effort": requested})
        return f"Updated reasoning effort to `{requested}`.", {"reasoning_effort": requested}
    return f"Reasoning effort `{requested}` requires a live runtime or state store.", {"ok": False, "reasoning_effort": requested}


def _handle_sessions(arg: str, *, rt: Any = None, store: Any = None) -> tuple[str, dict[str, Any]]:
    active_store = store or (getattr(rt, "store", None) if rt is not None else None)
    limit = 15
    if arg.strip().isdigit():
        limit = max(1, min(int(arg.strip()), 50))
    if active_store is None or not hasattr(active_store, "list_sessions"):
        return "Session store unavailable.", {"sessions": [], "count": 0}
    rows = list(active_store.list_sessions(limit=limit) or [])
    if not rows:
        return "No sessions stored yet.", {"sessions": [], "count": 0}
    lines = [f"**Recent sessions ({len(rows)}):**"]
    for row in rows[:limit]:
        sid = str(row.get("session_id") or "")
        title = str(row.get("title") or "Untitled").strip()[:80]
        status = str(row.get("status") or "idle")
        lines.append(f"- `{sid}` — {title} ({status})")
    return "\n".join(lines), {"sessions": rows[:limit], "count": len(rows)}


def _handle_search(arg: str, *, rt: Any = None, store: Any = None) -> tuple[str, dict[str, Any]]:
    query = arg.strip()
    if not query:
        return "Usage: `/search <query>` — search persisted session messages.", {"matches": [], "count": 0}
    active_store = store or (getattr(rt, "store", None) if rt is not None else None)
    if active_store is None or not hasattr(active_store, "search_messages"):
        return "Message search store unavailable.", {"matches": [], "count": 0}
    hits = list(active_store.search_messages(query, limit=10) or [])
    if not hits:
        return f"No messages matched `{query}`.", {"query": query, "matches": [], "count": 0}
    lines = [f"**Search results for `{query}` ({len(hits)}):**"]
    for h in hits[:10]:
        sid = str(h.get("session_id") or "")
        role = str(h.get("role") or "")
        snippet = " ".join(str(h.get("content") or h.get("snippet") or "").split())[:140]
        lines.append(f"- `{sid}` [{role}]: {snippet}")
    return "\n".join(lines), {"query": query, "matches": hits[:10], "count": len(hits)}


def _handle_memory(arg: str, *, rt: Any = None) -> tuple[str, dict[str, Any]]:
    query = arg.strip()
    if rt is None:
        return "Memory store unavailable in standalone phone state.", {"facts": [], "count": 0}
    facts: list[dict[str, Any]] = []
    try:
        from .memory_wiki_service import list_memory_facts

        res = list_memory_facts(rt, limit=25)
        raw = res.get("facts") if isinstance(res, Mapping) else res
        if isinstance(raw, list):
            facts = [dict(f) for f in raw if isinstance(f, Mapping)]
    except Exception:  # noqa: BLE001
        logger.debug("list_memory_facts failed during /memory; falling back to rt.memory", exc_info=True)
        mem = getattr(rt, "memory", None)
        if mem is not None and hasattr(mem, "list_facts"):
            try:
                facts = [dict(f) if isinstance(f, Mapping) else {"value": str(f)} for f in mem.list_facts(limit=25)]
            except Exception:  # noqa: BLE001
                logger.debug("Fallback rt.memory.list_facts failed during /memory", exc_info=True)
                facts = []
    if query:
        low = query.lower()
        facts = [
            f for f in facts
            if low in f"{f.get('key', '')} {f.get('subject', '')} {f.get('value', '')}".lower()
        ]
    if not facts:
        msg = f"No memory facts matched `{query}`." if query else "No saved memory facts found."
        return msg, {"facts": [], "count": 0}
    lines = [f"**Memory facts ({len(facts)}):**"]
    for f in facts[:15]:
        subj = str(f.get("subject") or "user")
        key = str(f.get("key") or "")
        val = " ".join(str(f.get("value") or "").split())[:140]
        lines.append(f"- [{subj}] `{key}`: {val}")
    return "\n".join(lines), {"facts": facts[:15], "count": len(facts)}


def _handle_skills(arg: str, *, rt: Any = None, session_id: str | None = None) -> tuple[str, dict[str, Any]]:
    query = arg.strip().lower()
    skills: list[dict[str, Any]] = []
    if rt is not None:
        try:
            from .memory_wiki_service import discover_skills

            skills = [dict(s) for s in (discover_skills(rt) or []) if isinstance(s, Mapping)]
            from jaeger_skills import is_skill_disabled

            from .skill_activation_service import effective_disabled_skill_ids

            disabled = effective_disabled_skill_ids(rt, session_id=session_id)
            skills = [
                s for s in skills
                if not is_skill_disabled(str(s.get("name") or s.get("id") or ""), disabled_ids=disabled)
            ]
        except Exception:  # noqa: BLE001
            logger.debug("discover_skills failed during /skills", exc_info=True)
            skills = []
    if query:
        skills = [
            s for s in skills
            if query in f"{s.get('name', '')} {s.get('description', '')}".lower()
        ]
    if not skills:
        msg = f"No skills matched `{arg.strip()}`." if query else "No skills discovered."
        return msg, {"skills": [], "count": 0}
    lines = [f"**Skills ({len(skills)}):**"]
    for s in skills[:20]:
        name = str(s.get("name") or s.get("id") or "skill")
        desc = " ".join(str(s.get("description") or "").split())[:100]
        lines.append(f"- `{name}`" + (f" — {desc}" if desc else ""))
    return "\n".join(lines), {"skills": skills[:20], "count": len(skills)}


def _handle_tools(
    arg: str,
    *,
    rt: Any = None,
    tools_provider: Callable[[], Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    raw_tools: Any = None
    if callable(tools_provider):
        try:
            raw_tools = tools_provider()
        except Exception:  # noqa: BLE001
            logger.debug("tools_provider failed during /tools", exc_info=True)
    elif rt is not None and getattr(rt, "tools", None) is not None and hasattr(rt.tools, "list_tools"):
        try:
            raw_tools = list(rt.tools.list_tools(limit=sys.maxsize))
        except TypeError:
            raw_tools = list(rt.tools.list_tools())
        except Exception:  # noqa: BLE001
            logger.debug("rt.tools.list_tools failed during /tools", exc_info=True)
    tool_list = (
        raw_tools.get("tools")
        if isinstance(raw_tools, Mapping)
        else (raw_tools if isinstance(raw_tools, list) else [])
    )
    names = [str(t.get("name") if isinstance(t, Mapping) else t) for t in (tool_list or []) if (t.get("name") if isinstance(t, Mapping) else t)]
    query = arg.strip().lower()
    if query:
        names = [n for n in names if query in n.lower()]
    if not names:
        msg = f"No tools matched `{arg.strip()}`." if query else "No tools available."
        return msg, {"tools": [], "count": 0}
    out = f"**Tools available ({len(names)}):** " + ", ".join(f"`{n}`" for n in names[:25]) + ("…" if len(names) > 25 else "")
    return out, {"tools": names[:50], "count": len(names)}


def _handle_mcp(*, rt: Any = None, state: Any = None) -> tuple[str, dict[str, Any]]:
    servers: list[dict[str, Any]] = []
    if rt is not None and getattr(rt, "mcp", None) is not None and hasattr(rt.mcp, "list_servers_health"):
        try:
            servers = [dict(s) for s in (rt.mcp.list_servers_health() or []) if isinstance(s, Mapping)]
        except Exception:  # noqa: BLE001
            logger.debug("list_servers_health failed during /mcp", exc_info=True)
            servers = []
    elif state is not None and hasattr(state, "get_section"):
        raw = state.get_section("mcp_servers") or {}
        servers = [dict(s) for s in raw.values() if isinstance(s, Mapping)]
    if not servers:
        return "No MCP servers configured.", {"servers": [], "count": 0}
    lines = [f"**MCP servers ({len(servers)}):**"]
    for s in servers[:20]:
        name = str(s.get("name") or s.get("id") or "mcp")
        status = str(s.get("status") or ("connected" if s.get("connected") else "configured"))
        lines.append(f"- `{name}` ({status})")
    return "\n".join(lines), {"servers": servers[:20], "count": len(servers)}


def _handle_cron(*, rt: Any = None, store: Any = None) -> tuple[str, dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    routines: list[dict[str, Any]] = []
    if rt is not None:
        try:
            from .scheduler_service import list_scheduled_jobs

            snap = list_scheduled_jobs(rt)
            jobs = list(snap.get("jobs") or [])
            routines = list(snap.get("active_routines") or [])
        except Exception:  # noqa: BLE001
            logger.debug("list_scheduled_jobs failed during /cron", exc_info=True)
    elif store is not None and hasattr(store, "list_scheduled_jobs"):
        try:
            jobs = list(store.list_scheduled_jobs() or [])
        except Exception:  # noqa: BLE001
            logger.debug("store.list_scheduled_jobs failed during /cron", exc_info=True)
            jobs = []
    if not jobs and not routines:
        return "No scheduled jobs or active routines.", {"jobs": [], "routines": [], "count": 0}
    lines = [f"**Scheduled jobs ({len(jobs)}) & active routines ({len(routines)}):**"]
    for j in jobs[:12]:
        jid = str(j.get("job_id") or "")
        st = str(j.get("status") or "")
        prompt = " ".join(str(j.get("prompt") or "").split())[:90]
        lines.append(f"- job `{jid}` [{st}]: {prompt}")
    for r in routines[:12]:
        rid = str(r.get("routine_id") or "")
        name = str(r.get("name") or rid)
        lines.append(f"- routine `{rid}`: {name}")
    return "\n".join(lines), {"jobs": jobs[:12], "routines": routines[:12], "count": len(jobs) + len(routines)}


def _handle_agents(*, rt: Any = None) -> tuple[str, dict[str, Any]]:
    from ..agent_registry import list_canonical_agents, sort_workers_by_priority, worker_priority_tier

    roster = getattr(rt, "bot_roster", None) if rt is not None else None
    store = getattr(rt, "store", None) if rt is not None else None
    if roster is None and store is None:
        return "Agent roster unavailable in standalone phone state.", {"workers": [], "count": 0}
    roster_bots = list(roster.list_bots()) if roster is not None and hasattr(roster, "list_bots") else []
    if roster_bots:
        ordered: list[Any] = sort_workers_by_priority(roster_bots)
    else:
        ordered = sort_workers_by_priority(list_canonical_agents(store=store, roster=roster, include_runners=True))
    if not ordered:
        return "No specialist agents configured.", {"workers": [], "count": 0}
    is_free = getattr(rt, "_is_specialist_free", None)
    workers: list[dict[str, Any]] = []
    tier1_lines: list[str] = []
    runner_lines: list[str] = []
    for bot in ordered:
        tier, label = worker_priority_tier(bot)
        if isinstance(bot, Mapping):
            bid = str(bot.get("bot_id") or bot.get("agent_id") or bot.get("id") or "")
            bname = str(bot.get("name") or bid)
            benabled = bool(bot.get("enabled", True))
            bmodel = str(bot.get("model_override") or "") or "default provider"
            bbackend = str(bot.get("backend") or "jaeger_loop")
            bdict = dict(bot)
        else:
            bid = bot.bot_id
            bname = bot.name
            benabled = bot.enabled
            bmodel = bot.model_override or "default provider"
            bbackend = bot.backend
            bdict = bot.to_dict()
        busy = (not is_free(bid)) if callable(is_free) else False
        entry = {**bdict, "priority_tier": tier, "tier_label": label, "busy": busy}
        workers.append(entry)
        state = "busy" if busy else ("ready" if benabled else "disabled")
        line = f"- `{bid}` ({bname}) — {state} · model=`{bmodel}`"
        if tier == 1:
            tier1_lines.append(line)
        else:
            runner_lines.append(f"{line} · tier {tier} ({label}, backend=`{bbackend}`)")
    parts = ["**Jaeger Agent Priority Hierarchy:**"]
    if tier1_lines:
        parts.append("\n**Tier 1 — Built-in & Custom Native Agents (default):**")
        parts.extend(tier1_lines)
    if runner_lines:
        parts.append("\n**Tier 2–3 — Overflow & External Runners (explicit request or quota fallback):**")
        parts.extend(runner_lines)
    return "\n".join(parts), {"workers": workers, "count": len(workers)}


def _handle_goal_status(*, rt: Any = None) -> tuple[str, dict[str, Any]]:
    goals = rt.learning.list_goals() if rt is not None and hasattr(rt, "learning") and hasattr(rt.learning, "list_goals") else []
    active: list[Any] = []
    other: list[tuple[str, str, str]] = []
    for g in goals:
        gid = str(getattr(g, "goal_id", "") or (g.get("goal_id", "") if isinstance(g, Mapping) else ""))
        title = str(getattr(g, "title", "") or (g.get("title", "") if isinstance(g, Mapping) else str(g)))
        st = str(getattr(g, "status", "") or (g.get("status", "") if isinstance(g, Mapping) else "") or "active").strip().lower()
        if st == "active":
            active.append((gid, title))
        else:
            other.append((gid, title, st))
    if active or other:
        lines: list[str] = []
        if active:
            lines.append("**Active persistent goals:**")
            for gid, title in active[:10]:
                lines.append(f"- `{gid}` — {title}")
        else:
            lines.append("No active goals. Use `/goal <objective>` to create and drive one.")
        if other:
            lines.append("\n**Other goals (paused / completed / planned):**")
            for gid, title, st in other[:10]:
                lines.append(f"- `{gid}` [{st}] — {title}")
        return "\n".join(lines), {"count": len(active), "active_count": len(active), "total_count": len(goals)}
    return "No active goals. Use `/goal <objective>` to create and drive one.", {"count": 0, "active_count": 0, "total_count": 0}


def _dispatch_common_slash(
    verb: str,
    arg: str,
    *,
    rt: Any = None,
    store: Any = None,
    state: Any = None,
    tools_provider: Callable[[], Any] | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    session_id: str = MAIN_CHAT_SESSION_ID,
) -> tuple[str, dict[str, Any]] | None:
    if verb == "/help":
        return _format_help(), {"commands": [c for c, _ in SLASH_COMMAND_HELP]}
    if verb == "/status":
        return _handle_status(rt=rt, store=store, session_id=session_id)
    if verb in ("/agents", "/workers"):
        return _handle_agents(rt=rt)
    if verb in ("/model", "/models"):
        return _handle_model(arg, rt=rt, models_provider=models_provider)
    if verb == "/effort":
        return _handle_effort(arg, rt=rt, state=state)
    if verb == "/sessions":
        return _handle_sessions(arg, rt=rt, store=store)
    if verb == "/search":
        return _handle_search(arg, rt=rt, store=store)
    if verb == "/memory":
        return _handle_memory(arg, rt=rt)
    if verb == "/skills":
        return _handle_skills(arg, rt=rt, session_id=session_id)
    if verb == "/tools":
        return _handle_tools(arg, rt=rt, tools_provider=tools_provider)
    if verb == "/clear":
        return "Cleared local view marker.", {"cleared": True}
    if verb == "/mcp":
        return _handle_mcp(rt=rt, state=state)
    if verb == "/cron":
        return _handle_cron(rt=rt, store=store)
    if verb == "/goal" and (not arg or arg.lower() == "status"):
        return _handle_goal_status(rt=rt)
    return None


def try_slash_command(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
) -> dict[str, Any] | None:
    """Handle model-free slash commands directly without invoking an LLM."""
    from .execution_mode_service import set_session_mode
    from .health_restart_service import self_health
    from .session_lifecycle import reset_session_context, session_compress, session_diff, session_fork

    stripped = (prompt or "").strip()
    if not stripped.startswith("/"):
        return None
    head, _, rest = stripped.partition(" ")
    verb, arg = head.lower(), rest.strip()

    def _finish(text: str, extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], **(extra or {})}

    if stripped in ("/chat", "/agent", "/plan"):
        mode_info = set_session_mode(rt, session_id, stripped[1:])
        suffix = {
            "chat": " (conversation only — no tools).",
            "plan": " (read-only planning — mutating tools blocked). Describe the task or use `/plan <task>` to draft a reviewable plan, click **Proceed** to execute it, or use `/agent` to switch back.",
        }.get(mode_info["mode"], " (mutating tools enabled).")
        return _finish(f"Session `{session_id}` switched to **{mode_info['mode'].upper()}** mode{suffix}", {"mode": mode_info})
    if stripped == "/diff":
        diff_info = session_diff(rt, session_id)
        diff_text = str(diff_info.get("unified_diff") or "").strip()
        text = (
            f"**Changed files ({len(diff_info['changed_files'])}):** {', '.join(diff_info['changed_files']) or 'none'}\n\n"
            + (f"```diff\n{diff_text[:6000]}\n```" if diff_text else "No uncommitted file edits recorded yet.")
        )
        return _finish(text, {"diff": diff_info})
    if stripped == "/fork":
        fork_info = session_fork(rt, session_id)
        new_sid = (fork_info.get("session") or {}).get("session_id", "")
        return _finish(
            f"Forked session `{session_id}` into new Focus thread `{new_sid}` ({fork_info.get('copied_messages', 0)} messages copied).",
            {"fork": fork_info},
        )
    if stripped in ("/compress", "/compact"):
        comp_info = session_compress(rt, session_id)
        comp_n = 1 if comp_info.get("compacted") else 0
        text = (
            f"Compressed session `{session_id}` ({comp_info.get('before_messages', 0)} messages → summary).\n\n"
            + str(comp_info.get("summary") or "")
        ).strip()
        if not comp_n:
            text = "Not enough conversation to compact. Context unchanged."
        res = _finish(text, {"context_compactions": comp_n, "usage": {"context_compactions": comp_n}, "compress": comp_info})
        if comp_n:
            hub.publish(
                session_id,
                "context.compacted",
                {
                    "session_id": session_id,
                    "reason": "slash_compress",
                    "before_messages": comp_info.get("before_messages", 0),
                    "before_tokens_est": comp_info.get("before_tokens_est", 0),
                    "after_tokens_est": comp_info.get("after_tokens_est", 0),
                },
                generation=generation,
            )
        return res
    if stripped == "/fresh":
        info = reset_session_context(rt, session_id, reason="fresh_session", preserve_task=True)
        return _finish("Fresh session started · History preserved", {"reset": info})
    if stripped in ("/reset", "/reset chat"):
        reset_info = reset_session_context(rt, session_id, reason="slash_reset")
        return _finish(
            f"Chat context reset cleanly (`{session_id}`). "
            f"All {reset_info['archived_messages_preserved']} prior message(s) remain searchable and durable memory is intact.",
            {"reset": reset_info},
        )
    if stripped in ("/health", "/health repair"):
        health_action = "repair" if stripped == "/health repair" else "diagnose"
        report = self_health(rt, action=health_action, restart_if_stale=(health_action == "repair"))
        r = (report.get("report") if health_action == "repair" else report) or report
        issues = r.get("issues") or []
        lines = [
            f"**Jaeger Self-Health:** {'Healthy' if r.get('healthy') else 'Needs attention'} "
            f"(pid `{r.get('pid')}`, uptime `{r.get('uptime_s')}s`, commit `{(r.get('git', {}).get('boot_commit') or 'unknown')[:9]}`)",
            f"- **Tools:** {r['tools']['model_visible_count']}/{r['tools']['registered_count']} visible to model (`shell`: {r['tools']['has_shell']}, `remote_exec`: {r['tools']['has_remote_exec']}, `gateway_restart`: {r['tools']['has_gateway_restart']})",
            f"- **Execution:** mode=`{r['execution']['autonomy_mode']}`, sandbox=`{r['execution']['sandbox']}`, estop=`{r['execution']['estop_active']}`",
            f"- **Storage:** gateway_db=`{r['storage']['gateway_db']['integrity']}`, memory_db=`{r['storage']['memory_db']['integrity']}` · **Context:** {r['context']['active_context_messages']} active msg(s)",
        ]
        if health_action == "repair" and report.get("actions_taken"):
            lines.append(f"- **Repairs run:** {', '.join(report['actions_taken'])}")
        if issues:
            lines.append("- **Issues:** " + "; ".join(f"[{i['severity']}] {i['summary']}" for i in issues))
        return _finish("\n".join(lines), {"self_health": report})

    common = _dispatch_common_slash(verb, arg, rt=rt, session_id=session_id)
    if common is None:
        return None
    text, extra = common
    return _finish(text, extra)


def execute_phone_slash_command(
    raw_cmd: str,
    *,
    store: Any = None,
    state: Any = None,
    tools_provider: Callable[[], Any] | None = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    rt: Any = None,
    session_id: str = MAIN_CHAT_SESSION_ID,
) -> dict[str, Any]:
    """Execute a Phone WS `slash.exec` command truthfully without fake echo fallbacks."""
    cleaned = str(raw_cmd or "").strip()
    if cleaned and not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    head, _, rest = cleaned.partition(" ")
    verb, arg = head.lower(), rest.strip()

    common = _dispatch_common_slash(
        verb,
        arg,
        rt=rt,
        store=store,
        state=state,
        tools_provider=tools_provider,
        models_provider=models_provider,
        session_id=session_id,
    )
    if common is not None:
        text, extra = common
        ok = extra.pop("ok", True)
        return {"ok": bool(ok), "command": cleaned, "output": text, **extra}
    if rt is not None and verb in ("/chat", "/agent", "/plan", "/diff", "/fork", "/compress", "/compact", "/reset", "/fresh", "/health"):
        class _NoopHub:
            def publish(self, *_a: Any, **_kw: Any) -> None:
                return None

        res = try_slash_command(rt, session_id, cleaned, 0, _NoopHub())  # type: ignore[arg-type]
        if res is not None:
            return {"ok": True, "command": cleaned, "output": str(res.get("content") or ""), "result": res}
    parsed_workflow = extract_inline_slash_commands(cleaned, rt=rt, session_id=session_id)
    if parsed_workflow is not None:
        directive = str(parsed_workflow.get("directive") or "")
        workflow_meta: dict[str, Any] = {}
        for k, v in parsed_workflow.items():
            if k == "directive":
                continue
            if isinstance(v, (set, frozenset)):
                workflow_meta[k] = sorted(v)
            elif isinstance(v, tuple):
                workflow_meta[k] = list(v)
            else:
                workflow_meta[k] = v
        return {
            "ok": True,
            "type": "send",
            "command": cleaned,
            "message": cleaned,
            "display": cleaned,
            "session_id": session_id,
            "output": f"Running `{cleaned}`…",
            "text": f"Running `{cleaned}`…",
            "workflow": True,
            "directive": directive,
            "workflow_meta": workflow_meta,
        }
    return {
        "ok": False,
        "command": cleaned,
        "error": f"Unknown slash command: {verb}. Run /help to see available commands.",
        "output": "",
    }


__all__ = [
    "SLASH_COMMAND_HELP",
    "SLASH_COMMAND_SPECS",
    "VALID_EFFORT_LEVELS",
    "WORKFLOW_SLASH_VERBS",
    "execute_phone_slash_command",
    "expand_workflow_slash_command",
    "extract_inline_slash_commands",
    "list_slash_commands",
    "try_slash_command",
]
