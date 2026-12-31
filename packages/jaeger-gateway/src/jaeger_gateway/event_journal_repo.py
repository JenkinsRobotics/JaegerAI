"""Requests, idempotency, approvals, notifications & SQLite health journal repository."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Mapping

from jaeger_events import StaleWriterError

from .awake import record_outcome
from .schedule_repo import insert_pending_job
from .store_db import RequestConflictError, StoreDatabase


def unknown_tool_outcome(saved: Mapping[str, Any]) -> dict[str, Any] | None:
    """An intent is not a receipt. Never infer success or retry from its presence."""
    pending = saved.get("pending_tools")
    if not pending:
        return None
    tools = ", ".join(str(item["tool"]) for item in list(pending.values())[:8])
    warning = (
        f"Outcome unknown for {tools}. No final receipt was saved. "
        "Review the result before repeating any action."
    )
    return {
        "pending_tools": pending, "verdict": "outcome_unknown", "ok": False,
        "needs_owner": True, "uncertain": True, "error": warning, "content": warning,
    }


class EventJournalRepository:
    """SQLite WAL repository for requests, approvals, notification outbox & DB health."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db
        self._generation_hub: Any = None

    def bind_generation_hub(self, hub: Any) -> None:
        self._generation_hub = hub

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

    def tool_usage(self, *, profile: str, since: float) -> list[dict[str, Any]]:
        """Count recorded attempts on settled turns without returning arguments or replies."""
        # Use a separate WAL reader. Aggregation must not hold the writer's lock.
        with self._db.connect() as conn:
            rows = conn.execute(
                """
                SELECT json_extract(call.value, '$.tool') AS tool, count(*) AS total
                FROM requests r JOIN sessions s ON s.session_id = r.session_id
                JOIN json_each(r.result_json, '$.tool_calls') AS call
                WHERE r.updated_at >= ? AND r.status IN ('completed', 'failed')
                  AND coalesce(json_extract(s.metadata_json, '$.restricted'), 0) = 0
                  AND coalesce(nullif(json_extract(s.metadata_json, '$.bot_id'), ''), 'default') = ?
                  AND call.type = 'object' AND json_type(call.value, '$.tool') = 'text'
                  AND length(trim(json_extract(call.value, '$.tool'))) > 0
                GROUP BY tool ORDER BY total DESC, tool
                """,
                (since, profile),
            ).fetchall()
        return [{"tool": row["tool"], "count": row["total"]} for row in rows]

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

    def list_requests(
        self,
        *,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent gateway runs across sessions with optional session/status filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 200))
        params.append(lim)
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM requests {where} ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [
            {
                "request_id": row["request_id"],
                "session_id": row["session_id"],
                "status": row["status"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "result": json.loads(row["result_json"] or "{}"),
            }
            for row in rows
        ]

    def save_openai_response(
        self,
        *,
        response_id: str,
        session_id: str,
        model: str,
        status: str,
        payload: Mapping[str, Any],
        previous_response_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist an OpenAI Responses API envelope for GET/DELETE and previous_response_id chaining."""
        now = time.time()
        payload_json = json.dumps(dict(payload), ensure_ascii=False)
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                """INSERT INTO openai_responses(
                       response_id, session_id, previous_response_id, model, status, payload_json, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(response_id) DO UPDATE SET
                       status = excluded.status,
                       payload_json = excluded.payload_json,
                       updated_at = excluded.updated_at""",
                (response_id, session_id, previous_response_id, model, status, payload_json, now, now),
            )
            conn.commit()
        return dict(payload)

    def get_openai_response(self, response_id: str) -> dict[str, Any] | None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM openai_responses WHERE response_id = ?",
                (response_id,),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload_json"] or "{}")
        if isinstance(payload, dict):
            payload.setdefault("id", row["response_id"])
            payload.setdefault("session_id", row["session_id"])
            payload.setdefault("previous_response_id", row["previous_response_id"])
            payload.setdefault("model", row["model"])
            payload.setdefault("status", row["status"])
            return payload
        return None

    def list_openai_responses(
        self,
        *,
        session_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._db._lock, self._db.connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM openai_responses WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
                    (session_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM openai_responses ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            payload = json.loads(row["payload_json"] or "{}")
            if isinstance(payload, dict):
                payload.setdefault("id", row["response_id"])
                payload.setdefault("session_id", row["session_id"])
                out.append(payload)
        return out

    def delete_openai_response(self, response_id: str) -> bool:
        with self._db._lock, self._db.connect() as conn:
            cur = conn.execute("DELETE FROM openai_responses WHERE response_id = ?", (response_id,))
            conn.commit()
        return cur.rowcount > 0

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
        journal_eligible: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotent request admission returning ``(record, is_replay)``."""
        rid = request_id or f"req_{uuid.uuid4().hex[:12]}"
        fp = self.fingerprint(prompt, extra)
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            inserted = conn.execute(
                """INSERT INTO requests(request_id, session_id, fingerprint, admitted_prompt, status,
                                        result_json, created_at, updated_at, journal_eligible)
                   VALUES (?, ?, ?, ?, 'queued', '{}', ?, ?, ?)
                   ON CONFLICT(request_id) DO NOTHING""",
                (rid, session_id, fp, prompt, now, now, int(journal_eligible)),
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

    def recover_interrupted_runs(self) -> list[dict[str, Any]]:
        """Save a restart handoff for abandoned running runs and sweep orphaned queued runs."""
        now = time.time()
        recovered: list[dict[str, Any]] = []
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT request_id, session_id, admitted_prompt, updated_at, result_json "
                "FROM requests WHERE status = 'running'"
            ).fetchall()
            for row in rows:
                result = json.loads(row["result_json"])
                receipts = result.get("tool_receipts", [])
                names = ", ".join(f"{item.get('tool', 'tool')} ({item['status']})" for item in receipts[-8:])
                content = "The Gateway restarted during this run. Check the workspace before continuing any interrupted action."
                review = unknown_tool_outcome(result)
                if review:
                    result.update(review)
                    content += " " + review["content"]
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
                metadata = {"request_id": row["request_id"], "verdict": "outcome_unknown" if review else "interrupted", "presentation": parts}
                conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                    (row["session_id"], content, json.dumps(metadata), now),
                )
                conn.execute(
                    "UPDATE requests SET journal_eligible=0, status = 'failed', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (json.dumps({**result, "ok": False, "error": content}), now, row["request_id"]),
                )
                conn.execute("UPDATE sessions SET status = 'idle' WHERE session_id = ?", (row["session_id"],))
                recovered.append({
                    "request_id": str(row["request_id"]),
                    "session_id": str(row["session_id"]),
                    "previous_status": "running",
                    "admitted_prompt": str(row["admitted_prompt"] or ""),
                    "updated_at": float(row["updated_at"] or now),
                    "outcome_unknown": bool(review),
                    "acp_continuation": bool(result.get("acp_continuation")),
                    "tool_receipts": list(receipts[-8:]),
                })
            queued_rows = conn.execute(
                "SELECT request_id, session_id, admitted_prompt, updated_at "
                "FROM requests WHERE status = 'queued'"
            ).fetchall()
            for qrow in queued_rows:
                conn.execute(
                    "UPDATE requests SET journal_eligible=0, status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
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
                recovered.append({
                    "request_id": str(qrow["request_id"]),
                    "session_id": str(qrow["session_id"]),
                    "previous_status": "queued",
                    "admitted_prompt": str(qrow["admitted_prompt"] or ""),
                    "updated_at": float(qrow["updated_at"] or now),
                    "outcome_unknown": False,
                    "acp_continuation": False,
                    "tool_receipts": [],
                })
            # In-flight tool approvals belong to a live turn's waiter in the previous process;
            # leaving them pending across a restart traps sessions in WAITING_APPROVAL forever.
            conn.execute(
                """UPDATE approvals
                   SET status = 'expired', decision = 'deny', note = 'gateway_restarted', resolved_at = ?
                   WHERE status = 'pending' AND tool_name != 'schedule-proposal'""",
                (now,),
            )
        return recovered

    def reconcile_stale_requests(self, *, max_age_s: float = 600.0) -> list[str]:
        """Mark abandoned 'running' or 'queued' requests older than ``max_age_s`` as interrupted."""
        cutoff = time.time() - max(1.0, float(max_age_s))
        now = time.time()
        reconciled: list[str] = []
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT request_id, session_id, status, result_json FROM requests WHERE status IN ('running', 'queued') AND updated_at < ?",
                (cutoff,),
            ).fetchall()
            for r in rows:
                rid = str(r["request_id"])
                prev_status = str(r["status"])
                saved = json.loads(r["result_json"])
                review = unknown_tool_outcome(saved)
                if review:
                    conn.execute(
                        "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                        (r["session_id"], review["content"], json.dumps({"request_id": rid, "verdict": review["verdict"]}), now),
                    )
                conn.execute(
                    "UPDATE requests SET journal_eligible=0, status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (
                        json.dumps({
                            **saved, "ok": False, "verdict": "interrupted",
                            "error": f"Reconciled stale {prev_status} request",
                            **(review or {}),
                        }),
                        now,
                        rid,
                    ),
                )
                reconciled.append(rid)
        return reconciled

    def save_tool_receipt(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT result_json, status FROM requests WHERE request_id = ?", (request_id,),
            ).fetchone()
            if row is None:  # Standalone turns need not have a durable request.
                return
            if row["status"] != "running":
                if receipt["status"] == "started":
                    raise StaleWriterError("Cannot dispatch tools for a settled request")
                return
            result = json.loads(row["result_json"])
            call_id = str(receipt.get("call_id") or "")
            if receipt["status"] == "started":
                # Pending calls outlive the rolling history of terminal receipts.
                if not call_id:
                    raise ValueError("A tool dispatch requires a call ID")
                result.setdefault("pending_tools", {})[call_id] = {
                    "tool": str(receipt.get("tool") or "tool")[:160], "step": receipt.get("step"),
                }
            else:
                pending = result.get("pending_tools", {})
                pending.pop(call_id, None)
                if not pending:
                    result.pop("pending_tools", None)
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

    def settle_request(
        self, request_id: str, status: str, result: Mapping[str, Any], *, journal_excluded: bool = False,
    ) -> None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT result_json, status FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            saved = json.loads(row["result_json"]) if row else {}
            settled = dict(result)
            review = unknown_tool_outcome(saved)
            if review:
                if status == "running":
                    raise StaleWriterError("Review unresolved tool effects before dispatch")
                status = "failed"
                settled = {**saved, **review}
            receipt = saved.get("acp_continuation")
            if receipt:
                if settled.get("ok") and settled.get("verdict") == "complete":
                    receipt["phase"] = "settled"
                settled["acp_continuation"] = receipt
            conn.execute(
                """UPDATE requests SET status = ?, result_json = ?, updated_at = ?,
                   journal_eligible = CASE WHEN ? THEN 0 ELSE journal_eligible END WHERE request_id = ?""",
                (status, json.dumps(settled, default=str), time.time(), journal_excluded, request_id),
            )

            # Replaying a settlement must not re-link work the owner removed.
            terminal = {"completed", "failed", "interrupted", "cancelled"}
            if row and row["status"] not in terminal and status in terminal:
                record_outcome(conn, request_id)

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
        expected_generation: int | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "approved" if decision.lower() in ("approve", "approved", "allow", "allow_session", "session", "allow_always", "always", "yes") else "denied"
        hub = self._generation_hub
        fence = hub is not None and status == "approved"
        guard = nullcontext()
        locked_sid: str | None = None
        if fence:
            # Lock order: generation_lock first, then the hub and store locks.
            pending = self.get_approval(approval_id)
            if pending is not None and pending["tool_name"] != "schedule-proposal":
                locked_sid = str(pending["session_id"] or "")
                guard = hub.generation_lock(locked_sid)
        with guard, self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND status = 'pending'", (approval_id,),
            ).fetchone()
            if row is None:
                return None
            if expected_generation is not None and (
                expected_generation <= 0 or int(row["execution_generation"] or 0) != int(expected_generation)
            ):
                return None
            if fence and row["tool_name"] != "schedule-proposal":
                if locked_sid is None or str(row["session_id"] or "") != locked_sid:
                    return None
                live_generation = hub.current_generation(locked_sid)
                if live_generation > 0 and live_generation != int(row["execution_generation"] or 0):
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
                    for field in ("completion", "missed_runs", "script", "scheduled_workspace", "scheduled_timezone"):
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

    def list_resolved_approvals(
        self, *, status: str | None = "approved", limit: int = 500,
    ) -> list[dict[str, Any]]:
        bounded = max(1, min(2000, int(limit)))
        with self._db._lock, self._db.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY COALESCE(resolved_at, created_at) DESC LIMIT ?",
                    (status, bounded),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status != 'pending' ORDER BY COALESCE(resolved_at, created_at) DESC LIMIT ?",
                    (bounded,),
                ).fetchall()
        return [dict(r) for r in rows]
