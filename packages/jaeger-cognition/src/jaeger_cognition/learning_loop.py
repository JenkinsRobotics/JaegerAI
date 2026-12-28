"""Closed-loop autonomous learning pipeline (CB-018, D-03, D-04, D10).

Connects:
  capability_gap proposals (runtime FailureRecords + jaeger-status learning_gap_proposals)
    -> proposal-type filter (only skill_draft becomes a skill; objective_plan/mcp_preset stay proposals)
    -> privacy-sanitized DeepResearchEngine query (opt-in/gated; if research is off, stays proposal-only)
    -> grounded SKILL.md draft synthesized from research excerpts + gap evidence (no generic boilerplate)
    -> pre-approval sandbox probe (skill_sandbox_probe) + independent grounding/anti-boilerplate verifier
    -> AutoDream promotion proposal with verification receipt (status='pending', owner approval required)

Strictly proposal-only: never auto-approves proposals, never mutates live skills on disk,
and never lets a proposal reach ready_for_promotion before BOTH sandbox probe and independent
verification succeed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import time
import uuid
import re
from typing import Any, Callable, Mapping, Sequence

from .autodream import AutoDreamEngine, validate_skill_proposal
from .autodream_sandbox_gate import run_sandbox_probe_gate

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CITATION_RE = re.compile(r"\[(\d+)\]")
_WORD_RE = re.compile(r"[a-z0-9_]{3,}")
_PRIVATE_PATTERNS = (
    re.compile(r"(?:/Users/|/home/|C:\\Users\\)[^\s]+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b(?:sk-|ghp_|xox[baprs]-|AIza)[A-Za-z0-9_-]{8,}\b"),
)
_BOILERPLATE_PHRASES = (
    "apply the targeted remediation steps below",
    "no excerpt available",
    "placeholder workflow",
    "todo: fill in",
)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "when", "into", "your",
    "use", "using", "check", "verify", "confirm", "before", "after", "only",
    "proposal", "skill", "workflow", "verification", "citations", "research",
})


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    checks: dict[str, bool]
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LearningLoopOutcome:
    gap_slug: str
    proposal_id: str
    source: str
    proposal_type: str
    stage: str
    status: str
    promotion_status: str
    sandbox_verdict: str
    verified: bool
    verification_reasons: tuple[str, ...] = ()
    research_sources: int = 0
    skipped_reason: str = ""
    proposal_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "gap_slug": self.gap_slug,
            "proposal_id": self.proposal_id,
            "source": self.source,
            "proposal_type": self.proposal_type,
            "stage": self.stage,
            "status": self.status,
            "promotion_status": self.promotion_status,
            "sandbox_verdict": self.sandbox_verdict,
            "verified": self.verified,
            "verification_reasons": list(self.verification_reasons),
            "research_sources": self.research_sources,
            "skipped_reason": self.skipped_reason,
            "proposal_only": self.proposal_only,
        }


def sanitize_research_query(proposal: Mapping[str, Any]) -> str:
    """Build a privacy-safe web search topic from capability gap metadata only."""
    artifact = proposal.get("suggested_artifact") if isinstance(proposal.get("suggested_artifact"), Mapping) else {}
    cluster = str(proposal.get("cluster_key") or "").strip()
    title = str(proposal.get("title") or "").strip()
    raw = title or cluster or str(artifact.get("skill_slug") or "")
    for pat in _PRIVATE_PATTERNS:
        raw = pat.sub("", raw)
    # Keep only safe alphanumeric / technical tokens
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._+-]{1,32}", raw)
    cleaned = " ".join(tokens[:10]).strip()
    return cleaned[:160]


def _normalize_proposal_dict(proposal: Any) -> dict[str, Any]:
    if isinstance(proposal, Mapping):
        return dict(proposal)
    if hasattr(proposal, "to_dict") and callable(proposal.to_dict):
        return dict(proposal.to_dict())
    raise TypeError(f"Unsupported capability gap proposal type: {type(proposal).__name__}")


def _gap_slug_for(prop: Mapping[str, Any]) -> str:
    artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
    raw_key = (
        str(artifact.get("skill_slug") or "").strip()
        or str(prop.get("cluster_key") or "").strip()
        or str(prop.get("title") or "").strip()
        or str(prop.get("proposal_id") or "").strip()
    )
    slug = _SLUG_RE.sub("-", raw_key.lower()).strip("-")[:48]
    if not slug:
        slug = "capability-gap"
    if not slug.startswith("gap-"):
        slug = f"gap-{slug}"[:52]
    return slug


def _extract_research_sources(research_payload: Any) -> list[dict[str, str]]:
    if research_payload is None:
        return []
    raw_sources: Any = None
    if isinstance(research_payload, Mapping):
        raw_sources = research_payload.get("sources")
    elif hasattr(research_payload, "sources"):
        raw_sources = getattr(research_payload, "sources")
    if not isinstance(raw_sources, Sequence) or isinstance(raw_sources, (str, bytes)):
        return []
    out: list[dict[str, str]] = []
    for idx, src in enumerate(raw_sources, start=1):
        if isinstance(src, Mapping):
            title = str(src.get("title") or src.get("url") or f"Source {idx}").strip()[:180]
            url = str(src.get("url") or "").strip()[:400]
            snippet = str(src.get("excerpt") or src.get("snippet") or "").strip()[:320]
        else:
            title = str(getattr(src, "title", "") or getattr(src, "url", "") or f"Source {idx}").strip()[:180]
            url = str(getattr(src, "url", "") or "").strip()[:400]
            snippet = str(getattr(src, "excerpt", "") or getattr(src, "snippet", "") or "").strip()[:320]
        if (url or title) and snippet:
            out.append({"index": str(len(out) + 1), "title": title, "url": url, "snippet": snippet})
    return out


def draft_skill_from_gap(
    proposal: Mapping[str, Any] | Any,
    *,
    research_payload: Any = None,
) -> tuple[str, str, str, str]:
    """Synthesize a grounded, non-boilerplate SKILL.md draft from gap evidence + research sources."""
    prop = _normalize_proposal_dict(proposal)
    artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
    slug = _gap_slug_for(prop)
    title = str(prop.get("title") or f"Capability playbook: {slug}").strip()[:140]
    summary = str(prop.get("summary") or "Recurring capability gap detected.").strip()[:360]
    source = str(artifact.get("source") or "capability-gap").strip()
    evidence_ids = [
        str(eid).strip()
        for eid in (artifact.get("evidence_ids") or ())
        if str(eid).strip()
    ]
    gap_ids = [
        str(gid).strip()
        for gid in (artifact.get("gap_ids") or ())
        if str(gid).strip()
    ]
    sources = _extract_research_sources(research_payload)
    if not sources:
        raise ValueError("Cannot synthesize grounded skill draft without research sources.")

    safe_desc = summary.replace('"', "'").replace("\n", " ")[:180]
    lines = [
        "---",
        f"name: {slug}",
        f'description: "{safe_desc}"',
        "tags:",
        "  - autodream",
        "  - capability-gap",
        f"  - {source}",
        "---",
        "",
        f"# {title}",
        "",
        "## Problem Statement",
        summary,
        "",
    ]
    ev_obj = prop.get("evidence") if isinstance(prop.get("evidence"), Mapping) else {}
    failure_patterns = [str(x).strip() for x in (ev_obj.get("failure_patterns") or ()) if str(x).strip()][:5]
    trigger_intents = [str(x).strip() for x in (ev_obj.get("trigger_intents") or ()) if str(x).strip()][:5]
    if failure_patterns or trigger_intents:
        lines.append("## Observed Failure Evidence")
        for fp in failure_patterns:
            lines.append(f"- Failure pattern: {fp[:180]}")
        for ti in trigger_intents:
            lines.append(f"- Trigger intent: {ti[:180]}")
        lines.append("")
    lines.append("## Grounded Procedure")
    for step_num, src in enumerate(sources[:5], start=1):
        idx = src["index"]
        excerpt = " ".join(src["snippet"].split())[:260]
        lines.append(f"{step_num}. Follow **{src['title']}** [{idx}]: {excerpt}")

    lines.extend(["", "## Citations"])
    for src in sources[:6]:
        idx = src["index"]
        if src["url"]:
            lines.append(f"- [{idx}] [{src['title']}]({src['url']})")
        else:
            lines.append(f"- [{idx}] {src['title']}")

    lines.extend(["", "## Verification"])
    lines.append("- Re-run the failing check or scenario after applying the cited procedure above.")
    if evidence_ids:
        lines.append(f"- Linked evidence IDs: {', '.join(evidence_ids[:10])}")
    if gap_ids:
        lines.append(f"- Linked gap IDs: {', '.join(gap_ids[:10])}")

    content_md = "\n".join(lines).strip() + "\n"
    rationale_parts = [f"source={source}", f"cluster={prop.get('cluster_key', slug)}", f"research_sources={len(sources)}"]
    if evidence_ids:
        rationale_parts.append(f"evidence={','.join(evidence_ids[:5])}")
    rationale = "; ".join(rationale_parts)[:300]
    return slug, title, content_md, rationale


def _content_terms(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower()) if w not in _STOPWORDS}


def default_independent_verifier(
    content_md: str,
    research_payload: Any,
    sandbox_report: Mapping[str, Any],
) -> VerificationResult:
    """Independent, fail-closed verification checking grounding, anti-boilerplate, citations, and sandbox safety."""
    ok_dry, dry_reason = validate_skill_proposal(content_md)
    verdict = str(sandbox_report.get("verdict") or "").upper()
    sandbox_safe = sandbox_report.get("safe") is True and verdict in ("PASS", "WARN")

    lower_md = (content_md or "").lower()
    no_boilerplate = not any(phrase in lower_md for phrase in _BOILERPLATE_PHRASES)

    sources = _extract_research_sources(research_payload)
    has_research = len(sources) > 0

    citations_ok = False
    citation_reason = ""
    grounded_overlap = False
    if has_research:
        matches = [int(m.group(1)) for m in _CITATION_RE.finditer(content_md)]
        invalid = sorted({n for n in matches if n < 1 or n > len(sources)})
        valid = sorted({n for n in matches if 1 <= n <= len(sources)})
        if invalid:
            citation_reason = f"invalid citation indices: {invalid}"
        elif not valid:
            citation_reason = "draft has zero valid inline citations"
        else:
            citations_ok = True

        # Strip Citations section when checking that procedure body itself overlaps with source excerpts
        body_before_cites = content_md.split("## Citations", 1)[0]
        body_terms = _content_terms(body_before_cites)
        source_terms: set[str] = set()
        for src in sources:
            source_terms |= _content_terms(src["title"] + " " + src["snippet"])
        overlap = body_terms & source_terms
        grounded_overlap = len(overlap) >= 3
    else:
        citation_reason = "missing research sources"

    checks = {
        "frontmatter_valid": ok_dry,
        "sandbox_safe": sandbox_safe,
        "no_boilerplate": no_boilerplate,
        "has_research_sources": has_research,
        "citations_valid": citations_ok,
        "grounded_in_research": grounded_overlap,
    }
    reasons: list[str] = []
    if not ok_dry:
        reasons.append(f"dry_run_failed:{dry_reason}")
    if not sandbox_safe:
        reasons.append(f"sandbox_not_safe:{verdict or 'UNKNOWN'}")
    if not no_boilerplate:
        reasons.append("rejected_boilerplate_draft")
    if not has_research:
        reasons.append("missing_research_sources")
    if not citations_ok and citation_reason:
        reasons.append(citation_reason)
    if has_research and not grounded_overlap:
        reasons.append("draft_ungrounded_in_research_excerpts")
    return VerificationResult(passed=all(checks.values()), checks=checks, reasons=tuple(reasons))


class ClosedLearningLoop:
    """Orchestrates capability_gap -> research -> grounded draft -> pre-approval sandbox + independent verify -> AutoDream proposal."""

    def __init__(
        self,
        autodream: AutoDreamEngine,
        *,
        research_fn: Callable[[str], Any] | None = None,
        verifier_fn: Callable[[str, Any, Mapping[str, Any]], VerificationResult | bool] | None = None,
    ) -> None:
        self._autodream = autodream
        self._research_fn = research_fn
        self._verifier_fn = verifier_fn or default_independent_verifier

    def _existing_slugs(self) -> set[str]:
        try:
            rows = self._autodream.list_proposals(status=None, limit=200)
        except Exception:  # noqa: BLE001
            return set()
        return {str(r.get("slug") or "").strip().lower() for r in rows if r.get("slug")}

    def run_for_proposal(
        self,
        proposal: Mapping[str, Any] | Any,
        *,
        existing_slugs: set[str] | None = None,
    ) -> LearningLoopOutcome:
        prop = _normalize_proposal_dict(proposal)
        artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
        source = str(artifact.get("source") or "capability-gap").strip()
        prop_type = str(prop.get("type") or "skill_draft").strip()
        slug = _gap_slug_for(prop)
        known = existing_slugs if existing_slugs is not None else self._existing_slugs()

        # Only skill_draft proposals become skill proposals; keep objective_plan/mcp_preset as proposals only.
        if prop_type != "skill_draft":
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id=str(prop.get("proposal_id") or ""),
                source=source,
                proposal_type=prop_type,
                stage="proposal_only",
                status="pending",
                promotion_status="proposal_only",
                sandbox_verdict="not_applicable",
                verified=False,
                skipped_reason=f"non_skill_proposal_type:{prop_type}",
            )

        if slug.lower() in known:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                proposal_type=prop_type,
                stage="deduplicated",
                status="skipped",
                promotion_status="skipped",
                sandbox_verdict="skipped",
                verified=False,
                skipped_reason="duplicate_slug_already_in_autodream",
            )

        # If research is OFF, do NOT fabricate a boilerplate skill — leave the gap as a proposal only.
        if self._research_fn is None:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id=str(prop.get("proposal_id") or ""),
                source=source,
                proposal_type=prop_type,
                stage="proposal_only_no_research",
                status="pending",
                promotion_status="proposal_only",
                sandbox_verdict="not_run",
                verified=False,
                skipped_reason="research_disabled_leaving_as_proposal",
            )

        # Stage 1: Privacy-sanitized research
        query = sanitize_research_query(prop)
        if not query:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                proposal_type=prop_type,
                stage="research",
                status="blocked",
                promotion_status="blocked_research",
                sandbox_verdict="not_run",
                verified=False,
                verification_reasons=("empty_sanitized_research_query",),
            )
        try:
            research_payload = self._research_fn(query)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Learning loop research failed for %s: %s", slug, exc, exc_info=True)
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                proposal_type=prop_type,
                stage="research",
                status="blocked",
                promotion_status="blocked_research",
                sandbox_verdict="not_run",
                verified=False,
                verification_reasons=(f"research_failed:{type(exc).__name__}",),
            )
        sources = _extract_research_sources(research_payload)
        if not sources:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                proposal_type=prop_type,
                stage="research",
                status="blocked",
                promotion_status="blocked_research",
                sandbox_verdict="not_run",
                verified=False,
                verification_reasons=("research_returned_zero_sources",),
            )

        # Stage 2: Grounded skill draft synthesis
        draft_slug, title, content_md, rationale = draft_skill_from_gap(
            prop, research_payload=research_payload
        )
        evidence_count = max(
            1,
            int(
                (prop.get("evidence") or {}).get("occurrence_count", 1)
                if isinstance(prop.get("evidence"), Mapping)
                else 1
            ),
        )

        # Stage 3: Validate, sandbox-probe, and independently verify BEFORE inserting into AutoDream DB
        # (eliminates any window where an unverified learning-loop proposal exists as pending/approvable).
        kind = "status_learning_gap" if source == "jaeger-status" else "capability_gap_skill"
        pid = f"prop_{uuid.uuid4().hex[:10]}"
        known.add(draft_slug.lower())

        ok_dry, dry_status = validate_skill_proposal(content_md)
        if not ok_dry:
            receipt = {"dry_run_ok": False, "reason": dry_status, "independent_verification": {"passed": False, "reasons": [f"dry_run_failed:{dry_status}"]}}
            self._insert_proposal_row(
                pid=pid, slug=draft_slug, kind=kind, title=title, rationale=rationale, content_md=content_md,
                status="blocked", evidence_count=evidence_count, dry_run_status=dry_status,
                promotion_status="blocked_sandbox", sandbox_verdict="BLOCK", report=receipt,
            )
            return LearningLoopOutcome(
                gap_slug=draft_slug, proposal_id=pid, source=source, proposal_type=prop_type,
                stage="dry_run", status="blocked", promotion_status="blocked_sandbox",
                sandbox_verdict="BLOCK", verified=False, verification_reasons=(f"dry_run_failed:{dry_status}",),
                research_sources=len(sources),
            )

        safe, sb_verdict, sb_report, sb_err = run_sandbox_probe_gate(
            proposal_id=pid, slug=draft_slug, content_md=content_md,
            skill_probe_fn=self._autodream._skill_probe_fn,
        )
        if not safe:
            receipt = {**dict(sb_report), "independent_verification": {"passed": False, "reasons": ["skipped_due_to_sandbox_block"]}}
            self._insert_proposal_row(
                pid=pid, slug=draft_slug, kind=kind, title=title, rationale=rationale, content_md=content_md,
                status="blocked", evidence_count=evidence_count, dry_run_status=dry_status,
                promotion_status="blocked_sandbox", sandbox_verdict=sb_verdict, report=receipt,
            )
            return LearningLoopOutcome(
                gap_slug=draft_slug, proposal_id=pid, source=source, proposal_type=prop_type,
                stage="sandbox_probe", status="blocked", promotion_status="blocked_sandbox",
                sandbox_verdict=sb_verdict, verified=False, verification_reasons=(sb_err or "sandbox_probe_blocked",),
                research_sources=len(sources),
            )

        try:
            raw_v = self._verifier_fn(content_md, research_payload, sb_report)
            if isinstance(raw_v, VerificationResult):
                v_res = raw_v
            else:
                passed_bool = bool(raw_v)
                v_res = VerificationResult(
                    passed=passed_bool,
                    checks={"custom_verifier": passed_bool},
                    reasons=() if passed_bool else ("custom_verifier_rejected",),
                )
        except Exception as exc:  # noqa: BLE001
            v_res = VerificationResult(
                passed=False,
                checks={"verifier_exception": False},
                reasons=(f"verifier_raised:{type(exc).__name__}",),
            )

        receipt = {
            **dict(sb_report),
            "research_query": query,
            "research_sources": len(sources),
            "independent_verification": v_res.to_dict(),
        }
        if not v_res.passed:
            receipt["safe"] = False
            self._insert_proposal_row(
                pid=pid, slug=draft_slug, kind=kind, title=title, rationale=rationale, content_md=content_md,
                status="blocked", evidence_count=evidence_count, dry_run_status=dry_status,
                promotion_status="blocked_sandbox", sandbox_verdict="FAIL_VERIFY", report=receipt,
            )
            return LearningLoopOutcome(
                gap_slug=draft_slug, proposal_id=pid, source=source, proposal_type=prop_type,
                stage="independent_verification", status="blocked", promotion_status="blocked_sandbox",
                sandbox_verdict="FAIL_VERIFY", verified=False, verification_reasons=v_res.reasons,
                research_sources=len(sources),
            )

        # Stage 4: Both sandbox probe AND independent verification passed -> insert as ready_for_promotion (owner approval required)
        self._insert_proposal_row(
            pid=pid, slug=draft_slug, kind=kind, title=title, rationale=rationale, content_md=content_md,
            status="pending", evidence_count=evidence_count, dry_run_status=dry_status,
            promotion_status="ready_for_promotion", sandbox_verdict=sb_verdict, report=receipt,
        )
        return LearningLoopOutcome(
            gap_slug=draft_slug, proposal_id=pid, source=source, proposal_type=prop_type,
            stage="ready_for_promotion", status="pending", promotion_status="ready_for_promotion",
            sandbox_verdict=sb_verdict, verified=True, research_sources=len(sources),
        )

    def _insert_proposal_row(
        self,
        *,
        pid: str,
        slug: str,
        kind: str,
        title: str,
        rationale: str,
        content_md: str,
        status: str,
        evidence_count: int,
        dry_run_status: str,
        promotion_status: str,
        sandbox_verdict: str,
        report: Mapping[str, Any],
    ) -> None:
        now = time.time()
        with self._autodream._lock, self._autodream._connect() as conn:  # noqa: SLF001
            conn.execute(
                """INSERT INTO autodream_proposals
                   (proposal_id, slug, kind, title, rationale, content_md, status,
                    evidence_count, dry_run_status, promotion_status, sandbox_verdict,
                    sandbox_report_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    pid, slug, kind, title, rationale, content_md, status,
                    max(1, int(evidence_count)), dry_run_status, promotion_status,
                    sandbox_verdict, json.dumps(dict(report), default=str), now,
                ),
            )

    def run_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | Any],
        *,
        max_proposals: int = 3,
        max_research_attempts: int | None = None,
    ) -> list[LearningLoopOutcome]:
        cap = max(1, min(int(max_proposals or 3), 20))
        research_cap = max(1, min(int(max_research_attempts if max_research_attempts is not None else cap), 5))
        existing = self._existing_slugs()
        outcomes: list[LearningLoopOutcome] = []
        created = 0
        research_attempts = 0
        for prop in proposals:
            if created >= cap:
                break
            if self._research_fn is not None and research_attempts >= research_cap:
                break
            outcome = self.run_for_proposal(prop, existing_slugs=existing)
            outcomes.append(outcome)
            if outcome.stage in ("research", "dry_run", "sandbox_probe", "independent_verification", "ready_for_promotion"):
                research_attempts += 1
            if outcome.proposal_id and outcome.stage in ("ready_for_promotion", "sandbox_probe", "independent_verification"):
                created += 1
        return outcomes


__all__ = [
    "ClosedLearningLoop",
    "LearningLoopOutcome",
    "VerificationResult",
    "default_independent_verifier",
    "draft_skill_from_gap",
    "sanitize_research_query",
]
