"""Requests, idempotency, approvals, notifications & SQLite health journal repository."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from .schedule_repo import insert_pending_job
from .store_db import RequestConflictError, StoreDatabase


class EventJournalRepository:
    """SQLite WAL repository for requests, approvals, notification outbox & DB health."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db

    @staticmethod
    def fingerprint(prompt: str, extra: Mapping[str, Any] | None = None) -> str:
        blob = json.dumps({"prompt": prompt, **(extra or {})}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def list_chat_work(self, session_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        """Read recent and active request receipts with their chat anchors."""
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                """
                WITH top_reqs AS (
                    SELECT request_id, session_id, status, updated_at, result_json, admitted_prompt
                    FROM requests
                    WHERE session_id = ?
                    ORDER BY (status IN ('running', 'queued')) DESC, updated_at DESC
                    LIMIT ?
                )
                SELECT r.request_id, r.session_id, r.status, r.updated_at,
                       json_extract(r.result_json, '$.verdict') AS verdict,
                       json_extract(r.result_json, '$.goal.goal_id') AS goal_id,
                       m.id AS message_id, COALESCE(m.content, r.admitted_prompt) AS prompt
                FROM top_reqs r
                LEFT JOIN messages m ON m.id = (
                    SELECT id FROM messages
                    WHERE session_id = r.session_id
                      AND json_extract(metadata_json, '$.request_id') = r.request_id
                      AND role = 'user'
                    ORDER BY id DESC LIMIT 1
                )
                ORDER BY (r.status IN ('running', 'queued')) DESC, r.updated_at DESC
                """,
                (session_id, limit),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            prompt = item.pop("prompt") or ""
            if prompt.startswith("[In character: ") and "]\n\n" in prompt:
                prompt = prompt.split("]\n\n", 1)[1]
            item["title"] = " ".join(prompt.split())[:160] or "Chat request"
            items.append(item)
        return items

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        """Read back a request row (status + result) by stable request ID."""
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return {
            "request_id": row["request_id"],
            "session_id": row["session_id"],
            "status": row["status"],
            "result": json.loads(row["result_json"] or "{}"),
        }

    def find_dispatch_receipt(self, session_id: str, request_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute("""SELECT content, metadata_json FROM messages
                WHERE session_id=? AND role='user' AND json_extract(metadata_json, '$.dispatch_request_id')=?
                ORDER BY id DESC LIMIT 1""", (session_id, request_id)).fetchone()
        return {"content": row["content"], "metadata": json.loads(row["metadata_json"])} if row else None

    def admit_request(
        self,
        session_id: str,
        prompt: str,
        *,
        request_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotent request admission returning ``(record, is_replay)``."""
        rid = request_id or f"req_{uuid.uuid4().hex[:12]}"
        fp = self.fingerprint(prompt, extra)
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            inserted = conn.execute(
                """INSERT INTO requests(request_id, session_id, fingerprint, admitted_prompt, status,
                                        result_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'queued', '{}', ?, ?)
                   ON CONFLICT(request_id) DO NOTHING""",
                (rid, session_id, fp, prompt, now, now),
            )
            if inserted.rowcount:
                return {"request_id": rid, "session_id": session_id, "status": "queued", "result": {}}, False
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (rid,)).fetchone()
            if row["session_id"] != session_id or row["fingerprint"] != fp:
                raise RequestConflictError(f"request_id {rid!r} already used with different payload")
            return {
                "request_id": row["request_id"],
                "session_id": row["session_id"],
                "status": row["status"],
                "result": json.loads(row["result_json"] or "{}"),
            }, True

    def recover_interrupted_runs(self) -> None:
        """Save a restart handoff for abandoned running runs and sweep orphaned queued runs."""
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                "SELECT request_id, session_id, result_json FROM requests WHERE status = 'running'"
            ).fetchall()
            for row in rows:
                result = json.loads(row["result_json"])
                receipts = result.get("tool_receipts", [])
                names = ", ".join(f"{item.get('tool', 'tool')} ({item['status']})" for item in receipts[-8:])
                content = "The Gateway restarted during this run. Check the workspace before continuing any interrupted action."
                if names:
                    content += f" Last saved tool results: {names}."
                if result.get("acp_continuation"):
                    content += " Review the ACP continuation receipt before sending another turn to that agent."
                parts = [
                    {"type": "tool", "callId": item.get("call_id", str(index)),
                     "toolName": item.get("tool", "tool"), "status": item["status"],
                     **{key: item[key] for key in ("output", "error", "fileChange") if key in item}}
                    for index, item in enumerate(receipts)
                ]
                parts.append({"type": "text", "text": content})
                metadata = {"request_id": row["request_id"], "verdict": "interrupted", "presentation": parts}
                conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                    (row["session_id"], content, json.dumps(metadata), now),
                )
                conn.execute(
                    "UPDATE requests SET status = 'failed', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (json.dumps({**result, "ok": False, "error": content}), now, row["request_id"]),
                )
                conn.execute("UPDATE sessions SET status = 'idle' WHERE session_id = ?", (row["session_id"],))
            queued_rows = conn.execute(
                "SELECT request_id, session_id FROM requests WHERE status = 'queued'"
            ).fetchall()
            for qrow in queued_rows:
                conn.execute(
                    "UPDATE requests SET status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (
                        json.dumps({
                            "ok": False,
                            "verdict": "interrupted",
                            "error": "Gateway restarted before this queued request started.",
                        }),
                        now,
                        qrow["request_id"],
                    ),
                )
                conn.execute(
                    "UPDATE sessions SET status = 'idle' WHERE session_id = ? AND status IN ('queued', 'running')",
                    (qrow["session_id"],),
                )

    def reconcile_stale_requests(self, *, max_age_s: float = 600.0) -> list[str]:
        """Mark abandoned 'running' or 'queued' requests older than ``max_age_s`` as interrupted."""
        cutoff = time.time() - max(1.0, float(max_age_s))
        now = time.time()
        reconciled: list[str] = []
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                "SELECT request_id, status, result_json FROM requests WHERE status IN ('running', 'queued') AND updated_at < ?",
                (cutoff,),
            ).fetchall()
            for r in rows:
                rid = str(r["request_id"])
                prev_status = str(r["status"])
                conn.execute(
                    "UPDATE requests SET status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (
                        json.dumps({
                            **json.loads(r["result_json"]),
                            "ok": False,
                            "verdict": "interrupted",
                            "error": f"Reconciled stale {prev_status} request",
                        }),
                        now,
                        rid,
                    ),
                )
                reconciled.append(rid)
        return reconciled

    def save_tool_receipt(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM requests WHERE request_id = ? AND status = 'running'",
                (request_id,),
            ).fetchone()
            if row is None:
                return
            result = json.loads(row["result_json"])
            result["tool_receipts"] = [*result.get("tool_receipts", []), dict(receipt)][-50:]
            conn.execute(
                "UPDATE requests SET result_json = ?, updated_at = ? WHERE request_id = ?",
                (json.dumps(result, default=str), time.time(), request_id),
            )

    def record_acp_dispatch(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM requests WHERE request_id = ? AND status = 'running'", (request_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("ACP prompt has no active Gateway request to journal its dispatch.")
            result = json.loads(row["result_json"])
            result["acp_continuation"] = {**receipt, "phase": "dispatched"}
            conn.execute(
                "UPDATE requests SET result_json = ?, updated_at = ? WHERE request_id = ?",
                (json.dumps(result), time.time(), request_id),
            )

    @staticmethod
    def _latest_acp_row(conn: Any, session_id: str, agent_id: str) -> Any:
        return conn.execute(
            "SELECT request_id, status, result_json FROM requests WHERE session_id = ? "
            "AND json_extract(result_json, '$.acp_continuation.agent_id') = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (session_id, agent_id),
        ).fetchone()

    def acp_continuation(self, session_id: str, agent_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = self._latest_acp_row(conn, session_id, agent_id)
        if row is None:
            return None
        return {**json.loads(row["result_json"])["acp_continuation"], "request_id": row["request_id"], "request_status": row["status"]}

    def review_acp_dispatch(self, session_id: str, agent_id: str, request_id: str) -> bool:
        with self._db._lock, self._db.connect() as conn:
            row = self._latest_acp_row(conn, session_id, agent_id)
            if row is None or row["request_id"] != request_id or row["status"] in ("running", "queued"):
                return False
            result = json.loads(row["result_json"])
            receipt = result["acp_continuation"]
            if receipt["phase"] == "reviewed":
                return True
            if receipt["phase"] != "dispatched":
                return False
            receipt["phase"] = "reviewed"
            conn.execute("UPDATE requests SET result_json = ? WHERE request_id = ?", (json.dumps(result), request_id))
            return True

    def settle_request(self, request_id: str, status: str, result: Mapping[str, Any]) -> None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT result_json FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            settled = dict(result)
            receipt = json.loads(row["result_json"]).get("acp_continuation") if row is not None else None
            if receipt:
                if result.get("ok") and result.get("verdict") == "complete":
                    receipt["phase"] = "settled"
                settled["acp_continuation"] = receipt
            conn.execute(
                "UPDATE requests SET status = ?, result_json = ?, updated_at = ? WHERE request_id = ?",
                (status, json.dumps(settled, default=str), time.time(), request_id),
            )

    def health_check(self, *, deep_integrity: bool = True) -> dict[str, Any]:
        """Verify SQLite integrity and report WAL / stuck-record counts."""
        with self._db._lock, self._db.connect() as conn:
            if deep_integrity:
                qc = conn.execute("PRAGMA quick_check(1)").fetchone()
                integrity = str(qc[0]) if qc else "unknown"
            else:
                conn.execute("SELECT 1").fetchone()
                integrity = "ok"
            stuck_jobs = int(
                conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE status = 'claimed'").fetchone()[0]
            )
            running_reqs = int(
                conn.execute("SELECT COUNT(*) FROM requests WHERE status = 'running'").fetchone()[0]
            )
            queued_reqs = int(
                conn.execute("SELECT COUNT(*) FROM requests WHERE status = 'queued'").fetchone()[0]
            )
        wal_path = Path(f"{self._db.db_path}-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
        return {
            "ok": integrity == "ok",
            "integrity": integrity,
            "db_bytes": self._db.db_path.stat().st_size if self._db.db_path.exists() else 0,
            "wal_bytes": wal_bytes,
            "claimed_jobs": stuck_jobs,
            "running_requests": running_reqs,
            "queued_requests": queued_reqs,
        }

    def email_preferences(self) -> dict[str, Any]:
        with self._db.connect() as conn:
            row = conn.execute("SELECT recipient, responses, tasks FROM email_preferences WHERE id=1").fetchone()
        return {"recipient": row[0], "responses": bool(row[1]), "tasks": bool(row[2])} if row else {"recipient": "", "responses": False, "tasks": False}

    def save_email_preferences(self, recipient: str, responses: bool, tasks: bool) -> None:
        with self._db.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO email_preferences VALUES(1, ?, ?, ?)", (recipient, responses, tasks))

    def stage_notification_emails(self, hub) -> None:
        with self._db.connect() as conn:
            for event, recipient, label in conn.execute("SELECT event, recipient, label FROM notification_events ORDER BY rowid LIMIT 100").fetchall():
                hub.stage_notification(event, recipient, label)
                conn.execute("DELETE FROM notification_events WHERE event=?", (event,))

    def create_approval(
        self,
        session_id: str,
        tool_name: str,
        prompt: str,
        *,
        execution_generation: int = 1,
    ) -> dict[str, Any]:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        now = time.time()
        gen = max(1, int(execution_generation))
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                """INSERT INTO approvals(approval_id, session_id, tool_name, prompt, status, execution_generation, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
                (aid, session_id, tool_name, prompt, gen, now),
            )
        return {
            "approval_id": aid,
            "session_id": session_id,
            "tool_name": tool_name,
            "prompt": prompt,
            "status": "pending",
            "execution_generation": gen,
            "created_at": now,
        }

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        """Get an approval by ID for owner authorization checking."""
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return dict(row) if row is not None else None

    def resolve_approval(
        self,
        approval_id: str,
        *,
        decision: str,
        note: str = "",
        allow_schedule_approval: bool = False,
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "approved" if decision.lower() in ("approve", "approved", "allow", "allow_always", "always", "yes") else "denied"
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND status = 'pending'", (approval_id,),
            ).fetchone()
            if row is None:
                return None
            job_id = None
            if row["tool_name"] == "schedule-proposal":
                if not allow_schedule_approval:
                    return None
                if status == "approved":
                    payload = json.loads(row["prompt"])
                    interval = payload.get("interval_s")
                    cron_expr = payload.get("cron_expr")
                    job_id = f"job_{approval_id}"
                    series_id = f"series_{approval_id}" if (interval is not None or cron_expr) else None
                    if cron_expr:
                        meta: dict[str, Any] = {
                            "series_id": series_id, "cron_expr": cron_expr, "fire_seq": 0,
                            "recurrence": {"kind": "cron", "cron_expr": cron_expr},
                        }
                    elif interval is not None:
                        meta = {
                            "series_id": series_id, "interval_s": interval, "fire_seq": 0,
                            "recurrence": {"kind": "fixed_delay", "interval_s": interval},
                        }
                    else:
                        meta = {}
                    for field in ("completion", "missed_runs", "script"):
                        if field in payload:
                            meta[field] = payload[field]
                    insert_pending_job(
                        conn, job_id, row["session_id"], payload["prompt"], payload["due_at"],
                        meta, now, series_id, interval, cron_expr,
                    )
            conn.execute(
                "UPDATE approvals SET status = ?, decision = ?, note = ?, resolved_at = ? WHERE approval_id = ?",
                (status, decision, note, now, approval_id),
            )
            resolved = dict(row) | {"status": status, "decision": decision, "note": note, "resolved_at": now}
            return resolved if job_id is None else resolved | {"job_id": job_id}

    def list_pending_approvals(self, *, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._db._lock, self._db.connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' AND session_id = ? ORDER BY created_at ASC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' ORDER BY created_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]
