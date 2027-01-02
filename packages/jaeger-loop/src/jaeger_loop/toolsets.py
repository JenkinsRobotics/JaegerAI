"""Deterministic ACI Domain Toolset Router (<= 24 active schemas per turn).

Replaces 145-tool flat catalog roulette with focused, typed Domain Toolsets
(Anthropic ACI + pydantic-ai FunctionToolset + jaeger-module-agent toolset scoping).

Runs in <1 ms on every turn BEFORE Step 1 so the model immediately receives the exact full
JSON schemas for the user's intent without fragile `tool_search -> tool_describe -> tool_call`
chains, while capping active schemas at `max_active=24`.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_PROJECT_PLAN_PROMPT = r"\bproject\s+plans?\b"
_PROJECT_PLAN_PROMPT_RE = re.compile(_PROJECT_PLAN_PROMPT, re.IGNORECASE)


@dataclass(frozen=True)
class DomainToolset:
    name: str
    description: str
    exact_tools: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()
    patterns: tuple[re.Pattern[str], ...] = ()

    def matches_tool(self, tool_name: str) -> bool:
        nm = str(tool_name or "").strip()
        if nm in self.exact_tools:
            return True
        return any(nm.startswith(pref) for pref in self.prefixes)

    def score_prompt(self, prompt_text: str) -> int:
        if not prompt_text:
            return 0
        hits = 0
        for pat in self.patterns:
            if pat.search(prompt_text):
                hits += 1
        return hits


@dataclass(frozen=True)
class ToolsetPlan:
    domains: tuple[str, ...]
    active_tools: tuple[str, ...]
    deferred_tools: tuple[str, ...]
    excluded_tools: tuple[tuple[str, str], ...] = ()


_PINNED_CORE_TOOLS: frozenset[str] = frozenset(
    {"tool_search", "tool_describe", "tool_call", "self_health", "ask_user"}
)

_DEFAULT_STATUS_FILTER_LOCK = threading.Lock()
_DEFAULT_STATUS_FILTER: Any | None = None


def set_default_status_filter(status_filter: Any | None) -> None:
    """Register or clear the process-wide optional default status filter."""
    global _DEFAULT_STATUS_FILTER
    with _DEFAULT_STATUS_FILTER_LOCK:
        _DEFAULT_STATUS_FILTER = status_filter


def get_default_status_filter() -> Any | None:
    """Return the currently registered default status filter, or None."""
    with _DEFAULT_STATUS_FILTER_LOCK:
        return _DEFAULT_STATUS_FILTER


def _evaluate_status_filter(status_filter: Any, tool_name: str) -> tuple[bool, str]:
    """Evaluate a duck-typed status filter for a single tool; fails open on error."""
    try:
        eligibility_fn = getattr(status_filter, "tool_eligibility", None)
        if callable(eligibility_fn):
            result = eligibility_fn(tool_name)
        elif callable(status_filter):
            result = status_filter(tool_name)
        else:
            return True, ""
    except Exception:
        logger.debug("status_filter lookup failed for %s", tool_name, exc_info=True)
        return True, ""

    if result is None:
        return True, ""

    if isinstance(result, tuple) and len(result) >= 2:
        eligible = bool(result[0])
        if not eligible:
            reason = str(result[1] or "").strip() or "excluded by status filter"
            return False, reason
        return True, ""

    if hasattr(result, "eligible"):
        if not bool(result.eligible):
            reason = str(getattr(result, "reason", "") or "").strip()
            if not reason:
                mod = str(getattr(result, "module", "") or "").strip()
                raw_health = getattr(result, "health", "unavailable")
                health_str = (
                    str(raw_health.value)
                    if hasattr(raw_health, "value")
                    else str(raw_health or "unavailable")
                )
                reason = f"module {mod} is {health_str}"
            return False, reason
        return True, ""

    return True, ""


def _rx(*exprs: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(e, re.IGNORECASE) for e in exprs)


DEFAULT_DOMAIN_TOOLSETS: tuple[DomainToolset, ...] = (
    DomainToolset(
        name="settings_runtime",
        description="Live model/provider self-awareness, conversational settings discovery, modification, verification, MCP status, and rollback",
        exact_tools=(
            "jaeger_settings_inspect",
            "jaeger_settings_update",
            "self_health",
            "mcp_manage",
            "module_status",
        ),
        prefixes=("jaeger_settings_",),
        patterns=_rx(
            r"\b(?:what\s+(?:llm|model|provider|version|tools|are\s+you\s+capable|can\s+you\s+(?:do|not\s+do))|which\s+(?:llm|model|provider|skills?|mcp|integrations?)|who\s+is\s+your\s+provider|are\s+you\s+running\s+locally|did\s+you\s+fall\s+back|how\s+much\s+context|switch\s+(?:yourself|your\s+model|model|to)|make\s+this\s+my\s+default\s+model|follow\s+default\s+model|reasoning\s+(?:effort|level)|routing\s+mode|local\s+models?\s+for\s+private)\b",
            r"\b(?:current\s+settings|all\s+(?:your\s+)?settings|show\s+(?:me\s+)?(?:your\s+)?settings|what\s+settings|settings\s+have\s+changed|require\s+a\s+restart|explain\s+this\s+setting|saved\s+and\s+running|configuration|restore\s+(?:your\s+|my\s+)?previous\s+config|rollback\s+(?:settings|config)|compare\s+revisions?|why\s+(?:are\s+you\s+using|did\s+(?:you\s+choose|that\s+fail))|subscription|fallback\s+config|change\s+your\s+theme)\b",
            r"\b(?:light\s+mode|dark\s+mode|font\s+size|larger\s+font|smaller\s+font|reduced\s+motion|high\s+contrast|cloud\s+budget|daily\s+budget|autonomous\s+budget|keep\s+private\s+tasks?\s+local|pin\s+primary|approval\s+mode|mcp\s+servers?|active\s+integrations?)\b",
        ),
    ),
    DomainToolset(
        name="worldview",
        description="Worldview 3D geospatial globe events, provenance inspection, camera focus, and layer controls",
        exact_tools=(
            "worldview_get_selected_event",
            "worldview_list_events",
            "worldview_focus_event",
            "worldview_set_layer_visibility",
        ),
        prefixes=("worldview_",),
        patterns=_rx(
            r"\b(?:worldview|globe|seismic|earthquake|earthquakes|geospatial|marker|wv-eq-[a-z0-9-]+)\b",
            r"\b(?:focus|center|select|hide|show|toggle)\b.*\b(?:globe|event|layer|seismic|worldview|tokyo|alaska|chile|iceland|cascadia|tonga)\b",
        ),
    ),
    DomainToolset(
        name="home_control",
        description="HomeKit / HomeClaw smart lighting, scenes, rooms, and desk lamp control",
        exact_tools=("desk_light", "home_control", "homekit_set", "homekit_list", "homekit_rooms"),
        prefixes=("homekit_", "home_", "mcp_homeclaw"),
        patterns=_rx(
            r"\b(?:light|lights|lamp|headlights?|nanoleaf|bulb|dim|brightness|homekit|homeclaw|thermostat|garage\s+door|smart\s+plug|mood\s+light)\b",
            r"\b(?:turn|switch|toggle|set)\b.*\b(?:lights?|lamp|scene|brightness)\b",
        ),
    ),
    DomainToolset(
        name="droid_vision",
        description="Live camera vision, screenshot/image inspection, 2-axis PTZ gimbal control, gestures, people recognition & standby",
        exact_tools=(
            "inspect_image",
            "droid_look",
            "droid_act",
            "identify_room_people",
            "remember_person",
            "live_vision_start",
            "live_vision_stop",
            "live_vision_status",
            "avatar_perform",
            "switch_character",
            "save_operator_calibration",
        ),
        prefixes=("droid_", "live_vision_", "jp01_", "avatar_"),
        patterns=_rx(
            r"\b(?:what\s+do\s+you\s+see|see\s+right\s+now|look\s+(?:through|around|over|at)|camera|gimbal|ptz|pan|tilt|nod\s+your\s+head|center\s+the\s+camera|park\s+the\s+camera)\b",
            r"\b(?:inspect\s+(?:this\s+|the\s+)?(?:image|screenshot|photo|png|jpeg|render)|what(?:'s|\s+is)\s+in\s+this\s+(?:image|screenshot|picture|photo)|inspect_image)\b",
            r"\b(?:who\s+is\s+in\s+the\s+room|how\s+many\s+people|people\s+are\s+present|sitting\s+at\s+the\s+desk|remember\s+(?:their|his|her|my\s+friend'?s?)\s+face|meet\s+[A-Z][a-z]+|learn\b.*\bface)\b",
            r"\b(?:droid\s+mode|wake\s+up\s+droid|go\s+to\s+sleep|stand\s+down|turn\s+off\s+the\s+camera)\b",
        ),
    ),
    DomainToolset(
        name="browser_devtools",
        description="Chrome DevTools MCP, supervised browser automation, DOM snapshots, console/network diagnostics, and local web UI verification",
        exact_tools=(
            "supervised_browser",
            "browser_gotchas",
            "browser_verify_local",
            "open_in_browser",
            "inspect_image",
            "mcp__chrome-devtools__navigate_page",
            "mcp__chrome-devtools__take_snapshot",
            "mcp__chrome-devtools__take_screenshot",
            "mcp__chrome-devtools__list_console_messages",
            "mcp__chrome-devtools__list_network_requests",
            "mcp__chrome-devtools__click",
            "mcp__chrome-devtools__fill",
            "mcp__chrome-devtools__evaluate_script",
        ),
        prefixes=("browser_", "mcp__chrome-devtools__", "mcp__chrome_devtools__"),
        patterns=_rx(
            r"\b(?:chrome[\s_-]?devtools|supervised[\s_-]?browser|open_in_browser|playwright|headless\s+browser|dom\s+snapshot|console\s+errors?|network\s+requests?|devtools|browser\s+automation)\b",
            r"\b(?:open|navigate|inspect|click|screenshot|verify)\b.{0,40}\b(?:web\s*page|webpage|browser\s+tab|localhost:\d+|127\.0\.0\.1:\d+|live\s+ui|live\s+page)\b",
        ),
    ),
    DomainToolset(
        name="research_knowledge",
        description="Deep multi-source research, Context7 library docs, Shared Brain MCP, knowledge graph, owner timeline, and commitments",
        exact_tools=(
            "deep_research",
            "knowledge_search",
            "wiki_knowledge",
            "cognition_graph",
            "owner_timeline",
            "commitments_list",
            "decision_digest",
            "intake_search",
            "web_search",
            "web_fetch",
        ),
        prefixes=("mcp__context7__", "mcp__shared-brain__", "mcp__shared_brain__"),
        patterns=_rx(
            r"\b(?:deep[\s_-]?research|context7|shared[\s_-]?brain|knowledge[\s_-]?(?:graph|search|base)|cognition[\s_-]?graph|wiki[\s_-]?knowledge)\b",
            r"\b(?:owner[\s_-]?timeline|commitments?[\s_-]?list|open\s+commitments?|decision[\s_-]?digest|library\s+docs?|framework\s+docs?|official\s+docs?)\b",
        ),
    ),
    DomainToolset(
        name="media_browser",
        description="Mac audio speaker routing, Safari/browser URL opening, YouTube playback & inline chat media",
        exact_tools=(
            "audio_output",
            "open_in_browser",
            "send_chat_media",
            "watch_along_recall",
            "media_archive",
            "web_search",
            "youtube_latest_playlist_video",
            "youtube_watch_video",
            "youtube_analyze_video",
        ),
        prefixes=("youtube_", "watch_along_"),
        patterns=_rx(
            r"\b(?:audio\s+output|speaker|speakers|lg\s+ultrafine|internal\s+speakers|safari\s+sound|switch\s+mac\s+audio)\b",
            r"\b(?:youtube|safari|in\s+my\s+browser|open\s+https?://|play\s+.*(?:song|video|music|lo-?fi|synthwave|hip\s*hop|stream))\b",
            r"\b(?:rendered|render|generated\s+clip|inline|send\s+that\s+(?:png|video|clip)|show\s+me\s+the\s+video|watch[\s-]?along|media\s+archive)\b",
        ),
    ),
    DomainToolset(
        name="apple_pim",
        description="Native macOS Apple Mail, Mail Steward triage, Calendar, Reminders, Notes, Messages, Contacts, Photos, Music, Shortcuts & Life OS",
        exact_tools=(
            "apple_mail",
            "mail_steward",
            "mail_list",
            "mail_read",
            "plan_mail_triage",
            "apple_calendar",
            "apple_reminders",
            "quick_reminder",
            "apple_notes",
            "apple_messages",
            "apple_contacts",
            "apple_photos",
            "apple_music",
            "apple_shortcuts",
            "finance_overview",
            "shopping_watchlist",
            "travel_itinerary",
            "workout_status",
        ),
        prefixes=("apple_", "macos_", "mail_", "finance_", "workout_"),
        patterns=_rx(
            r"\b(?:apple\s+mail|mail[\s_-]?steward|triage\s+(?:my\s+)?(?:mail|inbox|email)|unread\s+.*mail|recent\s+emails?|email|inbox|imessage)\b",
            r"\b(?:apple\s+calendar|calendar\s+events?|on\s+my\s+.*calendar|reminder|reminders|quick[\s_-]?reminder|apple\s+notes|notes\s+for)\b",
            r"\b(?:apple\s+contacts|contacts|apple\s+music|recent\s+photos|apple\s+photos|find\s+my\s+shortcut|shortcuts?)\b",
            r"\b(?:my\s+(?:finances?|budget|spending|expenses?|bank\s+accounts?)|finance[\s_-]?overview|shopping[\s_-]?watchlist|travel[\s_-]?itinerary|workout\s+(?:status|plan|log))\b",
        ),
    ),
    DomainToolset(
        name="workflows_and_extensions",
        description="DAG workflows, custom workspace extensions, model roundtables/evals/telemetry, and Jaeger verification MCP",
        exact_tools=(
            "workflow_create",
            "workflow_status",
            "extension_list",
            "extension_call",
            "extension_manage",
            "extension_scaffold",
            "extension_test",
            "model_roundtable",
            "model_telemetry",
            "model_eval_compare",
            "model_cookbook",
            "model_risk_cards",
            "jaeger_build",
            "self_repair",
        ),
        prefixes=("workflow_", "extension_", "model_", "mcp__jaeger-verify__", "mcp__jaeger_verify__"),
        patterns=_rx(
            r"\b(?:workflow[\s_-]?(?:create|status)|custom\s+extensions?|workspace\s+extensions?|extension[\s_-]?(?:list|call|scaffold|manage|test))\b",
            r"\b(?:model[\s_-]?(?:roundtable|telemetry|eval|cookbook|risk[\s_-]?cards?)|jaeger[\s_-]?verify|compare\s+models?|roundtable|self[\s_-]?repair)\b",
        ),
    ),
    DomainToolset(
        name="delegation",
        description="Assign work, check a worker's progress, or redirect one running assignment",
        exact_tools=("delegate_task", "delegate_status", "message_subagent", "coordinate_bots"),
        patterns=_rx(
            r"\b(?:delegate(?:_task|_status)?|sub[- ]?agents?|message_subagent|coordinate_bots)\b",
            r"\b(?:use|ask|assign|have|start|send|give|check|let|dispatch)\b.{0,48}"
            r"\b(?:workers?|specialists?|reviewer|implementer|delegates|agents)\b",
        ),
    ),
    DomainToolset(
        name="interactive_process",
        description="Interactive terminals, commands that prompt for input, and managed local processes",
        exact_tools=("pty_start", "pty_read", "pty_send", "pty_stop", "shell", "read_file"),
        patterns=_rx(
            r"\b(?:pty(?:_(?:start|send|read|stop))?|interactively|interactive\s+(?:terminal|process|cli|command|shell|script|prompt|session))\b",
            r"\b(?:managed\s+process|background\s+(?:process|server)|(?:local|dev|web|http)\s+server|keep\s+it\s+running)\b",
            r"\b(?:answer|type|send|enter|wait\s+for)\b.{0,50}\b(?:stdin|prompts?|terminal\s+input|when\s+asked)\b",
        ),
    ),
    DomainToolset(
        name="coding_workspace",
        description="Workspace files, code editing, tests, shell execution, git, repo map, PTY, offloaded output, and workspace skills",
        exact_tools=(
            "read_file",
            "write_file",
            "edit_file",
            "apply_patch",
            "search_files",
            "glob",
            "shell",
            "repo_map",
            "search_offloaded_output",
            "inspect_evidence",
            "code_diagnostics",
            "browser_verify_local",
            "load_workspace_skill",
            "search_workspace_skills",
            "save_workspace_skill",
            "update_workspace_skill",
            "delegate_task",
            "git_worktree",
            "execute_code",
            "acp_delegate",
            "acp_agents_list",
            "index_workspace",
            "search_workspace",
            "workspace_get_ui_context",
            "workspace_open_file",
            "workspace_focus_pane",
        ),
        prefixes=("git_", "lsp_", "acp_", "workspace_"),
        patterns=_rx(
            r"\b(?:test suite|failing tests?|tests? (?:are )?failing|(?:inspect|review) the code|(?:production|locate the) implementation|run the suite)\b",
            r"\b(?:find|fix|debug|resolve|correct|locate|repair)\b.{0,60}\b(?:tests?|bug|regression|implementation|parser|code|function)\b",
            r"(?:\b[\w-]+\.(?:py|ts|tsx|js|jsx|rs|go|sh|toml|yaml|yml|json|md|txt|csv|log|html|css|swift|c|cpp|h)\b|\bpytest\b|\bcodebase\b|\brepo\b|\brefactor\b|\bpackages/|\b_resolve_|\bacp\b|\bclaude\s+code\b|\bcodex\s+cli\b)",
            r"\b(?:workspace|index\s+(?:my\s+)?~?/|indexed\s+workspace|workspace\s+index|fts\s+workspace|run\s+(?:tests?|pytest|build)|fix\s+the\s+.*bug|read\s+.*file|write\s+.*file|edit\s+.*(?:code|file))\b",
            r"\b(?:build|create|make|scaffold|implement|develop|prototype|architect|optimize|investigate|profile|benchmark|migrate|audit|organize)\b.{0,80}\b(?:app|web\s*app|site|landing\s+page|frontend|backend|ui|api|server|service|database|sqlite|react|script|cli|tool|module|library|component|dashboard|feature|system|architecture|pipeline|project|prototype|tracker|workflow)\b",
            r"\b(?:technical\s+debt|clean\s+up|review\s+(?:my|the|this)\s+(?:work|code|pr|diff|patch|architecture)|why\s+is\s+(?:my|the)\s+(?:server|app|build|api|query|page)\s+(?:slow|broken|failing|crashing)|stack\s*trace|traceback|exception|compile\s+error|type\s*error)\b",
        ),
    ),
    DomainToolset(
        name="remote_nodes",
        description="Tailscale peers, SSH remote host discovery/connection, NAS/server storage, and remote command execution",
        exact_tools=("remote_hosts", "remote_discover", "remote_connect", "remote_exec", "tailscale_peers", "tailscale_connect"),
        prefixes=("remote_", "tailscale_"),
        patterns=_rx(
            r"\b(?:tailscale|ssh(?:\s+hosts?)?|scp|rsync|remote\s+(?:gpu|machine|workstation|host|exec|server)|linux\s+workstation|nvidia-smi)\b",
            r"\b(?:nas|unraid|synology|storage\s+(?:pool|server|array|usage)|disk\s+(?:space|usage|cleanup)|free\s+space\s+on)\b",
        ),
    ),
    DomainToolset(
        name="memory_goals_schedule",
        description="Persistent goals, work plans, task board DAG, scheduled jobs, stateful bot routines, follow-ups, live pages, Focus threads, and delegation",
        exact_tools=(
            "persistent_goals",
            "propose_work_plan",
            "work_live_snapshot",
            "chat_tasks",
            "chat_task_control",
            "task_board_list",
            "task_board_add",
            "task_board_update",
            "list_workers",
            "update_steps",
            "propose_scheduled_job",
            "list_scheduled_jobs",
            "manage_scheduled_job",
            "save_routine",
            "list_routines",
            "run_routine_now",
            "follow_up",
            "upsert_live_page",
            "delegate_task",
            "session_search",
            "session_list",
            "session_delete",
            "session_reset",
            "gateway_restart",
        ),
        prefixes=("session_", "goal_", "task_board"),
        patterns=_rx(
            r"\b(?:persistent\s+goal|project\s+goals?|top-priority\s+.*goal|work\s+plan|task\s*board|kanban|backlog\s+cards?|board\s+items?|open\s+tasks?|queued\s+tasks?|scheduled?\s+(?:a\s+)?(?:recurring\s+)?job|cron|routines?|automations?|recurring|follow[\s-]?ups?|live\s+pages?)\b",
            _PROJECT_PLAN_PROMPT,
            r"\b(?:focus\s+threads?|chat\s+sidebar|past\s+chat\s+sessions?|chat\s+sessions?|delete\s+old\s+.*threads?|restart\s+gateway)\b",
        ),
    ),
    DomainToolset(
        name="core_chat",
        description="Always-ready core engineering, memory, web research, skill discovery, and overflow tool_search",
        exact_tools=(
            "ask_user",
            "update_steps",
            "self_health",
            "read_file",
            "write_file",
            "edit_file",
            "apply_patch",
            "search_files",
            "glob",
            "shell",
            "code_diagnostics",
            "browser_verify_local",
            "web_search",
            "web_fetch",
            "inspect_image",
            "memory_recall",
            "memory_remember",
            "search_workspace_skills",
            "load_workspace_skill",
            "memory_list",
            "memory_forget",
            "tool_search",
            "tool_describe",
            "tool_call",
        ),
        prefixes=(),
        patterns=_rx(
            r"\b(?:self[\s_-]?health|diagnostics|stale|state\s*dir|gateway\s+build)\b",
        ),
    ),
)


class DomainToolsetRouter:
    """Routes any user prompt in <1 ms to its matching Domain Toolset(s), capped at <= 24 tools."""

    def __init__(
        self,
        toolsets: Sequence[DomainToolset] = DEFAULT_DOMAIN_TOOLSETS,
        *,
        extra_domain_keywords: Mapping[str, Sequence[str]] | None = None,
        status_filter: Any | None = None,
    ) -> None:
        self._toolsets = tuple(toolsets)
        self._by_name = {ts.name: ts for ts in self._toolsets}
        self._status_filter = status_filter
        self._extra_patterns: dict[str, tuple[re.Pattern[str], ...]] = {}
        for dom_name, keywords in (extra_domain_keywords or {}).items():
            cleaned = [str(k).strip() for k in keywords if str(k or "").strip() and len(str(k).strip()) >= 2]
            if cleaned:
                joined = "|".join(re.escape(k) for k in cleaned)
                self._extra_patterns[str(dom_name)] = (
                    re.compile(rf"(?<![A-Za-z0-9_])(?:{joined})(?![A-Za-z0-9_])", re.IGNORECASE),
                )

    @property
    def toolsets(self) -> tuple[DomainToolset, ...]:
        return self._toolsets

    def classify_domains(self, prompt_text: str, *, max_domains: int = 2) -> tuple[str, ...]:
        scored: list[tuple[int, int, str]] = []
        for idx, ts in enumerate(self._toolsets):
            if ts.name == "core_chat":
                continue
            sc = ts.score_prompt(prompt_text)
            for pat in self._extra_patterns.get(ts.name, ()):
                if pat.search(prompt_text or ""):
                    sc += 2
            if sc > 0:
                scored.append((-sc, idx, ts.name))
        if not scored:
            return ("core_chat",)
        scored.sort()
        picked = [name for _, _, name in scored[: max(1, int(max_domains))]]
        if "core_chat" not in picked:
            picked.append("core_chat")
        return tuple(picked)

    def select(
        self,
        prompt_text: str,
        *,
        available_tools: Iterable[str],
        max_active: int = 24,
        max_domains: int = 2,
        hint_domains: Sequence[str] = (),
        status_filter: Any | None = None,
    ) -> ToolsetPlan:
        cap = max(6, min(int(max_active), 24))
        raw_avail = [str(t).strip() for t in available_tools if str(t or "").strip()]

        effective_filter = (
            status_filter
            if status_filter is not None
            else (self._status_filter if self._status_filter is not None else get_default_status_filter())
        )

        excluded: list[tuple[str, str]] = []
        if effective_filter is not None:
            avail: list[str] = []
            excluded_seen: set[str] = set()
            batch_fn = getattr(effective_filter, "filter_tools", None)
            batch_results: dict[str, tuple[bool, str]] | None = None
            if callable(batch_fn):
                try:
                    batch_results = batch_fn(
                        [nm for nm in raw_avail if nm not in _PINNED_CORE_TOOLS]
                    )
                except Exception:
                    logging.getLogger(__name__).debug("batch filter_tools failed; falling back to per-tool check", exc_info=True)
                    batch_results = None
            for nm in raw_avail:
                if nm in _PINNED_CORE_TOOLS:
                    avail.append(nm)
                    continue
                if nm in excluded_seen:
                    continue
                if batch_results is not None and nm in batch_results:
                    eligible, reason = batch_results[nm]
                else:
                    eligible, reason = _evaluate_status_filter(effective_filter, nm)
                if not eligible:
                    excluded.append((nm, reason))
                    excluded_seen.add(nm)
                else:
                    avail.append(nm)
        else:
            avail = raw_avail

        avail_set = set(avail)
        domains = self.classify_domains(prompt_text, max_domains=max_domains)
        if domains == ("core_chat",) and hint_domains:
            valid_hints = [str(d) for d in hint_domains if str(d) in self._by_name and str(d) != "core_chat"]
            if valid_hints:
                merged = list(dict.fromkeys([*valid_hints[: max(1, int(max_domains))], "core_chat"]))
                domains = tuple(merged)

        active: list[str] = []
        seen: set[str] = set()

        def _add(name: str) -> None:
            if len(active) < cap and name in avail_set and name not in seen:
                active.append(name)
                seen.add(name)

        # Keep discovery and the two core prompt tools reachable in a crowded domain.
        for name in ("tool_search", "tool_describe", "tool_call", "self_health", "ask_user"):
            _add(name)

        # Creator add-ons are optional. Only promote already authorized discovery
        # and dispatch tools, never the extension management or approval tools.
        if re.search(
            r"\b(?:youtu\.be/|youtube|(?:study|watch|reaction|reference|copy|learn from)\b.{0,48}\bvideo"
            r"|render_presenter|(?:make|build|produce|create|generate|animate|render|export|record|film|turn)\b.{0,64}\b(?:videos?|presenters?|mp4|shorts?|vlog|explainer)"
            r"|(?:video|presenter|avatar)\b.{0,40}\b(?:script|render|episode|animation|shorts?)"
            r"|episodes?|narration|finish_video|finish (?:the |my |a )?video"
            r"|insta360|stitched (?:video|mp4)|camera_(?:intake|export)|green[ -]screen|composite_avatar"
            r"|(?:composite|overlay)\b.{0,36}\bavatar|channel[ _]analytics|prepare[ _](?:(?:an?|the) )?upload"
            r"|schedule (?:a |the )?video|rough[ -]cut|remix plan|study_video|cut_draft|storyboards?|thumbnails?|generative[ -](?:ai|studio)"
            r"|(?:generate|create|make)\b.{0,32}\b(?:image|illustration))\b", prompt_text or "", re.IGNORECASE,
        ):
            _add("extension_list")
            _add("extension_call")
            _add("send_chat_media")

        # Prioritize authorized room history before engineering tools fill the cap.
        if re.search(r"\b(?:group[ -]?chats?|channel history|room history)\b", prompt_text or "", re.IGNORECASE):
            _add("channel_recall")

        # Project-plan requests also match the coding domain ("create ... project"),
        # whose exact tools can fill the 24-schema cap before work-plan tools.
        if _PROJECT_PLAN_PROMPT_RE.search(prompt_text or ""):
            for name in ("propose_work_plan", "task_board_list", "task_board_update"):
                _add(name)

        # Select the explicit controls from every matching domain before any broad prefix.
        matched = []
        for dom_name in domains:
            if dom_name == "core_chat":
                continue
            ts = self._by_name.get(dom_name)
            if ts is None:
                continue
            matched.append(ts)
        for ts in sorted(matched, key=lambda domain: domain.name != "interactive_process"):
            for exact in ts.exact_tools:
                _add(exact)
        for ts in matched:
            for nm in avail:
                if ts.matches_tool(nm):
                    _add(nm)

        # Fill any remaining slots with general-purpose tools.
        core_ts = self._by_name.get("core_chat")
        if core_ts is not None:
            for exact in core_ts.exact_tools:
                _add(exact)

        deferred = [nm for nm in avail if nm not in seen]
        return ToolsetPlan(
            domains=domains,
            active_tools=tuple(active),
            deferred_tools=tuple(deferred),
            excluded_tools=tuple(excluded),
        )


__all__ = [
    "DEFAULT_DOMAIN_TOOLSETS",
    "DomainToolset",
    "DomainToolsetRouter",
    "ToolsetPlan",
    "get_default_status_filter",
    "set_default_status_filter",
]
