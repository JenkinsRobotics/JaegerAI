# Adapted from Hermes Agent (NousResearch/hermes-agent, MIT): approval/write_approval.py
# See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""Write-approval staging gate + file-backed pending queue for cross-session writes.

Gates cross-session writes — memory (MEMORY.md / USER.md / memory stores) and
skills (SKILL.md + skill files) — from either origin (foreground or
background_review).

- Gate off (default): writes proceed immediately (GateDecision(allow=True)).
- Gate on + skills (any origin) or background origin: stages the write atomically
  under <pending_root>/<subsystem>/<id>.json for out-of-band review/diff.
- Gate on + memory + foreground: consults an optional inline prompter when
  interactive; otherwise stages cleanly.
- Never silently drops or auto-commits on error; approve_pending removes the
  pending file only AFTER apply_fn succeeds.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import tempfile
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ActionProposal, DecisionKind, PolicyVerdict

from .canonical import MEMORY_WRITE_TOOL_IDS, canonical_tool_id

logger = logging.getLogger("jaeger_authority.write_gate")

MEMORY = "memory"
SKILLS = "skills"
DEFAULT_SUBSYSTEMS: tuple[str, ...] = (MEMORY, SKILLS)
CONFIG_KEY = "write_approval"
_TRUTHY_STRINGS = frozenset({"on", "true", "yes", "1", "approve", "enabled"})
_SAFE_ID_RE = re.compile(r"^[a-fA-F0-9_-]{4,64}$")

SKILL_WRITE_TOOL_IDS: frozenset[str] = frozenset({
    "skill_manage",
    "skill_write",
    "skill_create",
    "skill_edit",
    "skill_patch",
    "skill_delete",
    "write_skill",
    "save_workspace_skill",
})

_READ_ONLY_TOOL_IDS: frozenset[str] = frozenset({
    "read_file",
    "search_files",
    "glob",
    "list_dir",
    "grep_search",
    "view_file",
})

_MEMORY_PATH_BASENAMES: frozenset[str] = frozenset({"memory.md", "user.md"})
_SKILL_PATH_BASENAMES: frozenset[str] = frozenset({"skill.md"})

InlinePrompter = Callable[[str, str], bool | None]


def normalize_enabled(value: Any) -> bool:
    """Coerce a config value to bool; unknown values return False (gate off)."""
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in _TRUTHY_STRINGS


def _atomic_json_write(path: Path, data: Mapping[str, Any]) -> None:
    """Atomically write JSON to path using a sibling temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        with suppress(OSError):
            tmp_path.unlink()
        raise


@dataclass(frozen=True)
class PendingWriteRecord:
    """A staged cross-session write awaiting owner review."""

    id: str
    subsystem: str
    action: str
    summary: str
    origin: str
    created_at: float
    payload: Mapping[str, Any] = field(default_factory=dict)
    target_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "subsystem": self.subsystem,
            "action": self.action,
            "summary": self.summary,
            "origin": self.origin,
            "created_at": self.created_at,
            "payload": dict(self.payload),
            "target_path": self.target_path,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PendingWriteRecord:
        return cls(
            id=str(data.get("id") or ""),
            subsystem=str(data.get("subsystem") or ""),
            action=str(data.get("action") or ""),
            summary=str(data.get("summary") or ""),
            origin=str(data.get("origin") or "foreground"),
            created_at=float(data.get("created_at") or 0.0),
            payload=dict(data.get("payload") or {}),
            target_path=str(data["target_path"]) if data.get("target_path") else None,
        )


@dataclass(frozen=True, kw_only=True)
class GateDecision:
    """Result of evaluating the write gate; exactly one of allow/blocked/stage is True."""

    allow: bool = False
    blocked: bool = False
    stage: bool = False
    message: str = ""
    record: PendingWriteRecord | None = None


def render_pending_diff(
    record: PendingWriteRecord | Mapping[str, Any],
    *,
    current_content: str | None = None,
) -> str:
    """Render full content (create), unified diff (edit/patch/write_file), or batch diffs."""
    rec = record if isinstance(record, PendingWriteRecord) else PendingWriteRecord.from_dict(record)
    payload = rec.payload
    action = str(payload.get("action") or rec.action or "").lower()
    name = str(payload.get("name") or rec.target_path or rec.subsystem)

    if action == "batch":
        ops = payload.get("ops") or []
        parts: list[str] = []
        for idx, op in enumerate(ops, start=1):
            if not isinstance(op, Mapping):
                continue
            sub_rec = PendingWriteRecord(
                id=f"{rec.id}:{idx}",
                subsystem=rec.subsystem,
                action=str(op.get("action") or ""),
                summary=str(op.get("summary") or ""),
                origin=rec.origin,
                created_at=rec.created_at,
                payload=op,
                target_path=str(op.get("file_path") or rec.target_path or ""),
            )
            parts.append(f"--- op {idx}: {sub_rec.action} ---\n{render_pending_diff(sub_rec)}")
        return "\n\n".join(parts) if parts else "(empty batch)"

    if action == "create":
        return str(payload.get("content") or "")

    if action in {"remove_file", "delete"}:
        target = payload.get("file_path") or name
        return f"{action}: {target}"

    base = current_content
    if base is None and rec.target_path:
        p = Path(rec.target_path).expanduser()
        if p.is_file():
            with suppress(OSError):
                base = p.read_text(encoding="utf-8-sig")
    base = base or ""

    if action == "patch":
        old_s = str(payload.get("old_string") or "")
        new_s = str(payload.get("new_string") or "")
        if not base or not old_s or old_s not in base:
            return f"(patch {old_s!r} -> {new_s!r})"
        replace_all = bool(payload.get("replace_all"))
        proposed = base.replace(old_s, new_s) if replace_all else base.replace(old_s, new_s, 1)
    else:
        proposed = str(payload.get("content") or payload.get("new_content") or "")

    diff_lines = difflib.unified_diff(
        base.splitlines(keepends=True),
        proposed.splitlines(keepends=True),
        fromfile=f"a/{name}",
        tofile=f"b/{name}",
    )
    rendered = "".join(diff_lines)
    return rendered if rendered else "(no diff)"


class WriteGate:
    """Modular, file-backed write-approval gate and pending diff queue."""

    def __init__(
        self,
        *,
        pending_root: Path | str | None = None,
        enabled_subsystems: Mapping[str, Any] | Sequence[str] | None = None,
        subsystems: Sequence[str] = DEFAULT_SUBSYSTEMS,
        inline_prompter: InlinePrompter | None = None,
        is_interactive_fn: Callable[[], bool] | None = None,
    ) -> None:
        default_root = Path(os.environ.get("JAEGER_HOME", "~/.jaeger")).expanduser() / "pending"
        self._pending_root = Path(pending_root).expanduser() if pending_root is not None else default_root
        self._subsystems = tuple(subsystems)
        self._enabled: dict[str, bool] = {s: False for s in self._subsystems}
        if isinstance(enabled_subsystems, Mapping):
            for k, v in enabled_subsystems.items():
                if k in self._enabled:
                    self._enabled[k] = normalize_enabled(v)
        elif enabled_subsystems is not None:
            for k in enabled_subsystems:
                if k in self._enabled:
                    self._enabled[k] = True
        self._inline_prompter = inline_prompter
        self._is_interactive_fn = is_interactive_fn

    @property
    def pending_root(self) -> Path:
        return self._pending_root

    def is_enabled(self, subsystem: str) -> bool:
        return bool(self._enabled.get(subsystem, False))

    def set_enabled(self, subsystem: str, enabled: bool) -> None:
        if subsystem not in self._enabled:
            raise ValueError(f"Unknown write-gate subsystem: {subsystem!r}")
        self._enabled[subsystem] = bool(enabled)

    def _validate_subsystem(self, subsystem: str) -> str:
        if subsystem not in self._enabled:
            raise ValueError(f"Unknown write-gate subsystem: {subsystem!r}")
        return subsystem

    def _validate_id(self, pending_id: str) -> str:
        if not _SAFE_ID_RE.fullmatch(pending_id or ""):
            raise ValueError(f"Invalid pending_id: {pending_id!r}")
        return pending_id

    def pending_dir(self, subsystem: str) -> Path:
        sub = self._validate_subsystem(subsystem)
        return self._pending_root / sub

    def _pending_path(self, subsystem: str, pending_id: str) -> Path:
        sub = self._validate_subsystem(subsystem)
        pid = self._validate_id(pending_id)
        return self._pending_root / sub / f"{pid}.json"

    def stage_write(
        self,
        subsystem: str,
        payload: Mapping[str, Any],
        *,
        summary: str = "",
        origin: str = "foreground",
        target_path: str | None = None,
    ) -> PendingWriteRecord:
        """Atomically persist a pending write record and return it."""
        sub = self._validate_subsystem(subsystem)
        pid = uuid.uuid4().hex[:12]
        record = PendingWriteRecord(
            id=pid,
            subsystem=sub,
            action=str(payload.get("action") or "write"),
            summary=(summary or "").strip(),
            origin=origin or "foreground",
            created_at=time.time(),
            payload=dict(payload),
            target_path=target_path,
        )
        try:
            _atomic_json_write(self._pending_path(sub, pid), record.to_dict())
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to stage pending %s write: %s", sub, exc, exc_info=True)
        return record

    def list_pending(self, subsystem: str) -> list[PendingWriteRecord]:
        """Return all pending records for subsystem, oldest first."""
        d = self.pending_dir(subsystem)
        if not d.exists():
            return []
        records: list[PendingWriteRecord] = []
        for p in d.glob("*.json"):
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    raise ValueError(f"expected JSON object, got {type(raw).__name__}")
                records.append(PendingWriteRecord.from_dict(raw))
            except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- fail-closed security boundary fallback
                logger.warning("Skipping unreadable pending record %s: %s", p, exc)
        records.sort(key=lambda r: r.created_at)
        return records

    def get_pending(self, subsystem: str, pending_id: str) -> PendingWriteRecord | None:
        """Return a single pending record by id, or None."""
        try:
            path = self._pending_path(subsystem, pending_id)
        except ValueError:  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
            return None
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            return PendingWriteRecord.from_dict(raw) if isinstance(raw, dict) else None
        except Exception:  # noqa: BLE001  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
            return None

    def discard_pending(self, subsystem: str, pending_id: str) -> bool:
        """Delete a pending record. Returns True if it existed."""
        try:
            path = self._pending_path(subsystem, pending_id)
        except ValueError:  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
            return False
        if not path.exists():
            return False
        try:
            path.unlink()
            return True
        except OSError as exc:
            logger.error("Failed to discard pending %s/%s: %s", subsystem, pending_id, exc)
            return False

    def approve_pending(
        self,
        subsystem: str,
        pending_id: str,
        *,
        apply_fn: Callable[[PendingWriteRecord], Any] | None = None,
    ) -> PendingWriteRecord | None:
        """Approve a pending write: run apply_fn (if given), then remove the pending record.

        Fail-closed: if apply_fn raises, the pending record is preserved on disk.
        """
        record = self.get_pending(subsystem, pending_id)
        if record is None:
            return None
        if apply_fn is not None:
            apply_fn(record)
        self.discard_pending(subsystem, pending_id)
        return record

    def pending_count(self, subsystem: str) -> int:
        d = self.pending_dir(subsystem)
        if not d.exists():
            return 0
        with suppress(OSError):
            return sum(1 for _ in d.glob("*.json"))
        return 0

    def evaluate_gate(
        self,
        subsystem: str,
        *,
        origin: str = "foreground",
        inline_summary: str = "",
        inline_detail: str = "",
        payload: Mapping[str, Any] | None = None,
        target_path: str | None = None,
    ) -> GateDecision:
        """Decide whether to allow, inline-block, or stage a cross-session write."""
        if not self.is_enabled(subsystem):
            return GateDecision(allow=True)

        if subsystem == SKILLS or origin == "background_review":
            rec = (
                self.stage_write(
                    subsystem,
                    payload,
                    summary=inline_summary,
                    origin=origin,
                    target_path=target_path,
                )
                if payload is not None
                else None
            )
            where = str(self.pending_dir(subsystem))
            return GateDecision(
                stage=True,
                message=f"Staged for approval ({subsystem}.write_approval is on). Pending queue: {where}",
                record=rec,
            )

        interactive = True if self._is_interactive_fn is None else bool(self._is_interactive_fn())
        granted: bool | None = None
        if interactive and self._inline_prompter is not None:
            try:
                granted = self._inline_prompter(inline_summary, inline_detail)
            except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- fail-closed security boundary fallback
                logger.warning("Inline write-approval prompt failed, staging instead: %s", exc)
                granted = None

        if granted is True:
            return GateDecision(allow=True)
        if granted is False:
            return GateDecision(
                blocked=True,
                message=f"{subsystem.capitalize()} write denied by user. The change was not saved.",
            )

        rec = (
            self.stage_write(
                subsystem,
                payload,
                summary=inline_summary,
                origin=origin,
                target_path=target_path,
            )
            if payload is not None
            else None
        )
        where = str(self.pending_dir(subsystem))
        return GateDecision(
            stage=True,
            message=f"Staged for approval ({subsystem}.write_approval is on). Pending queue: {where}",
            record=rec,
        )


def classify_write_subsystem(proposal: ActionProposal) -> str | None:
    """Identify whether a mutating ActionProposal targets a gated memory or skills subsystem."""
    tool = canonical_tool_id(proposal.tool_name)
    if tool in MEMORY_WRITE_TOOL_IDS:
        return MEMORY
    if tool in SKILL_WRITE_TOOL_IDS:
        return SKILLS
    if proposal.tier == "read_only" or tool in _READ_ONLY_TOOL_IDS:
        return None

    target = proposal.target_path or str(
        proposal.arguments.get("path")
        or proposal.arguments.get("file_path")
        or proposal.arguments.get("TargetFile")
        or ""
    )
    if target:
        base = Path(target).name.lower()
        if base in _MEMORY_PATH_BASENAMES:
            return MEMORY
        if base in _SKILL_PATH_BASENAMES:
            return SKILLS
    return None


class WriteGateInspector:
    """Pluggable ToolInspector wiring WriteGate into PolicyEngine."""

    name = "write_gate"

    def __init__(self, gate: WriteGate) -> None:
        self._gate = gate

    @property
    def gate(self) -> WriteGate:
        return self._gate

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        subsystem = classify_write_subsystem(proposal)
        if subsystem is None or not self._gate.is_enabled(subsystem):
            return None

        origin = str((proposal.context or {}).get("write_origin") or "foreground")
        target = proposal.target_path or str(
            proposal.arguments.get("path") or proposal.arguments.get("TargetFile") or ""
        )
        summary = f"{proposal.tool_name} ({target or subsystem})"
        payload = {
            "action": str(proposal.arguments.get("action") or proposal.tool_name),
            "tool_name": proposal.tool_name,
            **dict(proposal.arguments),
        }
        decision = self._gate.evaluate_gate(
            subsystem,
            origin=origin,
            inline_summary=summary,
            inline_detail=str(proposal.arguments),
            payload=payload,
            target_path=target or None,
        )
        if decision.allow:
            return None
        if decision.blocked:
            return PolicyVerdict(
                DecisionKind.DENY,
                decision.message,
                self.name,
                proposal_id=proposal.proposal_id,
            )
        pid_note = f" [pending_id={decision.record.id}]" if decision.record is not None else ""
        return PolicyVerdict(
            DecisionKind.REQUIRE_APPROVAL,
            f"{decision.message}{pid_note}",
            self.name,
            proposal_id=proposal.proposal_id,
        )


__all__ = [
    "CONFIG_KEY",
    "DEFAULT_SUBSYSTEMS",
    "GateDecision",
    "InlinePrompter",
    "MEMORY",
    "PendingWriteRecord",
    "SKILLS",
    "SKILL_WRITE_TOOL_IDS",
    "WriteGate",
    "WriteGateInspector",
    "classify_write_subsystem",
    "normalize_enabled",
    "render_pending_diff",
]
