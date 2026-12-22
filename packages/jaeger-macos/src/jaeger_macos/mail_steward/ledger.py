"""Execution audit ledger with durable UNKNOWN tracking to prevent blind retries."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Protocol

from .models import ExecutionRecord, OutcomeStatus
from .protection import normalize_message_id


class LedgerStore(Protocol):
    """Persistence interface for steward execution records."""

    def append(self, record: ExecutionRecord) -> None:
        ...

    def records(self) -> List[ExecutionRecord]:
        ...

    def latest_for_message(self, rfc_message_id: str) -> Optional[ExecutionRecord]:
        ...

    def has_unresolved_unknown(self, rfc_message_id: str) -> bool:
        ...

    def unresolved_unknown_ids(self) -> List[str]:
        ...


def record_to_dict(record: ExecutionRecord) -> Dict[str, object]:
    return {
        "timestamp_utc": record.timestamp_utc,
        "rfc_message_id": record.rfc_message_id,
        "origin_account": record.origin_account,
        "origin_mailbox": record.origin_mailbox,
        "target_account": record.target_account,
        "target_mailbox": record.target_mailbox,
        "status": record.status.value,
        "reason": record.reason,
        "rule_id": record.rule_id,
        "phase": record.phase,
        "source_count_after": record.source_count_after,
        "destination_count_after": record.destination_count_after,
        "details": list(record.details),
    }


def dict_to_record(data: Dict[str, object]) -> ExecutionRecord:
    return ExecutionRecord(
        timestamp_utc=str(data["timestamp_utc"]),
        rfc_message_id=str(data["rfc_message_id"]),
        origin_account=str(data["origin_account"]),
        origin_mailbox=str(data["origin_mailbox"]),
        target_account=(
            None if data.get("target_account") is None else str(data["target_account"])
        ),
        target_mailbox=(
            None if data.get("target_mailbox") is None else str(data["target_mailbox"])
        ),
        status=OutcomeStatus(str(data["status"])),
        reason=str(data["reason"]),
        rule_id=None if data.get("rule_id") is None else str(data["rule_id"]),
        phase=None if data.get("phase") is None else str(data["phase"]),
        source_count_after=(
            None
            if data.get("source_count_after") is None
            else int(data["source_count_after"])  # type: ignore[arg-type]
        ),
        destination_count_after=(
            None
            if data.get("destination_count_after") is None
            else int(data["destination_count_after"])  # type: ignore[arg-type]
        ),
        details=tuple(str(d) for d in data.get("details", ())),  # type: ignore[union-attr]
    )


def _canonical_key(rfc_message_id: str) -> str:
    norm = normalize_message_id(rfc_message_id)
    return norm if norm is not None else rfc_message_id.strip()


class MemoryLedger:
    """In-memory execution ledger for synthetic testing and dry runs."""

    def __init__(self) -> None:
        self._records: List[ExecutionRecord] = []
        self._latest_significant: Dict[str, ExecutionRecord] = {}

    def append(self, record: ExecutionRecord) -> None:
        self._records.append(record)
        key = _canonical_key(record.rfc_message_id)
        if record.status != OutcomeStatus.HELD_PRIOR_UNKNOWN:
            self._latest_significant[key] = record

    def records(self) -> List[ExecutionRecord]:
        return list(self._records)

    def latest_for_message(self, rfc_message_id: str) -> Optional[ExecutionRecord]:
        return self._latest_significant.get(_canonical_key(rfc_message_id))

    def has_unresolved_unknown(self, rfc_message_id: str) -> bool:
        latest = self.latest_for_message(rfc_message_id)
        return latest is not None and latest.status == OutcomeStatus.UNKNOWN

    def unresolved_unknown_ids(self) -> List[str]:
        return sorted(
            key
            for key, rec in self._latest_significant.items()
            if rec.status == OutcomeStatus.UNKNOWN
        )


class JsonlLedger:
    """Append-only JSONL ledger durable across restarts."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._memory = MemoryLedger()
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped:
                    continue
                self._memory.append(dict_to_record(json.loads(stripped)))

    def append(self, record: ExecutionRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(record_to_dict(record), sort_keys=True)
        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(payload + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(self.path, 0o600)
        self._memory.append(record)

    def records(self) -> List[ExecutionRecord]:
        return self._memory.records()

    def latest_for_message(self, rfc_message_id: str) -> Optional[ExecutionRecord]:
        return self._memory.latest_for_message(rfc_message_id)

    def has_unresolved_unknown(self, rfc_message_id: str) -> bool:
        return self._memory.has_unresolved_unknown(rfc_message_id)

    def unresolved_unknown_ids(self) -> List[str]:
        return self._memory.unresolved_unknown_ids()
