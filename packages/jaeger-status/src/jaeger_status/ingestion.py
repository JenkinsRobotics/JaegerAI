"""Event-bus and receipt-file evidence ingestion for jaeger-status.

Consumes typed ``EventEnvelope`` messages from any ``EventBusPort`` via
``subscribe`` and cursor-based ``history(session_id, since_seq=cursor)``
replay. Strictly stdlib + ``jaeger-contracts`` only — no background threads,
no timers, and no direct imports of ``jaeger_events``.

Invariant: a claim without a concrete receipt creates zero evidence.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jaeger_contracts import (
    EventBusPort,
    EventEnvelope,
    Evidence,
    EvidenceKind,
    EvidenceOutcome,
)

from .graph import ModuleGraph
from .ledger import EvidenceLedger

logger = logging.getLogger(__name__)

_ASSIGNMENT_EVENTS = frozenset(
    {
        "assignment.wake",
        "assignment.result",
        "subagent.completed",
        "subagent.failed",
        "subagent.report",
    }
)
_TASK_BOARD_EVENTS = frozenset(
    {
        "board.settled",
        "task_board.result",
    }
)
_TURN_VERIFICATION_EVENTS = frozenset(
    {
        "turn.verification_receipt",
        "chat.turn_completed",
        "loop.turn.verification_receipt",
    }
)
_SELF_REPAIR_EVENTS = frozenset(
    {
        "self_repair.completed",
        "self_repair.rolled_back",
    }
)
_READINESS_EVENTS = frozenset(
    {
        "readiness.receipt",
    }
)
_PACKAGE_TEST_EVENTS = frozenset(
    {
        "package.test_result",
        "tests.package_result",
    }
)

EVENT_KIND_MAP: dict[str, EvidenceKind] = {
    **{ev: EvidenceKind.ASSIGNMENT_RESULT for ev in _ASSIGNMENT_EVENTS},
    **{ev: EvidenceKind.TASK_BOARD_RESULT for ev in _TASK_BOARD_EVENTS},
    **{ev: EvidenceKind.TURN_VERIFICATION_RECEIPT for ev in _TURN_VERIFICATION_EVENTS},
    **{ev: EvidenceKind.SELF_REPAIR_EVENT for ev in _SELF_REPAIR_EVENTS},
    **{ev: EvidenceKind.READINESS_RECEIPT for ev in _READINESS_EVENTS},
    **{ev: EvidenceKind.PACKAGE_TEST_RESULT for ev in _PACKAGE_TEST_EVENTS},
}

_PASS_OUTCOMES = frozenset({"pass", "passed", "ok", "completed", "success", "healthy", "done", "verified", "applied"})
_PARTIAL_OUTCOMES = frozenset({"partial", "degraded"})
_FAIL_OUTCOMES = frozenset({"fail", "failed", "rolled_back", "unhealthy", "blocked", "aborted"})
_ERROR_OUTCOMES = frozenset({"error", "crashed", "timeout"})
_SKIPPED_OUTCOMES = frozenset({"skipped", "not_requested"})


def _non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _as_int(value: Any, *, default: int = 0) -> int:
    if _is_int(value):
        return int(value)
    return default


def _short_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def _is_valid_check_entry(entry: Any) -> bool:
    if isinstance(entry, str):
        return bool(entry.strip())
    if isinstance(entry, Mapping):
        return any(
            (isinstance(v, str) and bool(v.strip()))
            or isinstance(v, bool)
            or (isinstance(v, (int, float)) and not isinstance(v, bool))
            or (isinstance(v, (list, tuple, Mapping)) and len(v) > 0)
            for v in entry.values()
        )
    return False


def _extract_verification_dict_ref(verification: Mapping[str, Any]) -> str | None:
    if not verification:
        return None
    for key in ("receipt_ref", "receipt_id", "artifact_path", "artifact"):
        ref = _non_empty_str(verification.get(key))
        if ref is not None:
            return ref

    checks = verification.get("checks")
    if isinstance(checks, (list, tuple)) and any(_is_valid_check_entry(c) for c in checks):
        return f"verification:checks:{_short_hash(checks)}"

    artifacts = verification.get("artifacts")
    has_artifacts = isinstance(artifacts, (list, tuple)) and any(
        _non_empty_str(a) is not None for a in artifacts
    )
    status_str = (_non_empty_str(verification.get("status")) or "").lower()
    has_status_verdict = status_str in {
        "verified",
        "passed",
        "pass",
        "ok",
        "failed",
        "fail",
        "error",
        "partial",
    }
    has_bool_verdict = isinstance(verification.get("passed"), bool) or isinstance(
        verification.get("ok"), bool
    )
    has_evidence = (
        has_artifacts
        or _non_empty_str(verification.get("evidence")) is not None
        or (
            isinstance(verification.get("evidence"), (Mapping, list, tuple))
            and len(verification["evidence"]) > 0
        )
        or _non_empty_str(verification.get("command")) is not None
        or _is_int(verification.get("exit_code"))
        or (
            has_status_verdict
            and (
                _non_empty_str(verification.get("summary")) is not None
                or _non_empty_str(verification.get("detail")) is not None
                or _non_empty_str(verification.get("check")) is not None
                or status_str in {"verified", "failed"}
            )
        )
    )
    if (has_bool_verdict or has_status_verdict) and has_evidence:
        return f"verification:{_short_hash(verification)}"

    return None


def _extract_receipt_ref(event_type: str, payload: Mapping[str, Any]) -> str | None:
    """Validate concrete receipt evidence for ``event_type`` and return a receipt reference.

    Returns ``None`` if the payload is an unverified claim lacking concrete
    receipt/artifact/check evidence.
    """
    kind = EVENT_KIND_MAP.get(event_type)
    if kind is None:
        return None

    if kind in (
        EvidenceKind.ASSIGNMENT_RESULT,
        EvidenceKind.TASK_BOARD_RESULT,
        EvidenceKind.TURN_VERIFICATION_RECEIPT,
    ):
        for key in ("receipt_ref", "receipt_id", "artifact_path", "verification_receipt"):
            raw = payload.get(key)
            ref = _non_empty_str(raw)
            if ref is not None:
                return ref
            if key == "verification_receipt" and isinstance(raw, Mapping):
                nested = _extract_verification_dict_ref(raw)
                if nested is not None:
                    return nested

        verification = payload.get("verification")
        if isinstance(verification, Mapping):
            return _extract_verification_dict_ref(verification)
        return None

    if kind == EvidenceKind.SELF_REPAIR_EVENT:
        for key in ("repair_id", "receipt_id", "receipt_ref", "plan_path"):
            ref = _non_empty_str(payload.get(key))
            if ref is not None:
                return ref
        return None

    if kind == EvidenceKind.READINESS_RECEIPT:
        for key in ("receipt_id", "receipt_ref", "artifact_path"):
            ref = _non_empty_str(payload.get(key))
            if ref is not None:
                return ref
        checks = payload.get("checks")
        if isinstance(checks, (list, tuple)) and len(checks) > 0:
            return f"readiness:checks:{_short_hash(checks)}"
        return None

    if kind == EvidenceKind.PACKAGE_TEST_RESULT:
        ref = (
            _non_empty_str(payload.get("receipt_ref"))
            or _non_empty_str(payload.get("receipt_id"))
            or _non_empty_str(payload.get("command"))
        )
        if ref is None:
            return None
        has_counts = any(
            _is_int(payload.get(field))
            for field in ("passed", "failed", "errors", "skipped", "exit_code")
        )
        if not has_counts:
            return None
        return ref

    return None


def _normalize_outcome_value(raw: Any) -> EvidenceOutcome | None:
    if isinstance(raw, EvidenceOutcome):
        return raw
    if isinstance(raw, bool):
        return EvidenceOutcome.PASS if raw else EvidenceOutcome.FAIL
    text = _non_empty_str(raw)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in _PASS_OUTCOMES:
        return EvidenceOutcome.PASS
    if lowered in _PARTIAL_OUTCOMES:
        return EvidenceOutcome.PARTIAL
    if lowered in _FAIL_OUTCOMES:
        return EvidenceOutcome.FAIL
    if lowered in _ERROR_OUTCOMES:
        return EvidenceOutcome.ERROR
    if lowered in _SKIPPED_OUTCOMES:
        return EvidenceOutcome.SKIPPED
    return None


_PROVIDER_QUOTA_MARKERS: tuple[str, ...] = (
    "antigravity subscription error",
    "individual quota reached",
    "quota reached",
    "quota exceeded",
    "insufficient_quota",
    "provider_quota",
    "rate limit",
    "rate_limit",
    "too many requests",
    "resource_exhausted",
    "http 429",
    "status 429",
)


def _is_provider_quota_error(payload: Mapping[str, Any]) -> bool:
    """Return True when an error payload reflects external provider quota/rate-limiting.

    Provider subscription quota exhaustion is a provider-level condition, not a
    defect in a JaegerAI module, and must not mark modules degraded or failing.
    """
    code = str(payload.get("error_code") or payload.get("code") or "").strip().lower()
    if code in {"429", "rate_limit", "rate_limit_exceeded", "insufficient_quota", "provider_quota", "resource_exhausted"}:
        return True
    chunks: list[str] = []
    for key in ("error", "reason", "message", "detail", "summary", "stderr", "exception"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            chunks.append(val.lower())
    verification = payload.get("verification")
    if isinstance(verification, Mapping):
        for key in ("error", "reason", "message", "detail"):
            val = verification.get(key)
            if isinstance(val, str) and val.strip():
                chunks.append(val.lower())
    if not chunks:
        return False
    blob = " ".join(chunks)
    return any(marker in blob for marker in _PROVIDER_QUOTA_MARKERS)


def _normalize_outcome(event_type: str, payload: Mapping[str, Any]) -> EvidenceOutcome | None:
    kind = EVENT_KIND_MAP.get(event_type)

    if kind == EvidenceKind.PACKAGE_TEST_RESULT:
        failed = _as_int(payload.get("failed"), default=0)
        errors = _as_int(payload.get("errors"), default=0)
        exit_code = payload.get("exit_code")
        passed = _as_int(payload.get("passed"), default=0)
        skipped = _as_int(payload.get("skipped"), default=0)
        if failed > 0 or errors > 0 or (_is_int(exit_code) and int(exit_code) != 0):
            return EvidenceOutcome.FAIL
        if passed == 0 and skipped > 0:
            return EvidenceOutcome.SKIPPED
        return EvidenceOutcome.PASS

    if event_type in ("self_repair.rolled_back", "subagent.failed"):
        return EvidenceOutcome.FAIL

    for key in ("outcome", "verdict", "status", "state", "result"):
        normalized = _normalize_outcome_value(payload.get(key))
        if normalized is not None:
            return normalized

    for key in ("ok", "passed"):
        if isinstance(payload.get(key), bool):
            return EvidenceOutcome.PASS if payload[key] else EvidenceOutcome.FAIL

    verification = payload.get("verification")
    if isinstance(verification, Mapping):
        for key in ("outcome", "verdict", "status", "ok", "passed"):
            normalized = _normalize_outcome_value(verification.get(key))
            if normalized is not None:
                return normalized

    return None


def _parse_iso_timestamp(raw: Any) -> float | None:
    text = _non_empty_str(raw)
    if text is None:
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        logger.debug("Ignoring invalid ISO timestamp %r", raw, exc_info=True)
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _collect_string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        item = value.strip()
        return [item] if item else []
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        items: list[str] = []
        for entry in value:
            text = _non_empty_str(entry)
            if text is not None:
                items.append(text)
        return items
    return []


class StatusEventIngestor:
    """Ingests verified event-bus envelopes and structured receipt files into ``EvidenceLedger``."""

    def __init__(
        self,
        *,
        graph: ModuleGraph,
        ledger: EvidenceLedger,
        commit_sha: str = "",
        default_producer: str = "jaeger-status",
        envelope_translator: Callable[[EventEnvelope], EventEnvelope | None] | None = None,
        verify_receipt_refs: bool = False,
    ) -> None:
        self._graph = graph
        self._ledger = ledger
        self._commit_sha = str(commit_sha or "")
        self._default_producer = _non_empty_str(default_producer) or "jaeger-status"
        self._envelope_translator = envelope_translator
        self._verify_receipt_refs = bool(verify_receipt_refs)
        self._req_module_map: dict[str, tuple[str, ...]] | None = None

    def attach(
        self,
        bus: EventBusPort,
        *,
        bus_id: str = "default",
        session_ids: Sequence[str] | None = None,
    ) -> Callable[[], None]:
        """Replay missed durable history for ``session_ids``, then subscribe to live events."""
        if session_ids is None:
            discovered: list[str] = ["default"]
            list_sessions_fn = getattr(bus, "session_ids", None)
            if callable(list_sessions_fn):
                for sid in list_sessions_fn():
                    if str(sid) not in discovered:
                        discovered.append(str(sid))
            target_sessions: Sequence[str] = tuple(discovered)
        else:
            target_sessions = session_ids

        for session_id in target_sessions:
            self.replay_from_bus(bus, bus_id=bus_id, session_id=session_id)

        def _handler(envelope: EventEnvelope) -> None:
            self.ingest_envelope(envelope, bus_id=bus_id)
            if envelope.seq > 0:
                self._ledger.set_cursor(bus_id, envelope.session_id, envelope.seq)

        return bus.subscribe("*", _handler)

    def replay_from_bus(
        self,
        bus: EventBusPort,
        *,
        bus_id: str = "default",
        session_id: str = "default",
    ) -> int:
        """Replay durable events after the persisted cursor and return newly inserted evidence count."""
        history_fn = getattr(bus, "history", None)
        if not callable(history_fn):
            return 0

        cursor = self._ledger.get_cursor(bus_id, session_id)
        all_envelopes = history_fn(session_id, since_seq=0)
        if all_envelopes and max(ev.seq for ev in all_envelopes) < cursor:
            envelopes = all_envelopes
            cursor = 0
        else:
            envelopes = [ev for ev in all_envelopes if ev.seq > cursor]
        inserted_count = 0
        for ev in envelopes:
            if ev.seq <= cursor:
                continue
            inserted = self.ingest_envelope(ev, bus_id=bus_id)
            inserted_count += len(inserted)
            self._ledger.set_cursor(bus_id, session_id, ev.seq)
            cursor = max(cursor, ev.seq)
        return inserted_count

    def ingest_envelope(
        self,
        envelope: EventEnvelope,
        *,
        bus_id: str = "default",
    ) -> tuple[Evidence, ...]:
        """Validate and ingest a single ``EventEnvelope``; returns newly inserted ``Evidence``."""
        if self._envelope_translator is not None:
            translated = self._envelope_translator(envelope)
            if translated is None:
                return ()
            envelope = translated

        kind = EVENT_KIND_MAP.get(envelope.event_type)
        if kind is None:
            return ()

        payload = envelope.payload if isinstance(envelope.payload, Mapping) else {}
        receipt_ref = _extract_receipt_ref(envelope.event_type, payload)
        if receipt_ref is None:
            return ()
        if self._verify_receipt_refs and not self._receipt_ref_resolves(receipt_ref, payload):
            return ()

        modules = self._resolve_target_modules(payload)
        if not modules:
            return ()

        outcome = _normalize_outcome(envelope.event_type, payload)
        if outcome is None:
            return ()
        if outcome in (EvidenceOutcome.FAIL, EvidenceOutcome.ERROR) and _is_provider_quota_error(payload):
            logger.debug("Ignoring provider quota error on %s; not attributing to module health", envelope.event_type)
            return ()
        commit_sha = (
            _non_empty_str(payload.get("commit_sha"))
            or _non_empty_str(payload.get("git_commit"))
            or self._commit_sha
        )
        producer = (
            _non_empty_str(payload.get("producer"))
            or _non_empty_str(payload.get("agent"))
            or _non_empty_str(payload.get("worker"))
            or self._default_producer
        )
        timestamp = float(envelope.timestamp)

        details: dict[str, Any] = dict(payload)
        details.setdefault("event_type", envelope.event_type)
        details.setdefault("session_id", envelope.session_id)
        details.setdefault("seq", int(envelope.seq))
        details.setdefault("bus_id", bus_id)

        inserted: list[Evidence] = []
        for module in modules:
            pkg_hash = self._resolve_package_hash(module, payload, evidence_commit=commit_sha, is_live_event=True)
            record = Evidence(
                evidence_id="",
                module=module,
                kind=kind,
                source=envelope.event_type,
                outcome=outcome,
                commit_sha=commit_sha,
                package_hash=pkg_hash,
                timestamp=timestamp,
                producer=producer,
                receipt_ref=receipt_ref,
                details=details,
                idempotency_key="",
            )
            if self._ledger.append(record):
                inserted.append(record)
        return tuple(inserted)

    def ingest_event(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        timestamp: float | None = None,
        session_id: str = "default",
        seq: int = 0,
    ) -> tuple[Evidence, ...]:
        """Directly ingest a single event without going through a live bus."""
        envelope = EventEnvelope(
            seq=int(seq),
            event_type=str(event_type),
            payload=dict(payload),
            session_id=str(session_id),
            timestamp=time.time() if timestamp is None else float(timestamp),
        )
        return self.ingest_envelope(envelope, bus_id="direct")

    def ingest_receipt_file(
        self,
        receipt_path: Path,
        *,
        modules: Sequence[str] = (),
        commit_sha: str | None = None,
    ) -> tuple[Evidence, ...]:
        """Ingest a structured JSON verification receipt file as ``REGISTRY_RECEIPT`` evidence."""
        path = Path(receipt_path)
        if not path.is_file():
            return ()

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.debug("Failed to read receipt file %s", path, exc_info=True)
            return ()

        if not isinstance(raw, Mapping):
            return ()

        receipt_ref = (
            _non_empty_str(raw.get("receipt_id"))
            or _non_empty_str(raw.get("receipt_ref"))
            or _non_empty_str(raw.get("integrity_sha256"))
        )
        if receipt_ref is None:
            return ()

        target_modules = self._resolve_target_modules(raw, explicit_modules=modules)
        if not target_modules:
            return ()

        outcome = _normalize_outcome_value(raw.get("outcome"))
        if outcome is None:
            outcome = _normalize_outcome_value(raw.get("status"))
        if outcome is None:
            return ()

        resolved_commit = (
            str(commit_sha)
            if commit_sha is not None
            else (
                _non_empty_str(raw.get("git_commit"))
                or _non_empty_str(raw.get("commit_sha"))
                or self._commit_sha
            )
        )
        producer = (
            _non_empty_str(raw.get("producer"))
            or _non_empty_str(raw.get("test_identity"))
            or self._default_producer
        )
        timestamp = (
            _parse_iso_timestamp(raw.get("executed_utc"))
            or _parse_iso_timestamp(raw.get("timestamp"))
            or path.stat().st_mtime
        )

        details: dict[str, Any] = dict(raw)
        if "evidence_tier" in raw:
            details["evidence_tier"] = str(raw["evidence_tier"])
        details["receipt_path"] = str(path)

        inserted: list[Evidence] = []
        for module in target_modules:
            pkg_hash = self._resolve_package_hash(module, raw, evidence_commit=resolved_commit, is_live_event=False)
            record = Evidence(
                evidence_id="",
                module=module,
                kind=EvidenceKind.REGISTRY_RECEIPT,
                source=str(path),
                outcome=outcome,
                commit_sha=resolved_commit,
                package_hash=pkg_hash,
                timestamp=float(timestamp),
                producer=producer,
                receipt_ref=receipt_ref,
                details=details,
                idempotency_key="",
            )
            if self._ledger.append(record):
                inserted.append(record)
        return tuple(inserted)

    def _resolve_target_modules(
        self,
        payload: Mapping[str, Any],
        *,
        explicit_modules: Sequence[str] = (),
    ) -> tuple[str, ...]:
        explicit: list[str] = []
        explicit.extend(_collect_string_list(explicit_modules))
        for key in ("module", "modules", "package", "packages"):
            explicit.extend(_collect_string_list(payload.get(key)))

        paths: list[str] = []
        for key in ("paths", "touched_files"):
            paths.extend(_collect_string_list(payload.get(key)))
        artifact_refs = payload.get("artifact_refs")
        if isinstance(artifact_refs, Sequence) and not isinstance(
            artifact_refs, (str, bytes, bytearray)
        ):
            for entry in artifact_refs:
                if isinstance(entry, Mapping):
                    ref_path = _non_empty_str(entry.get("path"))
                    if ref_path is not None:
                        paths.append(ref_path)

        from_paths = list(self._graph.modules_for_paths(paths)) if paths else []

        known_explicit = [m for m in explicit if self._graph.get_node(m) is not None]
        if known_explicit or from_paths:
            resolved = [*known_explicit, *from_paths]
        else:
            # Keep explicit module names when provided in a test/receipt outside the catalog.
            resolved = explicit

        if not resolved:
            req_ids = _collect_string_list(payload.get("requirement_ids"))
            if req_ids:
                req_map = self._load_requirement_module_map()
                for rid in req_ids:
                    for mod in req_map.get(rid, ()) :
                        if self._graph.get_node(mod) is not None:
                            resolved.append(mod)
        return tuple(dict.fromkeys(resolved))

    def _load_requirement_module_map(self) -> dict[str, tuple[str, ...]]:
        if self._req_module_map is not None:
            return self._req_module_map
        mapping: dict[str, tuple[str, ...]] = {}
        repo_root = getattr(self._graph, "_repo_root", None)
        if repo_root is not None:
            reg_path = Path(repo_root) / "docs" / "requirements" / "master_registry.json"
            if reg_path.is_file():
                try:
                    reg_data = json.loads(reg_path.read_text(encoding="utf-8"))
                    for req in reg_data.get("requirements") or ():
                        if not isinstance(req, Mapping):
                            continue
                        req_id = _non_empty_str(req.get("id"))
                        if not req_id:
                            continue
                        mods = tuple(
                            m
                            for m in _collect_string_list(req.get("modules"))
                            if self._graph.get_node(m) is not None
                        )
                        if mods:
                            mapping[req_id] = mods
                except (OSError, ValueError):
                    logger.debug(
                        "Failed reading master_registry.json for receipt attribution",
                        exc_info=True,
                    )
        self._req_module_map = mapping
        return mapping

    def _receipt_ref_resolves(self, receipt_ref: str, payload: Mapping[str, Any]) -> bool:
        if receipt_ref.startswith(("verification:", "readiness:")):
            return True
        if _non_empty_str(payload.get("repair_id")) == receipt_ref:
            return True
        if _non_empty_str(payload.get("command")) is not None and any(
            _is_int(payload.get(f)) for f in ("passed", "failed", "errors", "skipped", "exit_code")
        ):
            return True
        candidate = Path(receipt_ref).expanduser()
        if candidate.is_file():
            return True
        repo_root = getattr(self._graph, "_repo_root", None)
        if repo_root is not None:
            root_path = Path(repo_root)
            if (root_path / receipt_ref).is_file():
                return True
            receipts_dir = root_path / "docs" / "evidence" / "receipts"
            if (receipts_dir / receipt_ref).is_file() or (receipts_dir / f"{receipt_ref}.json").is_file():
                return True
        return False

    def _resolve_package_hash(
        self,
        module: str,
        payload: Mapping[str, Any],
        *,
        evidence_commit: str = "",
        is_live_event: bool = True,
    ) -> str:
        package_hashes = payload.get("package_hashes")
        if isinstance(package_hashes, Mapping):
            specific = _non_empty_str(package_hashes.get(module))
            if specific is not None:
                return specific

        explicit_hash = _non_empty_str(payload.get("package_hash")) or _non_empty_str(
            payload.get("content_hash")
        )
        if explicit_hash is not None:
            return explicit_hash

        ev_commit = str(evidence_commit or "").strip()
        boot_commit = self._commit_sha.strip()
        if ev_commit:
            if self._graph.get_node(module) is not None:
                if boot_commit and (
                    ev_commit == boot_commit
                    or ev_commit.startswith(boot_commit)
                    or boot_commit.startswith(ev_commit)
                ):
                    return self._graph.compute_package_hash(module)
                return self._graph.compute_package_hash_at_commit(module, ev_commit)
            return ""
        if not is_live_event:
            return ""
        if self._graph.get_node(module) is not None:
            return self._graph.compute_package_hash(module)
        return ""


__all__ = ["EVENT_KIND_MAP", "StatusEventIngestor", "_extract_receipt_ref"]
