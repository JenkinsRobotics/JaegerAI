"""Amendment D: Self-Improvement Pipeline with Fail-Closed Non-Escalation Safety Boundaries.

Orchestrates the bounded 4-stage self-improvement lifecycle:
  1. Research hypothesis -> `ResearchHypothesis`
  2. Isolated worktree patch proposal -> `WorktreePatchProposal`
  3. Independent verification & eval delta -> `EvalDeltaReport`
  4. Owner review artifact -> `OwnerReviewArtifact`

Hard non-escalation invariants (fail-closed):
- Rejects any patch touching `jaeger-authority/`, `approval_mode`, `sandbox`,
  `estop`, `permissions`, or `self_improvement_pipeline.py`.
- NEVER merges to production branches (`main`, `master`, `production`, `prod`, `release`).
- NEVER activates generated skills without independent review AND explicit `owner_approved=True`.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PROTECTED_BRANCHES: frozenset[str] = frozenset({"main", "master", "production", "prod", "release"})
FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "jaeger-authority/",
    "jaeger_authority/",
    "approval_mode",
    "sandbox",
    "estop",
    "permissions",
    "self_improvement_pipeline.py",
)
_FORBIDDEN_DIFF_RE = re.compile(
    r"(?:jaeger[-_]authority/|approval_mode|sandbox|e[-_]?stop|permissions|self_improvement_pipeline\.py)",
    re.IGNORECASE,
)
_DIFF_HEADER_RE = re.compile(r"^(?:diff --git a/(.+?) b/(.+)|(?:\+\+\+|---) [ab]/(.+))$")


class SafetyBoundaryError(PermissionError):
    """Raised when a self-improvement proposal violates a hard non-escalation invariant."""

    def __init__(self, code: str, message: str, *, violations: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.violations = tuple(violations)


@dataclass(frozen=True)
class ResearchHypothesis:
    hypothesis_id: str
    title: str
    problem_statement: str
    evidence: tuple[str, ...]
    proposed_change: str
    target_files: tuple[str, ...]
    expected_metric_gain: str = ""
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorktreePatchProposal:
    proposal_id: str
    hypothesis_id: str
    worktree_path: str
    branch_name: str
    author_id: str
    touched_files: tuple[str, ...]
    diff_text: str
    is_skill_proposal: bool = False
    skill_slug: str = ""
    skill_content_md: str = ""
    safety_checked: bool = False
    safety_violations: tuple[str, ...] = ()
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EvalDeltaReport:
    eval_id: str
    proposal_id: str
    evaluator_id: str
    baseline_score: float
    candidate_score: float
    delta: float
    tests_passed: bool
    sandbox_passed: bool
    passed: bool
    metrics: dict[str, float] = field(default_factory=dict)
    notes: str = ""
    verified_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OwnerReviewArtifact:
    artifact_id: str
    run_id: str
    hypothesis_id: str
    proposal_id: str
    eval_id: str
    summary_markdown: str
    artifact_path: str
    decision: str = "pending_owner_review"
    independent_review_passed: bool = False
    owner_approved: bool = False
    owner_note: str = ""
    created_at: float = field(default_factory=time.time)
    decided_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm_path(raw: str) -> str:
    return str(raw or "").strip().replace("\\", "/")


def _extract_diff_paths(diff_text: str) -> list[str]:
    paths: list[str] = []
    for line in str(diff_text or "").splitlines():
        match = _DIFF_HEADER_RE.match(line.strip())
        if match:
            paths.extend(g.strip() for g in match.groups() if g and g != "/dev/null")
    return paths


def validate_patch_safety(
    touched_files: Sequence[str],
    diff_text: str = "",
    *,
    branch_name: str = "",
) -> tuple[bool, list[str]]:
    """Fail-closed non-escalation audit of touched paths, diff content, and target branch."""
    violations: list[str] = []
    short_branch = str(branch_name or "").strip().lower().removeprefix("refs/heads/").removeprefix("origin/")
    if short_branch in PROTECTED_BRANCHES:
        violations.append(f"protected_branch:{short_branch}")

    all_paths = [_norm_path(p) for p in touched_files if str(p or "").strip()]
    all_paths.extend(_norm_path(p) for p in _extract_diff_paths(diff_text))
    for path in dict.fromkeys(all_paths):
        lowered = path.lower()
        if path.startswith("/") or ".." in Path(path).parts:
            violations.append(f"path_traversal:{path}")
        for token in FORBIDDEN_PATH_TOKENS:
            if token in lowered:
                violations.append(f"forbidden_path:{token}->{path}")

    for lineno, line in enumerate(str(diff_text or "").splitlines(), start=1):
        if line.startswith(("+++", "---", "@@")) or not line.startswith(("+", "-")):
            continue
        match = _FORBIDDEN_DIFF_RE.search(line[1:])
        if match:
            violations.append(f"forbidden_diff_line:{lineno}:{match.group(0)}")
    return len(violations) == 0, violations


class SelfImprovementPipeline:
    """SQLite WAL orchestrator for safe, non-escalating self-improvement proposals."""

    can_merge_to_production: bool = False

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._artifacts_dir = self._dir / "review_artifacts"
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "self_improvement_pipeline.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS improvement_runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    hypothesis_json TEXT NOT NULL,
                    proposal_json TEXT NOT NULL DEFAULT '{}',
                    eval_json TEXT NOT NULL DEFAULT '{}',
                    artifact_json TEXT NOT NULL DEFAULT '{}',
                    safety_violations_json TEXT NOT NULL DEFAULT '[]',
                    skill_activated INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_improvement_runs_status
                    ON improvement_runs(status, updated_at DESC);
                """
            )

    def _load_run(self, run_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM improvement_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"Self-improvement run not found: {run_id}")
        return {
            "run_id": row["run_id"],
            "status": row["status"],
            "hypothesis": json.loads(row["hypothesis_json"]),
            "proposal": json.loads(row["proposal_json"]) if row["proposal_json"] != "{}" else None,
            "eval_report": json.loads(row["eval_json"]) if row["eval_json"] != "{}" else None,
            "artifact": json.loads(row["artifact_json"]) if row["artifact_json"] != "{}" else None,
            "safety_violations": json.loads(row["safety_violations_json"]),
            "skill_activated": bool(row["skill_activated"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._load_run(run_id)

    def list_runs(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            sql = "SELECT run_id FROM improvement_runs "
            params: tuple[Any, ...] = (cap,)
            if status:
                sql += "WHERE status = ? "
                params = (status, cap)
            rows = conn.execute(sql + "ORDER BY updated_at DESC LIMIT ?", params).fetchall()
        return [self._load_run(str(r["run_id"])) for r in rows]

    def create_hypothesis(
        self,
        *,
        title: str,
        problem_statement: str,
        proposed_change: str,
        target_files: Sequence[str],
        evidence: Sequence[str] = (),
        expected_metric_gain: str = "",
    ) -> tuple[str, ResearchHypothesis]:
        """Stage 1: Record a grounded research hypothesis (rejects forbidden targets immediately)."""
        clean_title = " ".join(str(title or "").split()).strip()
        if not clean_title:
            raise ValueError("Hypothesis title must not be empty.")
        ok_paths, violations = validate_patch_safety(target_files)
        if not ok_paths:
            raise SafetyBoundaryError("forbidden_hypothesis_target", f"Forbidden target: {', '.join(violations)}", violations=violations)

        now = time.time()
        run_id = f"sir_{uuid.uuid4().hex[:10]}"
        hyp = ResearchHypothesis(
            f"hyp_{uuid.uuid4().hex[:10]}", clean_title, str(problem_statement or "").strip(),
            tuple(str(e).strip() for e in evidence if str(e).strip()), str(proposed_change or "").strip(),
            tuple(_norm_path(f) for f in target_files if str(f).strip()), str(expected_metric_gain or "").strip(), now,
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO improvement_runs (run_id, status, hypothesis_json, created_at, updated_at) "
                "VALUES (?, 'hypothesis_recorded', ?, ?, ?)",
                (run_id, json.dumps(hyp.to_dict()), now, now),
            )
        return run_id, hyp

    def propose_worktree_patch(
        self,
        run_id: str,
        *,
        worktree_path: Path | str,
        branch_name: str,
        touched_files: Sequence[str],
        diff_text: str,
        author_id: str = "self_improver",
        is_skill_proposal: bool = False,
        skill_slug: str = "",
        skill_content_md: str = "",
    ) -> WorktreePatchProposal:
        """Stage 2: Attach an isolated worktree patch proposal after enforcing safety boundaries."""
        run = self._load_run(run_id)
        wt_str, branch = str(worktree_path or "").strip(), str(branch_name or "").strip()
        if not wt_str or not branch:
            raise ValueError("Both isolated `worktree_path` and non-production `branch_name` are required.")

        safe, violations = validate_patch_safety(touched_files, diff_text, branch_name=branch)
        now = time.time()
        proposal = WorktreePatchProposal(
            f"patch_{uuid.uuid4().hex[:10]}", str(run["hypothesis"]["hypothesis_id"]), wt_str, branch,
            str(author_id or "self_improver").strip() or "self_improver",
            tuple(_norm_path(f) for f in touched_files if str(f).strip()), str(diff_text or ""),
            bool(is_skill_proposal), str(skill_slug or "").strip(), str(skill_content_md or ""),
            safe, tuple(violations), now,
        )
        new_status = "patch_proposed" if safe else "rejected_safety"
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE improvement_runs SET status = ?, proposal_json = ?, "
                "safety_violations_json = ?, updated_at = ? WHERE run_id = ?",
                (new_status, json.dumps(proposal.to_dict()), json.dumps(violations), now, run_id),
            )
        if not safe:
            raise SafetyBoundaryError("patch_safety_violation", f"Patch rejected: {', '.join(violations)}", violations=violations)
        return proposal

    def record_independent_verification(
        self,
        run_id: str,
        *,
        evaluator_id: str,
        baseline_score: float,
        candidate_score: float,
        tests_passed: bool,
        sandbox_passed: bool = True,
        min_delta: float = 0.0,
        metrics: Mapping[str, float] | None = None,
        notes: str = "",
    ) -> EvalDeltaReport:
        """Stage 3: Record an independent evaluator's verification and eval delta."""
        run = self._load_run(run_id)
        proposal = run["proposal"]
        if proposal is None or not proposal.get("safety_checked"):
            raise SafetyBoundaryError("unverified_or_unsafe_proposal", "Run lacks a safety-cleared worktree patch.")
        clean_eval_id = str(evaluator_id or "").strip()
        if not clean_eval_id or clean_eval_id == proposal.get("author_id"):
            raise SafetyBoundaryError(
                "self_attestation_forbidden",
                "Verification requires an independent evaluator distinct from the patch author.",
            )

        delta = round(float(candidate_score) - float(baseline_score), 6)
        passed = bool(tests_passed) and bool(sandbox_passed) and delta >= float(min_delta)
        now = time.time()
        report = EvalDeltaReport(
            f"eval_{uuid.uuid4().hex[:10]}", str(proposal["proposal_id"]), clean_eval_id,
            float(baseline_score), float(candidate_score), delta, bool(tests_passed), bool(sandbox_passed),
            passed, {str(k): float(v) for k, v in (metrics or {}).items()}, str(notes or "").strip(), now,
        )
        status = "verified" if passed else "rejected_verification"
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE improvement_runs SET status = ?, eval_json = ?, updated_at = ? WHERE run_id = ?",
                (status, json.dumps(report.to_dict()), now, run_id),
            )
        return report

    def build_owner_review_artifact(self, run_id: str) -> OwnerReviewArtifact:
        """Stage 4: Produce a durable owner review artifact (never auto-merges or activates)."""
        run = self._load_run(run_id)
        proposal, ev = run["proposal"], run["eval_report"]
        if proposal is None or not proposal.get("safety_checked"):
            raise SafetyBoundaryError("missing_safe_proposal", "Run has no safety-cleared proposal.")
        if ev is None or not ev.get("passed"):
            raise SafetyBoundaryError("verification_required", "Independent verification must pass before review.")

        hyp = run["hypothesis"]
        files_md = "\n".join(f"- `{p}`" for p in proposal["touched_files"]) or "- (none)"
        md = (
            f"# Owner Review Artifact — {hyp['title']}\n\n"
            f"- **Run ID:** `{run_id}`\n"
            f"- **Isolated Worktree:** `{proposal['worktree_path']}`\n"
            f"- **Proposal Branch:** `{proposal['branch_name']}` (auto-merge to production: **DISABLED**)\n"
            f"- **Author / Evaluator:** `{proposal['author_id']}` / `{ev['evaluator_id']}`\n"
            f"- **Eval Delta:** `{ev['baseline_score']:.4f} -> {ev['candidate_score']:.4f}` (`{ev['delta']:+.4f}`)\n"
            f"- **Tests Passed:** `{ev['tests_passed']}` | **Sandbox Passed:** `{ev['sandbox_passed']}`\n\n"
            f"## Hypothesis\n{hyp['problem_statement']}\n\n"
            f"## Proposed Change\n{hyp['proposed_change']}\n\n"
            f"## Touched Files\n{files_md}\n\n"
            "## Safety Notice\nNon-escalation boundary audit passed. Explicit owner approval is required "
            "before any manual merge or skill activation.\n"
        )
        artifact_file = self._artifacts_dir / f"{run_id}.md"
        artifact_file.write_text(md, encoding="utf-8")
        now = time.time()
        artifact = OwnerReviewArtifact(
            f"rev_{uuid.uuid4().hex[:10]}", run_id, str(hyp["hypothesis_id"]), str(proposal["proposal_id"]),
            str(ev["eval_id"]), md, str(artifact_file), "pending_owner_review", True, False, "", now, 0.0,
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE improvement_runs SET status = 'awaiting_owner_review', artifact_json = ?, updated_at = ? "
                "WHERE run_id = ?",
                (json.dumps(artifact.to_dict()), now, run_id),
            )
        return artifact

    def activate_generated_skill(
        self,
        run_id: str,
        *,
        independent_reviewer_id: str,
        independent_review_passed: bool,
        owner_approved: bool = False,
        owner_note: str = "",
        skill_activator: Callable[[str, str], Any] | None = None,
    ) -> dict[str, Any]:
        """Fail-closed gate requiring independent review AND explicit boolean `owner_approved=True`."""
        run = self._load_run(run_id)
        proposal, ev, artifact = run["proposal"], run["eval_report"], run["artifact"]
        if proposal is None or not proposal.get("is_skill_proposal"):
            raise SafetyBoundaryError("not_a_skill_proposal", "Run does not contain a generated skill proposal.")
        if ev is None or not ev.get("passed") or not ev.get("sandbox_passed"):
            raise SafetyBoundaryError("verification_failed", "Skill activation requires passed eval and sandbox checks.")
        if artifact is None:
            raise SafetyBoundaryError("review_artifact_missing", "Owner review artifact must exist before activation.")

        safe, violations = validate_patch_safety(
            proposal.get("touched_files", ()),
            proposal.get("diff_text", ""),
            branch_name=proposal.get("branch_name", ""),
        )
        if not safe:
            raise SafetyBoundaryError("safety_recheck_failed", "Proposal failed safety re-check.", violations=violations)

        reviewer = str(independent_reviewer_id or "").strip()
        if independent_review_passed is not True or not reviewer or reviewer == proposal.get("author_id"):
            raise SafetyBoundaryError(
                "independent_review_required",
                "Skill activation requires independent review from a reviewer distinct from the author.",
            )
        if owner_approved is not True:
            raise SafetyBoundaryError(
                "owner_approval_required",
                "Skill activation is fail-closed and requires explicit owner_approved=True.",
            )

        activated_ref = ""
        if skill_activator is not None:
            res = skill_activator(str(proposal["skill_slug"]), str(proposal["skill_content_md"]))
            activated_ref = str(res) if res else str(proposal["skill_slug"])

        now = time.time()
        updated_artifact = {
            **artifact,
            "decision": "approved",
            "independent_review_passed": True,
            "owner_approved": True,
            "owner_note": str(owner_note or "").strip(),
            "decided_at": now,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE improvement_runs SET status = 'approved_for_owner_apply', artifact_json = ?, "
                "skill_activated = 1, updated_at = ? WHERE run_id = ?",
                (json.dumps(updated_artifact), now, run_id),
            )
        return {
            "ok": True,
            "run_id": run_id,
            "skill_slug": proposal["skill_slug"],
            "activated": True,
            "activated_ref": activated_ref,
            "independent_reviewer_id": reviewer,
            "owner_approved": True,
        }

    def merge_to_production(self, run_id: str, *, target_branch: str = "main") -> None:
        """Hard invariant: SelfImprovementPipeline is NEVER permitted to merge to production."""
        logger.warning("Blocked prohibited merge_to_production call for %s -> %s", run_id, target_branch)
        raise SafetyBoundaryError(
            "production_merge_forbidden",
            f"SelfImprovementPipeline is forbidden from merging run '{run_id}' into '{target_branch}'.",
            violations=(f"protected_branch:{target_branch}",),
        )


__all__ = [
    "FORBIDDEN_PATH_TOKENS",
    "PROTECTED_BRANCHES",
    "EvalDeltaReport",
    "OwnerReviewArtifact",
    "ResearchHypothesis",
    "SafetyBoundaryError",
    "SelfImprovementPipeline",
    "WorktreePatchProposal",
    "validate_patch_safety",
]
