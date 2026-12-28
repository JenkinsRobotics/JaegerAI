"""Closed-loop autonomous learning pipeline (CB-018, D-03, D-04, D10).

Connects:
  capability_gap proposal (or jaeger-status learning_gap_proposals)
    -> deep_research (injectable research_fn)
    -> frontmatter-valid SKILL.md draft (proposal-only)
    -> AutoDream sandbox probe gate (skill_sandbox_probe)
    -> independent verification gate (fail-closed)
    -> AutoDream promotion proposal (status='pending', requires owner approval)

Strictly proposal-only: never auto-approves proposals, never mutates live
skills on disk, and preserves all existing AutoDream approval gates.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import logging
import re
from typing import Any, Callable, Mapping, Sequence

from .autodream import AutoDreamEngine, validate_skill_proposal

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CITATION_RE = re.compile(r"\[(\d+)\]")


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
            snippet = str(src.get("excerpt") or src.get("snippet") or "").strip()[:280]
        else:
            title = str(getattr(src, "title", "") or getattr(src, "url", "") or f"Source {idx}").strip()[:180]
            url = str(getattr(src, "url", "") or "").strip()[:400]
            snippet = str(getattr(src, "excerpt", "") or getattr(src, "snippet", "") or "").strip()[:280]
        if url or title:
            out.append({"index": str(idx), "title": title, "url": url, "snippet": snippet})
    return out


def draft_skill_from_gap(
    proposal: Mapping[str, Any] | Any,
    *,
    research_payload: Any = None,
) -> tuple[str, str, str, str]:
    """Synthesize a proposal-only, frontmatter-valid SKILL.md draft from a capability gap."""
    prop = _normalize_proposal_dict(proposal)
    artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
    slug = _gap_slug_for(prop)
    title = str(prop.get("title") or f"Address capability gap: {slug}").strip()[:140]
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

    safe_desc = summary.replace('"', "'").replace("\n", " ")[:180]
    lines = [
        "---",
        f"name: {slug}",
        f'description: "{safe_desc}"',
        "proposal_only: true",
        "requires_owner_approval: true",
        f"source: {source}",
        "---",
        "",
        f"# {title}",
        "",
        "## Problem Statement",
        summary,
        "",
        "## Workflow",
        "1. Confirm the capability gap context and reproduce the failure condition safely.",
        "2. Apply the targeted remediation steps below without bypassing approval or safety policies.",
        "3. Re-run focused verification checks to confirm the gap is resolved.",
    ]
    if sources:
        lines.extend(["", "## Research Findings"])
        for src in sources[:6]:
            idx = src["index"]
            note = src["snippet"] or src["title"]
            lines.append(f"- [{idx}] **{src['title']}**: {note}")
        lines.extend(["", "## Citations"])
        for src in sources[:6]:
            idx = src["index"]
            if src["url"]:
                lines.append(f"- [{idx}] [{src['title']}]({src['url']})")
            else:
                lines.append(f"- [{idx}] {src['title']}")

    lines.extend(["", "## Verification"])
    lines.append("- Proposal requires passing sandbox probe and independent verification before owner approval.")
    if evidence_ids:
        lines.append(f"- Evidence IDs: {', '.join(evidence_ids[:10])}")
    if gap_ids:
        lines.append(f"- Gap IDs: {', '.join(gap_ids[:10])}")

    content_md = "\n".join(lines).strip() + "\n"
    rationale_parts = [f"source={source}", f"cluster={prop.get('cluster_key', slug)}"]
    if evidence_ids:
        rationale_parts.append(f"evidence={','.join(evidence_ids[:5])}")
    if sources:
        rationale_parts.append(f"research_sources={len(sources)}")
    rationale = "; ".join(rationale_parts)[:300]
    return slug, title, content_md, rationale


def default_independent_verifier(
    content_md: str,
    research_payload: Any,
    sandbox_report: Mapping[str, Any],
) -> VerificationResult:
    """Deterministic, fail-closed independent verification for a drafted skill proposal."""
    ok_dry, dry_reason = validate_skill_proposal(content_md)
    verdict = str(sandbox_report.get("verdict") or "").upper()
    sandbox_safe = sandbox_report.get("safe") is True and verdict in ("PASS", "WARN")
    has_proposal_only = "proposal_only: true" in content_md
    has_workflow = "## Workflow" in content_md and "1." in content_md

    sources = _extract_research_sources(research_payload)
    citations_ok = True
    citation_reason = ""
    if sources:
        matches = [int(m.group(1)) for m in _CITATION_RE.finditer(content_md)]
        invalid = sorted({n for n in matches if n < 1 or n > len(sources)})
        valid = sorted({n for n in matches if 1 <= n <= len(sources)})
        if invalid:
            citations_ok = False
            citation_reason = f"invalid citation indices: {invalid}"
        elif not valid:
            citations_ok = False
            citation_reason = "research produced sources but draft has zero citations"

    checks = {
        "frontmatter_valid": ok_dry,
        "sandbox_safe": sandbox_safe,
        "proposal_only_marked": has_proposal_only,
        "has_workflow_section": has_workflow,
        "citations_valid": citations_ok,
    }
    reasons: list[str] = []
    if not ok_dry:
        reasons.append(f"dry_run_failed:{dry_reason}")
    if not sandbox_safe:
        reasons.append(f"sandbox_not_safe:{verdict or 'UNKNOWN'}")
    if not has_proposal_only:
        reasons.append("missing_proposal_only_marker")
    if not has_workflow:
        reasons.append("missing_workflow_section")
    if not citations_ok:
        reasons.append(citation_reason)
    return VerificationResult(passed=all(checks.values()), checks=checks, reasons=tuple(reasons))


class ClosedLearningLoop:
    """Orchestrates capability_gap -> research -> draft -> sandbox_probe -> independent verify -> AutoDream proposal."""

    def __init__(
        self,
        autodream: AutoDreamEngine,
        *,
        research_fn: Callable[[str], Any] | None = None,
        verifier_fn: Callable[[str, Any, Mapping[str, Any]], VerificationResult | bool] | None = None,
        require_research: bool = False,
    ) -> None:
        self._autodream = autodream
        self._research_fn = research_fn
        self._verifier_fn = verifier_fn or default_independent_verifier
        self._require_research = bool(require_research)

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
        slug = _gap_slug_for(prop)
        known = existing_slugs if existing_slugs is not None else self._existing_slugs()

        if slug.lower() in known:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                stage="deduplicated",
                status="skipped",
                promotion_status="skipped",
                sandbox_verdict="skipped",
                verified=False,
                skipped_reason="duplicate_slug_already_in_autodream",
            )

        # Stage 1: Research (optional unless require_research=True)
        research_payload: Any = None
        research_sources = 0
        if self._research_fn is not None:
            topic = str(prop.get("title") or prop.get("summary") or slug).strip()[:240]
            try:
                research_payload = self._research_fn(topic)
                research_sources = len(_extract_research_sources(research_payload))
            except Exception as exc:  # noqa: BLE001
                logger.debug("Learning loop research failed for %s: %s", slug, exc, exc_info=True)
                if self._require_research:
                    return LearningLoopOutcome(
                        gap_slug=slug,
                        proposal_id="",
                        source=source,
                        stage="research",
                        status="blocked",
                        promotion_status="blocked_research",
                        sandbox_verdict="not_run",
                        verified=False,
                        verification_reasons=(f"research_failed:{type(exc).__name__}",),
                    )
        if self._require_research and research_sources == 0:
            return LearningLoopOutcome(
                gap_slug=slug,
                proposal_id="",
                source=source,
                stage="research",
                status="blocked",
                promotion_status="blocked_research",
                sandbox_verdict="not_run",
                verified=False,
                verification_reasons=("research_returned_zero_sources",),
            )

        # Stage 2: Skill draft synthesis (proposal-only)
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

        # Stage 3: Submit to AutoDream + mandatory sandbox probe gate
        kind = "status_learning_gap" if source == "jaeger-status" else "capability_gap_skill"
        sub = self._autodream.submit_skill_proposal(
            slug=draft_slug,
            title=title,
            content_md=content_md,
            rationale=rationale,
            kind=kind,
            evidence_count=evidence_count,
            verify=True,
        )
        pid = str(sub.get("proposal_id") or "")
        known.add(draft_slug.lower())
        if not sub.get("ok"):
            return LearningLoopOutcome(
                gap_slug=draft_slug,
                proposal_id=pid,
                source=source,
                stage="sandbox_probe",
                status="blocked",
                promotion_status=str(sub.get("promotion_status") or "blocked_sandbox"),
                sandbox_verdict=str(sub.get("sandbox_verdict") or "BLOCK"),
                verified=False,
                verification_reasons=(str(sub.get("error") or "sandbox_probe_blocked"),),
                research_sources=research_sources,
            )

        # Stage 4: Independent verification (fail-closed)
        sandbox_report = sub.get("sandbox_report") if isinstance(sub.get("sandbox_report"), Mapping) else {
            "verdict": sub.get("sandbox_verdict", "PASS"),
            "safe": True,
        }
        try:
            raw_v = self._verifier_fn(content_md, research_payload, sandbox_report)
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

        if not v_res.passed:
            # Fail-closed: block proposal in AutoDream so approve_proposal refuses promotion
            blocked_report = {
                **dict(sandbox_report),
                "independent_verification": v_res.to_dict(),
                "safe": False,
            }
            self._autodream._record_probe_outcome(
                pid,
                status="blocked",
                promotion_status="blocked_sandbox",
                verdict="FAIL_VERIFY",
                report=blocked_report,
            )
            return LearningLoopOutcome(
                gap_slug=draft_slug,
                proposal_id=pid,
                source=source,
                stage="independent_verification",
                status="blocked",
                promotion_status="blocked_sandbox",
                sandbox_verdict="FAIL_VERIFY",
                verified=False,
                verification_reasons=v_res.reasons,
                research_sources=research_sources,
            )

        # Stage 5: Ready for owner approval (proposal-only, NEVER auto-approved)
        return LearningLoopOutcome(
            gap_slug=draft_slug,
            proposal_id=pid,
            source=source,
            stage="ready_for_promotion",
            status="pending",
            promotion_status=str(sub.get("promotion_status") or "ready_for_promotion"),
            sandbox_verdict=str(sub.get("sandbox_verdict") or "PASS"),
            verified=True,
            research_sources=research_sources,
        )

    def run_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | Any],
        *,
        max_proposals: int = 3,
    ) -> list[LearningLoopOutcome]:
        cap = max(1, min(int(max_proposals or 3), 20))
        existing = self._existing_slugs()
        outcomes: list[LearningLoopOutcome] = []
        created = 0
        for prop in proposals:
            if created >= cap:
                break
            outcome = self.run_for_proposal(prop, existing_slugs=existing)
            outcomes.append(outcome)
            if outcome.proposal_id:
                created += 1
        return outcomes


__all__ = [
    "ClosedLearningLoop",
    "LearningLoopOutcome",
    "VerificationResult",
    "default_independent_verifier",
    "draft_skill_from_gap",
]
