"""Safe Gateway runtime controller for local-only Knowledge Intake & Commitments.

Wraps `jaeger_memory.intake.IntakeScheduler` with three hard safety invariants:
1. **SourceSwitches default OFF**: every source starts disabled; only explicit owner
   calls can enable a source.
2. **ResourceGovernor-aware**: yields immediately whenever E-Stop is latched or Tier 1
   `OWNER_WORK` is active, and gates overnight backfill on idle-life readiness.
3. **Local-only triage**: enforces `assert_local_model` (loopback Ollama only, zero
   cloud/hosted fallback) before initializing or invoking `TriageEngine`.

Also exposes `register_intake_tools()` for `intake_search` and `commitments_list`.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_memory.intake import (
    DEFAULT_HOST,
    DEFAULT_MODEL,
    DEFAULT_PORT,
    ActionSink,
    CloudModelRefused,
    IntakeStore,
    KnowledgeIndex,
    LocalModelClient,
    OllamaClient,
    SourceSwitches,
    TriageEngine,
    assert_local_model,
    format_citations,
)
from jaeger_memory.intake.scheduler import IntakeScheduler, SchedulerConfig

from ..tools import ToolRegFn

logger = logging.getLogger(__name__)

COMMITMENT_KINDS = ("promise", "deadline", "followup", "reply", "bill", "meeting")


def _as_str_list(value: Any) -> list[str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return parts or None
    if isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value if str(p).strip()]
        return parts or None
    return None


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            return dict(loaded) if isinstance(loaded, Mapping) else {}
        except ValueError as exc:
            logger.debug("Skipping malformed JSON payload in intake store: %s", exc)
            return {}
    return {}


class IntakeRuntimeService:
    """Gateway runtime controller for local-only IntakeScheduler, search, and commitments."""

    def __init__(
        self,
        *,
        store: IntakeStore | None = None,
        db_path: Path | str | None = None,
        state_dir: Path | str | None = None,
        governor: Any = None,
        board: Any = None,
        readers: Mapping[str, Any] | None = None,
        triage_model: str = DEFAULT_MODEL,
        triage_host: str = DEFAULT_HOST,
        triage_port: int = DEFAULT_PORT,
        triage_client: LocalModelClient | None = None,
        enable_triage: bool = True,
        embedder: Any = None,
        config: SchedulerConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        # Fail closed on cloud/hosted triage models or non-loopback endpoints immediately.
        validated_model = assert_local_model(triage_model, host=triage_host)
        if store is not None:
            self._store = store
        else:
            resolved_path = Path(db_path) if db_path is not None else (
                (Path(state_dir) / "intake" / "intake.sqlite3") if state_dir is not None else None
            )
            self._store = IntakeStore(resolved_path)

        self._governor = governor
        self._switches = SourceSwitches(self._store)
        self._index = KnowledgeIndex(self._store, embedder=embedder)
        self._triage_model = validated_model
        self._triage_host = triage_host
        if enable_triage:
            client = triage_client or OllamaClient(host=triage_host, port=triage_port, timeout=30.0)
            self._triage: TriageEngine | None = TriageEngine(
                self._store,
                client=client,
                model=validated_model,
            )
        else:
            self._triage = None

        self._actions = ActionSink(self._store, board=board, state_dir=state_dir)
        self._scheduler = IntakeScheduler(
            self._store,
            triage=self._triage,
            actions=self._actions,
            readers=readers,
            index=self._index,
            config=config,
            clock=clock,
        )
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_tick: dict[str, Any] = {}

    @property
    def store(self) -> IntakeStore:
        return self._store

    @property
    def switches(self) -> SourceSwitches:
        return self._switches

    @property
    def index(self) -> KnowledgeIndex:
        return self._index

    @property
    def scheduler(self) -> IntakeScheduler:
        return self._scheduler

    @property
    def triage_model(self) -> str:
        return self._triage_model

    # ------------------------------------------------------------------ switches (owner only)
    def set_source_enabled(self, source_id: str, enabled: bool, *, actor: str = "owner") -> dict[str, Any]:
        if actor != "owner":
            raise PermissionError("Only the owner may toggle intake source switches.")
        return self._switches.set_enabled(source_id, bool(enabled))

    def disable_all_sources(self) -> list[dict[str, Any]]:
        return self._switches.disable_all()

    def register_reader(self, reader: Any, *, source: str | None = None) -> None:
        self._scheduler.register(reader, source=source)

    # ------------------------------------------------------------------ ResourceGovernor gating
    def governor_allows(self, *, lane: str = "live") -> tuple[bool, str]:
        gov = self._governor
        if gov is None:
            return True, "no_governor"
        snap = gov.snapshot() if hasattr(gov, "snapshot") else {}
        if snap.get("estop_active"):
            return False, "estop_active"
        if int(snap.get("active_owner_runs") or 0) > 0:
            return False, "owner_work_active"
        if lane == "backfill" and hasattr(gov, "can_run_idle_life"):
            allowed, reason = gov.can_run_idle_life()
            if not allowed:
                return False, str(reason)
        return True, "allowed"

    # ------------------------------------------------------------------ execution
    def tick(self, *, now: float | None = None) -> dict[str, Any]:
        """Run one governor-aware scheduler tick (live poll when due, backfill only when idle)."""
        with self._lock:
            if self._store.paused():
                out = {"ran": False, "paused": True, "skipped_reason": "intake_paused", "live": [], "backfill": []}
                self._last_tick = out
                return out
            if self._switches.enabled_count() == 0:
                out = {"ran": False, "paused": False, "skipped_reason": "no_sources_enabled", "live": [], "backfill": []}
                self._last_tick = out
                return out
            live_ok, live_reason = self.governor_allows(lane="live")
            if not live_ok:
                out = {"ran": False, "paused": False, "skipped_reason": live_reason, "live": [], "backfill": []}
                self._last_tick = out
                return out

            live_reports = [r.as_dict() for r in self._scheduler.poll_live(now=now)]
            backfill_reports: list[dict[str, Any]] = []
            backfill_skipped = ""
            if self._scheduler.in_backfill_window(now):
                bf_ok, bf_reason = self.governor_allows(lane="backfill")
                if bf_ok:
                    backfill_reports = [r.as_dict() for r in self._scheduler.backfill_step(now=now)]
                else:
                    backfill_skipped = bf_reason

            out = {
                "ran": True,
                "paused": False,
                "skipped_reason": "",
                "backfill_skipped_reason": backfill_skipped,
                "live": live_reports,
                "backfill": backfill_reports,
            }
            self._last_tick = out
            return out

    def start_background(self, *, interval_s: float = 30.0) -> bool:
        """Start a daemon background loop polling `tick()` safely without blocking the Gateway."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            wait_s = max(0.05, float(interval_s))

            def _loop() -> None:
                while not self._stop_event.is_set():
                    try:
                        self.tick()
                    except Exception:
                        logger.exception("IntakeRuntimeService background tick failed")
                    self._stop_event.wait(wait_s)

            self._thread = threading.Thread(target=_loop, name="jaeger-intake-scheduler", daemon=True)
            self._thread.start()
            return True

    def stop(self, *, timeout_s: float | None = 2.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)
        self._thread = None

    def close(self) -> None:
        self.stop()
        self._store.close()

    def status(self) -> dict[str, Any]:
        store_status = self._store.status()
        live_ok, live_reason = self.governor_allows(lane="live")
        return {
            "ok": True,
            "local_only": True,
            "triage_model": self._triage_model,
            "triage_host": self._triage_host,
            "enabled_count": self._switches.enabled_count(),
            "background_running": bool(self._thread is not None and self._thread.is_alive()),
            "governor_live_allowed": live_ok,
            "governor_reason": live_reason,
            "last_tick": dict(self._last_tick),
            "intake": store_status,
        }

    # ------------------------------------------------------------------ query APIs
    def search(
        self,
        query: str,
        *,
        sources: Sequence[str] | str | None = None,
        people: Sequence[str] | str | None = None,
        since: float | str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        clean = str(query or "").strip()
        if not clean:
            return {"ok": False, "error": "query is required", "results": [], "citations": []}
        cap = max(1, min(int(limit or 10), 50))
        hits = self._index.search(
            clean,
            sources=_as_str_list(sources),
            people=_as_str_list(people),
            since=since,
            limit=cap,
        )
        return {
            "ok": True,
            "local_only": True,
            "query": clean,
            "mode": getattr(self._index, "last_query_mode", "lexical"),
            "count": len(hits),
            "results": [hit.as_dict() for hit in hits],
            "citations": format_citations(hits),
        }

    def list_commitments(
        self,
        *,
        kinds: Sequence[str] | str | None = None,
        status: str | None = "proposed",
        include_drafts: bool = True,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List commitments, promises, deadlines, bills, and pending reply drafts from local intake."""
        cap = max(1, min(int(limit or 50), 200))
        wanted_kinds = [k.lower() for k in (_as_str_list(kinds) or list(COMMITMENT_KINDS))]
        clauses = ["1=1"]
        params: list[Any] = []
        if wanted_kinds:
            placeholders = ", ".join("?" for _ in wanted_kinds)
            clauses.append(f"LOWER(a.kind) IN ({placeholders})")
            params.extend(wanted_kinds)
        if status and str(status).strip().lower() != "all":
            clauses.append("LOWER(a.status) = LOWER(?)")
            params.append(str(status).strip())
        params.append(cap)

        sql = (
            "SELECT a.action_id, a.item_id, a.kind, a.status, a.board_item_id, a.payload_json, a.created_at, "
            "i.source, i.title, i.link, i.triage_json "
            "FROM actions a LEFT JOIN items i ON i.item_id = a.item_id "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY a.created_at DESC LIMIT ?"
        )
        rows = self._store.fetch_all(sql, params)
        commitments: list[dict[str, Any]] = []
        for row in rows:
            action_payload = _parse_json_dict(row.get("payload_json"))
            triage_payload = _parse_json_dict(row.get("triage_json"))
            triage_action = triage_payload.get("action") if isinstance(triage_payload.get("action"), Mapping) else {}
            summary = str(
                action_payload.get("summary")
                or triage_action.get("summary")
                or row.get("title")
                or ""
            ).strip()
            due = action_payload.get("due") or triage_action.get("due")
            commitments.append(
                {
                    "action_id": str(row.get("action_id") or ""),
                    "item_id": str(row.get("item_id") or ""),
                    "kind": str(row.get("kind") or ""),
                    "status": str(row.get("status") or ""),
                    "title": str(row.get("title") or ""),
                    "summary": summary,
                    "due": due,
                    "source": str(row.get("source") or ""),
                    "link": str(row.get("link") or ""),
                    "board_item_id": row.get("board_item_id"),
                    "created_at": row.get("created_at"),
                }
            )

        drafts: list[dict[str, Any]] = []
        if include_drafts:
            for d in self._store.list_drafts(status="draft")[:cap]:
                drafts.append(
                    {
                        "draft_id": str(d.get("draft_id") or ""),
                        "item_id": str(d.get("item_id") or ""),
                        "channel": str(d.get("channel") or ""),
                        "recipient": str(d.get("recipient") or ""),
                        "subject": d.get("subject"),
                        "status": str(d.get("status") or "draft"),
                        "created_at": d.get("created_at"),
                    }
                )

        return {
            "ok": True,
            "local_only": True,
            "enabled_sources_count": self._switches.enabled_count(),
            "count": len(commitments),
            "commitments": commitments,
            "drafts_count": len(drafts),
            "drafts": drafts,
        }


def register_intake_tools(
    runtime: Any,
    reg: ToolRegFn,
    *,
    intake_service: IntakeRuntimeService | None = None,
) -> None:
    """Register `intake_search` and `commitments_list` agent tools backed by local IntakeRuntimeService."""
    lock = threading.Lock()
    holder: dict[str, IntakeRuntimeService | None] = {"svc": intake_service}

    def _service() -> IntakeRuntimeService:
        existing = getattr(runtime, "intake_service", None) or holder["svc"]
        if existing is not None:
            return existing
        with lock:
            if holder["svc"] is None:
                holder["svc"] = IntakeRuntimeService(
                    state_dir=getattr(runtime, "state_dir", None),
                    db_path=os.environ.get("JAEGER_INTAKE_DB") or None,
                    governor=getattr(runtime, "governor", None),
                    board=getattr(runtime, "task_board", None),
                    enable_triage=False,
                )
            return holder["svc"]

    reg(
        "intake_search",
        "Search local knowledge intake (indexed mail, messages, calendar, notes, documents, and local wiki) with source citations. Local-only, zero cloud fallback.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "sources": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional source kinds filter (e.g. mail, notes, documents, calendar)",
                },
                "people": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional people filter",
                },
                "since": {"type": "string", "description": "Optional ISO date or unix timestamp lower bound"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: _service().search(
            str(args.get("query") or ""),
            sources=args.get("sources"),
            people=args.get("people"),
            since=args.get("since"),
            limit=int(args.get("limit") or 10),
        ),
        read_only=True,
        source="jaeger-memory",
    )

    reg(
        "commitments_list",
        "List open commitments, promises, deadlines, bills, follow-ups, and pending reply drafts tracked in local knowledge intake.",
        {
            "type": "object",
            "properties": {
                "kinds": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Filter commitment kinds (promise, deadline, followup, reply, bill, meeting)",
                },
                "status": {
                    "type": "string",
                    "default": "proposed",
                    "description": "Filter status (proposed, done, dismissed, or all)",
                },
                "include_drafts": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 200},
            },
        },
        lambda args: _service().list_commitments(
            kinds=args.get("kinds"),
            status=str(args.get("status") or "proposed"),
            include_drafts=bool(args.get("include_drafts", True)),
            limit=int(args.get("limit") or 50),
        ),
        read_only=True,
        source="jaeger-memory",
    )


__all__ = [
    "COMMITMENT_KINDS",
    "CloudModelRefused",
    "IntakeRuntimeService",
    "register_intake_tools",
]
