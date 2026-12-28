"""Resumable subagents, durable continuation, output-contract retries, and post-restart auto-resume (P1-1 / M1).

Extends AssignmentRuntime in place by persisting a resume_spec_json column
on the existing assignments table (no duplicate subagent database table).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import time

logger = logging.getLogger(__name__)
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from .assignment_runtime import AssignmentRecord, AssignmentRuntime, TurnEvidence, _row_to_record
from .output_contract import append_output_contract, build_retry_message, validate_output

__all__ = [
    "ResumeSpec",
    "SubagentResumeController",
]

_MAX_HISTORY_ENTRIES = 10
_MAX_ARTIFACTS = 20
_CONTINUABLE_STATES = frozenset({"paused", "needs_input", "completed", "failed"})


@dataclass
class ResumeSpec:
    """Durable resume, worktree retention, and output-contract metadata on an assignment."""

    output_schema: dict[str, Any] | None = None
    max_schema_retries: int = 2
    schema_retries: int = 0
    keeps_worktree: bool = False
    worktree_path: str = ""
    worktree_lease_id: str = ""
    auto_resume_enabled: bool = True
    max_auto_resumes: int = 1
    checkpoint_step: int = 0
    checkpoint_summary: str = ""
    checkpoint_artifacts: list[str] = field(default_factory=list)
    checkpoint_updated_at: float | None = None
    last_stop_reason: str = ""
    last_validation_errors: list[str] = field(default_factory=list)
    parsed_output: Any = None
    continuation_history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "ResumeSpec":
        d = dict(raw or {})
        schema = d.get("output_schema")
        return cls(
            output_schema=dict(schema) if isinstance(schema, Mapping) else None,
            max_schema_retries=max(0, int(d.get("max_schema_retries", 2))),
            schema_retries=max(0, int(d.get("schema_retries", 0))),
            keeps_worktree=bool(d.get("keeps_worktree", False)),
            worktree_path=str(d.get("worktree_path") or ""),
            worktree_lease_id=str(d.get("worktree_lease_id") or ""),
            auto_resume_enabled=bool(d.get("auto_resume_enabled", True)),
            max_auto_resumes=max(0, int(d.get("max_auto_resumes", 1))),
            checkpoint_step=max(0, int(d.get("checkpoint_step", 0))),
            checkpoint_summary=str(d.get("checkpoint_summary") or ""),
            checkpoint_artifacts=[str(x)[:240] for x in (d.get("checkpoint_artifacts") or []) if str(x).strip()][:_MAX_ARTIFACTS],
            checkpoint_updated_at=float(d["checkpoint_updated_at"]) if d.get("checkpoint_updated_at") is not None else None,
            last_stop_reason=str(d.get("last_stop_reason") or ""),
            last_validation_errors=[str(x)[:240] for x in (d.get("last_validation_errors") or []) if str(x).strip()][:10],
            parsed_output=d.get("parsed_output"),
            continuation_history=[
                dict(entry) for entry in (d.get("continuation_history") or []) if isinstance(entry, Mapping)
            ][-_MAX_HISTORY_ENTRIES:],
        )


class SubagentResumeController:
    """Durable subagent resume, checkpointing, output-contract enforcement, and boot auto-resume."""

    def __init__(self, runtime: AssignmentRuntime) -> None:
        self.runtime = runtime
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.runtime._lock, self.runtime._connect() as conn:
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(assignments)").fetchall()}
            if "resume_spec_json" not in cols:
                conn.execute("ALTER TABLE assignments ADD COLUMN resume_spec_json TEXT NOT NULL DEFAULT '{}'")

    def _load_spec_locked(self, conn: Any, assignment_id: str) -> ResumeSpec | None:
        row = conn.execute(
            "SELECT resume_spec_json FROM assignments WHERE assignment_id = ?",
            (assignment_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            raw = json.loads(row["resume_spec_json"] or "{}")
        except json.JSONDecodeError:
            raw = {}
        return ResumeSpec.from_dict(raw if isinstance(raw, Mapping) else {})

    def _save_spec_locked(self, conn: Any, assignment_id: str, spec: ResumeSpec, now: float) -> None:
        conn.execute(
            "UPDATE assignments SET resume_spec_json = ?, updated_at = ? WHERE assignment_id = ?",
            (json.dumps(spec.to_dict(), sort_keys=True), now, assignment_id),
        )

    def get_resume_spec(self, assignment_id: str) -> ResumeSpec | None:
        with self.runtime._lock, self.runtime._connect() as conn:
            return self._load_spec_locked(conn, assignment_id)

    def record_start(
        self,
        assignment_id: str,
        *,
        output_schema: Mapping[str, Any] | None = None,
        max_schema_retries: int = 2,
        keeps_worktree: bool = False,
        worktree_path: str = "",
        worktree_lease_id: str = "",
        auto_resume_enabled: bool = True,
        max_auto_resumes: int = 1,
    ) -> ResumeSpec:
        """Attach durable resume, worktree retention, and output-contract metadata to an assignment."""
        if output_schema is not None:
            if not isinstance(output_schema, Mapping):
                raise ValueError("output_schema must be a JSON object mapping")
            json.dumps(dict(output_schema))
        now = time.time()
        with self.runtime._lock, self.runtime._connect() as conn:
            existing = self._load_spec_locked(conn, assignment_id)
            if existing is None:
                raise KeyError(f"Assignment not found: {assignment_id}")
            spec = ResumeSpec(
                output_schema=dict(output_schema) if output_schema is not None else existing.output_schema,
                max_schema_retries=max(0, int(max_schema_retries)),
                schema_retries=existing.schema_retries,
                keeps_worktree=bool(keeps_worktree),
                worktree_path=str(worktree_path or existing.worktree_path),
                worktree_lease_id=str(worktree_lease_id or existing.worktree_lease_id),
                auto_resume_enabled=bool(auto_resume_enabled),
                max_auto_resumes=max(0, int(max_auto_resumes)),
                checkpoint_step=existing.checkpoint_step,
                checkpoint_summary=existing.checkpoint_summary,
                checkpoint_artifacts=list(existing.checkpoint_artifacts),
                checkpoint_updated_at=existing.checkpoint_updated_at,
                last_stop_reason=existing.last_stop_reason,
                last_validation_errors=list(existing.last_validation_errors),
                parsed_output=existing.parsed_output,
                continuation_history=list(existing.continuation_history),
            )
            self._save_spec_locked(conn, assignment_id, spec, now)
            detail = f"schema={bool(spec.output_schema)} keeps_worktree={spec.keeps_worktree} auto_resume={spec.auto_resume_enabled}"
            self.runtime._emit_event(conn, assignment_id, "resume_spec_recorded", detail)
            return spec

    def checkpoint(
        self,
        assignment_id: str,
        *,
        step: int,
        summary: str = "",
        artifacts: Sequence[str] = (),
        evidence: TurnEvidence | Mapping[str, Any] | None = None,
    ) -> ResumeSpec:
        """Persist an incremental progress checkpoint without settling the assignment."""
        now = time.time()
        with self.runtime._lock, self.runtime._connect() as conn:
            spec = self._load_spec_locked(conn, assignment_id)
            if spec is None:
                raise KeyError(f"Assignment not found: {assignment_id}")
            spec.checkpoint_step = max(spec.checkpoint_step, int(step))
            if summary.strip():
                spec.checkpoint_summary = summary.strip()[:2000]
            if artifacts:
                merged = list(spec.checkpoint_artifacts)
                for art in artifacts:
                    clean = str(art).strip()[:240]
                    if clean and clean not in merged:
                        merged.append(clean)
                spec.checkpoint_artifacts = merged[-_MAX_ARTIFACTS:]
            spec.checkpoint_updated_at = now
            self._save_spec_locked(conn, assignment_id, spec, now)
            if evidence is not None:
                ev = evidence if isinstance(evidence, TurnEvidence) else TurnEvidence.from_dict(evidence)
                conn.execute(
                    "UPDATE assignments SET evidence_json = ?, updated_at = ? WHERE assignment_id = ?",
                    (json.dumps(ev.to_dict()), now, assignment_id),
                )
            self.runtime._emit_event(conn, assignment_id, "checkpoint", f"step={spec.checkpoint_step}")
            return spec

    def record_stop(
        self,
        assignment_id: str,
        *,
        reason: str = "paused",
        keeps_worktree: bool | None = None,
        pause: bool = True,
    ) -> dict[str, Any]:
        """Record a resumable stop/pause while preserving worktree retention metadata."""
        now = time.time()
        with self.runtime._lock, self.runtime._connect() as conn:
            spec = self._load_spec_locked(conn, assignment_id)
            if spec is None:
                return {"ok": False, "error": f"Assignment not found: {assignment_id}"}
            spec.last_stop_reason = str(reason or "paused")[:240]
            if keeps_worktree is not None:
                spec.keeps_worktree = bool(keeps_worktree)
            self._save_spec_locked(conn, assignment_id, spec, now)
            self.runtime._emit_event(
                conn,
                assignment_id,
                "resume_stop_recorded",
                f"reason={spec.last_stop_reason} keeps_worktree={spec.keeps_worktree}",
            )
        pause_result: dict[str, Any] = {}
        if pause:
            rec = self.runtime.get(assignment_id)
            if rec is not None and rec.status in {"queued", "running", "waiting", "resume"}:
                pause_result = self.runtime.change_pause(assignment_id, pause=True, note=reason)
        rec = self.runtime.get(assignment_id)
        return {
            "ok": True,
            "assignment_id": assignment_id,
            "status": rec.status if rec else "unknown",
            "keeps_worktree": spec.keeps_worktree,
            "worktree_path": spec.worktree_path,
            "worktree_lease_id": spec.worktree_lease_id,
            "pause_result": pause_result,
        }

    def build_effective_brief(self, assignment_id: str) -> str:
        """Render the runnable brief with prior checkpoint, continuation notes, and output schema."""
        rec = self.runtime.get(assignment_id)
        if rec is None:
            raise KeyError(f"Assignment not found: {assignment_id}")
        spec = self.get_resume_spec(assignment_id) or ResumeSpec()
        parts: list[str] = [rec.brief]
        if spec.checkpoint_summary:
            cp = f"## Prior Checkpoint (step {spec.checkpoint_step})\n{spec.checkpoint_summary}"
            if spec.checkpoint_artifacts:
                cp += "\nArtifacts: " + ", ".join(spec.checkpoint_artifacts)
            parts.append(cp)
        if spec.continuation_history:
            latest = spec.continuation_history[-1]
            note = str(latest.get("instruction") or "").strip()
            if note:
                parts.append(f"## Continuation Instruction\n{note}")
        combined = "\n\n".join(p for p in parts if p.strip())
        if spec.output_schema is not None:
            combined = append_output_contract(combined, spec.output_schema)
        return combined

    def continue_subagent(
        self,
        assignment_id: str,
        *,
        instruction: str = "",
        reset_schema_retries: bool = False,
        requester: str = "owner",
    ) -> dict[str, Any]:
        """Durable action='continue': re-queue a paused, completed, or failed subagent with its state intact."""
        now = time.time()
        with self.runtime._lock, self.runtime._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            if row is None:
                return {"ok": False, "error": f"Assignment not found: {assignment_id}"}
            rec = _row_to_record(row)
            if rec.status not in _CONTINUABLE_STATES:
                return {
                    "ok": False,
                    "error": f"Assignment {assignment_id} in status '{rec.status}' cannot be continued.",
                    "status": rec.status,
                }
            spec = self._load_spec_locked(conn, assignment_id) or ResumeSpec()
            if reset_schema_retries:
                spec.schema_retries = 0
                spec.last_validation_errors = []
            entry = {
                "at": now,
                "requester": str(requester or "owner")[:80],
                "from_status": rec.status,
                "instruction": str(instruction or "").strip()[:2000],
            }
            spec.continuation_history = (spec.continuation_history + [entry])[-_MAX_HISTORY_ENTRIES:]
            self._save_spec_locked(conn, assignment_id, spec, now)
            conn.execute(
                """UPDATE assignments
                   SET status = 'queued',
                       continuations = continuations + 1,
                       outcome = 'continued',
                       outcome_detail = ?,
                       finished_at = NULL,
                       updated_at = ?
                   WHERE assignment_id = ?""",
                (
                    entry["instruction"][:240] or "Continued by requester.",
                    now,
                    assignment_id,
                ),
            )
            self.runtime._emit_event(
                conn,
                assignment_id,
                "resumed_continue",
                f"from={rec.status} keeps_worktree={spec.keeps_worktree}",
            )
            updated = _row_to_record(
                conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
            )
        self.runtime._notify_change(updated)
        return {
            "ok": True,
            "assignment_id": assignment_id,
            "status": updated.status,
            "continuations": updated.continuations,
            "keeps_worktree": spec.keeps_worktree,
            "worktree_path": spec.worktree_path,
            "worktree_lease_id": spec.worktree_lease_id,
            "brief": self.build_effective_brief(assignment_id),
        }

    def validate_and_settle(
        self,
        assignment_id: str,
        *,
        result_text: str,
        evidence: TurnEvidence | Mapping[str, Any] | None = None,
        verdict: str = "complete",
    ) -> dict[str, Any]:
        """Validate output against output_schema (auto-retrying on mismatch) before settling."""
        spec = self.get_resume_spec(assignment_id)
        if spec is None:
            return {"ok": False, "error": f"Assignment not found: {assignment_id}"}

        norm_verdict = "complete" if verdict == "done" else verdict
        if spec.output_schema is None or norm_verdict != "complete":
            settled = self.runtime.record_execution_end(
                assignment_id,
                verdict=norm_verdict,
                content=result_text,
                evidence=evidence,
            )
            rec_after = self.runtime.get(assignment_id)
            return {
                "ok": bool(settled.get("ok")),
                "status": rec_after.status if rec_after else str(settled.get("status") or "unknown"),
                "valid": True,
                "retrying": False,
                "parsed_output": None,
            }

        validation = validate_output(result_text, spec.output_schema)
        now = time.time()
        if validation.valid:
            with self.runtime._lock, self.runtime._connect() as conn:
                cur_spec = self._load_spec_locked(conn, assignment_id) or spec
                cur_spec.parsed_output = validation.parsed
                cur_spec.last_validation_errors = []
                self._save_spec_locked(conn, assignment_id, cur_spec, now)
                self.runtime._emit_event(conn, assignment_id, "output_contract_valid", "schema passed")
            settled = self.runtime.record_execution_end(
                assignment_id,
                verdict="complete",
                content=validation.raw_json or result_text,
                evidence=evidence,
            )
            rec_after = self.runtime.get(assignment_id)
            return {
                "ok": bool(settled.get("ok", True)),
                "status": rec_after.status if rec_after else "completed",
                "valid": True,
                "retrying": False,
                "parsed_output": validation.parsed,
                "raw_json": validation.raw_json,
                "errors": [],
            }

        if spec.schema_retries < spec.max_schema_retries:
            attempt = spec.schema_retries + 1
            retry_msg = build_retry_message(
                validation,
                spec.output_schema,
                attempt=attempt,
                max_retries=spec.max_schema_retries,
            )
            with self.runtime._lock, self.runtime._connect() as conn:
                cur_spec = self._load_spec_locked(conn, assignment_id) or spec
                cur_spec.schema_retries = attempt
                cur_spec.last_validation_errors = list(validation.errors[:10])
                cur_spec.continuation_history = (
                    cur_spec.continuation_history
                    + [{"at": now, "requester": "output_contract", "from_status": "running", "instruction": retry_msg}]
                )[-_MAX_HISTORY_ENTRIES:]
                self._save_spec_locked(conn, assignment_id, cur_spec, now)
                conn.execute(
                    """UPDATE assignments
                       SET status = 'queued',
                           continuations = continuations + 1,
                           outcome = 'schema_retry',
                           outcome_detail = ?,
                           updated_at = ?
                       WHERE assignment_id = ?""",
                    (
                        f"Output contract failed (attempt {attempt}/{spec.max_schema_retries}): {validation.errors[0][:180]}",
                        now,
                        assignment_id,
                    ),
                )
                self.runtime._emit_event(
                    conn,
                    assignment_id,
                    "output_contract_retry",
                    f"attempt={attempt}/{spec.max_schema_retries}",
                )
                updated = _row_to_record(
                    conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
                )
            self.runtime._notify_change(updated)
            return {
                "ok": True,
                "status": updated.status,
                "valid": False,
                "retrying": True,
                "attempt": attempt,
                "max_retries": spec.max_schema_retries,
                "retry_message": retry_msg,
                "errors": list(validation.errors),
            }

        with self.runtime._lock, self.runtime._connect() as conn:
            cur_spec = self._load_spec_locked(conn, assignment_id) or spec
            cur_spec.last_validation_errors = list(validation.errors[:10])
            self._save_spec_locked(conn, assignment_id, cur_spec, now)
            self.runtime._emit_event(
                conn,
                assignment_id,
                "output_contract_failed",
                f"retries_exhausted={cur_spec.schema_retries}/{cur_spec.max_schema_retries}",
            )
        error_summary = f"output_contract_invalid: {'; '.join(validation.errors[:3])}"
        self.runtime.record_execution_end(
            assignment_id,
            verdict="failed",
            content=result_text,
            error=error_summary,
            evidence=evidence,
        )
        rec_after = self.runtime.get(assignment_id)
        return {
            "ok": False,
            "status": rec_after.status if rec_after else "failed",
            "valid": False,
            "retrying": False,
            "attempt": spec.schema_retries,
            "max_retries": spec.max_schema_retries,
            "errors": list(validation.errors),
        }

    def run_post_restart_auto_resume(
        self,
        *,
        dispatch: Callable[[AssignmentRecord, ResumeSpec, str], Any] | None = None,
        outward_reconciler: Callable[[AssignmentRecord], Mapping[str, Any] | None] | None = None,
        workspace: Path | str | None = None,
    ) -> dict[str, Any]:
        """Reconcile interrupted runs on boot and auto-resume eligible safe assignments once."""
        reconciled = self.runtime.reconcile_on_boot(outward_reconciler=outward_reconciler, workspace=workspace)
        resumed: list[str] = []
        deferred_manual: list[str] = []
        dispatch_errors: list[dict[str, str]] = []
        now = time.time()

        for assignment_id in reconciled.get("rerun", []):
            rec = self.runtime.get(assignment_id)
            if rec is None:
                continue
            spec = self.get_resume_spec(assignment_id) or ResumeSpec()
            if not spec.auto_resume_enabled or rec.restarts > spec.max_auto_resumes:
                with self.runtime._lock, self.runtime._connect() as conn:
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'paused',
                               outcome = 'auto_resume_deferred',
                               outcome_detail = 'Interrupted on restart; awaiting manual continue.',
                               updated_at = ?
                           WHERE assignment_id = ?""",
                        (now, assignment_id),
                    )
                    self.runtime._emit_event(
                        conn,
                        assignment_id,
                        "auto_resume_deferred",
                        f"enabled={spec.auto_resume_enabled} restarts={rec.restarts}/{spec.max_auto_resumes}",
                    )
                deferred_manual.append(assignment_id)
                continue

            brief = self.build_effective_brief(assignment_id)
            if dispatch is not None:
                try:
                    dispatch(rec, spec, brief)
                except Exception as exc:
                    logger.exception("Failed to auto-resume subagent %s", assignment_id)
                    dispatch_errors.append({"assignment_id": assignment_id, "error": str(exc)[:240]})
                    continue
            with self.runtime._lock, self.runtime._connect() as conn:
                self.runtime._emit_event(
                    conn,
                    assignment_id,
                    "auto_resumed",
                    f"restarts={rec.restarts} keeps_worktree={spec.keeps_worktree}",
                )
            resumed.append(assignment_id)

        return {
            "reconciled": reconciled,
            "resumed": resumed,
            "deferred_manual": deferred_manual,
            "skipped_outward": list(reconciled.get("interrupted", [])),
            "dispatch_errors": dispatch_errors,
        }
