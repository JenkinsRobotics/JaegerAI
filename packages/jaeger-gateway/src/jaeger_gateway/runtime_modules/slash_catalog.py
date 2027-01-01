"""Canonical slash command catalog and inline workflow/skill parser (SSOT across WebUI, Gateway & Hermes)."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_loop.request_scope import requests_test_run

logger = logging.getLogger(__name__)

VALID_EFFORT_LEVELS: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)

_ENGINEERING = {
    '/fix': ('Diagnose, repair, test and verify locally',
             'Reproduce the problem, isolate the cause, make a focused repair and run regression tests. For local app changes build, deploy locally if safe, then verify the original behavior in the running app.'),
    '/ship': ('Build, deploy locally and verify',
              'Check scope and unrelated changes, test and build. Only after passing checks deploy to the intended local target with rollback available. Verify the served version and smoke test the running app.'),
    '/audit': ('Inspect system health and report risks',
               'Inspect the requested system read-only. Rank findings by impact with evidence and recommended fixes.'),
    '/debug': ('Reproduce and isolate a problem',
               'Investigate read-only. Reproduce safely, narrow the cause and report evidence and next steps without editing.'),
    '/qa': ('Test the running app',
            'Run non-destructive checks against the actual running app. Report expected versus observed behavior and untested paths. Do not edit or deploy.'),
}

_ENGINEERING_REQUEST = re.compile(
    r"^(?:please\s+)?(?:(?:can|could|would)\s+(?:you|u)\s+)?(?:please\s+)?"
    r"(fix|ship|deploy|audit|debug|qa|test)\s+(.+)", re.IGNORECASE,
)
_ENGINEERING_TARGET = re.compile(
    r"\b(?:nexus|jaegerai|gateway|frontend|backend|app|ui|api|build|patch|repo|code|tests?|"
    r"scroll(?:ing|bar)?|chat|streaming|sessions?|bug|crash|regression|deployment|server|dashboard|website)\b", re.IGNORECASE,
)
_NEGATED_LOCAL_DEPLOY = re.compile(
    r"\b(?:not|never|don'?t|do\s+not|without)\s+(?:local|locally|localhost|deploy|ship)\b", re.IGNORECASE,
)
_REPAIR_CONJUNCTION = re.compile(r"\b(?:and|then)\s+(?:fix|repair|patch|resolve)\b", re.IGNORECASE)
_SYMPTOM_DIAGNOSTIC = re.compile(
    r"\b(?:teleports?|jumps?|freezes?|crashes?|stalls?|broken|"
    r"(?:doesn'?t|do\s+not|don'?t|won'?t)\s+(?:scroll|align|sync|load|work)|out\s+of\s+sync)\b", re.IGNORECASE,
)
_META_SLASH_QUESTION = re.compile(
    r"^(?:please\s+)?(?:(?:can|could|would)\s+(?:you|u)\s+)?(?:please\s+)?"
    r"(?:explain|describe|compare|summarize|document|"
    r"what\s+(?:is|are|does|do)|how\s+(?:does|do)|tell\s+me\s+about|difference\s+between)\b", re.IGNORECASE,
)


def infer_engineering_workflow(prompt: str) -> str | None:
    text = prompt.strip()
    if not text or _META_SLASH_QUESTION.match(text):
        return None
    match = _ENGINEERING_REQUEST.match(text)
    if match:
        action, tail = match[1].lower(), match[2]
        if not _ENGINEERING_TARGET.search(tail):
            return None
        if action in ('ship', 'deploy'):
            if _NEGATED_LOCAL_DEPLOY.search(tail) or not re.search(r'\b(?:local|locally|localhost)\b', tail, re.IGNORECASE):
                return None
            return '/ship'
        if action in ('test', 'qa'):
            return '/fix' if _REPAIR_CONJUNCTION.search(tail) else '/qa'
        return '/' + action
    if not text.endswith('?') and _ENGINEERING_TARGET.search(text) and _SYMPTOM_DIAGNOSTIC.search(text):
        # A symptom alone implies investigation. An explicit test request
        # stays in the existing mode, including owner-selected PLAN or CHAT.
        return None if requests_test_run(text) else '/debug'
    return None


SLASH_COMMAND_SPECS: tuple[dict[str, str], ...] = (
    *({"name": key, "usage": key + " <target>", "description": desc, "category": "workflow"}
      for key, (desc, _) in _ENGINEERING.items()),
    # Autonomous workflow & planning commands (Antigravity / Codex / Claude Code parity)
    {"name": "/goal", "usage": "/goal <objective>", "description": "Save a persistent goal and drive multi-step execution until verified.", "category": "workflow"},
    {"name": "/plan", "usage": "/plan [task]", "description": "Create a step-by-step plan before coding (or toggle read-only PLAN mode with no args).", "category": "workflow"},
    {"name": "/teamwork", "usage": "/teamwork <task>", "description": "Coordinate Tier-1 native specialist agents in parallel with verified deliverables.", "category": "workflow"},
    {"name": "/swarm", "usage": "/swarm <task>", "description": "Alias for /teamwork — fan out across native specialist agents.", "category": "workflow"},
    {"name": "/boost", "usage": "/boost <task>", "description": "Deep-thinking, multi-perspective pass with rigorous verification.", "category": "workflow"},
    {"name": "/grill-me", "usage": "/grill-me <topic>", "description": "Interactive design interview to resolve requirements and trade-offs first.", "category": "workflow"},
    {"name": "/review", "usage": "/review [scope]", "description": "Defect-first code review of uncommitted changes or a target scope.", "category": "workflow"},
    {"name": "/schedule", "usage": "/schedule <task and timing>", "description": "Create a recurring or one-shot scheduled job or check-back.", "category": "workflow"},
    {"name": "/learn", "usage": "/learn <rule or lesson>", "description": "Persist a correction, workflow preference, or reusable skill.", "category": "workflow"},
    # Session & context commands
    {"name": "/compact", "usage": "/compact", "description": "Compact session context into a structured summary (alias: /compress).", "category": "session"},
    {"name": "/compress", "usage": "/compress", "description": "Compress session context into a structured summary.", "category": "session"},
    {"name": "/diff", "usage": "/diff", "description": "Show uncommitted file edits in the current session.", "category": "session"},
    {"name": "/fork", "usage": "/fork", "description": "Fork the current session into a new Focus thread.", "category": "session"},
    {"name": "/fresh", "usage": "/fresh", "description": "Start fresh in this chat without carrying forward its topic digest.", "category": "session"},
    {"name": "/reset", "usage": "/reset", "description": "Reset active chat context while preserving searchable history.", "category": "session"},
    {"name": "/clear", "usage": "/clear", "description": "Clear local view marker.", "category": "session"},
    # Mode, agent, model & system commands
    {"name": "/agents", "usage": "/agents", "description": "List native agents (Tier 1) and overflow/external runners (Tier 2–3) with models.", "category": "agents"},
    {"name": "/workers", "usage": "/workers", "description": "Alias for /agents — inspect specialist priority tiers and live status.", "category": "agents"},
    {"name": "/chat", "usage": "/chat", "description": "Switch session to conversation-only mode (no tools).", "category": "mode"},
    {"name": "/agent", "usage": "/agent", "description": "Switch session to full agent execution mode.", "category": "mode"},
    {"name": "/model", "usage": "/model [id]", "description": "Show current model or switch the active model.", "category": "models"},
    {"name": "/models", "usage": "/models", "description": "Show available models and subscriptions.", "category": "models"},
    {"name": "/effort", "usage": "/effort [level]", "description": "Show or update reasoning effort (none|minimal|low|medium|high|xhigh|max|ultra).", "category": "models"},
    {"name": "/sessions", "usage": "/sessions [limit]", "description": "List recent persisted sessions.", "category": "sessions"},
    {"name": "/search", "usage": "/search <query>", "description": "Search session message history.", "category": "sessions"},
    {"name": "/memory", "usage": "/memory [query]", "description": "List or search saved memory facts.", "category": "memory"},
    {"name": "/skills", "usage": "/skills [query]", "description": "List discovered skills (optional filter).", "category": "skills"},
    {"name": "/tools", "usage": "/tools", "description": "List available tools.", "category": "tools"},
    {"name": "/mcp", "usage": "/mcp", "description": "Show configured MCP servers and live health.", "category": "system"},
    {"name": "/cron", "usage": "/cron", "description": "List scheduled jobs and active routines.", "category": "system"},
    {"name": "/status", "usage": "/status", "description": "Show live JaegerAI Gateway runtime, model, and session status.", "category": "system"},
    {"name": "/health", "usage": "/health [repair]", "description": "Run Gateway self-health diagnostics (or repair).", "category": "system"},
    {"name": "/help", "usage": "/help", "description": "List available slash commands and usage.", "category": "system"},
)

SLASH_COMMAND_HELP: tuple[tuple[str, str], ...] = tuple(
    (spec["usage"], spec["description"]) for spec in SLASH_COMMAND_SPECS
)

WORKFLOW_SLASH_VERBS: frozenset[str] = frozenset({
    *_ENGINEERING,
    "/goal",
    "/plan",
    "/teamwork",
    "/swarm",
    "/boost",
    "/grill-me",
    "/review",
    "/schedule",
    "/learn",
})

_CODE_SEGMENT_RE = re.compile(r"```[\s\S]*?```|`[^`\n]+`")
_INLINE_SLASH_TOKEN_RE = re.compile(r"(?<!\S)/([a-zA-Z][a-zA-Z0-9_-]{0,63})(?=$|\s|[,.;:!?)\]])")


def list_slash_commands(
    *,
    rt: Any = None,
    skills_provider: Callable[[], list[dict[str, Any]]] | None = None,
    disabled_ids: Sequence[str] = (),
    session_id: str | None = None,
) -> dict[str, Any]:
    """Return canonical slash commands + discovered skill slash targets for WebUI & clients."""
    commands = [dict(spec) for spec in SLASH_COMMAND_SPECS]
    skills: list[dict[str, Any]] = []
    raw_skills: list[Any] = []
    if callable(skills_provider):
        try:
            raw_skills = list(skills_provider() or [])
        except Exception:
            logger.debug("skills_provider failed in list_slash_commands", exc_info=True)
    elif rt is not None:
        try:
            from .memory_wiki_service import discover_skills

            raw_skills = list(discover_skills(rt) or [])
        except Exception:
            logger.debug("discover_skills failed in list_slash_commands", exc_info=True)
    from jaeger_skills import is_skill_disabled

    from .skill_activation_service import effective_disabled_skill_ids

    eff_disabled = effective_disabled_skill_ids(rt, disabled_ids, session_id=session_id) if rt is not None else tuple(disabled_ids)
    seen_names = {spec["name"].lower() for spec in SLASH_COMMAND_SPECS}
    for entry in raw_skills:
        if not isinstance(entry, Mapping):
            continue
        raw_name = str(entry.get("name") or entry.get("id") or "").strip()
        if not raw_name or is_skill_disabled(raw_name, disabled_ids=eff_disabled):
            continue
        slash_name = raw_name if raw_name.startswith("/") else f"/{raw_name}"
        key = slash_name.lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        skills.append({
            "name": slash_name,
            "usage": f"{slash_name} [instructions]",
            "description": str(entry.get("description") or f"Invoke skill {raw_name}").strip()[:200],
            "category": "skill",
            "skill_name": raw_name,
            "path": str(entry.get("path") or ""),
        })
    return {
        "ok": True,
        "commands": commands,
        "skills": skills,
        "count": len(commands),
        "skills_count": len(skills),
    }


def _discover_skill_index(
    rt: Any = None,
    available_skills: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    disabled_ids: Sequence[str] = (),
    session_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Build a lowercase skill-name -> metadata map for inline `/<skill-name>` invocation."""
    from jaeger_skills import is_skill_disabled

    from .skill_activation_service import effective_disabled_skill_ids

    eff_disabled = effective_disabled_skill_ids(rt, disabled_ids, session_id=session_id) if rt is not None else tuple(disabled_ids)
    index: dict[str, dict[str, Any]] = {}
    if isinstance(available_skills, Mapping):
        for k, v in available_skills.items():
            name = str((v.get("name") if isinstance(v, Mapping) else None) or k or "").strip()
            if name and not is_skill_disabled(name, disabled_ids=eff_disabled):
                index[name.lower()] = dict(v) if isinstance(v, Mapping) else {"name": name}
        return index
    if rt is None:
        return index
    try:
        from .memory_wiki_service import discover_skills

        for entry in discover_skills(rt) or ():
            if not isinstance(entry, Mapping):
                continue
            name = str(entry.get("name") or "").strip()
            if name and name.lower() not in index and not is_skill_disabled(name, disabled_ids=eff_disabled):
                index[name.lower()] = dict(entry)
    except Exception:
        logger.debug("Skill index discovery skipped during inline slash parsing", exc_info=True)
    return index


def _load_skill_content(meta: Mapping[str, Any], max_chars: int = 12000) -> str:
    """Read skill markdown content safely for progressive-disclosure injection."""
    inline_text = meta.get("content")
    if isinstance(inline_text, str) and inline_text.strip():
        return inline_text.strip()[:max_chars]
    raw_path = str(meta.get("path") or "").strip()
    if not raw_path or raw_path.startswith("minecraft://"):
        desc = str(meta.get("description") or "").strip()
        return desc[:max_chars] if desc else ""
    try:
        path = Path(raw_path)
        if path.is_dir():
            path = path / "SKILL.md"
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace").strip()[:max_chars]
    except OSError:
        logger.debug("Unable to read skill file %s", raw_path, exc_info=True)
    return ""


def _workflow_directive_block(verb: str, _body: str) -> str:
    if verb in _ENGINEERING:
        return (
            f"[Slash workflow: {verb}]\n{_ENGINEERING[verb][1]} "
            "Respect request limits, permissions and read-only modes. No external publication. "
            "Ask for a missing target before acting. Separate test results from live verification and name blockers."
        )
    if verb == "/goal":
        return (
            "[Slash workflow: /goal]\n"
            "Autonomous completion mode: drive this owner goal all the way to a verified final deliverable. Do NOT stop early after planning or partial work.\n"
            "1. Break the goal into concrete steps with real acceptance criteria and verification commands.\n"
            "2. Execute directly with your tools or coordinate Tier-1 native Jaeger agents (`systems_principal`, "
            "`reliability_auditor`, `research_strategist`, `robotics_architect`, `creative_producer`) "
            "via `delegate_task` / `propose_work_plan`.\n"
            "3. Run real tests/checks and confirm passing output before marking the goal complete."
        )
    if verb == "/plan":
        return (
            "[Slash workflow: /plan]\n"
            "Unified read-only planning mode (Codex/Antigravity parity): inspect relevant files and ask any essential clarifying questions via `ask_user` BEFORE editing code.\n"
            "Produce a clear, structured implementation plan with target files, architecture decisions, verification commands, and acceptance criteria.\n"
            "Call `propose_work_plan` (with `kind=\"inferred\"` so it waits for review) to attach a one-click **Proceed / Implement** button that executes the approved plan without retyping. "
            "Do NOT mutate code files during this planning turn; any combined mutating command (`/fix`, `/goal`, `/ship`) runs only after owner approval."
        )
    if verb in ("/teamwork", "/swarm"):
        return (
            "[Slash workflow: /teamwork]\n"
            "Coordinate a multi-agent team pass across Jaeger's **Tier-1 native built-in agents** "
            "(`systems_principal`, `reliability_auditor`, `research_strategist`, "
            "`robotics_architect`, `creative_producer`) via `delegate_task` using your configured providers. "
            "Do NOT use Tier-2/3 external runners (`hermes`, `codex`, `antigravity`, `acp_delegate`) unless explicitly asked or native quotas fail. "
            "Give each agent an isolated scope (and `isolate_worktree=true` for parallel edits), require real file diffs and executable test output "
            "before accepting any handoff, and synthesize verified results."
        )
    if verb == "/boost":
        return (
            "[Slash workflow: /boost]\n"
            "Use deep analytical reasoning: map root causes and edge cases first, consider alternative architectures and failure modes, "
            "execute with Tier-1 native tools/agents as needed, and run real non-mocked verification before claiming completion."
        )
    if verb == "/grill-me":
        return (
            "[Slash workflow: /grill-me]\n"
            "Run a focused interactive design interview BEFORE editing any files. "
            "Use `ask_user` (or concise numbered questions with a recommended default for each) to ask 3–5 high-leverage clarifying "
            "questions resolving ambiguity, scope, edge cases, and trade-offs. Wait for the owner's answers before writing code."
        )
    if verb == "/review":
        return (
            "[Slash workflow: /review]\n"
            "Perform a read-only, defect-first code review. Inspect real files and diffs (do NOT edit files). "
            "Prioritize correctness bugs, contract mismatches, concurrency/state issues, security flaws, and missing tests. "
            "Cite exact file paths and line numbers for every actionable finding."
        )
    if verb == "/schedule":
        return (
            "[Slash workflow: /schedule]\n"
            "Create or update a real persisted schedule using `propose_scheduled_job` (or `check_back` for a one-shot follow-up). "
            "Confirm the exact cron/time, target session, and job ID returned by the tool — never claim a schedule was created without a tool receipt."
        )
    if verb == "/learn":
        return (
            "[Slash workflow: /learn]\n"
            "Persist this correction, preference, or reusable workflow durably using `memory_remember` (for owner preferences/facts) "
            "or `save_workspace_skill` (for reusable multi-step procedures). Report the exact stored key or skill path."
        )
    return f"[Slash workflow: {verb}]"


def extract_inline_slash_commands(
    prompt: str,
    *,
    rt: Any = None,
    available_skills: Mapping[str, Mapping[str, Any]] | None = None,
    disabled_ids: Sequence[str] = (),
    session_id: str | None = None,
) -> dict[str, Any] | None:
    """Extract workflow slash commands and `/<skill-name>` invocations from ANY position in ``prompt``."""
    raw = (prompt or "").strip()
    if not raw or "/" not in raw:
        return None
    if raw.startswith("[In character: ") and "]\n\n" in raw:
        raw = raw.split("]\n\n", 1)[1].strip()
    if not raw.startswith("/") and _META_SLASH_QUESTION.match(raw):
        return None

    skill_index = _discover_skill_index(rt=rt, available_skills=available_skills, disabled_ids=disabled_ids, session_id=session_id)
    code_spans = [(m.start(), m.end()) for m in _CODE_SEGMENT_RE.finditer(raw)]

    def _in_code(pos: int) -> bool:
        return any(s <= pos < e for s, e in code_spans)

    matched_spans: list[tuple[int, int]] = []
    workflows: list[str] = []
    seen_wf: set[str] = set()
    skills: list[dict[str, str]] = []
    seen_skills: set[str] = set()

    for m in _INLINE_SLASH_TOKEN_RE.finditer(raw):
        if _in_code(m.start()):
            continue
        end_pos = m.end()
        if end_pos < len(raw) and raw[end_pos] == "/":
            continue
        token_name = m.group(1).lower()
        verb = f"/{token_name}"
        if verb in WORKFLOW_SLASH_VERBS:
            matched_spans.append((m.start(), end_pos))
            canonical = "/teamwork" if verb == "/swarm" else verb
            if canonical not in seen_wf:
                seen_wf.add(canonical)
                workflows.append(canonical)
        elif token_name in skill_index:
            matched_spans.append((m.start(), end_pos))
            if token_name not in seen_skills:
                seen_skills.add(token_name)
                meta = skill_index[token_name]
                skills.append({
                    "name": str(meta.get("name") or token_name),
                    "path": str(meta.get("path") or ""),
                    "content": _load_skill_content(meta),
                })

    if not workflows and not skills:
        return None

    parts: list[str] = []
    cursor = 0
    for start, end in matched_spans:
        parts.append(raw[cursor:start])
        cursor = end
    parts.append(raw[cursor:])
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in "".join(parts).splitlines()]
    cleaned_prompt = "\n".join(ln for ln in cleaned_lines if ln).strip()

    if not skills and workflows == ["/plan"] and not cleaned_prompt:
        return None
    if not skills and workflows == ["/goal"] and (not cleaned_prompt or cleaned_prompt.lower() == "status"):
        return None

    wf_set = set(workflows)
    goal_mode = "/goal" in wf_set
    plan_active = "/plan" in wf_set
    has_readonly = bool(wf_set & {"/plan", "/grill-me", "/review", "/audit", "/debug", "/qa"})
    has_mutating = bool(wf_set & {"/goal", "/fix", "/ship"})
    # Explicit mixed-command rule: `/plan` ALWAYS stays read-only first (never silently cleared by `/fix`, `/goal`, `/ship`).
    read_only_turn = True if plan_active else (has_readonly and not has_mutating)
    force_agent_mode = bool(wf_set & {"/goal", "/teamwork"}) and not read_only_turn
    plan_review_only = plan_active
    mixed_mutating_deferred = tuple(sorted(wf_set & {"/goal", "/fix", "/ship"})) if plan_active else ()
    elevate_effort = "/boost" in wf_set
    boost_budget = bool(wf_set & {"/goal", "/teamwork", "/boost"})
    continue_after_verify = bool(wf_set & {"/goal", "/fix", "/ship", "/teamwork"}) and not read_only_turn

    promoted: list[str] = []
    extra_allowed: set[str] = set()
    if "/plan" in wf_set:
        promoted.extend(["propose_work_plan", "ask_user", "update_steps"])
        extra_allowed.update({"propose_work_plan", "ask_user", "update_steps"})
    if "/grill-me" in wf_set:
        promoted.append("ask_user")
        extra_allowed.add("ask_user")
    if "/goal" in wf_set:
        promoted.extend(["update_steps", "propose_work_plan", "delegate_task", "task_board_add", "task_board_list", "list_workers"])
    if "/teamwork" in wf_set:
        promoted.extend(["update_steps", "delegate_task", "list_workers", "propose_work_plan", "task_board_add", "task_board_list"])
    if "/schedule" in wf_set:
        promoted.extend(["propose_scheduled_job", "check_back", "list_scheduled_jobs"])
    if "/learn" in wf_set:
        promoted.extend(["memory_remember", "save_workspace_skill"])
    promoted_unique = tuple(dict.fromkeys(promoted))

    default_bodies = {
        **{key: "Ask which target to use before acting." for key in _ENGINEERING},
        "/teamwork": "Inspect the current goal/context and coordinate the Tier-1 native specialist team.",
        "/boost": "Perform a deep, multi-perspective review of the active task and verify every invariant.",
        "/grill-me": "our current project or plan",
        "/review": "all uncommitted changes (`git status` and `git diff`)",
        "/schedule": "List current schedules and ask what recurring or one-shot task should be scheduled.",
        "/learn": "Summarize the key lesson from our recent turns and ask what to persist.",
    }
    effective_body = cleaned_prompt or default_bodies.get(workflows[0] if workflows else "", raw)

    sections: list[str] = []
    for wf in workflows:
        sections.append(_workflow_directive_block(wf, effective_body))
    for sk in skills:
        if sk["content"]:
            sections.append(
                f"<invoked_skill name=\"{sk['name']}\" path=\"{sk['path']}\">\n"
                f"{sk['content']}\n"
                "</invoked_skill>\n"
                f"Follow the invoked `{sk['name']}` skill instructions above for this request."
            )
        else:
            sections.append(f"[Invoked skill: /{sk['name']}] Apply the `{sk['name']}` skill workflow.")
    sections.append(f"Request:\n{effective_body}")
    directive = "\n\n".join(sections)

    primary_cmd = workflows[0] if workflows else f"/{skills[0]['name']}"
    return {
        "workflow_command": primary_cmd,
        "workflows": tuple(workflows),
        "skills": tuple({"name": s["name"], "path": s["path"]} for s in skills),
        "cleaned_prompt": cleaned_prompt,
        "topic": effective_body,
        "directive": directive,
        "goal_mode": goal_mode,
        "force_agent_mode": force_agent_mode,
        "goal_text": cleaned_prompt if goal_mode else "",
        "read_only_turn": read_only_turn,
        "plan_review_only": plan_review_only,
        "mixed_mutating_deferred": mixed_mutating_deferred,
        "elevate_effort": elevate_effort,
        "boost_budget": boost_budget,
        "continue_after_verify": continue_after_verify,
        "promoted_tools": promoted_unique,
        "extra_allowed_tools": frozenset(extra_allowed),
    }


def expand_workflow_slash_command(
    prompt: str,
    *,
    rt: Any = None,
    available_skills: Mapping[str, Mapping[str, Any]] | None = None,
    disabled_ids: Sequence[str] = (),
    session_id: str | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Expand workflow slash commands and `/<skill>` tokens anywhere in ``prompt`` into directives + harness flags."""
    parsed = extract_inline_slash_commands(prompt, rt=rt, available_skills=available_skills, disabled_ids=disabled_ids, session_id=session_id)
    if parsed is None and (workflow := infer_engineering_workflow(prompt)):
        parsed = extract_inline_slash_commands(f"{workflow} {prompt}", rt=rt, available_skills=available_skills, disabled_ids=disabled_ids, session_id=session_id)
    if parsed is None:
        return None
    meta = {k: v for k, v in parsed.items() if k != "directive"}
    return str(parsed["directive"]), meta


__all__ = [
    "SLASH_COMMAND_HELP",
    "SLASH_COMMAND_SPECS",
    "VALID_EFFORT_LEVELS",
    "WORKFLOW_SLASH_VERBS",
    "expand_workflow_slash_command",
    "extract_inline_slash_commands",
    "list_slash_commands",
]
