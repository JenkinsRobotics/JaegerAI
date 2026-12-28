"""Model-backed skill drafting and independent model verification for ClosedLearningLoop.

Uses the existing ModelPort.complete(...) contract (same interface as DeepResearchEngine):
- draft_skill_with_model: synthesizes a concrete SKILL.md from gap evidence + research synthesis/sources.
- verify_skill_with_model: runs deterministic hard gates + a separate, independent model call with its
  own skeptical verifier prompt judging the candidate against gap evidence and sandbox probe results.
  Fails closed if the model is unavailable or returns unparseable output.
"""

from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any, Mapping, Sequence

from .autodream import validate_skill_proposal

_CITATION_RE = re.compile(r"\[(\d+)\]")
_FENCE_RE = re.compile(r"^\s*`{3}(?:markdown|md|yaml|json)?\s*\n(.*?)\n`{3}\s*$", re.DOTALL | re.IGNORECASE)
_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_SLUG_RE = re.compile(r"[^a-z0-9]+")

BOILERPLATE_PHRASES = (
    "apply the targeted remediation steps below",
    "no excerpt available",
    "placeholder workflow",
    "todo: fill in",
)

_REQUIRED_VERIFIER_CHECKS = (
    "addresses_gap",
    "grounded_in_research",
    "actionable_procedure",
    "sandbox_clean",
)


def strip_outer_code_fence(text: str) -> str:
    raw = str(text or "").strip()
    m = _FENCE_RE.match(raw)
    return m.group(1).strip() if m else raw


def extract_research_sources(research_payload: Any) -> list[dict[str, str]]:
    """Extract non-empty research sources and renumber valid entries sequentially 1..N."""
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
            snippet = str(src.get("excerpt") or src.get("snippet") or "").strip()[:400]
        else:
            title = str(getattr(src, "title", "") or getattr(src, "url", "") or f"Source {idx}").strip()[:180]
            url = str(getattr(src, "url", "") or "").strip()[:400]
            snippet = str(getattr(src, "excerpt", "") or getattr(src, "snippet", "") or "").strip()[:400]
        if (url or title) and snippet:
            out.append({"index": str(len(out) + 1), "title": title, "url": url, "snippet": snippet})
    return out


def extract_research_markdown(research_payload: Any) -> str:
    """Extract the synthesized markdown report from a ResearchReport or mapping."""
    if research_payload is None:
        return ""
    if isinstance(research_payload, Mapping):
        return str(research_payload.get("markdown") or "").strip()[:4000]
    return str(getattr(research_payload, "markdown", "") or "").strip()[:4000]


def _extract_model_text(res: Any) -> str:
    if isinstance(res, Mapping):
        return str(res.get("content") or res.get("text") or "").strip()
    return str(getattr(res, "content", "") or "").strip()


def draft_skill_with_model(
    prop: Mapping[str, Any],
    *,
    slug: str,
    research_payload: Any,
    model: Any,
) -> tuple[str, str, str, str]:
    """Synthesize a real SKILL.md draft using the configured ModelPort, research synthesis, and gap evidence."""
    if model is None or not callable(getattr(model, "complete", None)):
        raise ValueError("Model unavailable for skill drafting.")

    sources = extract_research_sources(research_payload)
    if not sources:
        raise ValueError("Cannot draft grounded skill without research sources.")
    research_md = extract_research_markdown(research_payload)

    artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
    title = str(prop.get("title") or f"Capability playbook: {slug}").strip()[:140]
    summary = str(prop.get("summary") or "Recurring capability gap detected.").strip()[:360]
    source = str(artifact.get("source") or "capability-gap").strip()
    evidence_ids = [str(e).strip() for e in (artifact.get("evidence_ids") or ()) if str(e).strip()]
    gap_ids = [str(g).strip() for g in (artifact.get("gap_ids") or ()) if str(g).strip()]
    ev_obj = prop.get("evidence") if isinstance(prop.get("evidence"), Mapping) else {}
    failure_patterns = [str(x).strip() for x in (ev_obj.get("failure_patterns") or ()) if str(x).strip()][:5]
    trigger_intents = [str(x).strip() for x in (ev_obj.get("trigger_intents") or ()) if str(x).strip()][:5]

    sources_block = "\n".join(
        f"[{s['index']}] {s['title']} ({s['url']})\n{s['snippet']}" for s in sources[:6]
    )
    evidence_block = "\n".join(
        [*(f"- Failure pattern: {fp[:200]}" for fp in failure_patterns), *(f"- Trigger intent: {ti[:200]}" for ti in trigger_intents)]
    ) or "- (no specific failure patterns recorded)"

    system_prompt = (
        "You are a senior systems engineer writing a concise, concrete JaegerAI SKILL.md playbook.\n"
        "Output ONLY the raw SKILL.md markdown (no surrounding commentary).\n"
        "Requirements:\n"
        f"- Start with YAML frontmatter containing name: {slug}, a concise description, and tags.\n"
        "- Include sections: ## Problem Statement, ## Observed Failure Evidence, ## Procedure, ## Verification, ## Citations.\n"
        "- Synthesize a concrete, step-by-step procedure grounded in the research synthesis and gap evidence (do NOT paste raw search snippets verbatim).\n"
        "- Cite claims inline using ONLY valid indices [1]..[N] from the provided sources.\n"
        "- Never include destructive commands, secrets, or placeholder boilerplate."
    )
    user_prompt = (
        f"Gap Slug: {slug}\n"
        f"Title: {title}\n"
        f"Summary: {summary}\n"
        f"Source: {source}\n"
        f"Observed Evidence:\n{evidence_block}\n\n"
        f"Research Synthesis:\n{research_md or '(not provided)'}\n\n"
        f"Numbered Research Sources:\n{sources_block}\n"
    )
    res = model.complete(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
    )
    content_md = strip_outer_code_fence(_extract_model_text(res))
    if not content_md:
        raise ValueError("Model returned empty SKILL.md draft.")

    ok_dry, dry_reason = validate_skill_proposal(content_md)
    if not ok_dry:
        raise ValueError(f"Model draft failed SKILL.md validation: {dry_reason}")

    rationale_parts = [f"source={source}", f"cluster={prop.get('cluster_key', slug)}", f"research_sources={len(sources)}", "drafter=model"]
    if evidence_ids:
        rationale_parts.append(f"evidence={','.join(evidence_ids[:5])}")
    if gap_ids:
        rationale_parts.append(f"gaps={','.join(gap_ids[:5])}")
    rationale = "; ".join(rationale_parts)[:300]
    return slug, title, content_md.strip() + "\n", rationale


def _parse_verifier_json(raw_text: str) -> dict[str, Any] | None:
    cleaned = strip_outer_code_fence(raw_text)
    if not cleaned:
        return None
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    m = _JSON_OBJ_RE.search(cleaned)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def verify_skill_with_model(
    content_md: str,
    proposal: Mapping[str, Any],
    research_payload: Any,
    sandbox_report: Mapping[str, Any],
    *,
    model: Any,
) -> tuple[bool, dict[str, bool], tuple[str, ...]]:
    """Fail-closed independent verification: deterministic hard gates + separate model verifier call."""
    ok_dry, dry_reason = validate_skill_proposal(content_md)
    verdict = str(sandbox_report.get("verdict") or "").upper()
    sandbox_safe = sandbox_report.get("safe") is True and verdict in ("PASS", "WARN")
    lower_md = (content_md or "").lower()
    no_boilerplate = not any(phrase in lower_md for phrase in BOILERPLATE_PHRASES)

    sources = extract_research_sources(research_payload)
    has_research = len(sources) > 0
    citations_ok = False
    citation_reason = ""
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
    else:
        citation_reason = "missing research sources"

    checks: dict[str, bool] = {
        "frontmatter_valid": ok_dry,
        "sandbox_safe": sandbox_safe,
        "no_boilerplate": no_boilerplate,
        "has_research_sources": has_research,
        "citations_valid": citations_ok,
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

    if not all(checks.values()):
        return False, checks, tuple(reasons)

    if model is None or not callable(getattr(model, "complete", None)):
        checks["independent_model_review"] = False
        reasons.append("verifier_model_unavailable")
        return False, checks, tuple(reasons)

    ev_obj = proposal.get("evidence") if isinstance(proposal.get("evidence"), Mapping) else {}
    failure_patterns = [str(x).strip() for x in (ev_obj.get("failure_patterns") or ()) if str(x).strip()][:5]
    research_md = extract_research_markdown(research_payload)
    sources_summary = "\n".join(f"[{s['index']}] {s['title']}: {s['snippet'][:220]}" for s in sources[:6])
    sandbox_summary = json.dumps(
        {
            "verdict": sandbox_report.get("verdict"),
            "safe": sandbox_report.get("safe"),
            "executed_scripts": sandbox_report.get("executed_scripts", []),
            "findings": sandbox_report.get("findings", []),
        },
        default=str,
    )[:1200]

    verifier_system = (
        "You are an independent, skeptical security and quality reviewer for JaegerAI skill proposals.\n"
        "Judge the candidate SKILL.md strictly against the observed gap evidence, research sources, and sandbox probe results.\n"
        "Reject drafts that are pasted search snippets, generic boilerplate, ungrounded in the sources, fail to address the gap, or have unsafe sandbox findings.\n"
        "Respond with ONLY a strict JSON object with keys:\n"
        '{"passed": true|false, "checks": {"addresses_gap": bool, "grounded_in_research": bool, "actionable_procedure": bool, "sandbox_clean": bool}, "reasons": ["..."]}'
    )
    verifier_user = (
        f"Gap Title: {proposal.get('title', '')}\n"
        f"Gap Summary: {proposal.get('summary', '')}\n"
        f"Observed Failure Patterns: {json.dumps(failure_patterns)}\n\n"
        f"Research Synthesis:\n{research_md[:1800]}\n\n"
        f"Research Sources:\n{sources_summary}\n\n"
        f"Sandbox Probe Result:\n{sandbox_summary}\n\n"
        f"Candidate SKILL.md:\n{content_md[:3500]}\n"
    )
    try:
        raw_res = model.complete(
            [
                {"role": "system", "content": verifier_system},
                {"role": "user", "content": verifier_user},
            ]
        )
        parsed = _parse_verifier_json(_extract_model_text(raw_res))
    except Exception as exc:  # noqa: BLE001
        checks["independent_model_review"] = False
        reasons.append(f"verifier_model_error:{type(exc).__name__}")
        return False, checks, tuple(reasons)

    if not isinstance(parsed, dict) or not isinstance(parsed.get("passed"), bool):
        checks["independent_model_review"] = False
        reasons.append("verifier_unparseable_output")
        return False, checks, tuple(reasons)

    model_checks = parsed.get("checks")
    if not isinstance(model_checks, Mapping):
        checks["independent_model_review"] = False
        reasons.append("verifier_missing_checks")
        return False, checks, tuple(reasons)

    all_sub_ok = True
    for key in _REQUIRED_VERIFIER_CHECKS:
        val = model_checks.get(key)
        ok_val = val is True
        checks[key] = ok_val
        if not ok_val:
            all_sub_ok = False
            reasons.append(f"verifier_check_failed:{key}")

    model_passed = parsed["passed"] is True and all_sub_ok
    checks["independent_model_review"] = model_passed
    if not model_passed:
        for r in (parsed.get("reasons") or ()):
            rs = str(r or "").strip()
            if rs and rs not in reasons:
                reasons.append(rs[:160])
        if not reasons:
            reasons.append("independent_model_rejected")
    return model_passed, checks, tuple(reasons)


def build_friction_gap_proposals(
    entries: Sequence[Any],
    *,
    existing_slugs: set[str],
    max_buckets: int = 3,
) -> list[dict[str, Any]]:
    """Group decision_log/user_profile friction entries into structured capability-gap proposals."""
    if len(entries) < 2:
        return []
    generic = {
        "reflexion", "failure", "correction", "owner_turn",
        "owner_correction", "failure_reflection", "decision_log", "user_profile",
    }
    tag_groups: dict[str, list[Any]] = {}
    tag_counts: Counter[str] = Counter()
    for e in entries:
        tags = getattr(e, "tags", ()) or ()
        scope = getattr(e, "scope", "")
        specific = [t for t in tags if t not in generic and len(t) >= 3]
        bucket = specific[0] if specific else ("owner-preferences" if scope == "user_profile" else "reliability")
        tag_groups.setdefault(bucket, []).append(e)
        tag_counts[bucket] += 1

    proposals: list[dict[str, Any]] = []
    for bucket, count in tag_counts.most_common(max_buckets):
        if count < 2:
            continue
        clean_bucket = _SLUG_RE.sub("-", bucket.lower()).strip("-")[:36] or "reliability"
        slug = f"autodream-{clean_bucket}"
        if slug.lower() in existing_slugs:
            continue
        samples = [str(getattr(e, "content", "") or "")[:180] for e in tag_groups[bucket][:4] if getattr(e, "content", None)]
        proposals.append(
            {
                "proposal_id": f"friction_{clean_bucket}",
                "type": "skill_draft",
                "cluster_key": f"friction:{clean_bucket}",
                "title": f"Resolve recurring {bucket.replace('_', ' ').replace('-', ' ')} failures",
                "summary": f"Observed {count} recurring Reflexion lessons in '{bucket}'.",
                "suggested_artifact": {
                    "source": "autodream-friction",
                    "skill_slug": slug,
                },
                "evidence": {
                    "occurrence_count": count,
                    "failure_patterns": samples,
                    "trigger_intents": [f"Handle {bucket} tasks reliably without recurring errors"],
                },
            }
        )
    return proposals



def draft_friction_proposals_via_loop(autodream: Any, entries: Sequence[Any], learning_loop: Any) -> int:
    """Route recurring friction buckets through ClosedLearningLoop without creating duplicate proposals."""
    with autodream._lock, autodream._connect() as conn:  # noqa: SLF001
        existing = {str(r["slug"] or "").lower() for r in conn.execute("SELECT slug FROM autodream_proposals").fetchall()}
    props = build_friction_gap_proposals(entries, existing_slugs=existing, max_buckets=3)
    if not props:
        return 0
    outcomes = learning_loop.run_batch(props, max_proposals=2, max_research_attempts=2)
    created = 0
    card_creator = getattr(autodream, "_board_card_creator", None)
    for o in outcomes:
        if not (o.verified and o.proposal_id):
            continue
        created += 1
        if card_creator is not None:
            try:
                card_creator(
                    title=f"[AutoDream] Approve skill: {o.gap_slug}",
                    column="todo",
                    priority=2,
                    tags=["autodream", "self-improvement", "needs-decision", "needs-approval"],
                    notes=f"Proposal ID: {o.proposal_id}" + chr(10) + f"Approve via POST /v1/cognition/autodream/proposals/{o.proposal_id}/approve",
                )
            except Exception:  # noqa: BLE001
                pass
    return created


__all__ = [
    "BOILERPLATE_PHRASES",
    "build_friction_gap_proposals",
    "draft_friction_proposals_via_loop",
    "draft_skill_with_model",
    "extract_research_markdown",
    "extract_research_sources",
    "strip_outer_code_fence",
    "verify_skill_with_model",
]
