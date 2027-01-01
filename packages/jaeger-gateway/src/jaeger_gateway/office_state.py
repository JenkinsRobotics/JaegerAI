"""Live Office state aggregation for Jaeger Gateway (extracted from runtime.py)."""

from __future__ import annotations

import re
import time
from typing import Any

from jaeger_orchestration import TaskBoardItem

from .store import AGENT_SESSION_ID, resolve_dispatch_session_id
import logging

logger = logging.getLogger(__name__)


def build_office_state(self) -> dict[str, Any]:
    """Assemble live Virtual Office snapshot from real Gateway, Subagent, Business, and Embodiment state."""
    now = time.time()
    ident = self.identity.get().to_dict()
    ai_name = str(ident.get("ai_name") or "Jaeger")
    base = self._base_model()
    active_model = str(getattr(base, "model_id", base.name))
    gov = self.governor.snapshot()
    estop_active = bool(gov.get("estop_active"))
    active_owner_runs = int(gov.get("active_owner_runs") or 0)
    cog = self.cognition.state.to_dict() if hasattr(self.cognition, "state") else {}
    init_status = self.initiative.status() if hasattr(self.initiative, "status") else {}
    autonomy_enabled = bool((init_status.get("config") or {}).get("enabled", True))
    pending_approvals = self.store.list_pending_approvals()
    pending_count = len(pending_approvals)

    # Inspect recent main-session hub events for live tool activity & feed
    recent_events = self.hub.replay_after(resolve_dispatch_session_id(self))[-25:]
    active_tool = ""
    open_tools: dict[str, str] = {}
    feed: list[dict[str, Any]] = []
    for ev in recent_events:
        etype = str(ev.get("event") or "")
        payload = ev.get("payload") or {}
        tname = str(payload.get("tool") or "")
        cid = str(payload.get("call_id") or ev.get("seq") or "")
        if etype == "tool.started" and tname:
            open_tools[cid] = tname
        elif etype in ("tool.completed", "tool.failed"):
            open_tools.pop(cid, None)
            feed.append({
                "id": f"ev-{ev.get('seq')}",
                "timestamp": now,
                "agentName": ai_name,
                "kind": "tool",
                "summary": f"{'Finished' if etype == 'tool.completed' else 'Failed'} `{tname or 'tool'}`",
            })
    if open_tools:
        active_tool = list(open_tools.values())[-1]

    read_tools = {
        "read_file", "list_files", "grep_files", "web_search", "web_fetch",
        "search_workspace", "memory_recall", "minecraft_status", "droid_capture",
        "business_team", "search_workspace_skills", "load_workspace_skill",
    }
    # Live & recently active subagents from SubagentOrchestrator (unified with autonomous workers)
    all_subagents = self.subagents.list_agents(include_completed=True, limit=12)
    running_subagents = [a for a in all_subagents if a.get("status") == "running"]

    primary_activity = "idle"
    primary_status = f"Standing by ({cog.get('mode') or 'ready'})"
    primary_task = str(cog.get("focus") or active_model)
    def _clean_human_task(raw: Any) -> str:
        line = str(raw or "").strip().splitlines()[0] if str(raw or "").strip() else ""
        cleaned = re.sub(
            r"^(?:\[From [^\]]+\]\s*|Autonomous execution burst on [^:]+:\s*|BOARD TASK \[[^\]]+\]:\s*|TASK \[[^\]]+\]:\s*)",
            "",
            line,
            flags=re.IGNORECASE,
        ).strip()
        if re.search(r"http://(?:127\.0\.0\.1|100\.\d+\.\d+\.\d+):8188/history/", cleaned, re.IGNORECASE):
            return "Polling ComfyUI render output & downloading MP4"
        return (cleaned or line)[:120]

    if estop_active:
        primary_activity = "estop"
        primary_status = "E-Stop latched"
    elif pending_count > 0:
        primary_activity = "waiting_approval"
        primary_status = f"Waiting on {pending_count} approval(s)"
    elif active_owner_runs > 0:
        if active_tool:
            primary_activity = "reading" if active_tool in read_tools else "typing"
            primary_status = f"Running {active_tool}"
        else:
            primary_activity = "thinking"
            primary_status = "Thinking through owner request"
    elif running_subagents:
        primary_activity = "thinking"
        primary_status = f"Coordinating {len(running_subagents)} specialist(s)"
        primary_task = _clean_human_task(running_subagents[0].get("title") or running_subagents[0].get("task") or primary_task)
    elif self.autodream.active:
        primary_activity = "dreaming"
        primary_status = "AutoDream running"
    elif str(cog.get("mode") or "") in ("acting", "exploring", "thinking", "proactive_work"):
        primary_activity = "typing" if str(cog.get("mode") or "") == "proactive_work" else "thinking"
        primary_status = f"Autonomous: {str(cog.get('mode') or '').replace('_', ' ')}"

    # Build clean, clone-free Roster Desks (Jaeger Chief of Staff + real Specialists in BotRoster)
    all_board_items = self.task_board.list_items(limit=60)
    roster_desks: list[dict[str, Any]] = [{
        "id": "jaeger",
        "botId": "chief",
        "name": ai_name,
        "role": "Chief of Staff & Dispatcher",
        "zone": "command",
        "state": "estop" if estop_active else ("needs_you" if pending_count > 0 else ("working" if (active_owner_runs > 0 or running_subagents) else "idle")),
        "statusLabel": primary_status,
        "currentTask": _clean_human_task(primary_task),
        "agentId": "",
        "boardItemId": "",
        "question": "",
        "laterNote": "",
        "steps": 0,
        "startedAt": now,
        "model": active_model,
        "upNext": [
            {"itemId": it.item_id, "title": it.title, "state": it.state, "humanStatus": it.human_status(now=now)}
            for it in all_board_items if it.state in ("ready", "waiting")
        ][:5],
        "recentOutputs": [
            {"title": _clean_human_task(a.get("title") or a.get("task")), "summary": str(a.get("summary") or "")[:220], "status": str(a.get("status") or ""), "at": float(a.get("finished_at") or a.get("started_at") or now)}
            for a in all_subagents if a.get("status") != "running"
        ][:3],
    }]
    specialist_zone_map = {
        "coder": "engineering",
        "ops": "engineering",
        "researcher": "research",
        "creator": "studio",
    }
    specialist_ids: set[str] = set()
    for bot in self.bot_roster.list_bots(enabled_only=True):
        specialist_ids.add(bot.bot_id)
        zone = specialist_zone_map.get(bot.bot_id, "engineering")
        live_run = next((s for s in running_subagents if str(s.get("role") or "") == bot.bot_id), None)
        bot_open = [
            it for it in all_board_items
            if (it.holder == bot.bot_id or it.for_bot == bot.bot_id) and it.state in ("working", "needs_person", "ready", "waiting")
        ]
        active_it = next((it for it in bot_open if it.state in ("working", "needs_person")), None)
        up_next_its = [it for it in bot_open if it.state in ("ready", "waiting")]
        done_its = [
            it for it in all_board_items
            if (it.holder == bot.bot_id or it.for_bot == bot.bot_id) and it.state in ("done", "failed")
        ]
        recent_runs_for_bot = [
            a for a in all_subagents
            if str(a.get("role") or "") == bot.bot_id and a.get("status") != "running"
        ]

        if estop_active:
            d_state, d_label, d_task = "estop", "E-Stop paused", ""
        elif active_it is not None and active_it.state == "needs_person":
            d_state, d_label, d_task = "needs_you", "Needs you", active_it.title
        elif live_run is not None:
            d_state, d_label = "working", f"{bot.name} working"
            d_task = _clean_human_task(live_run.get("title") or (active_it.title if active_it else live_run.get("task")))
        elif active_it is not None and active_it.later_at is not None:
            d_state, d_label, d_task = "check_back", active_it.human_status(now=now), active_it.title
        elif up_next_its:
            d_state, d_label, d_task = "up_next", "Up next", up_next_its[0].title
        else:
            d_state, d_label, d_task = "idle", "Free", ""

        recent_outs: list[dict[str, Any]] = []
        for it in done_its[:3]:
            recent_outs.append({
                "title": it.title, "summary": (it.result or "")[:220], "status": it.state, "at": it.updated_at,
                "verification": str(it.verification.get("status") or "not_requested"),
                "verifiedFiles": [entry["path"] for entry in it.verification.get("artifacts", [])],
            })
        if len(recent_outs) < 3:
            for a in recent_runs_for_bot[: 3 - len(recent_outs)]:
                recent_outs.append({
                    "title": _clean_human_task(a.get("title") or a.get("task")),
                    "summary": str(a.get("summary") or a.get("error") or "")[:220],
                    "status": str(a.get("status") or ""),
                    "at": float(a.get("finished_at") or a.get("started_at") or now),
                })

        roster_desks.append({
            "id": bot.bot_id,
            "botId": bot.bot_id,
            "name": bot.name,
            "role": bot.specialty,
            "zone": zone,
            "state": d_state,
            "statusLabel": d_label,
            "currentTask": d_task,
            "agentId": str(live_run.get("agent_id") or "") if live_run else "",
            "boardItemId": active_it.item_id if active_it else "",
            "question": active_it.question if (active_it and active_it.state == "needs_person") else "",
            "laterNote": active_it.later_note if (active_it and active_it.later_at is not None) else "",
            "steps": int(live_run.get("steps") or 0) if live_run else 0,
            "startedAt": float(live_run.get("started_at") or now) if live_run else now,
            "model": bot.model_override or active_model,
            "upNext": [
                {"itemId": it.item_id, "title": it.title, "state": it.state, "humanStatus": it.human_status(now=now)}
                for it in up_next_its[:4]
            ],
            "recentOutputs": recent_outs,
        })

    agents: list[dict[str, Any]] = [{
        "id": "jaeger",
        "name": ai_name,
        "role": "Primary Autonomous Mind",
        "kind": "primary",
        "zone": "command",
        "activity": primary_activity,
        "statusLabel": primary_status,
        "currentTool": active_tool or None,
        "currentTask": primary_task[:120] if primary_task else None,
        "model": active_model,
        "accentColor": "#22d3ee",
        "paletteIndex": 0,
        "seatId": "seat-command",
        "updatedAt": now,
    }]

    # Live TaskBoard items & Specialist roster (OpenMausBot DAG queue) -> live Office desks & feed
    try:
        open_board_items = self.task_board.list_items(state=("working", "needs_person", "ready"), limit=8)
        board_by_bot: dict[str, TaskBoardItem] = {}
        for bit in open_board_items:
            who = bit.holder or bit.for_bot
            if who and who not in board_by_bot:
                board_by_bot[who] = bit
        spec_seats = {
            "coder": ("engineering", "seat-eng-1", "#38bdf8", 4),
            "ops": ("engineering", "seat-eng-2", "#4ade80", 6),
            "researcher": ("research", "seat-res-1", "#a78bfa", 3),
            "creator": ("studio", "seat-studio-1", "#f59e0b", 1),
        }
        for bot in self.bot_roster.list_bots(enabled_only=True):
            bit = board_by_bot.get(bot.bot_id)
            running_for_bot = next((s for s in running_subagents if str(s.get("role") or "") == bot.bot_id), None)
            if bit is None and running_for_bot is None:
                continue
            zone, seat, color, pal = spec_seats.get(bot.bot_id, ("engineering", "seat-eng-3", "#38bdf8", 4))
            tool = ""
            if running_for_bot is not None:
                # Keep the specialist's last observed tool activity briefly instead of
                # guessing from its role when there is fresh evidence from the real run.
                aid = str(running_for_bot.get("agent_id") or "")
                latest = next((
                    ev for ev in reversed(self.events.history(aid))
                    if ev.event_type == "tool.result" and ev.payload.get("ok") and now - ev.timestamp <= 18
                ), None)
                tool = str(latest.payload.get("tool") or "") if latest else ""
                act_state = "reading" if tool in read_tools else "typing"
                st_label = f"{bot.name} working"
                cur_task = str(running_for_bot.get("title") or (bit.title if bit else bot.specialty))
            elif bit is not None and bit.state == "needs_person":
                act_state = "waiting_approval"
                st_label = "Needs you"
                cur_task = bit.question or bit.title
            elif bit is not None and bit.later_at is not None:
                act_state = "thinking"
                st_label = bit.human_status(now=now)
                cur_task = bit.later_note or bit.title
            else:
                act_state = "thinking"
                st_label = bit.human_status(now=now) if bit else "Up next"
                cur_task = bit.title if bit else bot.specialty
            agents.append({
                "id": f"spec_{bot.bot_id}",
                "name": bot.name,
                "role": bot.specialty[:48],
                "kind": "subagent",
                "zone": zone,
                "activity": "estop" if estop_active else act_state,
                "statusLabel": st_label,
                "currentTool": tool or None,
                "currentTask": cur_task[:120],
                "model": active_model,
                "accentColor": color,
                "paletteIndex": pal,
                "seatId": seat,
                "updatedAt": now,
            })
        # Feed internal Agent-to-Agent session messages into the Live Office activity feed
        self.store.agent_session()
        for am in self.store.list_messages(AGENT_SESSION_ID, limit=8, latest=True):
            am_meta = am.get("metadata") or {}
            feed.append({
                "id": f"ag-{am.get('id')}",
                "timestamp": float(am.get("created_at") or now),
                "agentName": str(am_meta.get("sender") or "Agent"),
                "kind": str(am_meta.get("kind") or "agent"),
                "summary": str(am.get("content") or "")[:180],
            })
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)

    # Live spawned subagents & autonomous workers (skip roles already represented on persistent specialist desks)
    subagent_seats = ["seat-eng-3", "seat-eng-4", "seat-eng-2", "seat-studio-4"]
    active_subagents = len(running_subagents)
    seen_auto = 0
    for sub in running_subagents:
        aid = str(sub.get("agent_id") or "")
        role = str(sub.get("role") or "worker")
        if role in specialist_ids:
            continue
        meta = self._subagent_meta.get(aid) or {}
        seat = subagent_seats[seen_auto % len(subagent_seats)]
        seen_auto += 1
        read_only = bool(meta.get("read_only"))
        task = _clean_human_task(sub.get("title") or sub.get("task") or meta.get("task") or "")
        low_task = task.lower()
        zone = "studio" if any(k in low_task for k in ("video", "teaser", "youtube", "render", "ltx", "wan")) else (
            "research" if "research" in role else "engineering"
        )
        agents.append({
            "id": f"sub_{aid}",
            "name": f"{role.replace('_', ' ').title()}",
            "role": f"{'Autonomous' if sub.get('is_autonomous') else 'Subagent'} ({'Read-Only' if read_only else 'Worker'})",
            "kind": "subagent",
            "zone": zone,
            "activity": "estop" if estop_active else ("reading" if read_only else "typing"),
            "statusLabel": "Researching" if read_only else "Working",
            "currentTask": task[:120],
            "model": active_model,
            "accentColor": "#4ade80",
            "paletteIndex": 4,
            "seatId": seat,
            "updatedAt": float(sub.get("started_at") or now),
        })

    # 8-role autonomous studio & business team
    role_layout: dict[str, tuple[str, str, str, int]] = {
        "producer": ("studio", "seat-studio-1", "#f59e0b", 1),
        "editor": ("studio", "seat-studio-2", "#fb7185", 2),
        "scriptwriter": ("studio", "seat-studio-3", "#a78bfa", 3),
        "designer": ("studio", "seat-studio-4", "#f472b6", 5),
        "engineer": ("engineering", "seat-eng-1", "#38bdf8", 0),
        "researcher": ("research", "seat-res-1", "#60a5fa", 6),
        "ops": ("research", "seat-res-2", "#34d399", 4),
        "publisher": ("research", "seat-res-3", "#fbbf24", 7),
    }
    from .director_bridge import director

    studio = director(self)
    episodes = [e.to_dict() for e in studio.episodes.list_episodes()] if studio else []
    business = self.business
    projects = [p.to_dict() for p in business.list_projects()] if business is not None else []
    active_workflows = [
        w for w in (r.to_dict() for r in self.workflows.list_runs(limit=20))
        if str(w.get("status") or "") in ("running", "awaiting_approval", "pending")
    ]
    role_tasks: dict[str, tuple[str, str]] = {}
    for ep in episodes:
        assigned = str(ep.get("assigned_role") or "")
        stage = str(ep.get("stage") or "")
        if assigned and stage != "published":
            role_tasks[assigned] = (f"Episode: {ep.get('title')} ({stage})", "typing" if stage in ("editing", "scripting") else "reading")
    for proj in projects:
        owner_role = str(proj.get("owner_role") or "")
        if owner_role and owner_role not in role_tasks:
            role_tasks[owner_role] = (f"Project: {proj.get('name')} ({proj.get('stage')})", "reading")
    if active_workflows and "ops" not in role_tasks:
        wf = active_workflows[0]
        role_tasks["ops"] = (
            f"Workflow: {wf.get('name') or wf.get('run_id')}",
            "waiting_approval" if wf.get("status") == "awaiting_approval" else "typing",
        )

    # Map real active Persistent Goals & open Work Board cards onto the Office specialist desks
    # so the Virtual Office reflects what your autonomous platform is actually working on!
    if autonomy_enabled and not estop_active:
        work_items: list[tuple[str, str, str, list[str]]] = []
        for g in self.learning.list_goals(status="active"):
            if (g.checkpoint or {}).get("source") == "auto_promoted":
                continue
            work_items.append((g.title, g.domain, "active_goal", []))
        try:
            bcols = self.board.summary()["columns"]
            for col_name in ("in_progress", "review", "todo"):
                for c in list(bcols.get(col_name) or []):
                    if "auto-goal" in (c.get("tags") or ()):
                        continue
                    if col_name == "todo" and int(c.get("priority") or 2) > 2:
                        continue
                    work_items.append((
                        str(c.get("title") or ""),
                        col_name,
                        col_name,
                        [str(t).lower() for t in (c.get("tags") or ())],
                    ))
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

        def _assign_role(title_s: str, domain_s: str, tags_l: list[str]) -> list[str]:
            blob = f"{title_s} {domain_s} {' '.join(tags_l)}".lower()
            targets: list[str] = []
            if any(k in blob for k in ("video-pipeline", "comfyui", "ltx", "wan", "pipeline", "mlx", "code", "build", "install", "calibration")):
                targets.extend(["engineer", "editor"])
            if any(k in blob for k in ("teaser", "trailer", "episode", "documentary", "youtube", "egypt", "video")):
                targets.extend(["producer", "editor", "scriptwriter"])
            if any(k in blob for k in ("upload", "publish", "awaiting-approval", "staged")):
                targets.append("publisher")
            if any(k in blob for k in ("gpu", "research", "benchmark", "compare", "audit", "hardware", "robotic")):
                targets.append("researcher")
            if any(k in blob for k in ("email", "mail", "nas", "sha256", "backup", "index", "reminder", "notes", "unifi")):
                targets.append("ops")
            if any(k in blob for k in ("design", "avatar", "ui", "pill")):
                targets.append("designer")
            return targets or ["engineer"]

        for w_title, w_domain, w_state, w_tags in work_items:
            if not w_title.strip():
                continue
            needs_app = w_state == "review" or any(t in ("awaiting-approval", "needs-decision", "needs-owner-approval") for t in w_tags)
            for target_role in _assign_role(w_title, w_domain, w_tags):
                if target_role not in role_tasks:
                    act_kind = "waiting_approval" if needs_app else ("reading" if target_role == "researcher" else "typing")
                    prefix = "Awaiting approval" if needs_app else ("In progress" if w_state == "in_progress" else "Goal")
                    role_tasks[target_role] = (f"{prefix}: {w_title[:95]}", act_kind)
                    break

    zone_seats: dict[str, list[tuple[str, str, int]]] = {
        "studio": [
            ("seat-studio-1", "#f59e0b", 1),
            ("seat-studio-2", "#fb7185", 2),
            ("seat-studio-3", "#a78bfa", 3),
            ("seat-studio-4", "#f472b6", 5),
        ],
        "engineering": [
            ("seat-eng-1", "#38bdf8", 0),
            ("seat-eng-2", "#22d3ee", 4),
            ("seat-eng-3", "#4ade80", 4),
            ("seat-eng-4", "#38bdf8", 0),
        ],
        "research": [
            ("seat-res-1", "#60a5fa", 6),
            ("seat-res-2", "#34d399", 4),
            ("seat-res-3", "#fbbf24", 7),
        ],
        "command": [("seat-command", "#22d3ee", 0)],
        "lounge": [("seat-res-3", "#a78bfa", 3)],
    }
    zone_used: dict[str, int] = {}

    for role in business.list_team() if business is not None else ():
        rid = str(role.get("role_id") or "")
        if rid in role_layout:
            zone, seat_id, color, pal = role_layout[rid]
            custom_zone = str(role.get("office_zone") or "").strip().lower()
            if custom_zone and custom_zone in zone_seats and custom_zone != zone:
                zone = custom_zone
                slots = zone_seats[zone]
                idx = zone_used.get(zone, 0)
                zone_used[zone] = idx + 1
                seat_id, color, pal = slots[idx % len(slots)]
        else:
            zone = str(role.get("office_zone") or "engineering").strip().lower()
            if zone not in zone_seats:
                zone = "engineering"
            slots = zone_seats[zone]
            idx = zone_used.get(zone, 0)
            zone_used[zone] = idx + 1
            seat_id, color, pal = slots[idx % len(slots)]
        task_info = role_tasks.get(rid)
        if estop_active:
            act, label, task = "estop", "E-Stop paused", None
        elif task_info:
            task, act = task_info
            label = "Active on studio work" if act != "waiting_approval" else "Awaiting owner approval"
        else:
            act = "coffee" if rid in ("publisher", "designer") else "idle"
            label = "Break lounge" if act == "coffee" else "Ready for assignment"
            task = str(role.get("mission") or "")[:110]
        linked_char = str(role.get("character_id") or "").strip()
        agents.append({
            "id": f"role_{rid}",
            "name": str(role.get("title") or rid.title()),
            "role": f"{rid.replace('_', ' ').title()}" + (f" · {linked_char}" if linked_char else ""),
            "kind": "team",
            "zone": zone,
            "activity": act,
            "statusLabel": label,
            "currentTask": task,
            "model": str(role.get("default_model") or active_model),
            "accentColor": color,
            "paletteIndex": pal,
            "seatId": seat_id,
            "updatedAt": now,
        })

    # Embodiment Ops (Minecraft + Droid)
    mc_obs = self.minecraft.observe() if self.minecraft is not None else {}
    mc_state = mc_obs.get("state") or {}
    mc_connected = bool(mc_state.get("connected"))
    mc_pos = mc_state.get("position") or {"x": 0, "y": 64, "z": 0}
    mc_biome = str(mc_state.get("biome") or "").strip()
    mc_summary = (
        f"Connected @ ({mc_pos.get('x', 0)}, {mc_pos.get('y', 64)}, {mc_pos.get('z', 0)})"
        + (f" • {mc_biome}" if mc_biome else "")
        if mc_connected
        else "Standby"
    )
    droid_obs = self.droid.observe()
    droid_awake = bool(droid_obs.get("awake"))
    emb_activity = "estop" if estop_active else ("typing" if mc_connected else ("reading" if droid_awake else "coffee"))
    emb_status = (
        "E-Stop halted"
        if estop_active
        else (
            f"Minecraft live: {mc_summary}"
            if mc_connected
            else ("Droid awake & observing" if droid_awake else "Droid parked • MC standby")
        )
    )
    agents.append({
        "id": "embodiment_ops",
        "name": "Embodiment Ops",
        "role": "Minecraft & Droid",
        "kind": "embodiment",
        "zone": "research",
        "activity": emb_activity,
        "statusLabel": emb_status,
        "currentTask": str(mc_state.get("active_goal") or "Ready for co-op & physical presence")[:120],
        "accentColor": "#34d399",
        "paletteIndex": 2,
        "seatId": "seat-res-4",
        "updatedAt": now,
    })

    # Combine recent autonomous initiative actions into the live feed
    for act_item in self.initiative.list_actions(limit=8):
        feed.append({
            "id": f"init-{act_item.get('action_id') or act_item.get('created_at')}",
            "timestamp": float(act_item.get("created_at") or now),
            "agentName": ai_name,
            "kind": "autonomy",
            "summary": f"[{act_item.get('kind', 'auto')}] {str(act_item.get('summary') or '')[:140]}",
        })
    feed.sort(key=lambda item: float(item.get("timestamp") or 0), reverse=True)

    return {
        "agents": agents,
        "rosterDesks": roster_desks,
        "officePresence": self.store.office_message_presence({desk["id"] for desk in roster_desks}, now),
        "activityFeed": feed[:12],
        "budgets": business.budget_summary() if business is not None else {},
        "pendingApprovals": pending_count,
        "activeSubagents": active_subagents,
        "estopActive": estop_active,
        "autonomyEnabled": autonomy_enabled,
        "minecraftConnected": mc_connected,
        "minecraftSummary": mc_summary,
        "droidAwake": droid_awake,
        "updatedAt": now,
    }

__all__ = ['build_office_state']
