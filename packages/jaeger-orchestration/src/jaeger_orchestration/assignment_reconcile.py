"""Boot reconciliation, parent wake fan-in, inbox draining, and query mixin for AssignmentRuntime."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .assignment_models import (
    _ACTIVE_STATES,
    _READY_OWNER_FIRST_ORDER,
    _UPDATED_DESC_ORDER,
    ASSIGNMENT_TERMINAL_STATES,
    AssignmentRecord,
    _row_to_record,
    build_deliverable_reconciler,
)

logger = logging.getLogger(__name__)


class AssignmentReconcileMixin:
    """Mixin providing boot reconciliation, parent wake dispatch, inbox, and queries."""

    @staticmethod
    def _summarize_outward_actions(actions: Sequence[str]) -> tuple[list[str], list[str]]:
        """Pair attempt:<tool> with done:<tool>:<ok|err> to separate finished vs in-flight actions."""
        in_flight: list[str] = []
        finished: list[str] = []
        for label in actions:
            text = str(label or "").strip()
            if text.startswith("attempt:"):
                in_flight.append(text.split(":", 1)[1])
            elif text.startswith("done:"):
                parts = text.split(":", 2)
                tool = parts[1] if len(parts) > 1 else ""
                status = parts[2] if len(parts) > 2 else "ok"
                if tool in in_flight:
                    in_flight.remove(tool)
                finished.append(f"{tool}:{status}")
            elif text:
                in_flight.append(text)
        return finished, in_flight

    def reconcile_on_boot(
        self,
        *,
        outward_reconciler: Callable[[AssignmentRecord], Mapping[str, Any] | None] | None = None,
        workspace: Path | str | None = None,
    ) -> dict[str, Any]:
        """OpenMausBot §5 restart policy: rerun clean cut turns once; inspect outward-acted turns without replaying."""
        now = time.time()
        rerun: list[str] = []
        interrupted: list[str] = []
        waiting: list[str] = []
        reconciled: list[str] = []
        wakes_to_fire: list[tuple[AssignmentRecord, list[dict[str, Any]]]] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM assignments WHERE status IN ('running', 'pausing')").fetchall()
            for row in rows:
                rec = _row_to_record(row)
                open_children = conn.execute(
                    """SELECT COUNT(*) AS c FROM assignments
                       WHERE parent_id = ? AND reply != 'none'
                         AND status NOT IN ('completed', 'failed', 'cancelled')""",
                    (rec.assignment_id,),
                ).fetchone()
                if rec.status == "pausing" and not rec.outward_actions:
                    conn.execute(
                        "UPDATE assignments SET status = 'paused', outcome = 'paused', updated_at = ? WHERE assignment_id = ?",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "paused", "Restored pause after restart.")
                elif open_children and int(open_children["c"]) > 0 and not rec.outward_actions:
                    conn.execute(
                        "UPDATE assignments SET status = 'waiting', updated_at = ? WHERE assignment_id = ?",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "waiting on children")
                    waiting.append(rec.assignment_id)
                elif rec.outward_actions:
                    if outward_reconciler is None:
                        outward_reconciler = build_deliverable_reconciler(self._dir, workspace)
                    self._reconcile_outward_assignment(
                        conn,
                        rec,
                        now=now,
                        outward_reconciler=outward_reconciler,
                        reconciled=reconciled,
                        interrupted=interrupted,
                        wakes_to_fire=wakes_to_fire,
                    )
                elif rec.restarts < 1:
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'queued', restarts = restarts + 1, outcome = 'restart_rerun',
                               outcome_detail = 'Rerunning once after restart; verify any partial work first.',
                               updated_at = ?
                           WHERE assignment_id = ?""",
                        (now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "rerun=1")
                    rerun.append(rec.assignment_id)
                else:
                    detail = "Interrupted by restart a second time; stopped."
                    conn.execute(
                        """UPDATE assignments
                           SET status = 'failed', outcome = 'interrupted', outcome_detail = ?,
                               finished_at = ?, updated_at = ?
                           WHERE assignment_id = ?""",
                        (detail, now, now, rec.assignment_id),
                    )
                    self._emit_event(conn, rec.assignment_id, "restart_reconciled", "failed: cut twice")
                    interrupted.append(rec.assignment_id)
                    self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)
        self._dispatch_wakes(wakes_to_fire)
        return {"rerun": rerun, "interrupted": interrupted, "waiting": waiting, "reconciled": reconciled}

    def _reconcile_outward_assignment(
        self,
        conn: sqlite3.Connection,
        rec: AssignmentRecord,
        *,
        now: float,
        outward_reconciler: Callable[[AssignmentRecord], Mapping[str, Any] | None] | None,
        reconciled: list[str],
        interrupted: list[str],
        wakes_to_fire: list[tuple[AssignmentRecord, list[dict[str, Any]]]],
    ) -> None:
        finished_actions, in_flight_actions = self._summarize_outward_actions(rec.outward_actions)
        probe = None
        if callable(outward_reconciler):
            try:
                probe = outward_reconciler(rec)
            except Exception:
                logger.warning(
                    "outward_reconciler failed for %s during boot reconciliation",
                    rec.assignment_id,
                    exc_info=True,
                )
                probe = None
        if isinstance(probe, Mapping) and str(probe.get("status") or "") == "completed":
            res_text = str(probe.get("result") or "Verified on disk after restart without replay.")
            ev_json = json.dumps(probe.get("evidence") or rec.evidence, ensure_ascii=False)
            conn.execute(
                """UPDATE assignments
                   SET status = 'completed', outcome = 'reconciled_verified',
                       outcome_detail = ?, result = ?, evidence_json = ?,
                       finished_at = ?, updated_at = ?
                   WHERE assignment_id = ?""",
                ("Verified after restart without replaying outward actions.", res_text, ev_json, now, now, rec.assignment_id),
            )
            self._emit_event(conn, rec.assignment_id, "restart_reconciled", "completed: verified without replay")
            reconciled.append(rec.assignment_id)
            self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)
            return
        parts = []
        if finished_actions:
            parts.append(f"completed before cut: {', '.join(finished_actions[:5])}")
        if in_flight_actions:
            parts.append(f"in-flight at cut: {', '.join(in_flight_actions[:5])}")
        probe_note = str(probe.get("detail") or "").strip() if isinstance(probe, Mapping) else ""
        if probe_note:
            parts.append(probe_note)
        summary = "; ".join(parts) if parts else ", ".join(rec.outward_actions[:5])
        detail = (
            f"Interrupted after outward action(s) ({summary}); "
            "side effects were not replayed."
        )
        conn.execute(
            """UPDATE assignments
               SET status = 'failed', outcome = 'interrupted', outcome_detail = ?,
                   finished_at = ?, updated_at = ?
               WHERE assignment_id = ?""",
            (detail, now, now, rec.assignment_id),
        )
        self._emit_event(conn, rec.assignment_id, "restart_reconciled", f"failed: {summary[:120]}")
        interrupted.append(rec.assignment_id)
        self._collect_parent_wake(conn, rec.assignment_id, wakes_to_fire)

    def _collect_parent_wake(
        self,
        conn: sqlite3.Connection,
        assignment_id: str,
        wakes: list[tuple[AssignmentRecord, list[dict[str, Any]]]],
    ) -> None:
        wake = self._settle_and_notify_parent(conn, _row_to_record(
            conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone(),
        ))
        if wake is not None:
            wakes.append(wake)

    def _dispatch_wakes(self, wakes: list[tuple[AssignmentRecord, list[dict[str, Any]]]]) -> None:
        if self._on_wake is None:
            return
        for parent_rec, inbox_items in wakes:
            try:
                self._on_wake(parent_rec, inbox_items)
            except Exception:  # noqa: BLE001
                logger.warning("reconcile_on_boot parent wake failed for %s", parent_rec.assignment_id, exc_info=True)

    def _enqueue_inbox(
        self,
        conn: sqlite3.Connection,
        *,
        recipient: str,
        assignment_id: str,
        kind: str,
        payload: Mapping[str, Any],
    ) -> None:
        conn.execute(
            """INSERT INTO assignment_inbox(recipient, assignment_id, kind, payload_json, delivered, created_at)
               VALUES (?, ?, ?, ?, 0, ?)""",
            (recipient, assignment_id, kind, json.dumps(dict(payload), default=str), time.time()),
        )

    def _settle_and_notify_parent(
        self,
        conn: sqlite3.Connection,
        child: AssignmentRecord,
    ) -> tuple[AssignmentRecord, list[dict[str, Any]]] | None:
        if child.reply == "none":
            return None
        target = child.parent_id or child.requester
        if not target:
            return None
        self._enqueue_inbox(
            conn,
            recipient=target,
            assignment_id=child.assignment_id,
            kind=("chief_resume" if not child.parent_id and child.requester == "chief"
                  and child.origin == "person" and child.reply == "resume" else "child_settled"),
            payload={
                "assignment_id": child.assignment_id,
                "assignee": child.assignee,
                "title": child.title,
                "status": child.status,
                "outcome": child.outcome,
                "outcome_detail": child.outcome_detail,
                "result": child.result[:2000],
                "evidence": child.evidence,
            },
        )
        if not child.parent_id or child.reply != "resume":
            return None
        return self._maybe_prepare_parent_wake(conn, child.parent_id, interrupt_for_question=False)

    def _maybe_prepare_parent_wake(
        self,
        conn: sqlite3.Connection,
        parent_id: str,
        *,
        interrupt_for_question: bool,
    ) -> tuple[AssignmentRecord, list[dict[str, Any]]] | None:
        prow = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (parent_id,)).fetchone()
        if prow is None or str(prow["status"]) != "waiting":
            return None
        if not interrupt_for_question:
            remaining = conn.execute(
                """SELECT COUNT(*) AS c FROM assignments
                   WHERE parent_id = ? AND reply != 'none'
                     AND status NOT IN ('completed', 'failed', 'cancelled')""",
                (parent_id,),
            ).fetchone()
            if remaining and int(remaining["c"]) > 0:
                return None
        now = time.time()
        conn.execute(
            "UPDATE assignments SET status = 'resume', updated_at = ? WHERE assignment_id = ?",
            (now, parent_id),
        )
        self._emit_event(
            conn,
            parent_id,
            "resume",
            "child asked question" if interrupt_for_question else "all children settled",
        )
        inbox_rows = conn.execute(
            "SELECT * FROM assignment_inbox WHERE recipient = ? AND delivered = 0 ORDER BY id ASC",
            (parent_id,),
        ).fetchall()
        inbox_ids = [int(r["id"]) for r in inbox_rows]
        if inbox_ids:
            conn.execute(
                f"UPDATE assignment_inbox SET delivered = 1 WHERE id IN ({','.join('?' for _ in inbox_ids)})",
                inbox_ids,
            )
        items = [
            {
                "id": int(r["id"]),
                "assignment_id": str(r["assignment_id"]),
                "kind": str(r["kind"]),
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": float(r["created_at"]),
            }
            for r in inbox_rows
        ]
        parent_rec = _row_to_record(
            conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (parent_id,)).fetchone()
        )
        return (parent_rec, items)

    def pending_chief_wakes(self, assignment_id: str = "") -> list[dict[str, Any]]:
        """Only new resume events; never replay pre-upgrade inbox history."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT id, assignment_id, payload_json FROM assignment_inbox
                   WHERE recipient='chief' AND kind='chief_resume' AND delivered=0
                   AND (?='' OR assignment_id=?) ORDER BY id LIMIT 16""",
                (assignment_id, assignment_id),
            ).fetchall()
        return [{"id": row["id"], "assignment_id": row["assignment_id"],
                 "payload": json.loads(row["payload_json"])} for row in rows]

    def acknowledge_chief_wake(self, event_id: int) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute(
                """UPDATE assignment_inbox SET delivered=1 WHERE id=? AND recipient='chief'
                   AND kind='chief_resume' AND delivered=0""", (event_id,),
            ).rowcount == 1

    def drain_inbox(self, recipient: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM assignment_inbox WHERE recipient = ? AND delivered = 0 AND kind != 'chief_resume' ORDER BY id ASC LIMIT ?",
                (recipient, max(1, min(int(limit), 100))),
            ).fetchall()
            ids = [int(r["id"]) for r in rows]
            if ids:
                conn.execute(
                    f"UPDATE assignment_inbox SET delivered = 1 WHERE id IN ({','.join('?' for _ in ids)})",
                    ids,
                )
        return [
            {
                "id": int(r["id"]),
                "assignment_id": str(r["assignment_id"]),
                "kind": str(r["kind"]),
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def get(self, assignment_id: str) -> AssignmentRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
        return _row_to_record(row) if row is not None else None

    def list_assignments(
        self,
        *,
        status: str | Sequence[str] | None = None,
        assignee: str | None = None,
        parent_id: str | None = None,
        board_item_id: str | None = None,
        limit: int = 40,
        requester: str | None = None,
        ready_only: bool = False,
    ) -> list[AssignmentRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            if isinstance(status, str):
                clauses.append("status = ?")
                params.append(status)
            else:
                st_list = [str(s) for s in status if str(s)]
                if st_list:
                    clauses.append(f"status IN ({','.join('?' for _ in st_list)})")
                    params.extend(st_list)
        if assignee:
            clauses.append("assignee = ?")
            params.append(assignee)
        if parent_id is not None:
            clauses.append("parent_id = ?")
            params.append(parent_id)
        if board_item_id is not None:
            clauses.append("board_item_id = ?")
            params.append(board_item_id)
        if requester is not None:
            clauses.append("requester = ?")
            params.append(requester)
        if ready_only:
            clauses.append("""(queue_after='' OR EXISTS (SELECT 1 FROM assignments predecessor
                WHERE predecessor.assignment_id=assignments.queue_after
                AND predecessor.status IN ('completed','failed','cancelled')))""")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 200)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM assignments {where} ORDER BY {_READY_OWNER_FIRST_ORDER if ready_only else _UPDATED_DESC_ORDER} LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_record(r) for r in rows]

    def list_events(self, assignment_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM assignment_events WHERE assignment_id = ? ORDER BY event_id ASC LIMIT ?",
                (assignment_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [
            {
                "event_id": int(r["event_id"]),
                "assignment_id": str(r["assignment_id"]),
                "event": str(r["event"]),
                "detail": str(r["detail"]),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def verify_invariants(self) -> list[str]:
        """Verify OpenMausBot runtime invariants (I1/I7); returns list of violation strings (empty = valid)."""
        violations: list[str] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM assignments").fetchall()
            for r in rows:
                aid = str(r["assignment_id"])
                ev_count = int(
                    conn.execute("SELECT COUNT(*) AS c FROM assignment_events WHERE assignment_id = ?", (aid,)).fetchone()["c"]
                )
                if ev_count == 0:
                    violations.append(f"I7: assignment {aid} has zero events")
                if str(r["status"]) in ASSIGNMENT_TERMINAL_STATES and r["finished_at"] is None:
                    violations.append(f"I4: terminal assignment {aid} missing finished_at")
                if str(r["status"]) == "needs_input" and not str(r["question"] or "").strip():
                    violations.append(f"I1: needs_input assignment {aid} missing question")
        return violations
