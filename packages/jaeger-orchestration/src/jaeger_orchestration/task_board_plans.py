"""Template, plan lifecycle, orphan-blocker, and goal query mixin for TaskBoard."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
import uuid
from typing import Any, Iterable, Mapping, Sequence

from jaeger_contracts.completion import normalize_completion

from .task_board_models import (
    _MAX_NEEDS,
    BOARD_OPEN_STATES,
    BOARD_TERMINAL_STATES,
    BoardError,
    TaskBoardItem,
    _row_to_item,
)

logger = logging.getLogger(__name__)


class TaskBoardPlansMixin:
    """Mixin providing templates, plan suggestions, orphan-blocker tracking, and plan moves."""

    def _validate_local_dag(self, items: list[dict[str, Any]]) -> None:
        if not isinstance(items, list) or not 1 <= len(items) <= 15:
            raise BoardError("board_bad_input", "Provide one to fifteen template items.", status=400)
        graph: dict[str, TaskBoardItem] = {}
        for raw in items:
            if not isinstance(raw, dict) or set(raw) - {"key", "title", "brief", "needs", "for_bot", "priority", "completion", "labels"}:
                raise BoardError("board_bad_input", "Unsupported template item fields.", status=400)
            key = raw.get("key")
            title = raw.get("title")
            needs = raw.get("needs", [])
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", key) or key in graph:
                raise BoardError("board_bad_input", "Every template item needs a unique simple key.", status=400)
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140:
                raise BoardError("board_bad_input", "Every template item needs a title.", status=400)
            if not isinstance(needs, list) or len(needs) > _MAX_NEEDS or any(not isinstance(n, str) for n in needs):
                raise BoardError("board_bad_input", "Template needs must be a short list of template item keys.", status=400)
            for field_name, cap in (("brief", 3000), ("for_bot", 64)):
                value = raw.get(field_name, "")
                if not isinstance(value, str) or len(value) > cap:
                    raise BoardError("board_bad_input", f"Invalid template {field_name}.", status=400)
            priority = raw.get("priority", 2)
            if type(priority) is not int or not 1 <= priority <= 3:
                raise BoardError("board_bad_input", "Template priority must be 1, 2 or 3.", status=400)
            if "completion" in raw:
                try:
                    normalize_completion(raw["completion"])
                except ValueError as exc:
                    raise BoardError("board_bad_input", str(exc), status=400) from exc
            graph[key] = TaskBoardItem(key, title, needs=needs)
        for item in graph.values():
            if any(n not in graph for n in item.needs) or self._closes_cycle(graph, item.item_id, item.needs):
                raise BoardError("board_bad_input", "Template needs must form an acyclic graph of local keys.", status=400)

    def save_template(self, template_id: str, name: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Save a reusable, self-contained board DAG without starting any workers."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", template_id) or not 1 <= len(name.strip()) <= 100:
            raise BoardError("board_bad_input", "Provide a valid template ID and name.", status=400)
        self._validate_local_dag(items)
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO board_templates(template_id, name, items_json) VALUES (?, ?, ?)
                   ON CONFLICT(template_id) DO UPDATE SET name = excluded.name, items_json = excluded.items_json""",
                (template_id, name.strip(), json.dumps(items)),
            )
        return {"id": template_id, "name": name.strip(), "items": items}

    def run_template(self, template_id: str) -> list[TaskBoardItem]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT items_json FROM board_templates WHERE template_id = ?", (template_id,)).fetchone()
        if row is None:
            raise BoardError("board_not_found", "No such task template.", status=404)
        return self.add_batch(json.loads(row["items_json"]), created_by="owner")

    def list_templates(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT template_id, name, items_json FROM board_templates ORDER BY name LIMIT 100").fetchall()
        return [{"id": row["template_id"], "name": row["name"], "items": json.loads(row["items_json"])} for row in rows]

    @staticmethod
    def _plan_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        plan_id = row["plan_id"]
        states = {r["item_id"]: r["state"] for r in conn.execute(
            "SELECT item_id, state FROM board_items WHERE goal_id = ? ORDER BY rowid", (plan_id,),
        )}
        state = row["state"]
        if conn.execute("SELECT 1 FROM plan_cancellations WHERE plan_id = ?", (plan_id,)).fetchone():
            state = "cancelled"
        elif states and all(value in BOARD_TERMINAL_STATES for value in states.values()):
            state = "done" if all(value == "done" for value in states.values()) else "blocked"
        elif state == "active" and any(value in ("failed", "cancelled", "needs_person") for value in states.values()):
            state = "blocked"
        return {
            "id": plan_id, "title": row["title"], "reason": row["reason"], "state": state,
            "source": json.loads(row["source_json"]), "items": json.loads(row["specs_json"]),
            "item_ids": list(states), "item_states": states, "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def suggest_plan(
        self, *, source: Mapping[str, Any], title: str, reason: str, items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Record an inert, immutable proposal. Retries cannot re-open a dismissed plan."""
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 140:
            raise BoardError("board_bad_input", "Provide a plan title (1–140 characters).", status=400)
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
            raise BoardError("board_bad_input", "Explain the evidence for the proposed plan.", status=400)
        kind = source.get("kind")
        if kind in ("requested", "inferred"):
            if not source.get("session_id") or not source.get("request_id") or not source.get("message_id"):
                raise BoardError("board_bad_input", "A chat plan needs a durable source message.", status=400)
            identity = ["chat", source["session_id"], source["message_id"]]
        elif kind == "legacy_card" and source.get("card_id"):
            identity = [kind, source["card_id"]]
        elif kind == "project" and source.get("project_id"):
            identity = [kind, str(source["project_id"]).strip(), str(source.get("plan_key") or title).strip()]
        else:
            raise BoardError("board_bad_input", "Unsupported plan source.", status=400)
        self._validate_local_dag(items)
        if any(not item.get("completion") or not str(item.get("brief") or "").strip() for item in items):
            raise BoardError("board_bad_input", "Every step needs a concrete brief and file deliverable.", status=400)
        outputs = [path for step in items for path in step["completion"]["artifacts"]]
        if len({p.casefold() for p in outputs}) != len(outputs):
            raise BoardError("board_bad_input", "Each plan artifact must belong to exactly one producing step.", status=400)
        fingerprint = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        plan_id = f"plan_{fingerprint}"
        now = time.time()
        specs = json.dumps(items, allow_nan=False)
        if len(specs) > 65536:
            raise BoardError("board_bad_input", "The plan is too large.", status=400)
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            if row is None:
                pending = conn.execute("SELECT COUNT(*) FROM work_plans WHERE state = 'suggested'").fetchone()[0]
                if pending >= 30:
                    raise BoardError("board_full", "Review existing suggestions before adding another.")
                conn.execute(
                    """INSERT INTO work_plans(plan_id, source_json, title, reason, specs_json, state, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 'suggested', ?, ?)""",
                    (plan_id, json.dumps(dict(source)), title.strip(), reason.strip(), specs, now, now),
                )
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            return self._plan_view(conn, row)

    def linked_plan_states(self, prefix: str) -> list[dict[str, str]]:
        """Read projections, including dismissed plans beyond the recent list window."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_plans WHERE json_extract(source_json, '$.kind') = 'legacy_card' "
                "AND substr(json_extract(source_json, '$.card_id'), 1, ?) = ?",
                (len(prefix), prefix),
            ).fetchall()
            return [
                {"card": plan["source"]["card_id"][len(prefix):], "id": plan["id"],
                 "state": plan["state"], "revision": plan["source"].get("revision", "")}
                for plan in (self._plan_view(conn, row) for row in rows)
            ]

    def list_plans(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM work_plans
                   ORDER BY (state = 'dismissed'), updated_at DESC LIMIT ?""",
                (max(1, min(limit, 60)),),
            ).fetchall()
            return [self._plan_view(conn, row) for row in rows]

    def list_items_for_goals(self, goal_ids: Sequence[str]) -> dict[str, list[TaskBoardItem]]:
        """Return all board items grouped by goal_id without the global list_items cap."""
        ids = [str(g).strip() for g in goal_ids if str(g).strip()]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._lock, self._connect() as conn:
            plan_to_parent: dict[str, str] = {}
            for prow in conn.execute(
                f"SELECT plan_id, json_extract(source_json, '$.goal_id') AS parent_gid "
                f"FROM work_plans WHERE json_extract(source_json, '$.goal_id') IN ({placeholders})",
                tuple(ids),
            ).fetchall():
                if prow["plan_id"] and prow["parent_gid"]:
                    plan_to_parent[str(prow["plan_id"])] = str(prow["parent_gid"])
            query_ids = sorted(set(ids) | set(plan_to_parent.keys()))
            q_placeholders = ",".join("?" for _ in query_ids)
            rows = conn.execute(
                f"SELECT * FROM board_items WHERE goal_id IN ({q_placeholders}) ORDER BY created_at ASC",
                tuple(query_ids),
            ).fetchall()
        grouped: dict[str, list[TaskBoardItem]] = {g: [] for g in ids}
        for row in rows:
            item = _row_to_item(row)
            if item.goal_id in grouped:
                grouped[item.goal_id].append(item)
            parent = plan_to_parent.get(item.goal_id)
            if parent and parent in grouped:
                grouped[parent].append(item)
        return grouped

    def list_all_working_items(self) -> list[TaskBoardItem]:
        """Return all currently working board items without the global list_items cap."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM board_items WHERE state = 'working' ORDER BY holder_since ASC"
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def list_authorized_plan_ids(self) -> list[str]:
        """Return active (owner-authorized) plan ids that were not cancelled, without a row cap."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT plan_id FROM work_plans
                   WHERE state = 'active'
                     AND plan_id NOT IN (SELECT plan_id FROM plan_cancellations)
                   ORDER BY created_at ASC"""
            ).fetchall()
        return [str(r["plan_id"]) for r in rows]

    def record_orphan_blocker(self, goal_id: str, reason: str, *, now: float | None = None) -> bool:
        """Record an owner-visible board notification for an orphaned goal.

        Deduped against the latest orphan event for this goal, including after the owner reads it.
        A new notification is written only when the blocker reason changes, or after the blocker
        was resolved and later returned.
        """
        gid = str(goal_id or "").strip()
        if not gid:
            return False
        ts = float(time.time() if now is None else now)
        marker_item_id = f"goal:{gid}"
        body = str(reason or "Open goal has no actionable execution route.")
        with self._lock, self._connect() as conn:
            latest = conn.execute(
                """SELECT event_type, body FROM board_notifications
                   WHERE item_id = ? AND event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                   ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (marker_item_id,),
            ).fetchone()
            if latest is not None and latest["event_type"] == "goal.orphaned_blocker" and latest["body"] == body:
                return False
            conn.execute(
                """INSERT INTO board_notifications
                   (notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at)
                   VALUES (?, ?, '', 'owner', 'goal.orphaned_blocker', ?, ?, NULL, ?)""",
                (
                    f"bn_{uuid.uuid4().hex[:12]}",
                    marker_item_id,
                    f"Orphaned goal blocker: {gid}",
                    body,
                    ts,
                ),
            )
            conn.commit()
        return True

    def resolve_cleared_orphan_blockers(self, still_orphaned: Iterable[str], *, now: float | None = None) -> list[str]:
        """Mark previously notified orphan blockers resolved once the goal is no longer stranded."""
        current = {str(x) for x in still_orphaned}
        ts = float(time.time() if now is None else now)
        resolved: list[str] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT item_id FROM board_notifications
                   WHERE event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                   GROUP BY item_id"""
            ).fetchall()
            for row in rows:
                marker = str(row["item_id"])
                if not marker.startswith("goal:"):
                    continue
                gid = marker[5:]
                if gid in current:
                    continue
                latest = conn.execute(
                    """SELECT event_type FROM board_notifications
                       WHERE item_id = ? AND event_type IN ('goal.orphaned_blocker', 'goal.orphaned_resolved')
                       ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                    (marker,),
                ).fetchone()
                if latest is None or latest["event_type"] != "goal.orphaned_blocker":
                    continue
                conn.execute(
                    """INSERT INTO board_notifications
                       (notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at)
                       VALUES (?, ?, '', 'owner', 'goal.orphaned_resolved', ?, ?, ?, ?)""",
                    (
                        f"bn_{uuid.uuid4().hex[:12]}",
                        marker,
                        f"Orphaned goal resolved: {gid}",
                        "Goal is no longer stranded.",
                        ts,
                        ts,
                    ),
                )
                conn.execute(
                    """UPDATE board_notifications SET read_at = ?
                       WHERE item_id = ? AND recipient = 'owner'
                         AND event_type = 'goal.orphaned_blocker' AND read_at IS NULL""",
                    (ts, marker),
                )
                resolved.append(gid)
            conn.commit()
        return resolved

    def list_plans_for_project(self, project_id: str) -> list[dict[str, Any]]:
        pid = str(project_id or "").strip()
        if not pid:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_plans WHERE json_extract(source_json, '$.project_id') = ? ORDER BY updated_at DESC",
                (pid,),
            ).fetchall()
            return [self._plan_view(conn, row) for row in rows]

    def settled_goal_id(self, link: str) -> str | None:
        """Check direct and sibling plan items together, without UI pagination."""
        with self._lock, self._connect() as conn:
            row = conn.execute("""
                WITH target(gid) AS (
                    SELECT CASE WHEN substr(:link, 1, 5) = 'plan_' THEN
                        (SELECT json_extract(source_json, '$.goal_id') FROM work_plans WHERE plan_id=:link)
                        ELSE :link END
                )
                SELECT gid FROM target JOIN board_items b ON b.goal_id = gid OR b.goal_id IN (
                    SELECT plan_id FROM work_plans WHERE json_extract(source_json, '$.goal_id') = gid
                )
                GROUP BY gid HAVING count(*) = sum(CASE WHEN b.state='done' THEN 1 ELSE 0 END)
                    AND sum(CASE WHEN b.goal_id=:link THEN 1 ELSE 0 END) > 0
            """, {"link": link}).fetchone()
            return str(row[0]) if row and row[0] else None

    def list_open_goal_ids(self) -> set[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("""SELECT DISTINCT goal_id FROM board_items
                WHERE goal_id != '' AND state IN ('waiting', 'ready', 'working', 'needs_person', 'for_review')""").fetchall()
            out = {str(row[0]) for row in rows if row[0]}
            plan_ids = [gid for gid in out if gid.startswith("plan_")]
            if plan_ids:
                placeholders = ",".join("?" for _ in plan_ids)
                for prow in conn.execute(
                    f"SELECT json_extract(source_json, '$.goal_id') FROM work_plans WHERE plan_id IN ({placeholders})",
                    plan_ids,
                ).fetchall():
                    if prow[0]:
                        out.add(str(prow[0]))
            return out

    def plan_review_outcomes(self, *, now: float | None = None) -> dict[str, int]:
        """Use completed forecast windows only. Late decisions count as no decision within 24h."""
        now = time.time() if now is None else now
        horizon = 86400
        with self._lock, self._connect() as conn:
            rows = conn.execute("""SELECT created_at, first_decision, first_decision_at FROM work_plans
                   WHERE created_at > ? AND created_at <= ? AND json_extract(source_json, '$.kind') = 'inferred'
                   AND (state = 'suggested' OR first_decision_at IS NOT NULL)
                   ORDER BY created_at DESC LIMIT 120""", (now - 90 * horizon, now - horizon)).fetchall()
        counts = {"approve": 0, "dismiss": 0, "no_decision": 0}
        for row in rows:
            decision = row["first_decision"]
            if decision in ("approve", "dismiss") and row["first_decision_at"] <= row["created_at"] + horizon:
                counts[decision] += 1
            else:
                counts["no_decision"] += 1
        return counts

    def is_plan_paused(self, plan_id: str) -> bool:
        if not plan_id.startswith("plan_"):
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT state FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
        return row is not None and row["state"] == "paused"

    def paused_plan_ids(self) -> frozenset[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT plan_id FROM work_plans WHERE state = 'paused' AND plan_id NOT IN (SELECT plan_id FROM plan_cancellations)").fetchall()
        return frozenset(str(r["plan_id"]) for r in rows)

    def reserve_plan_scan(self, *, now: float, interval_s: float) -> bool:
        """Bound lightweight idle discovery across restarts and concurrent ticks."""
        with self._lock, self._connect() as conn:
            result = conn.execute(
                """INSERT INTO plan_scan VALUES (1, ?)
                   ON CONFLICT(id) DO UPDATE SET last_at = excluded.last_at
                   WHERE plan_scan.last_at <= excluded.last_at - ?""",
                (now, interval_s),
            )
            return result.rowcount == 1

    def move_plan(self, plan_id: str, action: str, *, is_owner: bool = False) -> dict[str, Any]:
        """Owner interaction only. Approval and enqueue are a single SQLite transaction."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            if row is None:
                raise BoardError("board_not_found", "No such work plan.", status=404)
            state = row["state"]
            if action == "cancel" and not is_owner:
                raise BoardError("board_forbidden", "Only the owner can cancel a plan.", status=403)
            if conn.execute("SELECT 1 FROM plan_cancellations WHERE plan_id = ?", (plan_id,)).fetchone():
                if action == "cancel":
                    return self._plan_view(conn, row)
                raise BoardError("board_bad_move", "This plan was cancelled.")
            if action == "cancel":
                if state not in ("active", "paused"):
                    raise BoardError("board_bad_move", "Only approved plans can be cancelled.")
                now = time.time()
                changed = conn.execute("""UPDATE board_items SET state='cancelled', holder='', holder_since=0,
                    question='', later_at=NULL, later_note='', result='Plan cancelled by owner', updated_at=?
                    WHERE goal_id=? AND state IN ('waiting','ready','working','needs_person','for_review')""",
                    (now, plan_id)).rowcount
                if not changed:
                    raise BoardError("board_bad_move", "All plan steps have already stopped.")
                conn.execute("INSERT INTO plan_cancellations VALUES (?, ?)", (plan_id, now))
                # Use the existing non-runnable state for compatibility with older dispatchers.
                conn.execute("UPDATE work_plans SET state='paused', updated_at=? WHERE plan_id=?", (now, plan_id))
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id=?", (plan_id,)).fetchone()
                state = 'paused'
            target = {"cancel": "paused", "run": "active", "pause": "paused", "resume": "active", "dismiss": "dismissed"}.get(action)
            allowed = {"run": "suggested", "pause": "active", "resume": "paused", "dismiss": "suggested"}.get(action)
            if target is None or state not in (target, allowed):
                raise BoardError("board_bad_move", "That action is unavailable for this plan.")
            if action == "pause":
                item_states = [
                    r["state"] for r in conn.execute("SELECT state FROM board_items WHERE goal_id = ?", (plan_id,))
                ]
                if item_states and all(v in BOARD_TERMINAL_STATES for v in item_states):
                    raise BoardError("board_bad_move", "Completed or stopped plans cannot be paused.")
            if state != target:
                if action == "run":
                    specs = json.loads(row["specs_json"])
                    planned = {p.casefold() for step in specs for p in step["completion"]["artifacts"]}
                    claimed = {
                        p.casefold() for existing in conn.execute("""SELECT specs_json FROM work_plans AS p
                            WHERE p.state IN ('active', 'paused') AND EXISTS (
                                SELECT 1 FROM board_items WHERE goal_id = p.plan_id
                                AND state IN ('waiting', 'ready', 'working', 'needs_person', 'for_review'))""")
                        for step in json.loads(existing["specs_json"]) for p in step["completion"]["artifacts"]
                    }
                    if planned & claimed:
                        raise BoardError("board_conflict", "Another open plan already owns one of these deliverables.")
                    self._add_batch_locked(conn, specs, created_by="owner", work_plan_id=plan_id)
                now = time.time()
                if action in ("run", "dismiss"):
                    conn.execute("""UPDATE work_plans SET state = ?, updated_at = ?, first_decision = ?,
                                 first_decision_at = ? WHERE plan_id = ?""",
                                 (target, now, "approve" if action == "run" else "dismiss", now, plan_id))
                else:
                    conn.execute("UPDATE work_plans SET state = ?, updated_at = ? WHERE plan_id = ?",
                                 (target, now, plan_id))
                row = conn.execute("SELECT * FROM work_plans WHERE plan_id = ?", (plan_id,)).fetchone()
            view = self._plan_view(conn, row)
        self._emit_change()
        return view

