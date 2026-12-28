"""Closed-loop autonomous learning pipeline (CB-018, D-03, D-04, D10).

Connects:
  capability_gap proposals (AutoDream friction buckets + jaeger-status learning_gap_proposals)
    -> proposal-type filter (only skill_draft becomes a skill; objective_plan/mcp_preset stay proposals)
    -> privacy-sanitized DeepResearchEngine query (synthesis + grounded sources)
    -> model-backed SKILL.md draft (draft_skill_with_model; never pastes raw search snippets)
    -> sandbox practice probe (skill_sandbox_probe via run_sandbox_probe_gate)
    -> separate independent model verification (verify_skill_with_model, fail-closed)
    -> AutoDream promotion proposal with verification receipt (status="pending", owner approval required)
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from .autodream import AutoDreamEngine, validate_skill_proposal
from .autodream_sandbox_gate import run_sandbox_probe_gate
from .learning_loop_model import (
    draft_skill_with_model,
    extract_research_sources,
    learning_cooldown_active,
    record_learning_cooldown,
    verify_skill_with_model,
)

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_DRAFT_PREFIX_RE = re.compile(r"^\s*draft\s+skill\s*:\s*", re.IGNORECASE)
_PRIVATE_PATTERNS = (
    re.compile(r"(?:/Users/|/home/|C:\\Users\\)[^\s]+", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b(?:sk-|ghp_|xox[baprs]-|AIza)[A-Za-z0-9_-]{8,}\b"),
)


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
    """Build a privacy-safe web search topic from capability gap metadata and failure evidence."""
    artifact = proposal.get("suggested_artifact") if isinstance(proposal.get("suggested_artifact"), Mapping) else {}
    ev = proposal.get("evidence") if isinstance(proposal.get("evidence"), Mapping) else {}
    title = _DRAFT_PREFIX_RE.sub("", str(proposal.get("title") or "")).strip()
    summary = str(proposal.get("summary") or "").strip()
    cluster = str(proposal.get("cluster_key") or "").strip()
    patterns = [str(x).strip() for x in (ev.get("failure_patterns") or ()) if str(x).strip()]
    parts = [p for p in (title, summary if len(title.split()) <= 2 else "", patterns[0] if patterns and len(title.split()) <= 3 else "") if p]
    raw = " ".join(parts) or cluster or str(artifact.get("skill_slug") or "")
    for pat in _PRIVATE_PATTERNS:
        raw = pat.sub("", raw)
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._+-]{1,32}", raw)
    deduped = list(dict.fromkeys(tokens))
    return " ".join(deduped[:12]).strip()[:160]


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
    if not slug.startswith(("gap-", "autodream-")):
        slug = f"gap-{slug}"[:52]
    return slug


def draft_skill_from_gap(
    proposal: Mapping[str, Any] | Any,
    *,
    research_payload: Any = None,
    model: Any = None,
) -> tuple[str, str, str, str]:
    """Synthesize a grounded SKILL.md draft via the configured ModelPort (fails closed without model)."""
    prop = _normalize_proposal_dict(proposal)
    slug = _gap_slug_for(prop)
    return draft_skill_with_model(prop, slug=slug, research_payload=research_payload, model=model)


def default_independent_verifier(
    content_md: str,
    research_payload: Any,
    sandbox_report: Mapping[str, Any],
    *,
    proposal: Mapping[str, Any] | None = None,
    model: Any = None,
) -> VerificationResult:
    """Fail-closed independent verifier: deterministic hard gates + separate model review."""
    passed, checks, reasons = verify_skill_with_model(
        content_md,
        proposal or {},
        research_payload,
        sandbox_report,
        model=model,
    )
    return VerificationResult(passed=passed, checks=checks, reasons=reasons)


class ClosedLearningLoop:
    """Orchestrates capability_gap -> research -> model draft -> sandbox practice -> independent model verify -> AutoDream proposal."""

    def __init__(
        self,
        autodream: AutoDreamEngine,
        *,
        research_fn: Callable[[str], Any] | None = None,
        model: Any = None,
        verifier_model: Any = None,
        drafter_fn: Callable[[Mapping[str, Any], str, Any], tuple[str, str, str, str]] | None = None,
        verifier_fn: Callable[[str, Any, Mapping[str, Any]], VerificationResult | bool] | None = None,
    ) -> None:
        self._autodream = autodream
        self._research_fn = research_fn
        self._model = model
        self._verifier_model = verifier_model if verifier_model is not None else model
        self._drafter_fn = drafter_fn
        self._custom_verifier_fn = verifier_fn
        self.research_attempts = 0
        self.draft_attempts = 0

    def _existing_slugs(self) -> set[str]:
        try:
            rows = self._autodream.list_proposals(status=None, limit=200)
        except Exception:
            logger.debug("Could not list existing AutoDream proposal slugs", exc_info=True)
            return set()
        return {str(r.get("slug") or "").strip().lower() for r in rows if r.get("slug")}


    def _cooldown(self, slug: str, reason: str) -> None:
        try:
            record_learning_cooldown(self._autodream, slug, reason)
        except Exception:
            logger.debug("Could not record learning cooldown for %s", slug, exc_info=True)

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

        if prop_type != "skill_draft":
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id=str(prop.get("proposal_id") or ""), source=source,
                proposal_type=prop_type, stage="proposal_only", status="pending",
                promotion_status="proposal_only", sandbox_verdict="not_applicable",
                verified=False, skipped_reason=f"non_skill_proposal_type:{prop_type}",
            )

        if slug.lower() in known:
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="deduplicated", status="skipped", promotion_status="skipped",
                sandbox_verdict="skipped", verified=False,
                skipped_reason="duplicate_slug_already_in_autodream",
            )

        try:
            cooling = learning_cooldown_active(self._autodream, slug)
        except Exception:
            logger.debug("Could not read learning cooldown for %s", slug, exc_info=True)
            cooling = False
        if cooling:
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="cooldown", status="skipped", promotion_status="skipped",
                sandbox_verdict="skipped", verified=False,
                skipped_reason="learning_retry_cooldown_active",
            )

        if self._research_fn is None:
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id=str(prop.get("proposal_id") or ""), source=source,
                proposal_type=prop_type, stage="proposal_only_no_research", status="pending",
                promotion_status="proposal_only", sandbox_verdict="not_run",
                verified=False, skipped_reason="research_disabled_leaving_as_proposal",
            )

        if self._drafter_fn is None and (self._model is None or not callable(getattr(self._model, "complete", None))):
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id=str(prop.get("proposal_id") or ""), source=source,
                proposal_type=prop_type, stage="proposal_only_no_model", status="pending",
                promotion_status="proposal_only", sandbox_verdict="not_run",
                verified=False, skipped_reason="model_unavailable_leaving_as_proposal",
            )

        # Stage 1: Privacy-sanitized research
        query = sanitize_research_query(prop)
        if not query:
            self._cooldown(slug, "empty_sanitized_research_query")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="research", status="blocked", promotion_status="blocked_research",
                sandbox_verdict="not_run", verified=False,
                verification_reasons=("empty_sanitized_research_query",),
            )
        self.research_attempts += 1
        try:
            research_payload = self._research_fn(query)
        except Exception as exc:
            logger.debug("Learning loop research failed for %s: %s", slug, exc, exc_info=True)
            self._cooldown(slug, f"research_failed:{type(exc).__name__}")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="research", status="blocked", promotion_status="blocked_research",
                sandbox_verdict="not_run", verified=False,
                verification_reasons=(f"research_failed:{type(exc).__name__}",),
            )
        sources = extract_research_sources(research_payload)
        if not sources:
            self._cooldown(slug, "research_returned_zero_sources")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="research", status="blocked", promotion_status="blocked_research",
                sandbox_verdict="not_run", verified=False,
                verification_reasons=("research_returned_zero_sources",),
            )

        # Stage 2: Model-backed SKILL.md drafting (uses research synthesis + sources + gap evidence)
        self.draft_attempts += 1
        try:
            if self._drafter_fn is not None:
                draft_slug, title, content_md, rationale = self._drafter_fn(prop, slug, research_payload)
            else:
                draft_slug, title, content_md, rationale = draft_skill_with_model(
                    prop, slug=slug, research_payload=research_payload, model=self._model,
                )
        except Exception as exc:
            logger.debug("Learning loop model draft failed for %s: %s", slug, exc, exc_info=True)
            self._cooldown(slug, f"draft_failed:{type(exc).__name__}")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="draft", status="blocked", promotion_status="blocked_draft",
                sandbox_verdict="not_run", verified=False,
                verification_reasons=(f"draft_failed:{type(exc).__name__}:{str(exc)[:120]}",),
                research_sources=len(sources),
            )

        evidence_count = max(
            1,
            int(
                (prop.get("evidence") or {}).get("occurrence_count", 1)
                if isinstance(prop.get("evidence"), Mapping)
                else 1
            ),
        )
        kind = "status_learning_gap" if source == "jaeger-status" else "capability_gap_skill"
        pid = f"prop_{uuid.uuid4().hex[:10]}"
        # Stage 3: Validate & practice in sandbox BEFORE inserting into AutoDream DB
        ok_dry, dry_status = validate_skill_proposal(content_md)
        if not ok_dry:
            self._cooldown(slug, f"draft_invalid:{dry_status}")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="dry_run", status="blocked", promotion_status="blocked_draft",
                sandbox_verdict="not_run", verified=False, verification_reasons=(f"dry_run_failed:{dry_status}",),
                research_sources=len(sources),
            )
        known.add(draft_slug.lower())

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

        # Stage 4: Separate independent verification (fail-closed)
        try:
            if self._custom_verifier_fn is not None:
                raw_v = self._custom_verifier_fn(content_md, research_payload, sb_report)
                if isinstance(raw_v, VerificationResult):
                    v_res = raw_v
                else:
                    passed_bool = bool(raw_v)
                    v_res = VerificationResult(
                        passed=passed_bool,
                        checks={"custom_verifier": passed_bool},
                        reasons=() if passed_bool else ("custom_verifier_rejected",),
                    )
            else:
                v_res = default_independent_verifier(
                    content_md, research_payload, sb_report, proposal=prop, model=self._verifier_model,
                )
        except Exception as exc:
            logger.debug("Independent verifier raised for %s", draft_slug, exc_info=True)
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
        transient = (not v_res.passed) and any(
            str(r).startswith(("verifier_model_unavailable", "verifier_model_error", "verifier_unparseable_output", "verifier_missing_checks", "verifier_raised"))
            for r in v_res.reasons
        )
        if transient:
            known.discard(draft_slug.lower())
            self._cooldown(slug, ";".join(v_res.reasons)[:200] or "verifier_unavailable")
            return LearningLoopOutcome(
                gap_slug=slug, proposal_id="", source=source, proposal_type=prop_type,
                stage="independent_verification", status="blocked", promotion_status="verifier_unavailable",
                sandbox_verdict=sb_verdict, verified=False, verification_reasons=v_res.reasons,
                research_sources=len(sources),
            )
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

        # Stage 5: Both sandbox practice AND independent verification passed -> pending owner approval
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
        with self._autodream._lock, self._autodream._connect() as conn:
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
            if outcome.stage in ("research", "draft", "dry_run", "sandbox_probe", "independent_verification", "ready_for_promotion") or (
                outcome.stage == "dry_run"
            ):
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
