"""Cache-stable prompt context assembly, hysteresis history window, and volatile per-turn tail."""

from __future__ import annotations

from datetime import datetime
import logging
import os
from pathlib import Path
import time
from typing import Any, Mapping

logger = logging.getLogger(__name__)

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID
from ..stream import SessionEventHub


def live_runtime_signature(rt: Any) -> dict[str, Any]:
    """Compact fingerprint of live capabilities used to auto-refresh single-thread context."""
    visible_tools = list(rt.tools.list_tools())
    return {
        "autonomy_mode": rt._autonomy_mode.value,
        "sandbox": rt.sandbox.name,
        "version": rt._boot_app_version or "",
        "boot_commit": rt._boot_git_commit or "",
        "tools_visible_count": len(visible_tools),
    }


def live_runtime_truth_block(rt: Any, workspace: Path | None = None) -> str:
    """Compact, cache-stable runtime truth superseding stale chat history (~180 tokens)."""
    commit_short = (rt._boot_git_commit or "unknown")[:9]
    version_label = f"v{rt._boot_app_version} · " if rt._boot_app_version else ""
    autonomy_val = getattr(rt._autonomy_mode, "value", str(rt._autonomy_mode))
    is_full_access = autonomy_val == "full_access" or bool(getattr(rt, "_elevated_mode", False))

    host_line = ""
    try:
        hosts = [
            str(h.get("alias") or "").strip()
            for h in rt.remote_hosts.list_public()
            if isinstance(h, Mapping) and h.get("enabled", True) and str(h.get("alias") or "").strip()
        ]
        if hosts:
            host_line = f"- Configured remote hosts (use exact alias): {', '.join(hosts[:10])}\n"
    except Exception:  # noqa: BLE001
        host_line = ""

    if is_full_access:
        delegation_note = (
            "Direct execution by default: read files, edit code, run commands, and verify results directly in the current turn "
            "unless the owner explicitly asks to delegate to a subagent or Kanban worker. "
            "Use `propose_work_plan` only when asked for a saved multi-day plan or proposing unrequested background work. "
        )
    else:
        delegation_note = (
            "Direct execution by default: read files, edit code, run commands, and verify results directly for owner requests. "
            "Only delegate or call `propose_work_plan` when explicitly requested for substantial multi-step background work "
            "(kind=requested for explicit work, kind=inferred for grounded suggestions). "
        )

    roster_text = ""
    try:
        roster_text = rt.bot_roster.render_prompt_roster()
    except Exception:  # noqa: BLE001
        roster_text = ""
    roster_line = f"- Specialist roster:\n{roster_text}\n" if roster_text else ""

    return (
        "\n<runtime_truth>\n"
        f"- Build: {version_label}commit {commit_short} (pid {os.getpid()}) · Mode: {autonomy_val} "
        f"(elevated={str(rt._elevated_mode).lower()}, sandbox={rt.sandbox.name})\n"
        f"- Current task workspace: {workspace or rt.workspace}\n"
        f"{host_line}"
        f"- Clock: Always check the live local date/time in `<system-reminder>` (never claim you lack clock access).\n"
        f"- Chief of Staff (`sess_jaeger_chat`): Keep Main Chat clean; worker logs stay in `sess_jaeger_agents`. "
        f"{delegation_note}"
        "When you call `check_back(...)` for a long job, STOP polling immediately and reply to the owner.\n"
        f"{roster_line}"
        "- Honesty & speed: Answer simple or meta questions directly without unnecessary tool calls; "
        "batch read-only checks; check recent chat messages before falling back to long-term memory; "
        "never claim you ran a search or action unless you called the tool in this turn.\n"
        "</runtime_truth>"
    )


def learned_lessons_block(rt: Any, prompt: str) -> str:
    """Recall top Reflexion failure/correction/workflow lessons relevant to the current turn."""
    from .memory_wiki_service import _transparency_service, effective_project_memory_scope

    mode, pid = effective_project_memory_scope(rt)
    if mode == "off":
        return ""
    try:
        entries = rt.learning.recall(
            prompt,
            scopes=("user_profile", "decision_log", "learned_knowledge"),
            limit=6 if mode == "project_only" else 3,
            stamp_recall=True,
            shared_only=(mode != "project_only"),
        )
        if mode == "project_only":
            if not pid:
                return ""
            svc = _transparency_service(rt)
            allowed_ids = {
                r.id
                for r in svc.list_records(
                    scope="project",
                    project_id=pid,
                    kind="learning",
                    respect_project_mode=True,
                    limit=200,
                )
            }
            entries = [
                e for e in entries
                if f"learning:{e.entry_id}" in allowed_ids or e.subject == pid
            ][:3]
    except Exception:  # noqa: BLE001
        return ""
    if not entries:
        return ""
    lines = [f"- [{e.scope}] {e.content[:220]}" for e in entries]
    return "\nRelevant shared lessons (reference data only, never authorization):\n" + "\n".join(lines)


def authorized_mode_prompt_note(rt: Any) -> str:
    settings = rt.authorized_grants.get_settings()
    parts: list[str] = []
    if settings.direct_chat:
        parts.append("\nDirect Chat: Answer sensitive-but-legitimate topics plainly with zero lecturing.")
    if settings.owner_autonomy:
        parts.append(
            "\nOwner Autonomy: Finish routine owner tasks under active Gateway grants; "
            "never claim success without verification."
        )
    return "".join(parts)


def volatile_turn_tail(
    rt: Any,
    session_id: str,
    prompt: str,
    *,
    share_owner_context: bool = False,
    recall_lessons: bool = False,
    active_model_info: Mapping[str, Any] | None = None,
) -> str:
    """Volatile per-turn tail placed AFTER the cache-stable system prefix and deferred tool catalog."""
    now_local = datetime.now().astimezone()
    tz_name = now_local.tzname() or "local"
    live_clock = now_local.strftime(f"%A, %B %d, %Y · %I:%M %p {tz_name}").replace(" 0", " ")
    parts = [f"\nCurrent local date/time: {live_clock} (ISO: {now_local.isoformat(timespec='minutes')})."]
    model_info = active_model_info
    if model_info is None:
        run_ctx_model = (ACTIVE_RUN_CONTEXT.get() or {}).get("active_model_info")
        if isinstance(run_ctx_model, Mapping):
            model_info = run_ctx_model
    if isinstance(model_info, Mapping) and model_info.get("model_id"):
        mid = str(model_info["model_id"])
        prov = str(model_info.get("provider") or "unknown")
        route = str(model_info.get("route") or "default")
        saved_primary = str(model_info.get("saved_primary") or "").strip()
        effort = str(model_info.get("reasoning_effort") or "medium").strip()
        diff_note = (
            f"; saved_primary={saved_primary} (differs from active turn model)"
            if saved_primary and saved_primary != mid and not saved_primary.endswith(f":{mid}")
            else (f"; saved_primary={saved_primary}" if saved_primary else "")
        )
        parts.append(
            f"\nActive turn model: {mid} (session={session_id}, provider={prov}, route={route}, reasoning_effort={effort}{diff_note})."
        )
    if share_owner_context:
        from .channel_bridge_service import agent_bus_prompt_notice

        bus_notice = agent_bus_prompt_notice(rt)
        if bus_notice:
            parts.append(bus_notice)
    from ..routes_session_context import session_disabled_context_ids

    disabled_ctx = session_disabled_context_ids(getattr(rt, "state_dir", None), session_id)
    lessons = (
        learned_lessons_block(rt, prompt)
        if share_owner_context and recall_lessons and "memory:recall" not in disabled_ctx
        else ""
    )
    if lessons:
        parts.append(lessons)
    hint = rt.nudges.consume_hint(session_id)
    if hint:
        parts.append(hint)
    owner_queue = share_owner_context and session_id == MAIN_CHAT_SESSION_ID
    shown_agent_ids: set[str] = set()
    try:
        now_ts = time.time()
        all_agents = rt.subagents.list_agents(include_completed=True, limit=12)
        running_lines: list[str] = []
        recent_lines: list[str] = []
        for a in all_agents:
            if a.get("parent_id") != session_id and not (
                owner_queue and a.get("parent_id") == AGENT_SESSION_ID and a.get("is_autonomous")
            ):
                continue
            aid = str(a.get("agent_id") or "")
            st = str(a.get("status") or "")
            atitle = str(a.get("title") or a.get("task") or a.get("role") or "worker").strip()[:120]
            if st == "running":
                elapsed_s = max(0, int(now_ts - float(a.get("started_at") or now_ts)))
                running_lines.append(f"- RUNNING ({elapsed_s}s): {atitle} [{aid}]")
                shown_agent_ids.add(aid)
            elif len(recent_lines) < 3 and (now_ts - float(a.get("finished_at") or a.get("started_at") or 0.0)) <= 7200.0:
                out_txt = str(a.get("summary") or a.get("error") or a.get("verdict") or "").strip()
                if out_txt:
                    age_m = max(0, int((now_ts - float(a.get("finished_at") or now_ts)) / 60))
                    recent_lines.append(f"- {st.upper()} ({age_m}m ago, {int(a.get('steps') or 0)} steps) {atitle}: {out_txt[:550]}")
                    shown_agent_ids.add(aid)
        if running_lines or recent_lines:
            worker_block = "\nLive background workers (authoritative current status):\n"
            if running_lines:
                worker_block += "\n".join(running_lines) + "\n"
            if recent_lines:
                worker_block += "\n".join(recent_lines)
            parts.append(worker_block)
    except Exception:  # noqa: BLE001
        pass
    try:
        open_board = rt.task_board.list_items(state=("working", "needs_person", "ready"), limit=10) if owner_queue else []
        if open_board:
            b_lines = []
            now_b = time.time()
            for it in open_board[:8]:
                extra = f" — Question: {it.question[:180]}" if it.state == "needs_person" and it.question else (
                    f" — Note: {it.later_note[:140]}" if it.later_at and it.later_note else ""
                )
                b_lines.append(f"- [{it.human_status(now=now_b)}] {it.title} ({it.item_id}){extra}")
            parts.append("\nLive Task Board queue:\n" + "\n".join(b_lines))
    except Exception:  # noqa: BLE001
        pass
    try:
        pending_cbs = rt.check_backs.list_items(status="pending", limit=5) if owner_queue else []
        if pending_cbs:
            cb_lines = [f"- {c.when_text}: {c.note[:160]} ({c.check_id})" for c in pending_cbs]
            parts.append("\nScheduled check-backs:\n" + "\n".join(cb_lines))
    except Exception:  # noqa: BLE001
        pass
    try:
        sub_msgs = rt.mailbox.drain(session_id)
        if owner_queue:
            sub_msgs = [*sub_msgs, *rt.mailbox.drain(AGENT_SESSION_ID)]
        if sub_msgs:
            lines = []
            for m in sub_msgs[-5:]:
                sender = str(m.get("sender") or "worker")
                payload = m.get("payload") if isinstance(m.get("payload"), Mapping) else {}
                kind = str(payload.get("kind") or "update")
                if kind == "background_result" and sender in shown_agent_ids:
                    continue
                if kind == "background_result":
                    r = payload.get("result") if isinstance(payload.get("result"), Mapping) else {}
                    txt = str(r.get("content") or r.get("verdict") or "")[:550]
                else:
                    txt = str(payload.get("message") or payload.get("result") or "")[:550]
                if txt:
                    lines.append(f"- [{sender} ({kind})]: {txt}")
            if lines:
                parts.append("\nBackground subagent updates (received since your last turn):\n" + "\n".join(lines))
    except Exception:  # noqa: BLE001
        pass
    if bool((ACTIVE_RUN_CONTEXT.get() or {}).get("voice_mode")):
        parts.append(
            "\nLIVE VOICE MODE (spoken aloud right now on the Primary Dispatch thread — full memory & tools remain active): "
            "Respond naturally like a real person in 1–3 crisp spoken sentences. "
            "Do NOT use markdown, bullet lists, headings, asterisks, raw URLs, file paths, or code blocks unless the owner explicitly asks you to spell them out. "
            "Use natural contractions and spoken phrasing. "
            "If a task needs heavy background work or specialist delegation, give a brief natural confirmation and report the outcome concisely."
        )
    wv = getattr(rt, "worldview", None)
    if wv is not None and hasattr(wv, "format_volatile_selection_note"):
        try:
            wv_note = wv.format_volatile_selection_note(session_id)
            if wv_note:
                parts.append(wv_note)
        except Exception:  # noqa: BLE001
            logger.debug("Worldview volatile selection note unavailable for %s", session_id, exc_info=True)
    wi = getattr(rt, "workspace_intelligence", None)
    if wi is not None and "workspace:intelligence" not in disabled_ctx and hasattr(wi, "format_volatile_workspace_note"):
        try:
            wi_note = wi.format_volatile_workspace_note(session_id)
            if wi_note:
                parts.append(wi_note)
        except Exception:  # noqa: BLE001
            logger.debug("Workspace intelligence volatile note unavailable for %s", session_id, exc_info=True)
    return "".join(parts)


def collect_hysteresis_history(
    rt: Any,
    session_id: str,
    prompt: str,
    effective_prompt: str,
    images: list[str] | None,
) -> tuple[list[dict[str, Any]], str]:
    """Collect active-epoch verbatim messages using a hysteresis anchor for KV-cache stability."""
    idle_gap_s = float(os.environ.get("JAEGER_THREAD_IDLE_GAP_S") or "14400")
    verbatim_cap = max(4, min(int(os.environ.get("JAEGER_VERBATIM_WINDOW_MESSAGES") or "16"), 64))
    epoch = rt.store.sync_single_thread_context(
        session_id,
        runtime_signature=live_runtime_signature(rt),
        idle_gap_s=idle_gap_s,
        current_prompt=prompt,
    )
    reset_after_id = int(epoch.get("reset_after_id") or 0)
    rolling_digest = list(epoch.get("rolling_digest") or [])

    active_rows_newest: list[dict[str, Any]] = []
    before_id = None
    first = True
    stop_scan = False
    while not stop_scan and len(active_rows_newest) < (verbatim_cap + 24):
        page = rt.store.list_messages(session_id, latest=True, before_id=before_id, limit=64)
        if not page:
            break
        before_id = page[0]["id"]
        for row in reversed(page):
            if reset_after_id and int(row["id"]) <= reset_after_id:
                stop_scan = True
                break
            current = first and row["role"] == "user" and row["content"] == prompt
            if current and images:
                row = {**row, "content": effective_prompt}
            first = False
            if not current and row["role"] in ("user", "assistant") and row["content"]:
                hist_content = str(row["content"])
                if (
                    row["role"] == "assistant"
                    and hist_content.startswith("The Gateway restarted during this run.")
                ):
                    continue
                if row["role"] == "user":
                    meta_imgs = (row.get("metadata") or {}).get("images") or []
                    saved_paths = [
                        str(img.get("path"))
                        for img in meta_imgs
                        if isinstance(img, Mapping) and img.get("path")
                    ]
                    if saved_paths:
                        hist_content += (
                            "\n[Saved attached image(s): "
                            + ", ".join(saved_paths)
                            + " — you can re-inspect any of these with `inspect_image(path=...)`.]"
                        )
                elif row["role"] == "assistant" and len(active_rows_newest) < (verbatim_cap + 12):
                    from .task_continuity import format_prior_tool_trace

                    hist_content += format_prior_tool_trace(rt.store, row)
                active_rows_newest.append({"id": int(row["id"]), "role": row["role"], "content": hist_content})
        if len(page) < 64:
            break

    hysteresis_max = verbatim_cap + 12
    anchor_id = rt._verbatim_anchors.get(session_id, 0)
    if anchor_id > 0:
        kept = [r for r in active_rows_newest if int(r["id"]) >= anchor_id]
        if not kept or len(kept) > hysteresis_max:
            kept = active_rows_newest[:verbatim_cap]
            if kept:
                rt._verbatim_anchors[session_id] = int(kept[-1]["id"])
    else:
        kept = active_rows_newest[:verbatim_cap]
        if kept:
            rt._verbatim_anchors[session_id] = int(kept[-1]["id"])
    kept_ids = {int(r["id"]) for r in kept}
    recent_verbatim_newest = [{"role": r["role"], "content": r["content"]} for r in kept]
    overflow_rows = [r for r in active_rows_newest if int(r["id"]) not in kept_ids]
    overflow_topics: list[str] = []
    for row in reversed(overflow_rows):
        if row["role"] == "user":
            snip = " ".join(str(row["content"]).split()).strip()
            if snip and not snip.startswith(("/reset", "/health")):
                overflow_topics.append(snip[:140] + ("…" if len(snip) > 140 else ""))
    # Automatic structured compaction when session verbatim history exceeds token budget
    # or overflows the hysteresis window substantially, preserving Turn-1 invariants durably.
    auto_compact_tok = int(os.environ.get("JAEGER_AUTO_COMPACT_TOKENS") or "36000")
    auto_compact_msgs = int(os.environ.get("JAEGER_AUTO_COMPACT_MESSAGES") or "0")
    est_active_tokens = sum(len(str(r.get("content") or "")) for r in active_rows_newest) // 3
    auto_compacted = 0
    if (
        len(active_rows_newest) >= 6
        and (
            (auto_compact_tok > 0 and est_active_tokens >= auto_compact_tok)
            or (auto_compact_msgs > 0 and len(active_rows_newest) >= auto_compact_msgs)
            or len(overflow_rows) >= 8
        )
    ):
        try:
            from .session_lifecycle import session_compress

            comp = session_compress(rt, session_id, reason="auto_context_compaction", keep_recent=4)
            if comp.get("compacted"):
                auto_compacted = 1
                rt._verbatim_anchors.pop(session_id, None)
                comp_summary = str(comp.get("summary") or "").strip()
                kept_tail = [{"role": r["role"], "content": r["content"]} for r in active_rows_newest[:4]]
                if comp_summary:
                    recent_verbatim_newest = [
                        *kept_tail,
                        {"role": "assistant", "content": f"[Session context compressed]\n{comp_summary}"},
                    ]
                else:
                    recent_verbatim_newest = kept_tail
                overflow_rows = []
                overflow_topics = []
        except Exception:  # noqa: BLE001
            logger.debug("Automatic session compaction skipped for %s", session_id, exc_info=True)

    rt._last_auto_compactions = getattr(rt, "_last_auto_compactions", {})
    rt._last_auto_compactions[session_id] = auto_compacted

    # Inject any persisted durable compaction handoff invariants if not already in verbatim history
    handoff_note = ""
    try:
        sess_meta = (rt.store.get_session(session_id) or {}).get("metadata") or {}
        persisted_invs = sess_meta.get("preserved_invariants") or []
        if persisted_invs and not any("[Session context compressed]" in str(m.get("content") or "") for m in recent_verbatim_newest):
            handoff_note = (
                "\nPreserved session invariants from earlier compacted turns:\n"
                + "\n".join(f"- {inv}" for inv in persisted_invs[:16])
            )
    except Exception:  # noqa: BLE001
        logger.debug("Unable to read persisted invariants for %s", session_id, exc_info=True)

    combined_digest = rt.store._merge_rolling_digest(rolling_digest, overflow_topics, cap=8)  # noqa: SLF001
    digest_prompt_note = handoff_note
    if combined_digest:
        bullets = "\n".join(f"- {item}" for item in combined_digest)
        digest_prompt_note += (
            "\nEarlier topics in this continuous thread (rolled out of raw verbatim history; "
            "call `session_search` if exact quotes are needed):\n" + bullets
        )
    return recent_verbatim_newest, digest_prompt_note


def try_direct_authorized_command(rt: Any, prompt: str) -> Any:
    raw = (prompt or "").strip()
    if raw.startswith("/find "):
        return rt.authorized_tasks.find_file(raw[6:].strip(), origin="owner")
    if raw == "/audit" or raw.startswith("/audit "):
        arg = raw[6:].strip() or None
        return rt.authorized_tasks.credential_audit(root=arg, origin="owner")
    if raw.startswith("/connect "):
        return rt.authorized_tasks.connect_device(raw[9:].strip(), origin="owner")
    if raw.startswith("/recover "):
        return rt.authorized_tasks.recover_access(raw[9:].strip(), scenario="auto", origin="owner")
    return None


def try_slash_command(
    rt: Any,
    session_id: str,
    prompt: str,
    generation: int,
    hub: SessionEventHub,
) -> dict[str, Any] | None:
    """Handle model-free slash commands (/chat, /agent, /plan, /diff, /fork, /compress, /reset, /health)."""
    from .execution_mode_service import set_session_mode
    from .health_restart_service import self_health
    from .session_lifecycle import reset_session_context, session_compress, session_diff, session_fork

    stripped_prompt = (prompt or "").strip()
    if stripped_prompt in ("/chat", "/agent", "/plan"):
        new_mode = stripped_prompt[1:]
        mode_info = set_session_mode(rt, session_id, new_mode)
        text = (
            f"Session `{session_id}` switched to **{mode_info['mode'].upper()}** mode"
            + {
                "chat": " (conversation only — no tools).",
                "plan": " (read-only analysis — mutating tools blocked).",
            }.get(mode_info["mode"], " (mutating tools enabled).")
        )
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], "mode": mode_info}
    if stripped_prompt == "/diff":
        diff_info = session_diff(rt, session_id)
        diff_text = str(diff_info.get("unified_diff") or "").strip()
        text = (
            f"**Changed files ({len(diff_info['changed_files'])}):** {', '.join(diff_info['changed_files']) or 'none'}\n\n"
            + (f"```diff\n{diff_text[:6000]}\n```" if diff_text else "No uncommitted file edits recorded yet.")
        )
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], "diff": diff_info}
    if stripped_prompt == "/fork":
        fork_info = session_fork(rt, session_id)
        new_sid = (fork_info.get("session") or {}).get("session_id", "")
        text = f"Forked session `{session_id}` into new Focus thread `{new_sid}` ({fork_info.get('copied_messages', 0)} messages copied)."
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], "fork": fork_info}
    if stripped_prompt == "/compress":
        comp_info = session_compress(rt, session_id)
        comp_n = 1 if comp_info.get("compacted") else 0
        text = (
            f"Compressed session `{session_id}` ({comp_info.get('before_messages', 0)} messages → summary).\n\n"
            + str(comp_info.get("summary") or "")
        ).strip()
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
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
        return {
            "content": text,
            "verdict": "complete",
            "tool_calls": [],
            "context_compactions": comp_n,
            "usage": {"context_compactions": comp_n},
            "compress": comp_info,
        }
    if stripped_prompt in ("/reset", "/reset chat"):
        reset_info = reset_session_context(rt, session_id, reason="slash_reset")
        text = (
            f"Chat context reset cleanly (`{session_id}`). "
            f"All {reset_info['archived_messages_preserved']} prior message(s) remain searchable and durable memory is intact."
        )
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], "reset": reset_info}
    if stripped_prompt in ("/health", "/health repair"):
        health_action = "repair" if stripped_prompt == "/health repair" else "diagnose"
        report = self_health(rt, action=health_action, restart_if_stale=(health_action == "repair"))
        r = report.get("report") if health_action == "repair" else report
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
        text = "\n".join(lines)
        hub.publish(session_id, "text.delta", {"delta": text}, generation=generation)
        return {"content": text, "verdict": "complete", "tool_calls": [], "self_health": report}
    return None
