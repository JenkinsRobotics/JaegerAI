"""Durable storage links between active/completed runs and plan steps.

Replaces fragile agent-name matching with explicit (run_id -> plan_id, step_id)
storage rows in the TaskBoard SQLite database and an active_run_id column on
board_items. Existing databases migrate cleanly without losing historical rows.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Mapping

from .task_board_models import BoardError

LINK_ACTIVE_STATUSES = frozenset({"running", "waiting_approval", "queued"})
LINK_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
LINK_ALL_STATUSES = LINK_ACTIVE_STATUSES | LINK_TERMINAL_STATUSES


def _row_to_link(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "run_id": str(row["run_id"]),
        "plan_id": str(row["plan_id"]),
        "step_id": str(row["step_id"]),
        "agent": str(row["agent"]),
        "session_id": str(row["session_id"]),
        "kind": str(row["kind"]),
        "status": str(row["status"]),
        "linked_at": float(row["linked_at"]),
        "updated_at": float(row["updated_at"]),
    }


def link_run_to_step(
    board: Any,
    *,
    run_id: str,
    plan_id: str,
    step_id: str,
    agent: str = "",
    session_id: str = "",
    kind: str = "subagent",
    status: str = "running",
    now: float | None = None,
) -> dict[str, Any]:
    """Persist an explicit link between a run and a plan step."""
    clean_run = str(run_id or "").strip()
    clean_step = str(step_id or "").strip()
    clean_plan = str(plan_id or "").strip()
    if not clean_run:
        raise BoardError("board_bad_input", "run_id is required.", status=400)
    if not clean_step:
        raise BoardError("board_bad_input", "step_id is required.", status=400)
    clean_status = str(status or "running").strip().lower()
    if clean_status not in LINK_ALL_STATUSES:
        raise BoardError("board_bad_input", f"Invalid run link status: {clean_status!r}", status=400)
    clean_kind = str(kind or "subagent").strip().lower()
    if clean_kind not in ("turn", "subagent"):
        clean_kind = "subagent"
    ts = time.time() if now is None else float(now)

    with board._lock, board._connect() as conn:
        step_row = conn.execute(
            "SELECT item_id, goal_id FROM board_items WHERE item_id = ?",
            (clean_step,),
        ).fetchone()
        if step_row is not None and not clean_plan:
            clean_plan = str(step_row["goal_id"] or "")
        conn.execute(
            """
            INSERT INTO step_run_links(
                run_id, plan_id, step_id, agent, session_id, kind, status, linked_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                plan_id = excluded.plan_id,
                step_id = excluded.step_id,
                agent = excluded.agent,
                session_id = excluded.session_id,
                kind = excluded.kind,
                status = excluded.status,
                updated_at = excluded.updated_at
            """,
            (
                clean_run,
                clean_plan,
                clean_step,
                str(agent or "").strip(),
                str(session_id or "").strip(),
                clean_kind,
                clean_status,
                ts,
                ts,
            ),
        )
        if step_row is not None:
            active_val = clean_run if clean_status in LINK_ACTIVE_STATUSES else ""
            conn.execute(
                "UPDATE board_items SET active_run_id = ?, updated_at = ? WHERE item_id = ?",
                (active_val, ts, clean_step),
            )
        row = conn.execute(
            "SELECT * FROM step_run_links WHERE run_id = ?",
            (clean_run,),
        ).fetchone()
    board._emit_change()
    return _row_to_link(row)


def unlink_run_from_step(
    board: Any,
    run_id: str,
    *,
    final_status: str = "completed",
    now: float | None = None,
) -> dict[str, Any] | None:
    """Mark a run link terminal and clear active_run_id if this run still owns the step."""
    clean_run = str(run_id or "").strip()
    if not clean_run:
        return None
    status = str(final_status or "completed").strip().lower()
    if status not in LINK_TERMINAL_STATUSES:
        status = "completed"
    ts = time.time() if now is None else float(now)

    with board._lock, board._connect() as conn:
        existing = conn.execute(
            "SELECT * FROM step_run_links WHERE run_id = ?",
            (clean_run,),
        ).fetchone()
        if existing is None:
            return None
        conn.execute(
            "UPDATE step_run_links SET status = ?, updated_at = ? WHERE run_id = ?",
            (status, ts, clean_run),
        )
        conn.execute(
            "UPDATE board_items SET active_run_id = '', updated_at = ? WHERE item_id = ? AND active_run_id = ?",
            (ts, str(existing["step_id"]), clean_run),
        )
        row = conn.execute(
            "SELECT * FROM step_run_links WHERE run_id = ?",
            (clean_run,),
        ).fetchone()
    board._emit_change()
    return _row_to_link(row) if row is not None else None


def get_step_for_run(board: Any, run_id: str) -> dict[str, Any] | None:
    """Return the stored link for a single run_id, or None."""
    clean_run = str(run_id or "").strip()
    if not clean_run:
        return None
    with board._lock, board._connect() as conn:
        row = conn.execute(
            "SELECT * FROM step_run_links WHERE run_id = ?",
            (clean_run,),
        ).fetchone()
    return _row_to_link(row) if row is not None else None


def list_runs_for_step(
    board: Any,
    step_id: str,
    *,
    active_only: bool = False,
) -> list[dict[str, Any]]:
    """List run links attached to a plan step, newest first."""
    clean_step = str(step_id or "").strip()
    if not clean_step:
        return []
    with board._lock, board._connect() as conn:
        if active_only:
            placeholders = ",".join("?" for _ in LINK_ACTIVE_STATUSES)
            rows = conn.execute(
                f"SELECT * FROM step_run_links WHERE step_id = ? AND status IN ({placeholders}) ORDER BY updated_at DESC",
                (clean_step, *sorted(LINK_ACTIVE_STATUSES)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM step_run_links WHERE step_id = ? ORDER BY updated_at DESC",
                (clean_step,),
            ).fetchall()
    return [_row_to_link(r) for r in rows]


def list_active_run_links(
    board: Any,
    *,
    plan_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Return active run links keyed by run_id for Live Work resolution."""
    placeholders = ",".join("?" for _ in LINK_ACTIVE_STATUSES)
    params: list[Any] = list(sorted(LINK_ACTIVE_STATUSES))
    sql = f"SELECT * FROM step_run_links WHERE status IN ({placeholders})"
    if plan_id:
        sql += " AND plan_id = ?"
        params.append(str(plan_id).strip())
    sql += " ORDER BY updated_at DESC"
    with board._lock, board._connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return {str(r["run_id"]): _row_to_link(r) for r in rows}


def resolve_run_link(
    run_id: str,
    links: Mapping[str, Mapping[str, Any]] | None,
) -> tuple[str, str]:
    """Return (plan_id, step_id) for run_id from stored links, or ('', '')."""
    if not run_id or not links:
        return "", ""
    entry = links.get(run_id)
    if not isinstance(entry, Mapping):
        return "", ""
    return str(entry.get("plan_id") or "").strip(), str(entry.get("step_id") or "").strip()


__all__ = [
    "LINK_ACTIVE_STATUSES",
    "LINK_ALL_STATUSES",
    "LINK_TERMINAL_STATUSES",
    "get_step_for_run",
    "link_run_to_step",
    "list_active_run_links",
    "list_runs_for_step",
    "resolve_run_link",
    "unlink_run_from_step",
]
