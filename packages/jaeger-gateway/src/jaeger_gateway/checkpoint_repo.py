"""Smart session checkpoints and rolling context boundary repository."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Sequence
from typing import Any, Mapping

from .checkpoints import build_heuristic_checkpoints
from .store_db import MAIN_CHAT_SESSION_ID, StoreDatabase
import logging
logger = logging.getLogger(__name__)


class CheckpointRepository:
    """SQLite WAL repository for smart checkpoints and non-destructive context resets."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db

    @staticmethod
    def extract_topic_bullets(
        conn: sqlite3.Connection,
        session_id: str,
        *,
        after_id: int,
        upto_id: int,
        max_items: int = 6,
    ) -> list[str]:
        """Extract concise user-intent topic snippets (never old assistant refusal walls)."""
        if upto_id <= after_id:
            return []
        rows = conn.execute(
            """SELECT content FROM messages
               WHERE session_id = ? AND role = 'user' AND id > ? AND id <= ?
               ORDER BY id DESC LIMIT ?""",
            (session_id, after_id, upto_id, max_items * 3),
        ).fetchall()
        topics: list[str] = []
        seen: set[str] = set()
        for r in reversed(rows):
            raw = " ".join(str(r["content"] or "").split()).strip()
            if not raw or raw.startswith(("/reset", "/health")):
                continue
            snippet = raw[:140] + ("…" if len(raw) > 140 else "")
            key = snippet.lower()
            if key not in seen:
                seen.add(key)
                topics.append(snippet)
        return topics[-max_items:]

    @staticmethod
    def merge_rolling_digest(existing: Any, additions: Sequence[str], *, cap: int = 8) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        prior = existing if isinstance(existing, list) else []
        for item in [*prior, *additions]:
            text = " ".join(str(item or "").split()).strip()
            if not text:
                continue
            key = text.lower()
            if key not in seen:
                seen.add(key)
                merged.append(text[:160])
        return merged[-cap:]

    def get_session_checkpoints(self, session_id: str) -> dict[str, Any]:
        """Return persisted smart checkpoints for `session_id`, bootstrapping from SQLite history if needed."""
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": "", "checkpoints": [], "total_messages": 0}
            meta = json.loads(row["metadata_json"] or "{}")
            stored = meta.get("smart_checkpoints")
            active_project = str(meta.get("active_project") or "")
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ? AND role IN ('user','assistant')",
                (session_id,),
            ).fetchone()
            total_messages = int(count_row["cnt"]) if count_row else 0
            if isinstance(stored, list) and stored:
                return {
                    "active_project": active_project,
                    "checkpoints": stored,
                    "total_messages": total_messages,
                }
            msg_rows = conn.execute(
                "SELECT id, role, content, created_at FROM messages WHERE session_id = ? AND role IN ('user','assistant') ORDER BY id ASC",
                (session_id,),
            ).fetchall()
            msgs = [dict(r) for r in msg_rows]
            built = build_heuristic_checkpoints(msgs)
            meta["smart_checkpoints"] = built["checkpoints"]
            meta["active_project"] = built["active_project"]
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": built["active_project"],
                "checkpoints": built["checkpoints"],
                "total_messages": total_messages,
            }

    def save_session_checkpoints(
        self,
        session_id: str,
        *,
        checkpoints: list[dict[str, Any]],
        active_project: str = "",
    ) -> dict[str, Any]:
        """Persist smart checkpoints while preserving any user-pinned checkpoints."""
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": active_project, "checkpoints": checkpoints}
            meta = json.loads(row["metadata_json"] or "{}")
            existing = meta.get("smart_checkpoints") if isinstance(meta.get("smart_checkpoints"), list) else []
            pinned_map = {
                int(c["message_id"]): dict(c)
                for c in existing
                if isinstance(c, dict) and c.get("pinned") and int(c.get("message_id") or 0) > 0
            }
            merged: dict[int, dict[str, Any]] = {}
            for c in checkpoints:
                if not isinstance(c, dict):
                    continue
                mid = int(c.get("message_id") or 0)
                if mid > 0:
                    merged[mid] = dict(c)
            merged.update(pinned_map)
            final_list = [merged[k] for k in sorted(merged.keys())]
            meta["smart_checkpoints"] = final_list
            if active_project:
                meta["active_project"] = active_project[:60]
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": str(meta.get("active_project") or ""),
                "checkpoints": final_list,
            }

    def toggle_checkpoint_pin(
        self,
        session_id: str,
        *,
        message_id: int,
        title: str = "",
        project: str = "",
        summary: str = "",
        pinned: bool | None = None,
    ) -> dict[str, Any]:
        """Pin/keep, unpin, or edit a smart checkpoint on `session_id`."""
        mid = int(message_id)
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": "", "checkpoints": []}
            meta = json.loads(row["metadata_json"] or "{}")
            items = list(meta.get("smart_checkpoints") or []) if isinstance(meta.get("smart_checkpoints"), list) else []
            found = None
            for it in items:
                if isinstance(it, dict) and int(it.get("message_id") or 0) == mid:
                    found = it
                    break
            if found is not None:
                new_pin = (not bool(found.get("pinned"))) if pinned is None else bool(pinned)
                found["pinned"] = new_pin
                if new_pin:
                    found["auto"] = False
                if title.strip():
                    found["title"] = title.strip()[:80]
                if project.strip():
                    found["project"] = project.strip()[:40]
                if summary.strip():
                    found["summary"] = summary.strip()[:160]
            else:
                new_pin = True if pinned is None else bool(pinned)
                items.append({
                    "id": f"cp_{mid}",
                    "message_id": mid,
                    "title": (title.strip() or f"Checkpoint #{mid}")[:80],
                    "project": (project.strip() or str(meta.get("active_project") or "Pinned"))[:40],
                    "summary": summary.strip()[:160],
                    "turns": 1,
                    "pinned": new_pin,
                    "auto": not new_pin,
                    "created_at": time.time(),
                })
            items.sort(key=lambda c: int(c.get("message_id") or 0))
            meta["smart_checkpoints"] = items
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": str(meta.get("active_project") or ""),
                "checkpoints": items,
            }

    def reset_session_context(
        self,
        session_id: str,
        *,
        reason: str = "owner_requested",
        runtime_signature: Mapping[str, Any] | None = None,
        upto_id: int | None = None,
    ) -> dict[str, Any]:
        """Mark a non-destructive context boundary for ``session_id``."""
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                if session_id == MAIN_CHAT_SESSION_ID:
                    conn.execute(
                        """INSERT OR IGNORE INTO sessions(
                            session_id, title, workspace, status, metadata_json, created_at, updated_at
                        ) VALUES (?, 'Jaeger Chat', '', 'idle', '{}', ?, ?)""",
                        (MAIN_CHAT_SESSION_ID, now, now),
                    )
                    meta: dict[str, Any] = {}
                else:
                    raise KeyError(f"session not found: {session_id}")
            else:
                meta = json.loads(row["metadata_json"] or "{}")
            max_row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id, COUNT(*) AS total FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            max_id = int(max_row["max_id"] or 0)
            target_id = min(max_id, int(upto_id)) if upto_id is not None else max_id
            total_messages = int(max_row["total"] or 0)
            prev_reset = int(meta.get("context_reset_after_id") or 0)
            reset_count = int(meta.get("context_reset_count") or 0) + 1
            if reason == "fresh_session":
                meta["rolling_digest"] = []
                meta.pop("compaction_handoff", None)
                meta.pop("preserved_invariants", None)
            else:
                new_topics = self.extract_topic_bullets(conn, session_id, after_id=prev_reset, upto_id=target_id)
                meta["rolling_digest"] = self.merge_rolling_digest(meta.get("rolling_digest"), new_topics)
            meta["context_reset_after_id"] = target_id
            meta["context_reset_at"] = now
            meta["context_reset_reason"] = str(reason or "owner_requested")[:120]
            meta["context_reset_count"] = reset_count
            if runtime_signature is not None:
                meta["last_runtime_signature"] = dict(runtime_signature)
            conn.execute(
                "UPDATE sessions SET metadata_json = ?, status = 'idle', updated_at = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), now, session_id),
            )
        return {
            "ok": True,
            "session_id": session_id,
            "context_reset_after_id": target_id,
            "previous_reset_after_id": prev_reset,
            "archived_messages_preserved": total_messages,
            "context_reset_count": reset_count,
            "rolling_digest": list(meta["rolling_digest"]),
            "reset_at": now,
            "reason": meta["context_reset_reason"],
        }

    def sync_single_thread_context(
        self,
        session_id: str,
        *,
        runtime_signature: Mapping[str, Any],
        idle_gap_s: float = 14400.0,
        current_prompt: str | None = None,
        legacy_rollover_threshold: int = 24,
    ) -> dict[str, Any]:
        """Automatically keep a single continuous chat thread fresh without manual `/reset`."""
        now = time.time()
        sig = dict(runtime_signature)
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {
                    "reset_after_id": 0,
                    "rolling_digest": [],
                    "auto_rolled": False,
                    "reason": None,
                }
            meta = json.loads(row["metadata_json"] or "{}")
            reset_after = max(0, int(meta.get("context_reset_after_id") or 0))
            last_sig = meta.get("last_runtime_signature")
            digest = list(meta.get("rolling_digest") or []) if isinstance(meta.get("rolling_digest"), list) else []

            recent_rows = conn.execute(
                """SELECT id, role, content, created_at FROM messages
                   WHERE session_id = ? AND id > ?
                   ORDER BY id DESC LIMIT 3""",
                (session_id, reset_after),
            ).fetchall()
            prior_row = None
            skipped_current = False
            for r in recent_rows:
                if (
                    not skipped_current
                    and current_prompt is not None
                    and r["role"] == "user"
                    and r["content"] == current_prompt
                ):
                    skipped_current = True
                    continue
                prior_row = r
                break

            if prior_row is None:
                if last_sig != sig:
                    meta["last_runtime_signature"] = sig
                    conn.execute(
                        "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                        (json.dumps(meta, default=str), session_id),
                    )
                return {
                    "reset_after_id": reset_after,
                    "rolling_digest": digest,
                    "auto_rolled": False,
                    "reason": None,
                }

            prior_id = int(prior_row["id"])
            prior_ts = float(prior_row["created_at"] or 0.0)
            active_prior_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_id = ? AND id > ? AND id <= ?",
                    (session_id, reset_after, prior_id),
                ).fetchone()[0]
            )

            roll_reason: str | None = None
            if isinstance(last_sig, dict) and last_sig:
                if (
                    last_sig.get("autonomy_mode") != sig.get("autonomy_mode")
                    or last_sig.get("sandbox") != sig.get("sandbox")
                ):
                    roll_reason = "auto_mode_change"
                elif idle_gap_s > 0 and prior_ts > 0 and (now - prior_ts) >= float(idle_gap_s):
                    roll_reason = "auto_idle_gap"
            elif active_prior_count >= max(1, int(legacy_rollover_threshold)):
                roll_reason = "auto_legacy_rollover"

            if roll_reason is not None:
                new_topics = self.extract_topic_bullets(conn, session_id, after_id=reset_after, upto_id=prior_id)
                digest = self.merge_rolling_digest(digest, new_topics)
                meta["rolling_digest"] = digest
                meta["context_reset_after_id"] = prior_id
                meta["context_reset_at"] = now
                meta["context_reset_reason"] = roll_reason
                meta["context_reset_count"] = int(meta.get("context_reset_count") or 0) + 1
                meta["last_runtime_signature"] = sig
                conn.execute(
                    "UPDATE sessions SET metadata_json = ?, updated_at = ? WHERE session_id = ?",
                    (json.dumps(meta, default=str), now, session_id),
                )
                return {
                    "reset_after_id": prior_id,
                    "rolling_digest": digest,
                    "auto_rolled": True,
                    "reason": roll_reason,
                }

            if last_sig != sig:
                meta["last_runtime_signature"] = sig
                conn.execute(
                    "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                    (json.dumps(meta, default=str), session_id),
                )
            return {
                "reset_after_id": reset_after,
                "rolling_digest": digest,
                "auto_rolled": False,
                "reason": None,
            }

    def get_rolling_digest(self, session_id: str) -> list[str]:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return []
        meta = json.loads(row["metadata_json"] or "{}")
        raw = meta.get("rolling_digest")
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def get_context_reset_after_id(self, session_id: str) -> int:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return 0
        meta = json.loads(row["metadata_json"] or "{}")
        try:
            return max(0, int(meta.get("context_reset_after_id") or 0))
        except (TypeError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
            return 0

    def count_messages_since_reset(self, session_id: str) -> dict[str, int]:
        reset_after = self.get_context_reset_after_id(session_id)
        with self._db._lock, self._db.connect() as conn:
            total = int(
                conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
            )
            active = int(
                conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_id = ? AND id > ?",
                    (session_id, reset_after),
                ).fetchone()[0]
            )
        return {"total_messages": total, "active_context_messages": active, "reset_after_id": reset_after}
