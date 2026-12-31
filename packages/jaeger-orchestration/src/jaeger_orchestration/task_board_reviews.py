"""Review workflow, item reassignment, and filtered listing mixin for TaskBoard."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from typing import Any, Mapping, Sequence

from .task_board_models import (
    BOARD_REVIEW_STATUSES,
    BOARD_STATE_TO_LEDGER_STATUS,
    BOARD_TERMINAL_STATES,
    BoardError,
    TaskBoardItem,
    _row_to_item,
    ledger_status_to_states,
)

logger = logging.getLogger(__name__)


class TaskBoardReviewsMixin:
    """Mixin providing review requests/decisions, reassignment, and item queries."""

    @staticmethod
    def _normalize_review_checklist(raw_checklist: Any) -> list[dict[str, Any]]:
        if raw_checklist is None:
            return []
        if not isinstance(raw_checklist, (list, tuple)):
            raise BoardError("board_bad_input", "checklist must be a list of strings or objects.", status=400)
        out: list[dict[str, Any]] = []
        for entry in raw_checklist[:30]:
            if isinstance(entry, str):
                label = entry.strip()[:200]
                if label:
                    out.append({"label": label, "passed": False})
            elif isinstance(entry, Mapping):
                label = str(entry.get("label") or entry.get("item") or "").strip()[:200]
                if not label:
                    raise BoardError("board_bad_input", "Each checklist object requires a non-empty label.", status=400)
                out.append({"label": label, "passed": bool(entry.get("passed", False))})
            else:
                raise BoardError("board_bad_input", "Each checklist entry must be a string or object.", status=400)
        return out

    @staticmethod
    def _review_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d: dict[str, Any] = {
            "review_id": str(row["review_id"]),
            "item_id": str(row["item_id"]),
            "status": str(row["status"]),
            "requested_by": str(row["requested_by"]),
            "reviewer": str(row["reviewer"]),
            "summary": str(row["summary"]),
            "checklist": json.loads(row["checklist_json"] or "[]"),
            "feedback": str(row["feedback"]),
            "decided_by": str(row["decided_by"]),
            "created_at": float(row["created_at"]),
            "decided_at": float(row["decided_at"]) if row["decided_at"] is not None else None,
        }
        keys = row.keys()
        if "item_title" in keys:
            d["item_title"] = str(row["item_title"])
        if "item_state" in keys:
            item_state = str(row["item_state"])
            d["item_state"] = item_state
            d["item_ledger_status"] = BOARD_STATE_TO_LEDGER_STATUS.get(item_state, "canceled")
        if "item_task_key" in keys:
            d["item_task_key"] = str(row["item_task_key"] or "")
        return d

    def request_review(
        self,
        item_id: str,
        *,
        requested_by: str = "owner",
        reviewer: str = "owner",
        summary: str = "",
        checklist: Any = None,
    ) -> dict[str, Any]:
        clean_req = str(requested_by or "owner").strip()[:80] or "owner"
        clean_rev = str(reviewer or "owner").strip()[:80] or "owner"
        clean_summary = str(summary or "").strip()[:2000]
        clean_checklist = self._normalize_review_checklist(checklist)
        now = time.time()
        review_id = f"rev_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            self._require_dependencies(conn, item)
            if item.state in BOARD_TERMINAL_STATES:
                raise BoardError(
                    "board_bad_move",
                    f"Cannot request review for item in terminal state '{item.state}'. Reopen it first.",
                    status=409,
                )
            conn.execute(
                """UPDATE board_reviews
                   SET status = 'superseded', decided_at = ?
                   WHERE item_id = ? AND status = 'pending'""",
                (now, item_id),
            )
            new_result = clean_summary if (clean_summary and not item.result) else item.result
            conn.execute(
                """UPDATE board_items
                   SET state = 'for_review',
                       holder = '',
                       holder_since = 0.0,
                       question = '',
                       later_at = NULL,
                       later_note = '',
                       result = ?,
                       updated_at = ?
                   WHERE item_id = ?""",
                (new_result, now, item_id),
            )
            author_ids = {a for a in (clean_req.lower(), str(item.holder or "").strip().lower()) if a and a != "owner"}
            if clean_rev.lower() != "owner" and clean_rev.lower() in author_ids:
                raise BoardError(
                    "self_verification_forbidden",
                    f"Peer verifier {clean_rev!r} must be different from author/holder.",
                    status=409,
                )
            conn.execute(
                """INSERT INTO board_reviews(
                       review_id, item_id, status, requested_by, reviewer,
                       summary, checklist_json, feedback, decided_by, created_at, decided_at
                   ) VALUES (?, ?, 'pending', ?, ?, ?, ?, '', '', ?, NULL)""",
                (
                    review_id,
                    item_id,
                    clean_req,
                    clean_rev,
                    clean_summary,
                    json.dumps(clean_checklist),
                    now,
                ),
            )
            if clean_summary:
                conn.execute(
                    """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                       VALUES (?, ?, ?, ?, 'review', ?)""",
                    (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_req, f"Review requested: {clean_summary}", now),
                )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="review_requested",
                actor=clean_req,
                summary=clean_summary or f"Review requested from {clean_rev}",
                payload={
                    "review_id": review_id,
                    "reviewer": clean_rev,
                    "from_state": item.state,
                    "to_state": "for_review",
                },
                now=now,
                notify_title=f"Review requested: {item.title}",
                notify_body=clean_summary or f"{clean_req} requested review from {clean_rev}.",
                notify_recipient=clean_rev,
            )
            updated = self._require_item_unlocked(conn, item_id)
            rev_row = conn.execute(
                """SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                   FROM board_reviews r
                   JOIN board_items i ON i.item_id = r.item_id
                   WHERE r.review_id = ?""",
                (review_id,),
            ).fetchone()
            assert rev_row is not None
            review_dict = self._review_row_to_dict(rev_row)
        self._emit_change()
        return {"review": review_dict, "item": updated.to_dict(now=now)}

    def decide_review(
        self,
        item_id: str,
        *,
        decision: str,
        decided_by: str = "owner",
        feedback: str = "",
        review_id: str = "",
        target_state: str = "",
    ) -> dict[str, Any]:
        norm_dec = str(decision or "").strip().lower()
        if norm_dec in ("approve", "approved"):
            final_status = "approved"
        elif norm_dec in ("request_changes", "changes_requested", "reject", "rejected"):
            final_status = "changes_requested"
        else:
            raise BoardError(
                "board_bad_input",
                f"Unsupported review decision '{decision}'. Expected 'approve' or 'request_changes'.",
                status=400,
            )
        clean_actor = str(decided_by or "owner").strip()[:80] or "owner"
        clean_feedback = str(feedback or "").strip()[:2000]
        if final_status == "changes_requested" and not clean_feedback:
            raise BoardError(
                "board_bad_input",
                "Feedback is required when requesting changes.",
                status=400,
            )
        clean_target = str(target_state or "").strip().lower()
        if final_status == "changes_requested":
            if clean_target and clean_target not in ("ready", "working"):
                raise BoardError(
                    "board_bad_input",
                    "target_state for request_changes must be 'ready' or 'working'.",
                    status=400,
                )
            next_state = clean_target or "ready"
        else:
            next_state = "done"

        now = time.time()
        unlocked: list[str] = []
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            if final_status == "approved":
                self._require_dependencies(conn, item)
            clean_rev_id = str(review_id or "").strip()
            # An item-only callback could belong to a superseded submission.
            if not clean_rev_id and conn.execute(
                "SELECT 1 FROM board_items WHERE item_id=? AND dependency_review != ''", (item_id,)
            ).fetchone():
                raise BoardError("board_review_required", "Specify the current review ID for this decision.")
            rev_row: sqlite3.Row | None = None
            if clean_rev_id:
                rev_row = conn.execute(
                    "SELECT * FROM board_reviews WHERE review_id = ? AND item_id = ?",
                    (clean_rev_id, item_id),
                ).fetchone()
                if rev_row is None:
                    raise BoardError("board_not_found", f"Unknown review '{clean_rev_id}' for item '{item_id}'.", status=404)
                if str(rev_row["status"]) != "pending":
                    raise BoardError(
                        "board_bad_move",
                        f"Review '{clean_rev_id}' is already '{rev_row['status']}'.",
                        status=409,
                    )
            else:
                rev_row = conn.execute(
                    """SELECT * FROM board_reviews
                       WHERE item_id = ? AND status = 'pending'
                       ORDER BY created_at DESC LIMIT 1""",
                    (item_id,),
                ).fetchone()

            if rev_row is not None and item.state != "for_review":
                raise BoardError("board_bad_move", "Item is no longer awaiting review.", status=409)
            if rev_row is None:
                if item.state != "for_review":
                    raise BoardError(
                        "board_bad_move",
                        f"Item '{item_id}' has no pending review and is in state '{item.state}'.",
                        status=409,
                    )
                resolved_id = f"rev_{uuid.uuid4().hex[:10]}"
                requested_by = item.created_by or "owner"
                conn.execute(
                    """INSERT INTO board_reviews(
                           review_id, item_id, status, requested_by, reviewer,
                           summary, checklist_json, feedback, decided_by, created_at, decided_at
                       ) VALUES (?, ?, ?, ?, ?, '', '[]', ?, ?, ?, ?)""",
                    (
                        resolved_id,
                        item_id,
                        final_status,
                        requested_by,
                        clean_actor,
                        clean_feedback,
                        clean_actor,
                        now,
                        now,
                    ),
                )
            else:
                resolved_id = str(rev_row["review_id"])
                requested_by = str(rev_row["requested_by"] or item.created_by or "owner")
                conn.execute(
                    """UPDATE board_reviews
                       SET status = ?, feedback = ?, decided_by = ?, decided_at = ?
                       WHERE review_id = ?""",
                    (final_status, clean_feedback, clean_actor, now, resolved_id),
                )

            if final_status == "approved":
                new_result = clean_feedback if (clean_feedback and not item.result) else item.result
                conn.execute(
                    """UPDATE board_items
                       SET state = 'done', dependency_review = '',
                           holder = '',
                           holder_since = 0.0,
                           question = '',
                           later_at = NULL,
                           later_note = '',
                           result = ?,
                           updated_at = ?
                       WHERE item_id = ?""",
                    (new_result, now, item_id),
                )
                unlocked = self._unlock_dependents(conn, now)
                if clean_feedback:
                    conn.execute(
                        """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                           VALUES (?, ?, ?, ?, 'review', ?)""",
                        (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_actor, f"Approved: {clean_feedback}", now),
                    )
                self._record_event_locked(
                    conn,
                    item_id=item_id,
                    event_type="review_approved",
                    actor=clean_actor,
                    summary=clean_feedback or f"Review approved by {clean_actor}",
                    payload={
                        "review_id": resolved_id,
                        "decision": "approved",
                        "to_state": "done",
                        "unlocked": unlocked,
                    },
                    now=now,
                    notify_title=f"Review approved: {item.title}",
                    notify_body=clean_feedback or f"Approved by {clean_actor}.",
                    notify_recipient=requested_by,
                )
            else:
                conn.execute(
                    """UPDATE board_items
                       SET state = ?,
                           holder = CASE WHEN ? = 'ready' THEN '' ELSE holder END,
                           holder_since = CASE WHEN ? = 'ready' THEN 0.0 ELSE holder_since END,
                           question = '',
                           later_at = NULL,
                           later_note = '',
                           updated_at = ?
                       WHERE item_id = ?""",
                    (next_state, next_state, next_state, now, item_id),
                )
                conn.execute(
                    """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                       VALUES (?, ?, ?, ?, 'review', ?)""",
                    (f"cmt_{uuid.uuid4().hex[:10]}", item_id, clean_actor, f"Changes requested: {clean_feedback}", now),
                )
                self._record_event_locked(
                    conn,
                    item_id=item_id,
                    event_type="review_changes_requested",
                    actor=clean_actor,
                    summary=clean_feedback,
                    payload={
                        "review_id": resolved_id,
                        "decision": "changes_requested",
                        "to_state": next_state,
                    },
                    now=now,
                    notify_title=f"Changes requested: {item.title}",
                    notify_body=clean_feedback,
                    notify_recipient=requested_by,
                )

            updated = self._require_item_unlocked(conn, item_id)
            out_row = conn.execute(
                """SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                   FROM board_reviews r
                   JOIN board_items i ON i.item_id = r.item_id
                   WHERE r.review_id = ?""",
                (resolved_id,),
            ).fetchone()
            assert out_row is not None
            review_dict = self._review_row_to_dict(out_row)
        self._emit_change()
        return {"review": review_dict, "item": updated.to_dict(now=now), "unlocked": unlocked}

    def list_reviews(
        self,
        *,
        item_id: str | None = None,
        status: str | None = None,
        reviewer: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if item_id:
            clauses.append("r.item_id = ?")
            params.append(str(item_id).strip())
        if status:
            norm_status = str(status).strip().lower()
            if norm_status not in BOARD_REVIEW_STATUSES:
                raise BoardError(
                    "board_bad_input",
                    f"Unsupported review status '{status}'. Expected one of: {', '.join(sorted(BOARD_REVIEW_STATUSES))}.",
                    status=400,
                )
            clauses.append("r.status = ?")
            params.append(norm_status)
        if reviewer:
            clauses.append("r.reviewer = ?")
            params.append(str(reviewer).strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(capped)
        with self._lock, self._connect() as conn:
            if item_id:
                self._require_item_unlocked(conn, str(item_id).strip())
            rows = conn.execute(
                f"""SELECT r.*, i.title AS item_title, i.state AS item_state, i.task_key AS item_task_key
                    FROM board_reviews r
                    JOIN board_items i ON i.item_id = r.item_id
                    {where}
                    ORDER BY r.created_at DESC
                    LIMIT ?""",
                tuple(params),
            ).fetchall()
        return [self._review_row_to_dict(r) for r in rows]

    def reassign_item(
        self,
        item_id: str,
        for_bot: str | None = None,
        *,
        priority: int | None = None,
        title: str | None = None,
        brief: str | None = None,
    ) -> TaskBoardItem:
        """Update mutable routing/metadata fields (`for_bot`, `priority`, `title`, `brief`) on an item."""
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"No such board item: {item_id}", status=404)
            new_bot = str(for_bot).strip()[:64] if for_bot is not None else str(row["for_bot"])
            new_prio = max(1, min(int(priority), 3)) if priority is not None else int(row["priority"] or 2)
            new_title = (" ".join(str(title).split()).strip()[:140] or str(row["title"])) if title is not None else str(row["title"])
            new_brief = str(brief).strip()[:3000] if brief is not None else str(row["brief"])
            conn.execute(
                "UPDATE board_items SET for_bot = ?, priority = ?, title = ?, brief = ?, updated_at = ? WHERE item_id = ?",
                (new_bot, new_prio, new_title, new_brief, now, item_id),
            )
            updated_row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
            item = _row_to_item(updated_row)
        self._emit_change()
        return item

    def list_items(
        self,
        *,
        state: str | Sequence[str] | None = None,
        ledger_status: str | Sequence[str] | None = None,
        goal_id: str | None = None,
        task_key: str | None = None,
        limit: int = 80,
    ) -> list[TaskBoardItem]:
        clauses: list[str] = []
        params: list[Any] = []
        effective_states: list[str] = []
        if state is not None:
            raw_states = [state] if isinstance(state, str) else list(state)
            effective_states.extend(str(s).strip() for s in raw_states if str(s).strip())
        if ledger_status is not None:
            raw_ls = [ledger_status] if isinstance(ledger_status, str) else list(ledger_status)
            ls_states: list[str] = []
            for ls in raw_ls:
                if str(ls or "").strip():
                    ls_states.extend(ledger_status_to_states(str(ls)))
            if effective_states:
                effective_states = [s for s in effective_states if s in ls_states]
                if not effective_states:
                    return []
            else:
                effective_states = ls_states
        if effective_states:
            deduped = list(dict.fromkeys(effective_states))
            clauses.append(f"state IN ({','.join('?' for _ in deduped)})")
            params.extend(deduped)
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(goal_id)
        if task_key:
            clauses.append("task_key = ?")
            params.append(str(task_key).strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 250)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM board_items {where} ORDER BY priority ASC, created_at ASC LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_item(r) for r in rows]




    def verify_and_approve_review(
        self,
        item_id: str,
        *,
        verifier_id: str,
        captured_output: str,
        command: str = "",
        exit_code: int = 0,
        review_id: str = "",
    ) -> dict[str, Any]:
        """Approve a review only after independent peer verification with captured command output."""
        from .delegation import PeerVerificationError, verify_peer_receipt

        item = self.get(item_id)
        if item is None:
            raise BoardError("board_not_found", f"Unknown task board item: {item_id}", status=404)
        author_id = str(item.holder or item.for_bot or item.created_by or "").strip()
        try:
            receipt = verify_peer_receipt(
                author_id=author_id,
                verifier_id=verifier_id,
                captured_output=captured_output,
                command=command,
                exit_code=exit_code,
                assignment_id=item.active_run_id or item.item_id,
            )
        except PeerVerificationError as exc:
            raise BoardError(exc.code, str(exc), status=409 if exc.code == "self_verification_forbidden" else 400) from exc
        res = self.decide_review(
            item_id,
            decision="approve",
            decided_by=verifier_id,
            feedback=receipt["captured_output"][:500],
            review_id=review_id,
        )
        res["receipt"] = receipt
        return res
