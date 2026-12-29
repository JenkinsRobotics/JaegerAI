"""Session state and optional disk persistence for the Jaeger ACP server."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class AcpSessionRecord:
    """In-memory and serializable state for a single ACP session."""

    session_id: str
    cwd: str
    mode_id: str = "ask"
    mcp_servers: list[dict[str, Any]] = field(default_factory=list)
    gateway_session_id: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    allowed_tools: set[str] = field(default_factory=set)
    rejected_tools: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "cwd": self.cwd,
            "mode_id": self.mode_id,
            "mcp_servers": self.mcp_servers,
            "gateway_session_id": self.gateway_session_id,
            "history": self.history,
            "allowed_tools": sorted(self.allowed_tools),
            "rejected_tools": sorted(self.rejected_tools),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AcpSessionRecord:
        return cls(
            session_id=str(data["session_id"]),
            cwd=str(data["cwd"]),
            mode_id=str(data.get("mode_id", "ask")),
            mcp_servers=list(data.get("mcp_servers") or []),
            gateway_session_id=(
                str(data["gateway_session_id"])
                if data.get("gateway_session_id")
                else None
            ),
            history=list(data.get("history") or []),
            allowed_tools=set(data.get("allowed_tools") or []),
            rejected_tools=set(data.get("rejected_tools") or []),
        )


class AcpSessionStore:
    """Stores ACP sessions in memory and optionally persists them as JSON files."""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._state_dir = state_dir
        self._sessions: dict[str, AcpSessionRecord] = {}
        if self._state_dir is not None:
            self._state_dir.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        *,
        cwd: str,
        mcp_servers: list[dict[str, Any]] | None = None,
        mode_id: str = "ask",
        session_id: str | None = None,
    ) -> AcpSessionRecord:
        sid = session_id or f"acp_{uuid.uuid4().hex[:16]}"
        record = AcpSessionRecord(
            session_id=sid,
            cwd=cwd,
            mode_id=mode_id,
            mcp_servers=list(mcp_servers or []),
        )
        self._sessions[sid] = record
        self.save_sync(record)
        return record

    def get(self, session_id: str) -> AcpSessionRecord | None:
        existing = self._sessions.get(session_id)
        if existing is not None:
            return existing
        return self._load_from_disk_sync(session_id)

    def save_sync(self, record: AcpSessionRecord) -> None:
        self._sessions[record.session_id] = record
        if self._state_dir is None:
            return
        path = self._session_path(record.session_id)
        tmp_path = path.with_suffix(".tmp")
        payload = json.dumps(record.to_dict(), ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(path)

    def _load_from_disk_sync(self, session_id: str) -> AcpSessionRecord | None:
        if self._state_dir is None:
            return None
        path = self._session_path(session_id)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load persisted ACP session %s: %s", session_id, exc)
            return None
        if not isinstance(raw, dict) or "session_id" not in raw or "cwd" not in raw:
            return None
        record = AcpSessionRecord.from_dict(raw)
        self._sessions[record.session_id] = record
        return record

    def _session_path(self, session_id: str) -> Path:
        assert self._state_dir is not None
        safe_id = "".join(ch for ch in session_id if ch.isalnum() or ch in ("-", "_"))
        if not safe_id:
            safe_id = "session"
        return self._state_dir / f"{safe_id}.json"
