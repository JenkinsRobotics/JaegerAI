"""Durable human questions scoped to one Gateway execution generation."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Mapping

from pydantic import ValidationError
from jaeger_contracts import ToolResult
from jaeger_tools import ToolSpec

from .contracts.base import ContractValidationError
from .contracts.canonical import RequestRespondParams
from .contracts.server_requests import ClarifyRequestParams, ClarifyRequestResult
from .store_db import StoreDatabase


logger = logging.getLogger(__name__)


class Clarifications:
    def __init__(self, db: StoreDatabase) -> None:
        self._db = db
        self._changed = threading.Condition()
        self._worker_requests: dict[str, Any] = {}
        with self._db._lock, self._db.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS clarifications (
                    prompt_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
                    generation INTEGER NOT NULL, question_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    answer_json TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS clarifications_open ON clarifications(session_id, status)")

    @staticmethod
    def _coerce_options(raw_options: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_options, (list, tuple)):
            return []
        coerced: list[dict[str, Any]] = []
        used_ids: set[str] = set()
        for idx, item in enumerate(raw_options):
            if isinstance(item, str):
                raw_label = item.strip()
                if not raw_label:
                    continue
                rec = False
                m_rec = re.match(r"^\(recommended\)\s*(.+)$", raw_label, flags=re.IGNORECASE)
                if m_rec:
                    rec = True
                    raw_label = m_rec.group(1).strip()
                opt_id = f"opt_{idx + 1}"
                while opt_id in used_ids:
                    opt_id = f"{opt_id}_{idx + 1}"
                used_ids.add(opt_id)
                coerced.append({"id": opt_id, "label": raw_label, "description": "", "recommended": rec})
            elif isinstance(item, Mapping):
                entry = dict(item)
                raw_label = str(entry.get("label") or entry.get("title") or "").strip()
                rec = bool(entry.get("recommended", False))
                m_rec = re.match(r"^\(recommended\)\s*(.+)$", raw_label, flags=re.IGNORECASE)
                if m_rec:
                    rec = True
                    raw_label = m_rec.group(1).strip()
                raw_id = str(entry.get("id") or "").strip()
                if not raw_id and raw_label:
                    slug = re.sub(r"[^a-z0-9]+", "_", raw_label.lower()).strip("_")[:32]
                    raw_id = slug or f"opt_{idx + 1}"
                    if raw_id in used_ids:
                        raw_id = f"{raw_id}_{idx + 1}"
                if raw_id:
                    used_ids.add(raw_id)
                coerced.append({
                    "id": raw_id,
                    "label": raw_label,
                    "description": str(entry.get("description") or ""),
                    "recommended": rec,
                })
            else:
                coerced.append(item)  # Let Pydantic reject malformed types cleanly
        return coerced

    def open(self, session_id: str, generation: int, args: Mapping[str, Any], *, timeout_s: int = 120, worker: Any = None) -> dict[str, Any]:
        values = {key: args[key] for key in ("question", "options", "multi_select", "allow_freeform") if key in args}
        if "options" in values and isinstance(values["options"], (list, tuple)):
            values["options"] = self._coerce_options(values["options"])
        prefix = "clarify_worker_" if worker else "clarify_"
        if worker and isinstance(values.get("question"), str) and values["question"].strip():
            values["question"] = f"{worker.label} {values['question']}"
        prompt = ClarifyRequestParams.model_validate({
            **values, "prompt_id": f"{prefix}{uuid.uuid4().hex}", "session_id": session_id,
            "execution_generation": generation, "timeout_s": timeout_s,
        })
        ids = [option.id for option in prompt.options]
        if (generation < 1 or not prompt.question.strip() or len(prompt.question) > 2000
                or len(ids) > 12 or len(set(ids)) != len(ids) or (not ids and not prompt.allow_freeform)
                or any(not option.id.strip() or len(option.id) > 64 or not option.label.strip()
                       or len(option.label) > 200 or len(option.description) > 400 for option in prompt.options)):
            raise ValueError("Clarification requires a question and distinct, nonempty choices or free text.")
        now = time.time()
        data = prompt.model_dump(mode="json")
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                "INSERT INTO clarifications(prompt_id,session_id,generation,question_json,created_at,expires_at) VALUES(?,?,?,?,?,?)",
                (prompt.prompt_id, session_id, generation, json.dumps(data), now, now + timeout_s),
            )
        if worker:
            with self._changed:
                self._worker_requests[prompt.prompt_id] = worker
        return self._entry(data, now)

    def current(self, prompt_id: str, session_id: str, generation: int, active_generation: int) -> bool:
        if not prompt_id.startswith("clarify_worker_"):
            return generation == active_generation
        with self._changed:
            worker = self._worker_requests.get(prompt_id)
        return bool(
            worker and worker.origin.session_id == session_id
            and worker.origin.generation == generation and not worker.has_abort()
        )

    @staticmethod
    def _entry(prompt: dict[str, Any], created_at: float) -> dict[str, Any]:
        return {"kind": "clarify", "prompt_id": prompt["prompt_id"], "session_id": prompt["session_id"],
                "execution_generation": prompt["execution_generation"], "created_at": created_at,
                "approval": None, "clarify": prompt}

    def pending(self, session_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT question_json, created_at FROM clarifications WHERE session_id = ? "
                                "AND status = 'pending' AND expires_at > ? ORDER BY created_at", (session_id, time.time())).fetchall()
        return [self._entry(json.loads(row["question_json"]), row["created_at"]) for row in rows]

    def get(self, prompt_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM clarifications WHERE prompt_id = ?", (prompt_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _answer(question: dict[str, Any], payload: Mapping[str, Any]) -> dict[str, Any]:
        answer = ClarifyRequestResult.model_validate(payload)
        ids, text = answer.selected_ids, answer.freeform_text.strip()
        allowed = {item["id"] for item in question["options"]}
        if (not ids and not text) or not set(ids) <= allowed or len(ids) != len(set(ids)):
            raise ValueError("Choose a listed answer or enter a response.")
        if len(ids) > 1 and not question["multi_select"]:
            raise ValueError("This question accepts one choice.")
        if text and (not question["allow_freeform"] or len(text) > 4000):
            raise ValueError("This question does not accept that free-text response.")
        return {"selected_ids": sorted(ids), "freeform_text": text}

    def respond(self, prompt_id: str, payload: Mapping[str, Any]) -> str:
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM clarifications WHERE prompt_id = ?", (prompt_id,)).fetchone()
            if row is None:
                return "not_found"
            if row["status"] not in ("pending", "answered"):
                return row["status"]
            if row["status"] == "pending" and row["expires_at"] <= time.time():
                return "expired"
            answer = self._answer(json.loads(row["question_json"]), payload)
            if row["status"] == "answered":
                return "answered" if json.loads(row["answer_json"]) == answer else "already_answered"
            conn.execute("UPDATE clarifications SET status = 'answered', answer_json = ? WHERE prompt_id = ?",
                         (json.dumps(answer), prompt_id))
        with self._changed:
            self._changed.notify_all()
        return "answered"

    def cancel(self, prompt_id: str, reason: str) -> None:
        with self._changed:
            self._worker_requests.pop(prompt_id, None)
        with self._db._lock, self._db.connect() as conn:
            conn.execute("UPDATE clarifications SET status = ? WHERE prompt_id = ? AND status = 'pending'", (reason, prompt_id))

    def recover(self) -> None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute("UPDATE clarifications SET status = 'interrupted' WHERE status = 'pending'")

    def wait(self, prompt_id: str, mailbox: Any) -> dict[str, Any]:
        with self._changed:
            while True:
                row = self.get(prompt_id)
                if row is None:
                    return {"ok": False, "error": "Clarification was removed."}
                if mailbox.has_abort():
                    self.cancel(prompt_id, "cancelled")
                    return {"ok": False, "error": "Clarification cancelled."}
                if row["status"] == "answered":
                    answer = json.loads(row["answer_json"])
                    labels = {option["id"]: option["label"] for option in json.loads(row["question_json"])["options"]}
                    return {"ok": True, **answer, "selected_labels": [labels[value] for value in answer["selected_ids"]]}
                remaining = row["expires_at"] - time.time()
                if remaining <= 0 or row["status"] != "pending":
                    self.cancel(prompt_id, "expired")
                    return {"ok": False, "error": "Clarification is no longer pending."}
                self._changed.wait(min(remaining, 0.25))


def ask_user(runtime: Any, args: Mapping[str, Any], *, worker: Any = None) -> dict[str, Any]:
    from jaeger_loop import pause_active_liveness_watchdog
    from .coordinator import ACTIVE_RUN_CONTEXT
    from .stream import StaleWriterError

    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    session_id = str(ctx.get("session_id") or "")
    generation = int(ctx.get("generation") or 0)
    if worker:
        if worker.has_abort():
            return {"ok": False, "error": "This worker no longer has an active owner chat."}
        session_id, generation = worker.origin.session_id, worker.origin.generation
        mailbox = worker
    else:
        mailbox = runtime.coordinator.get_active_mailbox(session_id)
        if not ctx.get("owner_local") or not session_id or not generation or mailbox is None:
            return {"ok": False, "error": "Clarification requires an active local owner turn."}
    try:
        entry = runtime.store.clarifications.open(session_id, generation, args, worker=worker)
    except (ValidationError, ValueError):
        return {"ok": False, "error": "Provide a question with distinct options or allow free text."}
    prompt_id = entry["prompt_id"]
    event_generation = None if worker else generation
    try:
        runtime.hub.publish(session_id, "clarification.requested", {"prompt": entry}, generation=event_generation)
        with pause_active_liveness_watchdog():
            return runtime.store.clarifications.wait(prompt_id, mailbox)
    except StaleWriterError:
        return {"ok": False, "error": "This turn was superseded."}
    finally:
        runtime.store.clarifications.cancel(prompt_id, "cancelled")
        try:
            runtime.hub.publish(session_id, "clarification.closed", {"prompt_id": prompt_id}, generation=event_generation)
        except StaleWriterError:
            logger.debug("Clarification %s closed after the turn was superseded", prompt_id)


def respond_to_clarification(store: Any, coordinator: Any, params: RequestRespondParams, *, owner_local: bool) -> dict[str, Any]:
    row = store.clarifications.get(params.prompt_id) if owner_local else None
    status = "not_found"
    if row is not None:
        if row["session_id"] != params.session_id:
            status = "session_mismatch"
        elif row["generation"] != params.execution_generation:
            status = "stale_generation"
        elif row["status"] == "pending" and not store.clarifications.current(
            params.prompt_id, params.session_id, params.execution_generation,
            coordinator.active_generation(params.session_id),
        ):
            status = "stale_generation"
        else:
            try:
                status = store.clarifications.respond(params.prompt_id, params.payload)
            except ValueError as exc:
                raise ContractValidationError(4001, "Invalid clarification response.", field_path="payload") from exc
    return {"ok": status == "answered", "prompt_id": params.prompt_id, "status": status}



def clarification_tool_result(runtime: Any, args: Mapping[str, Any], *, worker: Any = None) -> ToolResult:
    answer = ask_user(runtime, args, worker=worker)
    if not answer["ok"]:
        return ToolResult("ask_user", False, error=answer["error"])
    return ToolResult("ask_user", True, output=json.dumps(answer, ensure_ascii=False))


def register_clarification_tool(runtime: Any) -> None:
    def handle(args: Mapping[str, Any]) -> ToolResult:
        return clarification_tool_result(runtime, args)

    runtime.tools.register(ToolSpec(
        name="ask_user",
        description=(
            "Ask the local user a concise clickable multiple-choice or free-text question when genuinely blocked on an "
            "ambiguous requirement. Put a recommended choice first (`recommended: true`). Never ask for secrets or tool approval."
        ),
        schema={"type": "object", "properties": {
            "question": {"type": "string", "description": "Concise question for the user."},
            "options": {"type": "array", "items": {"type": "object", "properties": {
                "id": {"type": "string"},
                "label": {"type": "string"},
                "description": {"type": "string"},
                "recommended": {"type": "boolean"},
            }, "required": ["id", "label"]}},
            "multi_select": {"type": "boolean"},
            "allow_freeform": {"type": "boolean"},
        }, "required": ["question"]},
        handler=handle, read_only=True, tier="read_only", source="jaeger-gateway",
    ))
