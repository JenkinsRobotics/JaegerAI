"""Antigravity-style reviewable plan artifacts with safe redaction and bounded size.

Each plan carries three typed reviewable artifacts:
- implementation_plan: intent, scope, and risks before editing
- task_list: structured checklist of steps and incremental progress
- walkthrough: post-verification evidence (test outputs, diffs, receipts)

All text and labels exposed to Live Work pass through redaction and length caps
so secrets and raw home paths never leak onto shared status views.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .task_board_models import BoardError

ARTIFACT_TYPES = ("implementation_plan", "task_list", "walkthrough")
ARTIFACT_TYPE_SET = frozenset(ARTIFACT_TYPES)

MAX_TITLE_LEN = 120
MAX_SUMMARY_LEN = 240
MAX_EXCERPT_LEN = 600
MAX_EVIDENCE_ITEMS = 20
MAX_EVIDENCE_LABELS = 6
MAX_CHECKLIST_ITEMS = 50

_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|xai|ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp)-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-]{12,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd)\s*[:=]\s*['\"]?[^\s'\",;]{6,}['\"]?"),
)
_HOME_PATH_RE = re.compile(r"(?:/Users/[^/\s'\"]+|/home/[^/\s'\"]+|[A-Za-z]:\\Users\\[^\\\s'\"]+)")


def sanitize_artifact_text(value: Any, *, max_len: int = MAX_SUMMARY_LEN) -> str:
    """Redact secrets and raw user home paths, normalize whitespace, and bound length."""
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    text = _HOME_PATH_RE.sub("~", text)
    if len(text) > max_len:
        return text[: max(1, max_len - 1)].rstrip() + "…"
    return text


def sanitize_evidence_item(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a walkthrough evidence entry (test output, diff, or receipt) safely."""
    kind = sanitize_artifact_text(raw.get("kind") or "receipt", max_len=32).lower() or "receipt"
    if kind not in ("test_output", "diff", "receipt", "deliverable"):
        kind = "receipt"
    outcome = sanitize_artifact_text(raw.get("outcome") or "info", max_len=24).lower() or "info"
    if outcome not in ("pass", "fail", "info"):
        outcome = "info"
    recorded_raw = raw.get("recorded_at")
    try:
        recorded_at = float(recorded_raw) if recorded_raw is not None else time.time()
    except (TypeError, ValueError):
        recorded_at = time.time()
    return {
        "kind": kind,
        "label": sanitize_artifact_text(raw.get("label") or raw.get("subject") or kind, max_len=MAX_TITLE_LEN),
        "outcome": outcome,
        "summary": sanitize_artifact_text(raw.get("summary") or raw.get("output") or "", max_len=MAX_EXCERPT_LEN),
        "recorded_at": recorded_at,
    }


@dataclass(frozen=True)
class PlanArtifactView:
    """Safe, bounded reviewable artifact summary for Live Work snapshots."""

    artifact_type: str
    title: str
    summary: str
    revision: int = 0
    evidence_count: int = 0
    evidence_labels: tuple[str, ...] = ()
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_type": self.artifact_type,
            "title": self.title,
            "summary": self.summary,
            "revision": self.revision,
            "evidence_count": self.evidence_count,
            "evidence_labels": list(self.evidence_labels),
            "updated_at": self.updated_at,
        }


def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
    try:
        content = json.loads(row["content_json"] or "{}")
    except (json.JSONDecodeError, TypeError):
        content = {}
    try:
        evidence = json.loads(row["evidence_json"] or "[]")
    except (json.JSONDecodeError, TypeError):
        evidence = []
    return {
        "plan_id": str(row["plan_id"]),
        "artifact_type": str(row["artifact_type"]),
        "title": str(row["title"]),
        "summary": str(row["summary"]),
        "content": content if isinstance(content, dict) else {},
        "evidence": evidence if isinstance(evidence, list) else [],
        "revision": int(row["revision"] or 0),
        "updated_by": str(row["updated_by"]),
        "updated_at": float(row["updated_at"]),
    }


def _sanitize_content(content: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(content, Mapping):
        return {}
    out: dict[str, Any] = {}
    for idx, (k, v) in enumerate(content.items()):
        if idx >= MAX_CHECKLIST_ITEMS:
            break
        key = sanitize_artifact_text(k, max_len=64)
        if not key:
            continue
        if isinstance(v, (list, tuple)):
            out[key] = [
                sanitize_artifact_text(item, max_len=MAX_SUMMARY_LEN)
                if not isinstance(item, Mapping)
                else {
                    sanitize_artifact_text(sk, max_len=48): sanitize_artifact_text(sv, max_len=MAX_SUMMARY_LEN)
                    for sk, sv in list(item.items())[:12]
                }
                for item in list(v)[:MAX_CHECKLIST_ITEMS]
            ]
        elif isinstance(v, Mapping):
            out[key] = {
                sanitize_artifact_text(sk, max_len=48): sanitize_artifact_text(sv, max_len=MAX_SUMMARY_LEN)
                for sk, sv in list(v.items())[:20]
            }
        elif isinstance(v, (bool, int, float)):
            out[key] = v
        else:
            out[key] = sanitize_artifact_text(v, max_len=MAX_EXCERPT_LEN)
    return out


def upsert_plan_artifact(
    board: Any,
    plan_id: str,
    artifact_type: str,
    *,
    title: str = "",
    summary: str = "",
    content: Mapping[str, Any] | None = None,
    evidence: Sequence[Mapping[str, Any]] | None = None,
    updated_by: str = "agent",
    now: float | None = None,
) -> dict[str, Any]:
    """Create or revise one of a plan's three typed reviewable artifacts."""
    clean_plan = str(plan_id or "").strip()
    if not clean_plan:
        raise BoardError("board_bad_input", "plan_id is required.", status=400)
    clean_type = str(artifact_type or "").strip().lower()
    if clean_type not in ARTIFACT_TYPE_SET:
        raise BoardError(
            "board_bad_input",
            f"artifact_type must be one of {ARTIFACT_TYPES}, got {clean_type!r}.",
            status=400,
        )
    ts = time.time() if now is None else float(now)
    safe_title = sanitize_artifact_text(title or clean_type.replace("_", " ").title(), max_len=MAX_TITLE_LEN)
    safe_summary = sanitize_artifact_text(summary, max_len=MAX_SUMMARY_LEN)
    safe_content = _sanitize_content(content)
    safe_evidence = [
        sanitize_evidence_item(e)
        for e in (evidence or ())[:MAX_EVIDENCE_ITEMS]
        if isinstance(e, Mapping)
    ]
    safe_actor = sanitize_artifact_text(updated_by or "agent", max_len=64) or "agent"

    with board._lock, board._connect() as conn:
        existing = conn.execute(
            "SELECT revision FROM plan_artifacts WHERE plan_id = ? AND artifact_type = ?",
            (clean_plan, clean_type),
        ).fetchone()
        revision = int(existing["revision"]) + 1 if existing is not None else 1
        conn.execute(
            """
            INSERT INTO plan_artifacts(
                plan_id, artifact_type, title, summary, content_json, evidence_json,
                revision, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plan_id, artifact_type) DO UPDATE SET
                title = excluded.title,
                summary = excluded.summary,
                content_json = excluded.content_json,
                evidence_json = excluded.evidence_json,
                revision = excluded.revision,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (
                clean_plan,
                clean_type,
                safe_title,
                safe_summary,
                json.dumps(safe_content),
                json.dumps(safe_evidence),
                revision,
                safe_actor,
                ts,
            ),
        )
        row = conn.execute(
            "SELECT * FROM plan_artifacts WHERE plan_id = ? AND artifact_type = ?",
            (clean_plan, clean_type),
        ).fetchone()
    board._emit_change()
    return _row_to_artifact(row)


def record_walkthrough_evidence(
    board: Any,
    plan_id: str,
    *,
    test_outputs: Sequence[Mapping[str, Any]] = (),
    diffs: Sequence[Mapping[str, Any]] = (),
    receipts: Sequence[Mapping[str, Any]] = (),
    summary: str = "",
    updated_by: str = "agent",
    now: float | None = None,
) -> dict[str, Any]:
    """Append sanitized verification evidence to a plan's walkthrough artifact."""
    existing_map = get_plan_artifacts(board, plan_id, synthesize=False)
    current = existing_map.get("walkthrough") or {}
    prior_evidence = list(current.get("evidence") or [])
    new_items: list[dict[str, Any]] = []
    for raw in test_outputs:
        if isinstance(raw, Mapping):
            new_items.append(sanitize_evidence_item({**raw, "kind": "test_output"}))
    for raw in diffs:
        if isinstance(raw, Mapping):
            new_items.append(sanitize_evidence_item({**raw, "kind": "diff"}))
    for raw in receipts:
        if isinstance(raw, Mapping):
            new_items.append(sanitize_evidence_item({**raw, "kind": "receipt"}))
    combined = (prior_evidence + new_items)[-MAX_EVIDENCE_ITEMS:]
    final_summary = summary or current.get("summary") or f"{len(combined)} verification evidence item(s)"
    return upsert_plan_artifact(
        board,
        plan_id,
        "walkthrough",
        title=current.get("title") or "Walkthrough",
        summary=final_summary,
        content=current.get("content") or {"evidence_kinds": sorted({e["kind"] for e in combined})},
        evidence=combined,
        updated_by=updated_by,
        now=now,
    )


def _synthesize_task_list(plan_id: str, steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    items = []
    done = 0
    for step in list(steps)[:MAX_CHECKLIST_ITEMS]:
        state = str(step.get("state") or "")
        if state == "done":
            done += 1
        items.append({
            "step_id": str(step.get("step_id") or step.get("item_id") or ""),
            "title": sanitize_artifact_text(step.get("title"), max_len=MAX_TITLE_LEN),
            "state": state,
            "owner": sanitize_artifact_text(step.get("owner") or step.get("for_bot"), max_len=48),
        })
    return {
        "plan_id": plan_id,
        "artifact_type": "task_list",
        "title": "Task List",
        "summary": f"{done}/{len(items)} steps done",
        "content": {"tasks": items},
        "evidence": [],
        "revision": 0,
        "updated_by": "system",
        "updated_at": max((float(s.get("updated_at") or 0.0) for s in steps), default=0.0),
    }


def _synthesize_walkthrough(plan_id: str, steps: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    evidence: list[dict[str, Any]] = []
    for step in steps:
        ver = step.get("verification")
        if isinstance(ver, str) and ver in ("verified", "failed"):
            evidence.append(sanitize_evidence_item({
                "kind": "receipt",
                "label": step.get("title") or step.get("step_id") or "step",
                "outcome": "pass" if ver == "verified" else "fail",
                "summary": step.get("result") or ver,
                "recorded_at": step.get("updated_at") or 0.0,
            }))
        elif isinstance(ver, Mapping) and ver:
            status = str(ver.get("status") or "").lower()
            if status in ("verified", "failed", "fail"):
                evidence.append(sanitize_evidence_item({
                    "kind": "receipt",
                    "label": step.get("title") or step.get("item_id") or "step",
                    "outcome": "pass" if status == "verified" else "fail",
                    "summary": ver.get("summary") or step.get("result") or status,
                    "recorded_at": step.get("updated_at") or 0.0,
                }))
    bounded = evidence[:MAX_EVIDENCE_ITEMS]
    return {
        "plan_id": plan_id,
        "artifact_type": "walkthrough",
        "title": "Walkthrough",
        "summary": f"{len(bounded)} verified check(s)" if bounded else "No verification evidence yet",
        "content": {},
        "evidence": bounded,
        "revision": 0,
        "updated_by": "system",
        "updated_at": max((float(e.get("recorded_at") or 0.0) for e in bounded), default=0.0),
    }


def get_plan_artifacts(
    board: Any,
    plan_id: str,
    *,
    steps: Sequence[Mapping[str, Any]] | None = None,
    synthesize: bool = True,
) -> dict[str, dict[str, Any]]:
    """Return stored artifacts for plan_id, optionally synthesizing task_list/walkthrough defaults."""
    clean_plan = str(plan_id or "").strip()
    if not clean_plan:
        return {}
    with board._lock, board._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM plan_artifacts WHERE plan_id = ?",
            (clean_plan,),
        ).fetchall()
    stored = {str(r["artifact_type"]): _row_to_artifact(r) for r in rows}
    if not synthesize:
        return stored
    step_list = list(steps or ())
    if "implementation_plan" not in stored:
        stored["implementation_plan"] = {
            "plan_id": clean_plan,
            "artifact_type": "implementation_plan",
            "title": "Implementation Plan",
            "summary": "Pending implementation plan",
            "content": {},
            "evidence": [],
            "revision": 0,
            "updated_by": "system",
            "updated_at": 0.0,
        }
    if "task_list" not in stored:
        stored["task_list"] = _synthesize_task_list(clean_plan, step_list)
    if "walkthrough" not in stored:
        stored["walkthrough"] = _synthesize_walkthrough(clean_plan, step_list)
    return {k: stored[k] for k in ARTIFACT_TYPES if k in stored}


def artifact_views_for_live_work(
    raw_artifacts: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None,
    *,
    plan_id: str,
    steps: Sequence[Mapping[str, Any]] = (),
) -> tuple[PlanArtifactView, ...]:
    """Convert raw stored or inline plan artifacts into safe PlanArtifactView tuples."""
    by_type: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_artifacts, Mapping):
        for k, v in raw_artifacts.items():
            if isinstance(v, Mapping) and str(k) in ARTIFACT_TYPE_SET:
                by_type[str(k)] = v
    elif isinstance(raw_artifacts, (list, tuple)):
        for item in raw_artifacts:
            if isinstance(item, Mapping):
                atype = str(item.get("artifact_type") or "").strip().lower()
                if atype in ARTIFACT_TYPE_SET:
                    by_type[atype] = item

    if "task_list" not in by_type and steps:
        by_type["task_list"] = _synthesize_task_list(plan_id, steps)
    if "walkthrough" not in by_type and steps:
        by_type["walkthrough"] = _synthesize_walkthrough(plan_id, steps)

    views: list[PlanArtifactView] = []
    for atype in ARTIFACT_TYPES:
        entry = by_type.get(atype)
        if entry is None:
            continue
        ev_raw = entry.get("evidence")
        ev_list = [sanitize_evidence_item(e) for e in ev_raw if isinstance(e, Mapping)] if isinstance(ev_raw, (list, tuple)) else []
        labels = tuple(e["label"] for e in ev_list[:MAX_EVIDENCE_LABELS] if e.get("label"))
        try:
            updated_at = float(entry.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            updated_at = 0.0
        views.append(
            PlanArtifactView(
                artifact_type=atype,
                title=sanitize_artifact_text(entry.get("title") or atype.replace("_", " ").title(), max_len=MAX_TITLE_LEN),
                summary=sanitize_artifact_text(entry.get("summary") or "", max_len=MAX_SUMMARY_LEN),
                revision=int(entry.get("revision") or 0),
                evidence_count=len(ev_list),
                evidence_labels=labels,
                updated_at=updated_at,
            )
        )
    return tuple(views)


__all__ = [
    "ARTIFACT_TYPES",
    "ARTIFACT_TYPE_SET",
    "PlanArtifactView",
    "artifact_views_for_live_work",
    "get_plan_artifacts",
    "record_walkthrough_evidence",
    "sanitize_artifact_text",
    "sanitize_evidence_item",
    "upsert_plan_artifact",
]
