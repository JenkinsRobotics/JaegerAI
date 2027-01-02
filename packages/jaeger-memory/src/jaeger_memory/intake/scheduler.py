"""Intake scheduling: a short live poll plus an overnight, throttled, resumable backfill.

Both lanes respect the global intake pause and both are idempotent: a poll that
is interrupted at any point leaves either a committed batch (safe to re-read,
``items`` dedupes on ``item_id``) or an uncommitted one (nothing happened).
Backfill progress is persisted after every batch, so a Gateway restart resumes
from the stored cursor instead of restarting the history.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .actions import ActionSink
from .knowledge import KnowledgeWriter
from .readers.base import Batch, Reader
from .store import IntakeStore, TRIAGE_ERROR, TRIAGE_PENDING
from .triage import TriageEngine, TriageResult
import logging

logger = logging.getLogger(__name__)

#: Backfill order follows the spec: mail history first, then the rest.
BACKFILL_ORDER = ("mail", "messages", "calendar", "notes", "reminders", "documents", "desktop", "downloads", "nas_personal", "nas_robotics", "gdrive", "icloud", "onedrive", "ai_chats")


@dataclass
class SchedulerConfig:
    live_interval_s: float = 180.0  # 2-5 minutes per spec 4.7
    live_batch: int = 200
    backfill_batch: int = 200
    backfill_window: tuple[int, int] = (1, 6)  # local 01:00-06:00
    backfill_budget_s: float = 20.0  # throttle: stop a pass after this much wall time
    backfill_pause_s: float = 0.0
    triage_retry_batch: int = 25


@dataclass
class PollReport:
    source: str
    status: str = "ok"
    lane: str = "live"
    added: int = 0
    updated: int = 0
    triaged: int = 0
    actions: int = 0
    drafts: int = 0
    knowledge_writes: int = 0
    pending: int = 0
    indexed: int = 0
    note: str = ""
    cursor: Any = None
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "status": self.status,
            "lane": self.lane,
            "added": self.added,
            "updated": self.updated,
            "triaged": self.triaged,
            "actions": self.actions,
            "drafts": self.drafts,
            "knowledge_writes": self.knowledge_writes,
            "pending": self.pending,
            "indexed": self.indexed,
            "note": self.note,
            "cursor": self.cursor,
        }


class IntakeScheduler:
    """Drives readers → store → triage → actions/knowledge for the live and backfill lanes."""

    def __init__(
        self,
        store: IntakeStore,
        *,
        triage: TriageEngine | None = None,
        actions: ActionSink | None = None,
        knowledge: KnowledgeWriter | None = None,
        readers: Mapping[str, Reader] | None = None,
        index: Any = None,
        config: SchedulerConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._triage = triage
        self._actions = actions or ActionSink(store)
        self._knowledge = knowledge
        #: Optional ``KnowledgeIndex``: committed items are chunked and embedded right after triage.
        self._index = index
        self._readers: dict[str, Reader] = dict(readers or {})
        self.config = config or SchedulerConfig()
        self._clock = clock
        self._next_live_at = 0.0
        self._last_backfill_at = 0.0

    # ------------------------------------------------------------------ wiring
    def register(self, reader: Reader, *, source: str | None = None) -> None:
        key = source or getattr(reader, "source", "")
        if not key:
            raise ValueError("reader needs a source name")
        self._readers[key] = reader

    def reader(self, source: str) -> Reader | None:
        return self._readers.get(source)

    @property
    def store(self) -> IntakeStore:
        return self._store

    # ------------------------------------------------------------------ live lane
    def poll_live(self, *, source: str | None = None, now: float | None = None) -> list[PollReport]:
        """Poll every enabled source (or one) and process what arrived."""
        ts = float(now if now is not None else self._clock())
        reports: list[PollReport] = []
        if self._store.paused():
            return [PollReport(source or "*", status="paused", note="intake paused")]
        for name in self._enabled_order(source):
            reader = self._readers.get(name)
            if reader is None:
                continue
            reports.append(self._poll_one(name, reader, lane="live", limit=self.config.live_batch, now=ts))
        self._retry_pending(self.config.triage_retry_batch)
        self._next_live_at = ts + self.config.live_interval_s
        return reports

    def _enabled_order(self, only: str | None) -> list[str]:
        enabled = set(self._store.enabled_sources())
        if only:
            return [only] if only in enabled else []
        return [name for name in BACKFILL_ORDER if name in enabled]

    def _poll_one(self, name: str, reader: Reader, *, lane: str, limit: int, now: float, cursor: Any = None) -> PollReport:
        report = PollReport(source=name, lane=lane)
        # The initial list can go stale during a slow preceding source or probe.
        def revoked() -> bool:
            if self._store.paused() or not self._store.is_enabled(name):
                report.status = "skipped"
                report.note = "paused or disabled"
                return True
            return False

        if revoked():
            return report
        probe = reader.probe()
        if revoked():
            return report
        if probe != "ok":
            self._store.set_source_status(name, probe, error=f"{lane} probe: {probe}")
            report.status = probe
            report.note = f"source {probe}"
            return report
        cur = cursor if cursor is not None else None
        if cur is None:
            # Every poll after the first reads forward from the committed watermark;
            # only a lane with no watermark yet takes the reader's baseline below.
            cur = self._store.get_watermark(name, lane)
        if cur is None:
            # First poll for this lane: persist the baseline so the next poll reads forward.
            cur = dict(reader.init_cursor(lane))
            self._store.set_watermark(name, lane, cur)
            if lane == "backfill":
                self._store.set_backfill_progress(name, cursor=cur, done=0, total=self._safe_total(reader))
        if revoked():
            return report
        try:
            batch = reader.read(cursor=cur, lane=lane, limit=limit)
        except Exception as exc:  # noqa: BLE001 - a reader failure must never crash the gateway  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            self._store.set_source_status(name, "error", error=f"{type(exc).__name__}: {exc}"[:400])
            report.status = "error"
            report.note = f"reader raised {type(exc).__name__}"
            return report
        if revoked():
            return report
        if batch.status != "ok":
            self._store.set_source_status(name, batch.status, error=batch.note[:400])
            report.status = batch.status
            report.note = batch.note
            return report
        if lane == "backfill":
            for item in batch.items:
                item["lane"] = "backfill"
        try:
            result = self._store.commit_items(
                cursor=batch.next_cursor, items=batch.items, source=name, lane=lane, require_enabled=True
            )
        except PermissionError:
            report.status = "skipped"
            report.note = "Source authorization changed or mismatched"
            return report
        report.added, report.updated = result.added, result.updated
        report.cursor = batch.next_cursor
        self._store.set_source_status(name, "ok")
        report.status = "ok"
        if batch.items:
            processed = self._process(result.item_ids)
            report.triaged = processed["triaged"]
            report.actions = processed["actions"]
            report.drafts = processed["drafts"]
            report.knowledge_writes = processed["knowledge_writes"]
            report.pending = processed["pending"]
            report.indexed = self._index_items(result.item_ids)
        return report

    def _index_items(self, item_ids: Sequence[str]) -> int:
        """Embed freshly committed items; an index failure never breaks the poll (retry via index_pending)."""
        if self._index is None or not item_ids:
            return 0
        try:
            return int(self._index.index_items(item_ids).get("indexed", 0))
        except Exception:  # noqa: BLE001 - the index is local and retryable  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0

    # ------------------------------------------------------------------ processing
    def _process(self, item_ids: Sequence[str]) -> dict[str, int]:
        counts = {"triaged": 0, "actions": 0, "drafts": 0, "knowledge_writes": 0, "pending": 0}
        for item_id in item_ids:
            item = self._store.item(item_id)
            if not item:
                continue
            if self._knowledge is not None:
                try:
                    self._knowledge.record_identities(item)
                except Exception:  # noqa: BLE001 - identity bookkeeping must not break intake  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                    logger.debug("Suppressed exception", exc_info=True)
            if item.get("triage_state") not in (TRIAGE_PENDING, TRIAGE_ERROR):
                continue
            if self._triage is None:
                counts["pending"] += 1
                continue
            try:
                verdict: TriageResult = self._triage.triage_item(item)
            except Exception as exc:  # noqa: BLE001 - keep going; item stays pending  # health: allow JH003 -- boundary handler returns structured error without crashing caller
                self._store.mark_triage(item_id, TRIAGE_PENDING, payload={"error": f"{type(exc).__name__}"})
                counts["pending"] += 1
                continue
            item = self._store.item(item_id) or item
            if verdict.state == TRIAGE_PENDING:
                counts["pending"] += 1
                continue
            counts["triaged"] += 1
            payload = item.get("triage") or {}
            action = self._actions.apply(item, payload) if item.get("triage_state") == "action" else None
            if action is not None:
                counts["actions"] += 1
                if str(action.kind) == "reply" and self._draft_body(payload):
                    self._actions.create_reply_draft(item, self._draft_body(payload))
                    counts["drafts"] += 1
            if self._knowledge is not None:
                writes = self._knowledge.apply(item, payload).writes
                counts["knowledge_writes"] += sum(1 for w in writes if not w.skipped)
        return counts

    @staticmethod
    def _draft_body(payload: Mapping[str, Any]) -> str:
        action = payload.get("action") if isinstance(payload, Mapping) else None
        if isinstance(action, Mapping):
            body = str(action.get("draft") or action.get("reply") or "")
            if body:
                return body
        return ""

    def _retry_pending(self, limit: int) -> None:
        if self._triage is None:
            return
        try:
            pending = self._store.pending_items(limit)
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return
        if not pending:
            return
        ids = [str(p["item_id"]) for p in pending]
        self._process(ids)

    # ------------------------------------------------------------------ backfill lane
    def in_backfill_window(self, now: float | None = None) -> bool:
        ts = float(now if now is not None else self._clock())
        hour = time.localtime(ts).tm_hour
        start, end = self.config.backfill_window
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end  # window wrapping midnight

    def backfill_step(
        self,
        *,
        source: str | None = None,
        now: float | None = None,
        max_items: int | None = None,
        force: bool = False,
    ) -> list[PollReport]:
        """Run one throttled, resumable backfill pass (overnight window unless ``force``)."""
        ts = float(now if now is not None else self._clock())
        if self._store.paused():
            return [PollReport(source=source or "*", lane="backfill", status="paused", note="intake paused")]
        if not force and not self.in_backfill_window(ts):
            return [PollReport(source=source or "*", lane="backfill", status="skipped", note="outside backfill window")]
        budget = float(self.config.backfill_budget_s)
        deadline = time.monotonic() + budget
        reports: list[PollReport] = []
        remaining_items = int(max_items) if max_items is not None else 10**9
        for name in self._enabled_order(source):
            if remaining_items <= 0:
                break
            reader = self._readers.get(name)
            if reader is None:
                continue
            progress = self._store.get_backfill_progress(name)
            cursor = progress["cursor"] if progress else None
            batch_limit = min(self.config.backfill_batch, remaining_items)
            report = self._poll_one(
                name, reader, lane="backfill", limit=batch_limit, now=ts, cursor=cursor
            )
            report.lane = "backfill"
            remaining_items -= report.added + report.updated
            done = (progress["done"] if progress else 0) + report.added
            total = (progress["total"] if progress and progress["total"] else 0) or self._safe_total(reader)
            if report.status == "ok":
                self._store.set_backfill_progress(
                    name,
                    cursor=report.cursor,
                    done=done,
                    total=total,
                    finished=not report.cursor or report.added == 0,
                )
            reports.append(report)
            if time.monotonic() > deadline:
                break
        self._last_backfill_at = ts
        return reports

    @staticmethod
    def _safe_total(reader: Reader) -> int:
        try:
            return int(reader.total_estimate())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0

    # ------------------------------------------------------------------ one tick
    def tick(self, *, now: float | None = None) -> dict[str, Any]:
        """One scheduler iteration: live poll when due, backfill when in the window."""
        ts = float(now if now is not None else self._clock())
        out: dict[str, Any] = {"paused": self._store.paused(), "live": [], "backfill": []}
        if out["paused"]:
            return out
        if ts >= self._next_live_at:
            out["live"] = [r.as_dict() for r in self.poll_live(now=ts)]
        if self.in_backfill_window(ts) and ts >= self._last_backfill_at + self.config.backfill_pause_s:
            out["backfill"] = [r.as_dict() for r in self.backfill_step(now=ts)]
        return out

    def run_live_once(self, *, now: float | None = None) -> list[PollReport]:
        return self.poll_live(now=now)


__all__ = ["BACKFILL_ORDER", "IntakeScheduler", "PollReport", "SchedulerConfig"]
