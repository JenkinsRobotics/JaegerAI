"""Phase 2 — Universal Gateway Conversation Manager for JaegerAI Group Chat.

Coordinates multi-agent participation across all 10 conversation modes using one
universal engine with interchangeable policies—without permanent first-speaker bias
toward the primary agent, without expensive router LLM calls when deterministic
scoring suffices, and with first-class Speak / React / Pass (natural silence) and
repetitive-reply suppression.
"""

from __future__ import annotations

import logging
import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..group_settings import GroupRoomSettings
from .group_agent_context import GroupMemberProfile, normalize_member_token

logger = logging.getLogger(__name__)

MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_-]{1,64})")
BROADCAST_MENTIONS = frozenset({"all", "everyone", "everybody", "team", "room"})

_ROLL_CALL_RE = re.compile(
    r"^\s*(?:who(?:'s|\s+is)\s+(?:here|in\s+here|in\s+the\s+room|online)|sound\s+off|roll\s+call|introduce\s+yourselves)[?!.]*\s*$",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|yo|sup|good\s+(?:morning|afternoon|evening)|howdy|greetings|what'?s\s+up)(?:\s+(?:there|everyone|team|guys|folks|all|y'?all))?[?!.,]*\s*$",
    re.IGNORECASE,
)
_MULTI_STEP_VERIFY_RE = re.compile(
    r"\b(?:and\s+(?:then\s+)?(?:verify|review|audit|check|confirm)|review\s+and\s+verify)\b",
    re.IGNORECASE,
)
_DISAGREEMENT_SIGNAL_RE = re.compile(
    r"\b(?:disagree|however|counterpoint|on\s+the\s+other\s+hand|actually|challenge|caveat|push\s+back|alternative|risk|blocker|bug|wait)\b",
    re.IGNORECASE,
)
_PASS_TOKEN_RE = re.compile(r"^\s*(?:\[PASS\]|<pass\s*/?>|PASS|\[SILENT\]|\[NO_REPLY\])\s*$", re.IGNORECASE)
_REACT_TOKEN_RE = re.compile(r"^\s*\[REACT:\s*([^\]]{1,12})\s*\]\s*$", re.IGNORECASE)

_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "systems": ("architecture", "system", "kernel", "rust", "performance", "latency", "concurrency", "database", "sql", "sqlite", "network", "protocol", "gateway", "backend", "infra", "refactor", "code", "implement", "fix", "patch"),
    "qa": ("test", "qa", "verify", "verification", "audit", "reliability", "regression", "bug", "flake", "flaky", "ci", "release", "safety", "estop", "edge case", "security", "permission"),
    "research": ("research", "paper", "study", "compare", "benchmark", "literature", "strategy", "market", "survey", "history", "trend", "analyze", "synthesis"),
    "design": ("ui", "ux", "design", "css", "layout", "typography", "color", "animation", "mobile", "iphone", "duo", "screen", "visual", "accessibility", "wcag"),
    "coordination": ("plan", "roadmap", "coordinate", "prioritize", "schedule", "goal", "assign", "summary", "status", "overview"),
}


@dataclass(frozen=True)
class SpeakerCandidateScore:
    member: GroupMemberProfile
    score: float
    reasons: tuple[str, ...] = ()


@dataclass
class TurnRoutingPlan:
    effective_mode: str
    speaker_selection: str
    initial_speakers: list[GroupMemberProfile]
    can_pass_ids: set[str] = field(default_factory=set)
    blind_parallel: bool = False
    consolidate_consensus: bool = False
    synthesizer: GroupMemberProfile | None = None
    allow_followups: bool = True
    max_followups: int = 3
    max_rounds: int = 5
    max_total_turns: int = 6
    role_directives: dict[str, str] = field(default_factory=dict)
    next_round_robin_cursor: int | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ParticipationOutcome:
    decision: str  # "speak" | "pass" | "react"
    text: str = ""
    reaction_emoji: str = ""
    reason: str = ""


def detect_direct_addressed_members(
    prompt: str,
    members: Sequence[GroupMemberProfile],
) -> tuple[list[GroupMemberProfile], bool]:
    """Return `(addressed_members, is_broadcast)` from `@mentions` or natural vocative addressing.

    Handles both `@alpha what do you think?` and natural human addressing like
    `Alpha, what do you think?`, `Hey Ares — can you check this?`, or `Question for Rivet:`.
    """
    if not members:
        return [], False
    raw = str(prompt or "")
    raw_mentions = [normalize_member_token(tok) for tok in MENTION_RE.findall(raw)]
    mentions = [m for m in raw_mentions if m]
    if any(m in BROADCAST_MENTIONS for m in mentions):
        return list(members), True

    matched: list[GroupMemberProfile] = []
    seen: set[str] = set()
    for tok in mentions:
        for member in members:
            if member.member_id in seen:
                continue
            if tok == member.member_id.lower() or tok in member.aliases:
                seen.add(member.member_id)
                matched.append(member)
    if matched:
        return matched, False

    # Check natural vocative addressing when no `@mention` was typed:
    # e.g. "Alpha, ...", "Hey Alpha ...", "Ask Ares ...", "..., Alpha?"
    cleaned = re.sub(r"```[\s\S]*?```|`[^`]+`", " ", raw).strip()
    if not cleaned:
        return [], False
    # Do NOT treat "Ares and Alpha, ..." as single-agent addressing when all room names appear;
    # collect every vocatively addressed member!
    for member in members:
        names_to_check = {
            normalize_member_token(member.display_name),
            normalize_member_token(member.member_id),
            *(a for a in member.aliases if len(a) >= 3 and a not in ("default", "primary")),
        }
        names_to_check.discard("")
        for token in names_to_check:
            esc = re.escape(token)
            vocative_patterns = (
                rf"^\s*(?:hey|hi|hello|yo|ok|okay|dear)?\s*{esc}\s*[,:—\-?!]",
                rf"^\s*(?:hey|hi|hello)\s+{esc}\b",
                rf"\b(?:ask|asking|question\s+for|for\s+you)\s+{esc}\b",
                rf",\s*{esc}\s*[?.!]*\s*$",
            )
            if any(re.search(pat, cleaned, re.IGNORECASE) for pat in vocative_patterns):
                if member.member_id not in seen:
                    seen.add(member.member_id)
                    matched.append(member)
                break

    return matched, False


_EXEC_ACTION_RE = re.compile(r"\b(?:fix|implement|build|create|write|edit|update|patch|refactor|deploy)\b", re.IGNORECASE)
_AUDIT_ACTION_RE = re.compile(r"\b(?:audit|verify|review|test|inspect|validate|check\s+reliability)\b", re.IGNORECASE)


def _expertise_score(prompt: str, member: GroupMemberProfile) -> tuple[float, list[str]]:
    low_prompt = str(prompt or "").lower()
    profile_blob = f"{member.member_id} {member.display_name} {member.role} {member.instructions}".lower()
    is_pure_verifier = member.read_only or (
        any(k in profile_blob for k in ("verifier", "auditor"))
        and not any(k in profile_blob for k in ("engineer", "builder", "coder", "principal", "coordinator"))
    )
    has_exec_verb = bool(_EXEC_ACTION_RE.search(low_prompt))
    has_audit_verb = bool(_AUDIT_ACTION_RE.search(low_prompt))

    score = 0.0
    reasons: list[str] = []
    if has_exec_verb and not has_audit_verb:
        if any(k in profile_blob for k in ("systems", "principal", "engineer", "rivet", "coder", "builder")):
            score = 0.36
            reasons = ["expertise:engineering_exec(+0.36)"]
        elif not is_pure_verifier:
            score = 0.22
            reasons = ["expertise:writable_exec(+0.22)"]

    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if domain == "qa" and has_exec_verb and not has_audit_verb and is_pure_verifier:
            continue
        prompt_hits = sum(1 for kw in keywords if kw in low_prompt)
        if not prompt_hits:
            continue
        profile_hits = sum(1 for kw in keywords if kw in profile_blob)
        if domain in profile_blob:
            profile_hits += 2
        if domain == "qa" and any(k in profile_blob for k in ("auditor", "verifier", "qa", "reliability", "alpha")):
            profile_hits += 3
        elif domain == "systems" and any(k in profile_blob for k in ("systems", "principal", "engineer", "rivet", "coder")):
            profile_hits += 3
        elif domain == "research" and any(k in profile_blob for k in ("research", "strategist", "folio")):
            profile_hits += 3
        elif domain == "design" and any(k in profile_blob for k in ("design", "ui", "ux", "caliper", "lumen")):
            profile_hits += 3
        elif domain == "coordination" and any(k in profile_blob for k in ("coordinator", "lead", "orchestrat")):
            profile_hits += 2
        if profile_hits > 0:
            boost = min(0.45, 0.10 * min(prompt_hits, 3) + 0.05 * min(profile_hits, 4))
            if boost > score:
                score = boost
                reasons = [f"expertise:{domain}(+{boost:.2f})"]
    return score, reasons


def _recent_speaker_counts(recent_messages: Sequence[Mapping[str, Any]]) -> tuple[dict[str, int], str]:
    counts: dict[str, int] = {}
    last_agent = ""
    for row in recent_messages[-16:]:
        if str(row.get("role") or "").lower() != "assistant":
            continue
        meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        sid = str(meta.get("sender_id") or meta.get("agent_id") or "").strip().lower()
        if sid:
            counts[sid] = counts.get(sid, 0) + 1
            last_agent = sid
    return counts, last_agent


def _personality_delta(personality: str, prompt: str) -> float:
    p = str(personality or "balanced").strip().lower()
    if p == "talkative":
        return 0.14
    if p == "reserved":
        return -0.14
    if p == "inquisitive" and "?" in prompt:
        return 0.08
    if p == "analytical" and len(prompt) > 80:
        return 0.08
    return 0.0


class ConversationManager:
    """Universal Group-Chat Speaker Router & Policy Coordinator."""

    def __init__(self, *, rng: random.Random | None = None) -> None:
        self._rng: random.Random = rng if rng is not None else random.SystemRandom()

    def score_candidates(
        self,
        prompt: str,
        members: Sequence[GroupMemberProfile],
        *,
        settings: GroupRoomSettings,
        recent_messages: Sequence[Mapping[str, Any]] = (),
        reply_to: Mapping[str, Any] | None = None,
        leader_override: str = "",
    ) -> list[SpeakerCandidateScore]:
        """Score active members across relevance, continuity, balance, personality, and fair tie-breaking."""
        counts, last_agent = _recent_speaker_counts(recent_messages)
        total_recent = sum(counts.values())
        effective_leader = (leader_override or settings.default_leader or "").strip().lower()
        reply_target = ""
        if isinstance(reply_to, Mapping):
            reply_target = str(reply_to.get("sender_id") or "").strip().lower()

        raw_scores: list[tuple[GroupMemberProfile, float, list[str]]] = []
        for member in members:
            mid = member.member_id.lower()
            cfg = settings.agent_config(mid)
            if cfg.muted:
                continue
            s = 0.50
            reasons: list[str] = []

            exp, exp_reasons = _expertise_score(prompt, member)
            if exp > 0:
                s += exp
                reasons.extend(exp_reasons)

            if reply_target and reply_target == mid:
                s += 0.42
                reasons.append("reply_to_continuity(+0.42)")
            elif last_agent and last_agent == mid and total_recent <= 2 and len(prompt.split()) <= 10:
                # Mild short-followup continuity without letting one agent monopolize
                s += 0.06
                reasons.append("thread_continuity(+0.06)")

            if settings.participation_balance == "balanced" and total_recent > 0:
                expected_share = 1.0 / max(1, len(members))
                actual_share = counts.get(mid, 0) / total_recent
                bal_adj = max(-0.24, min(0.24, (expected_share - actual_share) * 0.48))
                if abs(bal_adj) >= 0.02:
                    s += bal_adj
                    reasons.append(f"balance({bal_adj:+.2f})")

            p_adj = _personality_delta(cfg.personality, prompt)
            if p_adj:
                s += p_adj
                reasons.append(f"personality:{cfg.personality}({p_adj:+.2f})")

            if cfg.speaking_weight != 1.0:
                w_adj = max(-0.25, min(0.25, (cfg.speaking_weight - 1.0) * 0.20))
                s += w_adj
                reasons.append(f"weight({w_adj:+.2f})")

            if effective_leader and effective_leader == mid:
                lead_boost = 0.50 if settings.speaker_selection == "leader_first" else 0.25
                s += lead_boost
                reasons.append(f"room_lead(+{lead_boost:.2f})")

            raw_scores.append((member, s, reasons))

        if not raw_scores:
            return []

        # Fair weighted randomness / rotation within equal-suitability bands (NO fixed Ares-first bias!)
        jitter_band = 0.22 if settings.speaker_selection == "weighted_random" else 0.14
        scored: list[SpeakerCandidateScore] = []
        for member, base_s, reasons in raw_scores:
            weight = max(0.2, settings.agent_config(member.member_id).speaking_weight)
            jitter = self._rng.uniform(0.0, jitter_band) * min(1.5, weight)
            final_reasons = (*reasons, f"fair_tiebreak(+{jitter:.3f})")
            scored.append(SpeakerCandidateScore(member=member, score=round(base_s + jitter, 4), reasons=final_reasons))

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored

    def plan_turn(
        self,
        prompt: str,
        members: Sequence[GroupMemberProfile],
        *,
        settings: GroupRoomSettings,
        recent_messages: Sequence[Mapping[str, Any]] = (),
        reply_to: Mapping[str, Any] | None = None,
        mode_override: str = "",
        leader_override: str = "",
    ) -> TurnRoutingPlan:
        """Produce the complete execution plan for one owner group prompt."""
        active_members = [m for m in members if not settings.agent_config(m.member_id).muted]
        effective_mode = (mode_override or settings.conversation_mode or "natural").strip().lower()
        effective_leader = (leader_override or settings.default_leader or "").strip().lower()
        addressed, is_broadcast = detect_direct_addressed_members(prompt, active_members)

        if not active_members:
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection=settings.speaker_selection,
                initial_speakers=[],
                diagnostics={"reason": "all_members_muted_or_empty"},
            )

        # 1. Direct mention / direct natural name address -> ONLY the addressed agent(s) speak!
        if addressed and not is_broadcast:
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection="direct_address",
                initial_speakers=addressed,
                can_pass_ids=set(),
                blind_parallel=(effective_mode == "independent" and len(addressed) > 1),
                allow_followups=settings.agent_discussion and settings.auto_followups > 0,
                max_followups=settings.auto_followups,
                max_rounds=settings.max_rounds,
                max_total_turns=max(len(addressed), min(10, len(addressed) + settings.auto_followups)),
                diagnostics={
                    "mode": effective_mode,
                    "trigger": "direct_address",
                    "selected": [m.member_id for m in addressed],
                    "quiet": [m.member_id for m in active_members if m.member_id not in {a.member_id for a in addressed}],
                },
            )

        # 2. Explicit broadcast (@everyone / @all) or roll-call ("Who is here") -> everyone speaks
        if is_broadcast or _ROLL_CALL_RE.match(prompt or ""):
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection="broadcast_roll_call",
                initial_speakers=list(active_members[:8]),
                can_pass_ids=set(),
                blind_parallel=(effective_mode == "independent"),
                allow_followups=settings.agent_discussion and settings.auto_followups > 0,
                max_followups=settings.auto_followups,
                max_rounds=settings.max_rounds,
                max_total_turns=max(len(active_members), min(10, len(active_members) + settings.auto_followups)),
                diagnostics={
                    "mode": effective_mode,
                    "trigger": "broadcast_or_roll_call",
                    "selected": [m.member_id for m in active_members[:8]],
                },
            )

        # 2b. Explicit @mentions that match no active member -> no forced responders + clear unmatched signal
        raw_mentions = [normalize_member_token(tok) for tok in MENTION_RE.findall(prompt or "")]
        unmatched_mentions = [m for m in raw_mentions if m and m not in BROADCAST_MENTIONS]
        if unmatched_mentions:
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection="unmatched_mention",
                initial_speakers=[],
                allow_followups=False,
                max_followups=0,
                max_rounds=0,
                max_total_turns=0,
                diagnostics={
                    "mode": effective_mode,
                    "trigger": "unmatched_mention",
                    "unmatched_mentions": unmatched_mentions,
                    "selected": [],
                },
            )

        # 3. Mention-only mode (or automatic participation OFF) without direct mention
        if effective_mode == "mention_only" or settings.speaker_selection == "mention_only" or not settings.auto_participation:
            lead = next((m for m in active_members if m.member_id.lower() == effective_leader), None)
            chosen = [lead] if lead is not None else []
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection="mention_only",
                initial_speakers=chosen,
                allow_followups=False,
                max_followups=0,
                max_rounds=1,
                max_total_turns=len(chosen),
                diagnostics={
                    "mode": effective_mode,
                    "trigger": "mention_only_unaddressed",
                    "selected": [m.member_id for m in chosen],
                },
            )

        scored = self.score_candidates(
            prompt, active_members, settings=settings,
            recent_messages=recent_messages, reply_to=reply_to, leader_override=leader_override,
        )
        ranked_members = [item.member for item in scored]
        score_summary = [
            {"agent_id": item.member.member_id, "name": item.member.display_name, "score": item.score, "reasons": list(item.reasons)}
            for item in scored
        ]

        structured = self._plan_structured_mode(
            prompt=prompt,
            effective_mode=effective_mode,
            effective_leader=effective_leader,
            active_members=active_members,
            ranked_members=ranked_members,
            score_summary=score_summary,
            settings=settings,
        )
        if structured is not None:
            return structured

        # 10. Natural (default ⭐), Casual, and Custom modes:
        # - On a simple neutral greeting ("hello", "hey"), pick 1 primary greeter (via fair weighted rotation!)
        #   plus at most 1 optional casual peer who can `[PASS]` or `[REACT:👋]` instead of everyone spamming "Hello!".
        if _GREETING_RE.match(prompt or ""):
            max_greeters = 2 if (effective_mode == "casual" and len(ranked_members) >= 2) else 1
            chosen = ranked_members[:max_greeters]
            passable = {m.member_id for m in chosen[1:]}
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection=settings.speaker_selection,
                initial_speakers=chosen,
                can_pass_ids=passable,
                allow_followups=settings.agent_discussion and settings.auto_followups > 0,
                max_followups=settings.auto_followups,
                max_rounds=settings.max_rounds,
                max_total_turns=min(6, len(chosen) + settings.auto_followups),
                diagnostics={
                    "mode": effective_mode,
                    "trigger": "greeting_fair_selection",
                    "selected": [m.member_id for m in chosen],
                    "scores": score_summary,
                },
            )

        # General open prompt to the room:
        # Most relevant scored agent responds first; if auto_followups > 0 and agent_discussion is ON,
        # up to `min(auto_followups, 2)` top peers may evaluate and either contribute new value/challenge,
        # react (`[REACT:...]`), or stay silent (`[PASS]`).
        top_exp, _ = _expertise_score(prompt, ranked_members[0])
        has_reply_target = bool(isinstance(reply_to, Mapping) and str(reply_to.get("sender_id") or "").strip())
        peer_cap = min(len(ranked_members) - 1, min(2, settings.auto_followups)) if settings.agent_discussion else 0
        secondary: list[GroupMemberProfile] = []
        for cand in scored[1:]:
            if len(secondary) >= peer_cap:
                break
            cand_exp, _ = _expertise_score(prompt, cand.member)
            # Only narrow secondary peers when the first speaker was explicitly replied-to or holds a clear domain-expertise lead
            if (not has_reply_target and (top_exp - cand_exp) < 0.36) or effective_mode == "casual":
                secondary.append(cand.member)

        chosen = [ranked_members[0], *secondary]
        passable = {m.member_id for m in secondary} if settings.allow_silence else set()
        return TurnRoutingPlan(
            effective_mode=effective_mode,
            speaker_selection=settings.speaker_selection,
            initial_speakers=chosen,
            can_pass_ids=passable,
            allow_followups=settings.agent_discussion and settings.auto_followups > 0,
            max_followups=settings.auto_followups,
            max_rounds=settings.max_rounds,
            max_total_turns=min(8, len(chosen) + settings.auto_followups),
            diagnostics={
                "mode": effective_mode,
                "trigger": "intelligent_relevance_and_balance",
                "selected": [m.member_id for m in chosen],
                "pass_eligible": sorted(passable),
                "scores": score_summary,
            },
        )

    def _plan_structured_mode(
        self,
        *,
        prompt: str,
        effective_mode: str,
        effective_leader: str,
        active_members: list[GroupMemberProfile],
        ranked_members: list[GroupMemberProfile],
        score_summary: list[dict[str, Any]],
        settings: GroupRoomSettings,
    ) -> TurnRoutingPlan | None:
        """Handle structured conversation policies (modes 4-9) if matched."""
        # 4. Round-Robin mode / selection
        if effective_mode == "round_robin" or settings.speaker_selection == "round_robin":
            n = len(active_members)
            start = settings.round_robin_cursor % n
            ordered = [active_members[(start + i) % n] for i in range(n)]
            return TurnRoutingPlan(
                effective_mode=effective_mode,
                speaker_selection="round_robin",
                initial_speakers=ordered,
                can_pass_ids=set(),
                allow_followups=False,
                max_followups=0,
                max_rounds=1,
                max_total_turns=n,
                next_round_robin_cursor=(start + 1) % n,
                diagnostics={"mode": effective_mode, "trigger": "round_robin", "cursor": start, "selected": [m.member_id for m in ordered]},
            )

        # 5. Independent mode (everyone thinks independently before seeing others' answers)
        if effective_mode == "independent":
            return TurnRoutingPlan(
                effective_mode="independent",
                speaker_selection=settings.speaker_selection,
                initial_speakers=ranked_members,
                can_pass_ids=set(),
                blind_parallel=True,
                allow_followups=False,
                max_followups=0,
                max_rounds=1,
                max_total_turns=len(ranked_members),
                role_directives={m.member_id: "Provide your independent analysis without seeing teammates' drafts." for m in ranked_members},
                diagnostics={"mode": "independent", "blind_parallel": True, "scores": score_summary},
            )

        # 6. Consensus mode (deliberate independently, then synthesize ONE consolidated public answer)
        if effective_mode == "consensus":
            synth = next((m for m in active_members if m.member_id.lower() == effective_leader), None) or ranked_members[0]
            return TurnRoutingPlan(
                effective_mode="consensus",
                speaker_selection=settings.speaker_selection,
                initial_speakers=ranked_members,
                can_pass_ids=set(),
                blind_parallel=settings.independent_thinking,
                consolidate_consensus=True,
                synthesizer=synth,
                allow_followups=False,
                max_followups=0,
                max_rounds=settings.max_rounds,
                max_total_turns=len(ranked_members) + 1,
                role_directives={
                    m.member_id: "Internal deliberation pass: state your concrete recommendation, key evidence, and any risks."
                    for m in ranked_members
                },
                diagnostics={
                    "mode": "consensus",
                    "synthesizer": synth.member_id,
                    "participants": [m.member_id for m in ranked_members],
                    "scores": score_summary,
                },
            )

        # 7. Lead & Reviewer mode (or explicit "update X and verify it" prompt!)
        if effective_mode == "lead_reviewer" or (len(ranked_members) >= 2 and _MULTI_STEP_VERIFY_RE.search(prompt or "")):
            lead = next((m for m in active_members if m.member_id.lower() == effective_leader), None)
            if lead is None:
                writable = [m for m in ranked_members if not m.read_only]
                lead = writable[0] if writable else ranked_members[0]
            remaining = [m for m in ranked_members if m.member_id != lead.member_id]
            auditors = [
                m for m in remaining
                if any(k in f"{m.member_id} {m.role}".lower() for k in ("audit", "qa", "verif", "reliab", "alpha", "review"))
            ]
            reviewer = auditors[0] if auditors else (remaining[0] if remaining else None)
            pair = [lead, *([reviewer] if reviewer is not None else [])]
            directives = {lead.member_id: "Lead: execute or propose the primary solution with concrete evidence."}
            if reviewer is not None:
                directives[reviewer.member_id] = (
                    f"Independent Reviewer: audit {lead.display_name}'s work/proposal, verify facts or files, "
                    "and call out any gaps or confirm correctness."
                )
            return TurnRoutingPlan(
                effective_mode="lead_reviewer" if effective_mode == "lead_reviewer" else effective_mode,
                speaker_selection=settings.speaker_selection,
                initial_speakers=pair,
                can_pass_ids=set(),
                allow_followups=settings.agent_discussion and settings.auto_followups > 0,
                max_followups=settings.auto_followups,
                max_rounds=settings.max_rounds,
                max_total_turns=max(len(pair), min(8, len(pair) + settings.auto_followups)),
                role_directives=directives,
                diagnostics={
                    "mode": effective_mode,
                    "pattern": "lead_reviewer",
                    "lead": lead.member_id,
                    "reviewer": reviewer.member_id if reviewer else None,
                    "scores": score_summary,
                },
            )

        # 8. Debate mode (Proposer vs Challenger(s) + rebuttal follow-ups)
        if effective_mode == "debate":
            debaters = ranked_members[: min(len(ranked_members), 3)]
            directives: dict[str, str] = {}
            for idx, m in enumerate(debaters):
                if idx == 0:
                    directives[m.member_id] = "Opening Position: present a clear, strongly reasoned thesis with concrete trade-offs."
                else:
                    directives[m.member_id] = (
                        "Counter-Position & Challenge: test the opening thesis critically, surface blind spots, "
                        "and defend the strongest alternative view."
                    )
            return TurnRoutingPlan(
                effective_mode="debate",
                speaker_selection=settings.speaker_selection,
                initial_speakers=debaters,
                can_pass_ids={m.member_id for m in debaters[2:]},
                allow_followups=settings.agent_discussion,
                max_followups=max(1, settings.auto_followups),
                max_rounds=settings.max_rounds,
                max_total_turns=min(10, len(debaters) + max(1, settings.auto_followups)),
                role_directives=directives,
                diagnostics={"mode": "debate", "selected": [m.member_id for m in debaters], "scores": score_summary},
            )

        # 9. Collaboration mode (lead starts + peers join / @mention freely within limits)
        if effective_mode == "collaboration":
            collab_team = ranked_members[: min(len(ranked_members), max(2, min(4, 1 + settings.auto_followups)))]
            return TurnRoutingPlan(
                effective_mode="collaboration",
                speaker_selection=settings.speaker_selection,
                initial_speakers=collab_team,
                can_pass_ids={m.member_id for m in collab_team[1:]} if settings.allow_silence else set(),
                allow_followups=True,
                max_followups=max(2, settings.auto_followups),
                max_rounds=settings.max_rounds,
                max_total_turns=min(10, len(collab_team) + max(2, settings.auto_followups)),
                role_directives={
                    collab_team[0].member_id: "Coordinate the initial step and @mention teammates directly if you want their input or verification.",
                },
                diagnostics={"mode": "collaboration", "selected": [m.member_id for m in collab_team], "scores": score_summary},
            )
        return None


def parse_participation_decision(
    raw_text: str,
    *,
    allow_silence: bool = True,
) -> ParticipationOutcome:
    """Interpret an agent output into `speak`, `pass` (natural silence), or `react`."""
    cleaned = str(raw_text or "").strip()
    if not cleaned:
        return ParticipationOutcome(decision="pass", reason="empty_output")
    if allow_silence and _PASS_TOKEN_RE.match(cleaned):
        return ParticipationOutcome(decision="pass", reason="agent_chose_silence")
    react_m = _REACT_TOKEN_RE.match(cleaned)
    if react_m:
        emoji = react_m.group(1).strip()[:8] or "👍"
        return ParticipationOutcome(decision="react", reaction_emoji=emoji, reason="agent_chose_reaction")
    return ParticipationOutcome(decision="speak", text=cleaned)


def _content_shingles(text: str) -> tuple[set[str], set[tuple[str, ...]]]:
    lowered = re.sub(r"```[\s\S]*?```", " ", str(text or "").lower())
    words = [w for w in re.findall(r"[a-z0-9_]{2,}", lowered) if w not in {"the", "and", "for", "that", "this", "with", "are", "you", "from", "have"}]
    word_set = set(words)
    trigrams = {tuple(words[i : i + 3]) for i in range(len(words) - 2)} if len(words) >= 3 else set()
    return word_set, trigrams


def is_repetitive_reply(
    candidate_text: str,
    prior_replies: Sequence[Mapping[str, Any]],
    *,
    has_tool_calls: bool = False,
    allow_disagreements: bool = True,
) -> bool:
    """Gateway-level suppression of redundant 'I agree / same answer' replies in a group round."""
    if not prior_replies or has_tool_calls:
        return False
    cand = str(candidate_text or "").strip()
    if not cand or "```" in cand:
        return False
    if allow_disagreements and _DISAGREEMENT_SIGNAL_RE.search(cand):
        return False
    cand_words, cand_tri = _content_shingles(cand)
    if len(cand_words) < 5:
        return False
    for prev in prior_replies:
        prev_body = str(prev.get("content") or "").strip()
        if not prev_body:
            continue
        prev_words, prev_tri = _content_shingles(prev_body)
        if not prev_words:
            continue
        word_jaccard = len(cand_words & prev_words) / max(1, len(cand_words | prev_words))
        novel_ratio = len(cand_words - prev_words) / max(1, len(cand_words))
        tri_jaccard = (len(cand_tri & prev_tri) / max(1, len(cand_tri | prev_tri))) if (cand_tri and prev_tri) else 0.0
        if word_jaccard >= 0.62 or tri_jaccard >= 0.45 or (word_jaccard >= 0.50 and novel_ratio <= 0.22):
            return True
    return False


def synthesize_consensus_recommendation(
    *,
    synthesizer: GroupMemberProfile,
    prompt: str,
    drafts: Sequence[Mapping[str, Any]],
    group_name: str,
    owner_label: str,
    turn_model: Any,
    complete_fn: Callable[..., Any],
    max_tokens: int = 1600,
) -> dict[str, Any]:
    """Consolidate independent member positions into ONE authoritative consensus reply."""
    positions_block = "\n\n".join(
        f"### {d.get('sender_name', d.get('sender_id', 'Agent'))} ({d.get('sender_role', 'Member')})\n{d.get('content', '')}"
        for d in drafts
        if str(d.get("content") or "").strip()
    )
    sys_msg = (
        f"You are **{synthesizer.display_name}** (@{synthesizer.member_id}), synthesizing the final consensus "
        f"response for room '{group_name}' on behalf of the participating agents.\n"
        f"- Deliver ONE clear, consolidated recommendation to {owner_label}—never output two duplicate versions.\n"
        f"- Integrate the strongest points from every agent, note any resolved trade-offs briefly, and give a decisive recommendation.\n"
        f"- Do NOT prefix with your own speaker badge."
    )
    user_msg = (
        f"Owner prompt from {owner_label}:\n{prompt}\n\n"
        f"Internal agent deliberation drafts:\n{positions_block}\n\n"
        "Now write the single consolidated consensus answer for the room."
    )
    res = dict(
        complete_fn(
            turn_model,
            [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}],
            max_tokens=max_tokens,
            temperature=0.4,
        )
        or {}
    )
    return res


__all__ = [
    "BROADCAST_MENTIONS",
    "ConversationManager",
    "MENTION_RE",
    "ParticipationOutcome",
    "SpeakerCandidateScore",
    "TurnRoutingPlan",
    "detect_direct_addressed_members",
    "is_repetitive_reply",
    "parse_participation_decision",
    "synthesize_consensus_recommendation",
]
