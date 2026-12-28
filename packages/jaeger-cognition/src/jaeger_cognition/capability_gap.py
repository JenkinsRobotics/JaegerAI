"""Autonomous capability-gap detection and proposal synthesis.

Inspects structured turn and tool failure records (`unknown_tool_outcome`,
`missing_tool`, and repeated unfulfilled user intents), clusters recurring
gaps above a configurable threshold, and emits reproducible `CapabilityProposal`
objects (`mcp_preset`, `skill_draft`, or `objective_plan`).

Zero cross-package dependencies: stdlib only so `jaeger-cognition` stays
strictly layered and self-contained.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

PROPOSAL_TYPES: tuple[str, ...] = ("mcp_preset", "skill_draft", "objective_plan")

_KIND_ALIASES: dict[str, str] = {
    "unknown_tool_outcome": "unknown_tool_outcome",
    "unknown_outcome": "unknown_tool_outcome",
    "tool_unknown_outcome": "unknown_tool_outcome",
    "missing_tool": "missing_tool",
    "tool_not_found": "missing_tool",
    "unknown_tool": "missing_tool",
    "unfulfilled_intent": "unfulfilled_intent",
    "user_unfulfilled_intent": "unfulfilled_intent",
    "unmet_intent": "unfulfilled_intent",
    "capability_missing": "unfulfilled_intent",
}

DEFAULT_MCP_CATALOG: dict[str, str] = {
    "github": "github",
    "gh": "github",
    "notion": "notion",
    "linear": "linear",
    "slack": "slack",
    "jira": "jira",
    "gmail": "google-workspace",
    "gcal": "google-workspace",
    "calendar": "google-workspace",
    "gdrive": "google-workspace",
    "postgres": "postgres",
    "postgresql": "postgres",
    "supabase": "supabase",
    "figma": "figma",
    "stripe": "stripe",
    "sentry": "sentry",
    "playwright": "browser-automation",
    "browser": "browser-automation",
    "discord": "discord",
    "airtable": "airtable",
    "confluence": "atlassian",
}

_STOP_WORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "onto",
    "your", "have", "has", "had", "was", "were", "are", "can", "could",
    "would", "should", "will", "please", "help", "need", "want", "make",
    "just", "about", "there", "their", "them", "then", "than", "when",
    "what", "where", "which", "how", "all", "any", "not", "but", "our",
    "out", "use", "using", "via", "per", "get", "set", "run",
})

_OBJECTIVE_KEYWORDS: frozenset[str] = frozenset({
    "architect", "architecture", "automate", "automation", "build", "dashboard",
    "deploy", "deployment", "design", "end-to-end", "integrate", "integration",
    "migrate", "migration", "pipeline", "platform", "refactor", "roadmap",
    "schedule", "system", "workflow",
})

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_TRANSIENT_RE = re.compile(
    r"(?:0x[0-9a-f]+|[0-9a-f]{8,}|/\S+|\b\d+(?:\.\d+)?\b|'[^']*'|\"[^\"]*\")",
    re.IGNORECASE,
)


def _normalize_kind(raw: str) -> str:
    key = re.sub(r"[\s\-]+", "_", (raw or "").strip().lower())
    return _KIND_ALIASES.get(key, key or "unfulfilled_intent")


def _content_tokens(text: str) -> tuple[str, ...]:
    tokens = [
        tok for tok in _TOKEN_RE.findall((text or "").lower())
        if len(tok) >= 3 and tok not in _STOP_WORDS and not tok.isdigit()
    ]
    return tuple(dict.fromkeys(tokens))


def _normalize_error_signature(error: str) -> str:
    cleaned = _TRANSIENT_RE.sub(" ", (error or "").lower())
    tokens = [t for t in _TOKEN_RE.findall(cleaned) if len(t) >= 2][:6]
    return "_".join(tokens) if tokens else "unspecified_error"


def _slugify(text: str, *, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:max_len].rstrip("-")) or "capability"


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(slots=True)
class FailureRecord:
    """Structured turn/tool failure observation used for capability-gap mining."""

    kind: str
    tool_name: str = ""
    intent: str = ""
    error: str = ""
    session_id: str = ""
    turn_id: str = ""
    timestamp: float = 0.0
    domain: str = ""
    record_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.kind = _normalize_kind(self.kind)
        self.tool_name = (self.tool_name or "").strip()
        self.intent = (self.intent or "").strip()
        self.error = (self.error or "").strip()
        self.session_id = (self.session_id or "").strip()
        self.turn_id = (self.turn_id or "").strip()
        self.domain = (self.domain or "").strip().lower()
        if not self.record_id:
            seed = f"{self.kind}|{self.tool_name}|{self.intent}|{self.error}|{self.session_id}|{self.turn_id}|{self.timestamp}"
            self.record_id = f"fail_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:12]}"

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> FailureRecord:
        kind = str(raw.get("kind") or raw.get("failure_kind") or raw.get("type") or "unfulfilled_intent")
        return cls(
            kind=kind,
            tool_name=str(raw.get("tool_name") or raw.get("tool") or ""),
            intent=str(raw.get("intent") or raw.get("user_intent") or raw.get("prompt") or ""),
            error=str(raw.get("error") or raw.get("outcome") or raw.get("reason") or ""),
            session_id=str(raw.get("session_id") or ""),
            turn_id=str(raw.get("turn_id") or ""),
            timestamp=float(raw.get("timestamp") or raw.get("ts") or 0.0),
            domain=str(raw.get("domain") or ""),
            record_id=str(raw.get("record_id") or raw.get("id") or ""),
            metadata=dict(raw.get("metadata") or {}) if isinstance(raw.get("metadata"), Mapping) else {},
        )


@dataclass(slots=True)
class GapEvidence:
    """Reproducible provenance supporting a proposed capability upgrade."""

    occurrence_count: int
    session_ids: list[str]
    turn_ids: list[str]
    record_ids: list[str]
    sample_errors: list[str]
    sample_intents: list[str]
    first_seen_at: float
    last_seen_at: float
    failure_kinds: list[str] = field(default_factory=list)
    tool_names: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "occurrence_count": self.occurrence_count,
            "session_ids": list(self.session_ids),
            "turn_ids": list(self.turn_ids),
            "record_ids": list(self.record_ids),
            "sample_errors": list(self.sample_errors),
            "sample_intents": list(self.sample_intents),
            "first_seen_at": self.first_seen_at,
            "last_seen_at": self.last_seen_at,
            "failure_kinds": list(self.failure_kinds),
            "tool_names": list(self.tool_names),
        }


@dataclass(slots=True)
class CapabilityProposal:
    """Actionable proposal synthesized from a recurring capability gap cluster."""

    proposal_id: str
    type: str
    cluster_key: str
    title: str
    summary: str
    confidence: float
    suggested_artifact: dict[str, Any]
    evidence: GapEvidence

    def __post_init__(self) -> None:
        if self.type not in PROPOSAL_TYPES:
            raise ValueError(f"Unsupported proposal type {self.type!r}; expected one of {PROPOSAL_TYPES}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "type": self.type,
            "cluster_key": self.cluster_key,
            "title": self.title,
            "summary": self.summary,
            "confidence": self.confidence,
            "suggested_artifact": dict(self.suggested_artifact),
            "evidence": self.evidence.to_dict(),
        }


class CapabilityGapDetector:
    """Clusters recurring turn/tool failures and emits structured capability proposals."""

    def __init__(
        self,
        *,
        min_occurrences: int = 3,
        min_distinct_sessions: int = 1,
        intent_similarity_threshold: float = 0.45,
        window_seconds: float | None = None,
        mcp_catalog: Mapping[str, str] | None = None,
    ) -> None:
        self.min_occurrences = max(1, int(min_occurrences))
        self.min_distinct_sessions = max(1, int(min_distinct_sessions))
        self.intent_similarity_threshold = max(0.1, min(1.0, float(intent_similarity_threshold)))
        self.window_seconds = float(window_seconds) if window_seconds is not None else None
        self.mcp_catalog: dict[str, str] = dict(DEFAULT_MCP_CATALOG)
        if mcp_catalog:
            self.mcp_catalog.update({k.lower(): v for k, v in mcp_catalog.items()})
        self._records: list[FailureRecord] = []

    def record(self, item: FailureRecord | Mapping[str, Any]) -> FailureRecord:
        """Append a single failure record to the detector's in-memory buffer."""
        rec = item if isinstance(item, FailureRecord) else FailureRecord.from_mapping(item)
        self._records.append(rec)
        return rec

    def record_many(self, items: Iterable[FailureRecord | Mapping[str, Any]]) -> list[FailureRecord]:
        """Append multiple failure records."""
        return [self.record(it) for it in items]

    def clear(self) -> None:
        self._records.clear()

    def _coerce(self, records: Iterable[FailureRecord | Mapping[str, Any]] | None) -> list[FailureRecord]:
        if records is None:
            return list(self._records)
        return [r if isinstance(r, FailureRecord) else FailureRecord.from_mapping(r) for r in records]

    def _match_mcp_preset(self, rec: FailureRecord) -> str | None:
        candidates: list[str] = []
        if rec.domain:
            candidates.append(rec.domain)
        if rec.tool_name:
            parts = [p for p in re.split(r"[.:/_-]+", rec.tool_name.lower()) if p]
            candidates.extend(parts[:2])
        if rec.metadata.get("mcp_preset"):
            return str(rec.metadata["mcp_preset"]).strip().lower()
        for tok in _content_tokens(f"{rec.intent} {rec.error}"):
            candidates.append(tok)
        for cand in candidates:
            if cand in self.mcp_catalog:
                return self.mcp_catalog[cand]
        return None

    def cluster_records(
        self,
        records: Sequence[FailureRecord],
    ) -> dict[str, list[FailureRecord]]:
        """Group failure records into deterministic, semantically coherent clusters."""
        clusters: dict[str, list[FailureRecord]] = {}
        intent_clusters: list[tuple[str, frozenset[str], list[FailureRecord]]] = []

        for rec in records:
            if rec.kind == "missing_tool":
                preset = self._match_mcp_preset(rec)
                if preset:
                    key = f"missing_tool:mcp:{preset}"
                else:
                    tool_key = _slugify(rec.tool_name or rec.domain or rec.intent)
                    key = f"missing_tool:tool:{tool_key}"
                clusters.setdefault(key, []).append(rec)
                continue

            if rec.kind == "unknown_tool_outcome":
                tool_key = _slugify(rec.tool_name or "unknown")
                err_sig = _normalize_error_signature(rec.error)
                key = f"unknown_tool_outcome:{tool_key}:{err_sig}"
                clusters.setdefault(key, []).append(rec)
                continue

            # Repeated unfulfilled intents: cluster by Jaccard overlap on normalized content tokens.
            tok_set = frozenset(_content_tokens(f"{rec.domain} {rec.intent} {rec.tool_name}"))
            matched_idx: int | None = None
            best_sim = 0.0
            for idx, (_ckey, centroid, _items) in enumerate(intent_clusters):
                sim = _jaccard(tok_set, centroid)
                if sim >= self.intent_similarity_threshold and sim > best_sim:
                    best_sim = sim
                    matched_idx = idx
            if matched_idx is not None:
                ckey, centroid, items = intent_clusters[matched_idx]
                items.append(rec)
                intent_clusters[matched_idx] = (ckey, centroid | tok_set, items)
            else:
                stem = "-".join(sorted(tok_set)[:4]) or _slugify(rec.intent or rec.error or "intent")
                ckey = f"unfulfilled_intent:{stem}"
                intent_clusters.append((ckey, tok_set, [rec]))

        for ckey, _centroid, items in intent_clusters:
            clusters.setdefault(ckey, []).extend(items)
        return clusters

    def _classify_proposal_type(self, cluster_key: str, items: Sequence[FailureRecord]) -> tuple[str, str | None]:
        kinds = {r.kind for r in items}
        preset_votes = Counter(p for r in items if (p := self._match_mcp_preset(r)))
        top_preset = preset_votes.most_common(1)[0][0] if preset_votes else None

        if cluster_key.startswith("missing_tool:mcp:") and top_preset:
            return "mcp_preset", top_preset
        if "missing_tool" in kinds and top_preset:
            return "mcp_preset", top_preset
        if any("mcp" in (r.error + " " + r.intent).lower() for r in items) and top_preset:
            return "mcp_preset", top_preset

        all_tokens = set().union(*(_content_tokens(f"{r.intent} {r.error}") for r in items))
        distinct_tools = {r.tool_name for r in items if r.tool_name}

        if "unknown_tool_outcome" in kinds and len(distinct_tools) <= 1:
            return "skill_draft", None

        if "unfulfilled_intent" in kinds:
            has_objective_signal = bool(all_tokens & _OBJECTIVE_KEYWORDS) or len(distinct_tools) >= 2
            if has_objective_signal:
                return "objective_plan", None
            if top_preset and any(r.metadata.get("requires_external_integration") for r in items):
                return "mcp_preset", top_preset
            return "skill_draft", None

        return "skill_draft", None

    def _build_proposal(self, cluster_key: str, items: Sequence[FailureRecord]) -> CapabilityProposal:
        proposal_type, preset = self._classify_proposal_type(cluster_key, items)
        ordered = sorted(items, key=lambda r: (r.timestamp, r.record_id))
        session_ids = list(dict.fromkeys(r.session_id for r in ordered if r.session_id))
        turn_ids = list(dict.fromkeys(r.turn_id for r in ordered if r.turn_id))
        record_ids = [r.record_id for r in ordered]
        sample_errors = list(dict.fromkeys(r.error for r in ordered if r.error))[:5]
        sample_intents = list(dict.fromkeys(r.intent for r in ordered if r.intent))[:5]
        tool_names = sorted({r.tool_name for r in ordered if r.tool_name})
        failure_kinds = sorted({r.kind for r in ordered})
        timestamps = [r.timestamp for r in ordered if r.timestamp > 0]
        first_seen = min(timestamps) if timestamps else 0.0
        last_seen = max(timestamps) if timestamps else 0.0

        evidence = GapEvidence(
            occurrence_count=len(ordered),
            session_ids=session_ids,
            turn_ids=turn_ids,
            record_ids=record_ids,
            sample_errors=sample_errors,
            sample_intents=sample_intents,
            first_seen_at=first_seen,
            last_seen_at=last_seen,
            failure_kinds=failure_kinds,
            tool_names=tool_names,
        )

        # Deterministic confidence: frequency + cross-session diversity + signal clarity.
        freq_score = min(1.0, len(ordered) / max(float(self.min_occurrences + 2), 4.0))
        session_diversity = min(1.0, max(1, len(session_ids)) / 3.0)
        clarity = 1.0 if (tool_names or sample_intents) else 0.6
        confidence = round(min(0.99, 0.55 * freq_score + 0.30 * session_diversity + 0.15 * clarity), 3)

        proposal_id = f"cap_{hashlib.sha256(f'{proposal_type}:{cluster_key}'.encode('utf-8')).hexdigest()[:12]}"

        if proposal_type == "mcp_preset":
            preset_name = preset or _slugify(tool_names[0] if tool_names else cluster_key)
            title = f"Enable MCP preset: {preset_name}"
            summary = (
                f"Detected {len(ordered)} recurring missing-tool failures across "
                f"{max(1, len(session_ids))} session(s) requiring the `{preset_name}` integration."
            )
            artifact: dict[str, Any] = {
                "preset_id": preset_name,
                "requested_tools": tool_names,
                "requires_owner_approval": True,
            }
        elif proposal_type == "objective_plan":
            lead_intent = sample_intents[0] if sample_intents else cluster_key.split(":", 1)[-1].replace("-", " ")
            title = f"Objective plan: {lead_intent[:72]}"
            summary = (
                f"Detected {len(ordered)} recurring unfulfilled intents across "
                f"{max(1, len(session_ids))} session(s) needing multi-step capability buildout."
            )
            artifact = {
                "objective_title": title,
                "problem_statement": lead_intent,
                "milestones": [
                    "Audit recurring failure evidence and specify acceptance contract",
                    "Implement missing tools, adapters, or workflow wiring",
                    "Verify with deterministic regression tests",
                ],
                "target_tools": tool_names,
            }
        else:
            subject = tool_names[0] if tool_names else (sample_intents[0][:48] if sample_intents else cluster_key)
            slug = _slugify(subject)
            title = f"Draft skill: {slug}"
            summary = (
                f"Detected {len(ordered)} recurring failures for `{subject}` "
                f"({', '.join(failure_kinds)}); a procedural skill can standardize handling."
            )
            artifact = {
                "skill_slug": slug,
                "target_tools": tool_names,
                "trigger_intents": sample_intents[:3],
                "failure_patterns": sample_errors[:3],
                "draft_steps": [
                    "Validate preconditions and tool arguments before execution",
                    "Handle observed error modes deterministically with clear fallback",
                    "Verify post-conditions and emit structured status",
                ],
            }

        return CapabilityProposal(
            proposal_id=proposal_id,
            type=proposal_type,
            cluster_key=cluster_key,
            title=title,
            summary=summary,
            confidence=confidence,
            suggested_artifact=artifact,
            evidence=evidence,
        )

    def detect(
        self,
        records: Iterable[FailureRecord | Mapping[str, Any]] | None = None,
        *,
        now: float | None = None,
    ) -> list[CapabilityProposal]:
        """Cluster records above threshold and return ranked `CapabilityProposal` objects."""
        all_records = self._coerce(records)
        if self.window_seconds is not None:
            ref_now = float(now) if now is not None else max((r.timestamp for r in all_records), default=0.0)
            cutoff = ref_now - self.window_seconds
            all_records = [r for r in all_records if r.timestamp == 0.0 or r.timestamp >= cutoff]

        clusters = self.cluster_records(all_records)
        proposals: list[CapabilityProposal] = []
        for cluster_key, items in clusters.items():
            if len(items) < self.min_occurrences:
                continue
            distinct_sessions = {r.session_id for r in items if r.session_id}
            if distinct_sessions and len(distinct_sessions) < self.min_distinct_sessions:
                continue
            if not distinct_sessions and self.min_distinct_sessions > 1:
                continue
            proposals.append(self._build_proposal(cluster_key, items))

        proposals.sort(key=lambda p: (-p.confidence, -p.evidence.occurrence_count, p.proposal_id))
        return proposals

    def detect_from_status_gaps(
        self,
        gaps: Sequence[Any],
        *,
        now: float | None = None,
    ) -> list[CapabilityProposal]:
        """Synthesize proposal-only ``CapabilityProposal`` items from module status learning gaps.

        Accepts ``LearningGap`` objects or compatible mappings via duck typing so
        ``jaeger-cognition`` retains zero cross-package dependencies. Strictly
        proposal-only: never mutates files, tools, skills, or detector buffers.
        """
        records: list[FailureRecord] = []
        ts = float(now) if now is not None else time.time()

        for gap in gaps:
            if isinstance(gap, Mapping):
                gap_id = str(gap.get("gap_id") or "").strip()
                module = str(gap.get("module") or "").strip()
                gap_kind = str(gap.get("kind") or "unfulfilled_intent").strip()
                summary = str(gap.get("summary") or "").strip()
                severity = str(gap.get("severity") or "low").strip()
                raw_evidence_ids = gap.get("evidence_ids") or ()
            else:
                gap_id = str(getattr(gap, "gap_id", "") or "").strip()
                module = str(getattr(gap, "module", "") or "").strip()
                gap_kind = str(getattr(gap, "kind", "unfulfilled_intent") or "unfulfilled_intent").strip()
                summary = str(getattr(gap, "summary", "") or "").strip()
                severity = str(getattr(gap, "severity", "low") or "low").strip()
                raw_evidence_ids = getattr(gap, "evidence_ids", ()) or ()

            if not module and not summary:
                continue

            evidence_ids = tuple(
                dict.fromkeys(str(eid).strip() for eid in raw_evidence_ids if str(eid).strip())
            )
            failure_kind = (
                "unknown_tool_outcome"
                if gap_kind in ("failing_module", "degraded_module")
                else "unfulfilled_intent"
            )
            records.append(
                FailureRecord(
                    kind=failure_kind,
                    tool_name=module,
                    intent=summary or f"Resolve {gap_kind} for {module}",
                    error=f"{gap_kind}: {summary}" if summary else gap_kind,
                    timestamp=ts,
                    domain=module,
                    record_id=gap_id,
                    metadata={
                        "proposal_only": True,
                        "evidence_ids": list(evidence_ids),
                        "gap_id": gap_id,
                        "gap_kind": gap_kind,
                        "severity": severity,
                        "module": module,
                    },
                )
            )

        if not records:
            return []

        clusters = self.cluster_records(records)
        proposals: list[CapabilityProposal] = []
        for cluster_key, items in clusters.items():
            proposal = self._build_proposal(cluster_key, items)
            merged_evidence_ids = list(
                dict.fromkeys(
                    str(eid)
                    for item in items
                    for eid in (item.metadata.get("evidence_ids") or ())
                    if str(eid).strip()
                )
            )
            merged_gap_ids = list(
                dict.fromkeys(
                    str(item.metadata.get("gap_id") or item.record_id)
                    for item in items
                    if str(item.metadata.get("gap_id") or item.record_id).strip()
                )
            )
            proposal.suggested_artifact["proposal_only"] = True
            proposal.suggested_artifact["requires_owner_approval"] = True
            proposal.suggested_artifact["evidence_ids"] = merged_evidence_ids
            proposal.suggested_artifact["gap_ids"] = merged_gap_ids
            proposal.suggested_artifact["source"] = "jaeger-status"
            proposals.append(proposal)

        proposals.sort(key=lambda p: (-p.confidence, -p.evidence.occurrence_count, p.proposal_id))
        return proposals


__all__ = [
    "CapabilityGapDetector",
    "CapabilityProposal",
    "DEFAULT_MCP_CATALOG",
    "FailureRecord",
    "GapEvidence",
    "PROPOSAL_TYPES",
]
