"""Behavioral consistency eval harness for JaegerAI (20 everyday asks x 3 phrasings = 60 cases).

Verifies that paraphrased real-world asks deterministically route to the exact same Domain
Toolset(s), keep active tool schemas <= 24 per turn, never reference hidden tools in the active
system prompt, and keep the static core prompt under budget.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import re
from typing import Any


@dataclass(frozen=True)
class ConsistencyCase:
    case_id: str
    intent: str
    phrasing: str
    expected_domains: tuple[str, ...]
    expected_tools_any: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConsistencyCaseResult:
    case_id: str
    intent: str
    phrasing: str
    passed: bool
    routed_domains: tuple[str, ...]
    active_tool_count: int
    missing_expected_tools: tuple[str, ...] = ()
    hidden_prompt_tools: tuple[str, ...] = ()
    error: str = ""


@dataclass(frozen=True)
class ConsistencyReport:
    total: int
    passed: int
    pass_rate: float
    group_consistency_rate: float
    max_active_tools: int
    failures: tuple[ConsistencyCaseResult, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "pass_rate": round(self.pass_rate, 4),
            "group_consistency_rate": round(self.group_consistency_rate, 4),
            "max_active_tools": self.max_active_tools,
            "failure_count": len(self.failures),
            "failures": [
                {
                    "case_id": f.case_id,
                    "intent": f.intent,
                    "phrasing": f.phrasing,
                    "routed_domains": list(f.routed_domains),
                    "active_tool_count": f.active_tool_count,
                    "missing_expected_tools": list(f.missing_expected_tools),
                    "hidden_prompt_tools": list(f.hidden_prompt_tools),
                    "error": f.error,
                }
                for f in self.failures
            ],
            "details": self.details,
        }


# 20 real-world everyday Jaeger asks x 3 distinct phrasings = 60 deterministic cases
_CANONICAL_SCENARIOS: tuple[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, str, str]], ...] = (
    # --- Home Control (HomeKit / Lights) ---
    (
        "lights_on",
        ("home_control",),
        ("desk_light", "home_control", "homekit_set"),
        (
            "Turn on the ceiling lights",
            "Can you switch the Nanoleaf lights on in the room?",
            "Lights on please, it's dark in here",
        ),
    ),
    (
        "desk_lamp",
        ("home_control",),
        ("desk_light",),
        (
            "Turn on my desk light",
            "Switch the headlights lamp off",
            "Toggle the desk lamp please",
        ),
    ),
    (
        "home_scene",
        ("home_control",),
        ("desk_light", "home_control", "homekit_set"),
        (
            "Set the room lights to 50 percent brightness",
            "Dim the bedroom Nanoleaf mood light",
            "Check my HomeKit rooms and lights",
        ),
    ),
    # --- Droid Vision & Gimbal Embodiment ---
    (
        "camera_look",
        ("droid_vision",),
        ("droid_look",),
        (
            "What do you see right now?",
            "Look through your camera and tell me what's on my desk",
            "Take a look around the room",
        ),
    ),
    (
        "gimbal_move",
        ("droid_vision",),
        ("droid_act",),
        (
            "Pan the gimbal to the left",
            "Look over to the right side of the room",
            "Nod your head and center the camera",
        ),
    ),
    (
        "room_people",
        ("droid_vision",),
        ("identify_room_people",),
        (
            "Who is in the room with you?",
            "Check how many people are present right now",
            "Can you see who's sitting at the desk?",
        ),
    ),
    (
        "remember_face",
        ("droid_vision",),
        ("remember_person",),
        (
            "Meet Alex, remember their face for next time",
            "This is Sam on the left, remember them",
            "Learn my friend Jordan's face",
        ),
    ),
    (
        "droid_sleep_wake",
        ("droid_vision",),
        ("droid_act",),
        (
            "Go to sleep and park the camera for the night",
            "Wake up Droid mode",
            "Stand down and turn off the camera",
        ),
    ),
    # --- Media, Speakers & Browser ---
    (
        "switch_speakers",
        ("media_browser",),
        ("audio_output",),
        (
            "Switch Mac audio output to the LG UltraFine monitor",
            "Move Safari sound back to internal speakers",
            "List my Mac speaker outputs",
        ),
    ),
    (
        "play_youtube",
        ("media_browser",),
        ("open_in_browser", "web_search"),
        (
            "Play some lo-fi hip hop on YouTube in Safari",
            "Open https://example.com in my browser",
            "Put on a synthwave YouTube video",
        ),
    ),
    (
        "send_media",
        ("media_browser",),
        ("send_chat_media",),
        (
            "Show me the video you just rendered in chat",
            "Send that PNG render inline so I can watch it",
            "Display the generated clip here",
        ),
    ),
    # --- Apple PIM ---
    (
        "apple_mail_calendar",
        ("apple_pim",),
        ("apple_mail", "apple_calendar", "macos_mail", "macos_calendar"),
        (
            "Check my unread Apple Mail from today",
            "What is on my Apple Calendar this afternoon?",
            "Show my upcoming calendar events and recent emails",
        ),
    ),
    (
        "apple_reminders_notes",
        ("apple_pim",),
        ("apple_reminders", "apple_notes", "macos_reminders", "macos_notes"),
        (
            "Add a reminder to buy servo cables tomorrow",
            "Search my Apple Notes for the robot wiring list",
            "Check my Reminders and Notes",
        ),
    ),
    (
        "apple_contacts_music",
        ("apple_pim",),
        ("apple_contacts", "apple_music", "apple_photos", "apple_shortcuts"),
        (
            "Look up Alex in my Apple Contacts",
            "Pause Apple Music and check my recent Photos",
            "Run my Find My shortcut",
        ),
    ),
    # --- Coding & Workspace ---
    (
        "code_edit_test",
        ("coding_workspace",),
        ("read_file", "edit_file", "shell"),
        (
            "Read host_droid.py and fix the PTZ resolution bug",
            "Run pytest on packages/jaeger-droid/tests",
            "Search the codebase for _resolve_droid_ptz",
        ),
    ),
    (
        "workspace_index",
        ("coding_workspace",),
        ("index_workspace", "search_workspace"),
        (
            "Index my ~/Documents folder for fast search",
            "Search my indexed workspace files for invoices",
            "Rebuild the local FTS workspace index",
        ),
    ),
    # --- Remote Nodes & Tailscale ---
    (
        "remote_tailscale",
        ("remote_nodes",),
        ("remote_connect", "tailscale_peers", "remote_discover"),
        (
            "Connect to my Linux workstation over Tailscale",
            "List reachable Tailscale peers and SSH hosts",
            "Run nvidia-smi on my remote GPU machine",
        ),
    ),
    # --- Memory, Persistent Goals, Sessions & Scheduling ---
    (
        "goals_and_schedule",
        ("memory_goals_schedule",),
        ("persistent_goals", "propose_scheduled_job"),
        (
            "Save this as a top-priority persistent goal",
            "Schedule a recurring job every morning at 8am",
            "Update my active project goals and work plan",
        ),
    ),
    (
        "focus_threads",
        ("memory_goals_schedule",),
        ("session_list", "session_delete"),
        (
            "List all Focus threads in my chat sidebar",
            "Clean up and delete old Focus threads",
            "Search my past chat sessions for dentist",
        ),
    ),
    # --- Core Chat / Self-Health ---
    (
        "self_health_and_chat",
        ("core_chat",),
        ("self_health",),
        (
            "Run self health diagnostics on the Gateway",
            "Check if your Gateway build or state dir is stale",
            "Hey Jaeger, how are you doing today?",
        ),
    ),
)


def default_consistency_cases() -> list[ConsistencyCase]:
    cases: list[ConsistencyCase] = []
    for intent, domains, tools_any, phrasings in _CANONICAL_SCENARIOS:
        for idx, text in enumerate(phrasings, start=1):
            cases.append(
                ConsistencyCase(
                    case_id=f"{intent}_v{idx}",
                    intent=intent,
                    phrasing=text,
                    expected_domains=domains,
                    expected_tools_any=tools_any,
                )
            )
    return cases


_BACKTICK_TOOL_RE = re.compile(r"`([a-z][a-z0-9_]{2,})(?:\([^)]*\))?`")


def find_hidden_prompt_tools(
    prompt_text: str,
    active_tools: Iterable[str],
    all_registered_tools: Iterable[str],
) -> list[str]:
    """Return sorted list of registered tool names referenced in prompt_text but absent from active_tools."""
    active_set = {str(t).strip() for t in active_tools}
    registered_set = {str(t).strip() for t in all_registered_tools}
    referenced = {m.group(1) for m in _BACKTICK_TOOL_RE.finditer(prompt_text or "")}
    hidden = sorted((referenced & registered_set) - active_set)
    return hidden


def estimate_prompt_tokens(text: str) -> int:
    """Fast deterministic token estimate (~4 chars/token) for CI prompt-budget enforcement."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)


def evaluate_routing_consistency(
    route_fn: Callable[[str], Mapping[str, Any]],
    *,
    cases: Sequence[ConsistencyCase] | None = None,
    all_registered_tools: Iterable[str] = (),
    max_active_tools_budget: int = 24,
) -> ConsistencyReport:
    """Evaluate a DomainToolsetRouter across all 60 paraphrased consistency cases.

    ``route_fn(prompt)`` must return a mapping with:
      - ``domains``: sequence of matched domain names
      - ``active_tools``: sequence of active tool names exposed to the model
      - ``prompt_block`` (optional): domain prompt text rendered for this turn
    """
    suite = list(cases) if cases is not None else default_consistency_cases()
    reg_set = {str(t) for t in all_registered_tools}
    results: list[ConsistencyCaseResult] = []
    domains_by_intent: dict[str, list[tuple[str, ...]]] = {}
    max_seen = 0

    for case in suite:
        out = route_fn(case.phrasing)
        domains = tuple(str(d) for d in (out.get("domains") or ()))
        active = tuple(str(t) for t in (out.get("active_tools") or ()))
        prompt_block = str(out.get("prompt_block") or "")
        max_seen = max(max_seen, len(active))
        domains_by_intent.setdefault(case.intent, []).append(domains)

        domain_ok = all(d in domains for d in case.expected_domains)
        tools_ok = True
        missing_tools: list[str] = []
        if case.expected_tools_any and reg_set:
            relevant_expected = [t for t in case.expected_tools_any if t in reg_set]
            if relevant_expected and not any(t in active for t in relevant_expected):
                tools_ok = False
                missing_tools = relevant_expected
        budget_ok = len(active) <= max_active_tools_budget
        hidden = find_hidden_prompt_tools(prompt_block, active, reg_set) if reg_set else []
        present_forbidden = [t for t in case.forbidden_tools if t in active]
        passed = domain_ok and tools_ok and budget_ok and not hidden and not present_forbidden
        err_parts: list[str] = []
        if not domain_ok:
            err_parts.append(f"expected domains {case.expected_domains}, got {domains}")
        if not tools_ok:
            err_parts.append(f"missing any expected tool from {missing_tools}")
        if not budget_ok:
            err_parts.append(f"active_tools={len(active)} exceeds budget {max_active_tools_budget}")
        if hidden:
            err_parts.append(f"prompt references hidden tools: {hidden}")
        if present_forbidden:
            err_parts.append(f"forbidden tools exposed: {present_forbidden}")

        results.append(
            ConsistencyCaseResult(
                case_id=case.case_id,
                intent=case.intent,
                phrasing=case.phrasing,
                passed=passed,
                routed_domains=domains,
                active_tool_count=len(active),
                missing_expected_tools=tuple(missing_tools),
                hidden_prompt_tools=tuple(hidden),
                error="; ".join(err_parts),
            )
        )

    passed_count = sum(1 for r in results if r.passed)
    # Group consistency: all 3 phrasings of an intent hit the required expected_domains consistently
    consistent_groups = 0
    for intent, group_runs in domains_by_intent.items():
        expected = next(c.expected_domains for c in suite if c.intent == intent)
        if all(all(d in run for d in expected) for run in group_runs):
            consistent_groups += 1
    group_rate = consistent_groups / max(1, len(domains_by_intent))
    failures = tuple(r for r in results if not r.passed)
    return ConsistencyReport(
        total=len(results),
        passed=passed_count,
        pass_rate=passed_count / max(1, len(results)),
        group_consistency_rate=group_rate,
        max_active_tools=max_seen,
        failures=failures,
        details={"intents_evaluated": len(domains_by_intent), "consistent_intents": consistent_groups},
    )


__all__ = [
    "ConsistencyCase",
    "ConsistencyCaseResult",
    "ConsistencyReport",
    "default_consistency_cases",
    "estimate_prompt_tokens",
    "evaluate_routing_consistency",
    "find_hidden_prompt_tools",
]
