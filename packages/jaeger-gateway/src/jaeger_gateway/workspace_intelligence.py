"""Phase 8D — Unified Workspace Intelligence (Gateway-owned structured UI context & commands).

Extends Worldview's typed Gateway event/command seam across every Nexus workspace pane:
code editor, integrated terminal, file tree, diff review, research, dashboards,
documents, and geospatial worldview.

Design invariants:
  - Gateway owns canonical per-session UI state; closing/hiding a pane never drops state.
  - Sensitive tokens/secrets are scrubbed and excerpts are strictly bounded before persistence.
  - Commands validate pane names, workspace-relative file paths (zero traversal), and E-Stop.
  - Prompt injection uses the volatile per-turn context suffix only (zero system-prompt cache churn).
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

WORKSPACE_PANE_KINDS: tuple[str, ...] = (
    "editor",
    "terminal",
    "files",
    "review",
    "research",
    "dashboard",
    "documents",
    "worldview",
)
VALID_WORKSPACE_COMMANDS: frozenset[str] = frozenset(
    {
        "workspace.focusPane",
        "workspace.openFile",
        "workspace.revealLine",
        "workspace.selectDiffFile",
        "workspace.focusTerminal",
    }
)

_STATE_FILE = "workspace_intelligence.json"
_MAX_EXCERPT_CHARS = 1600
_MAX_TERMINAL_TAIL_CHARS = 1600
_MAX_DIAGNOSTICS = 20
_MAX_SELECTED_PATHS = 25
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|xai-[A-Za-z0-9_-]{12,})"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
)


class WorkspaceValidationError(ValueError):
    """Raised when a workspace context update or UI command is invalid."""


class WorkspaceSafetyBlockedError(PermissionError):
    """Raised when a workspace UI command is blocked by E-Stop or safety boundaries."""


def _scrub_text(raw: Any, *, max_chars: int = _MAX_EXCERPT_CHARS) -> str:
    text = str(raw or "")
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "…"
    return text


def _safe_rel_path(raw_path: Any, workspace: Path | None) -> str:
    text = str(raw_path or "").strip().replace("\\", "/")
    if not text:
        return ""
    if text.startswith("/") or text.startswith("~") or ".." in Path(text).parts:
        raise WorkspaceValidationError(f"Path must be workspace-relative without traversal: {text!r}")
    if workspace is not None:
        ws_root = Path(workspace).resolve()
        cand = (ws_root / text).resolve()
        if not cand.is_relative_to(ws_root):
            raise WorkspaceValidationError(f"Path escapes active workspace: {text!r}")
    return text


def _sanitize_pane_name(raw: Any, *, required: bool = False) -> str | None:
    if raw is None or raw == "":
        if required:
            raise WorkspaceValidationError("`pane` is required.")
        return None
    pane = str(raw).strip().lower()
    if pane not in WORKSPACE_PANE_KINDS:
        allowed = ", ".join(WORKSPACE_PANE_KINDS)
        raise WorkspaceValidationError(f"Unknown pane {pane!r}; expected one of: {allowed}")
    return pane


def _sanitize_diagnostics(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:_MAX_DIAGNOSTICS]:
        if not isinstance(item, Mapping):
            continue
        severity = str(item.get("severity") or "info").strip().lower()
        if severity not in {"error", "warning", "info", "hint"}:
            severity = "info"
        line_val = item.get("line")
        line_num = int(line_val) if isinstance(line_val, int) and line_val >= 1 else None
        out.append(
            {
                "severity": severity,
                "line": line_num,
                "message": _scrub_text(item.get("message"), max_chars=240),
                "source": _scrub_text(item.get("source"), max_chars=48),
            }
        )
    return out


def _sanitize_editor(raw: Mapping[str, Any], workspace: Path | None) -> dict[str, Any]:
    path_raw = raw.get("active_file")
    active_file = _safe_rel_path(path_raw, workspace) if path_raw else ""
    line = raw.get("cursor_line")
    col = raw.get("cursor_column")
    return {
        "active_file": active_file,
        "language": _scrub_text(raw.get("language"), max_chars=32),
        "cursor_line": int(line) if isinstance(line, int) and line >= 1 else None,
        "cursor_column": int(col) if isinstance(col, int) and col >= 1 else None,
        "selection_excerpt": _scrub_text(raw.get("selection_excerpt"), max_chars=_MAX_EXCERPT_CHARS),
        "dirty": bool(raw.get("dirty", False)),
        "diagnostics": _sanitize_diagnostics(raw.get("diagnostics")),
    }


def _sanitize_terminal(raw: Mapping[str, Any]) -> dict[str, Any]:
    exit_code = raw.get("last_exit_code")
    return {
        "tab_id": _scrub_text(raw.get("tab_id"), max_chars=64),
        "title": _scrub_text(raw.get("title"), max_chars=80),
        "cwd": _scrub_text(raw.get("cwd"), max_chars=200),
        "last_exit_code": int(exit_code) if isinstance(exit_code, int) else None,
        "output_tail": _scrub_text(raw.get("output_tail"), max_chars=_MAX_TERMINAL_TAIL_CHARS),
    }


def _sanitize_files(raw: Mapping[str, Any], workspace: Path | None) -> dict[str, Any]:
    raw_paths = raw.get("selected_paths")
    paths: list[str] = []
    if isinstance(raw_paths, list):
        for p in raw_paths[:_MAX_SELECTED_PATHS]:
            if isinstance(p, str) and p.strip():
                paths.append(_safe_rel_path(p, workspace))
    return {
        "selected_paths": list(dict.fromkeys(paths)),
        "active_branch": _scrub_text(raw.get("active_branch"), max_chars=80),
    }


def _sanitize_review(raw: Mapping[str, Any], workspace: Path | None) -> dict[str, Any]:
    path_raw = raw.get("active_file")
    active_file = _safe_rel_path(path_raw, workspace) if path_raw else ""
    hunks = raw.get("hunk_count")
    rejected = raw.get("rejected_hunks")
    return {
        "active_file": active_file,
        "hunk_count": max(0, int(hunks)) if isinstance(hunks, int) else 0,
        "rejected_hunks": max(0, int(rejected)) if isinstance(rejected, int) else 0,
    }


def _sanitize_generic_pane(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "title": _scrub_text(raw.get("title"), max_chars=120),
        "target_id": _scrub_text(raw.get("target_id"), max_chars=120),
        "summary": _scrub_text(raw.get("summary"), max_chars=600),
    }


@dataclass(frozen=True)
class WorkspaceCommandReceipt:
    """Honest acknowledgement for a Gateway -> Nexus workspace command."""

    command_id: str
    kind: str
    session_id: str
    accepted: bool
    delivered: bool
    client_available: bool
    pane: str | None = None
    file_path: str | None = None
    line: int | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "kind": self.kind,
            "session_id": self.session_id,
            "accepted": self.accepted,
            "delivered": self.delivered,
            "client_available": self.client_available,
            "pane": self.pane,
            "file_path": self.file_path,
            "line": self.line,
            "detail": self.detail,
        }


class WorkspaceContextService:
    """Gateway-owned structured UI workspace state & validated command bus per session."""

    def __init__(
        self,
        *,
        state_dir: Path,
        workspace: Path | None = None,
        estop_checker: Callable[[], bool] | None = None,
    ) -> None:
        self._state_path = Path(state_dir) / _STATE_FILE
        self._workspace = Path(workspace).resolve() if workspace else None
        self._estop_checker = estop_checker
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = self._load_from_disk()

    def _load_from_disk(self) -> dict[str, dict[str, Any]]:
        if not self._state_path.is_file():
            return {}
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("Could not read %s; initializing empty workspace context store", self._state_path, exc_info=True)
            return {}
        if not isinstance(raw, Mapping):
            return {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, Mapping)}

    def _save_to_disk(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self._state_path.parent, delete=False, mode="w", encoding="utf-8") as fp:
            json.dump(self._sessions, fp, indent=2)
            fp.write("\n")
            tmp = fp.name
        os.replace(tmp, self._state_path)

    def _default_session_state(self, session_id: str) -> dict[str, Any]:
        return {
            "session_id": session_id,
            "active_pane": None,
            "open_panes": [],
            "client_available": False,
            "panes": {},
            "last_command": None,
            "updated_at": 0.0,
        }

    def get_state(self, session_id: str) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        with self._lock:
            cur = self._sessions.get(sid)
            if cur is None:
                return self._default_session_state(sid)
            return json.loads(json.dumps(cur))

    def has_active_context(self, session_id: str) -> bool:
        st = self.get_state(session_id)
        return bool(st.get("active_pane") or st.get("panes"))

    def update_state(self, session_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        if not sid:
            raise WorkspaceValidationError("session_id is required.")
        with self._lock:
            cur = dict(self._sessions.get(sid) or self._default_session_state(sid))
            panes = dict(cur.get("panes") or {})

            if "active_pane" in patch:
                cur["active_pane"] = _sanitize_pane_name(patch.get("active_pane"), required=False)
            if "open_panes" in patch:
                raw_open = patch.get("open_panes")
                if not isinstance(raw_open, list):
                    raise WorkspaceValidationError("`open_panes` must be a list of pane IDs.")
                cur["open_panes"] = list(
                    dict.fromkeys(p for item in raw_open if (p := _sanitize_pane_name(item)) is not None)
                )
            if "client_available" in patch:
                cur["client_available"] = bool(patch.get("client_available"))

            self._apply_pane_patches(panes, patch)
            cur["panes"] = panes
            cur["updated_at"] = round(time.time(), 3)
            self._sessions[sid] = cur
            self._save_to_disk()
            return json.loads(json.dumps(cur))

    def _apply_pane_patches(self, panes: dict[str, Any], patch: Mapping[str, Any]) -> None:
        if isinstance(patch.get("editor"), Mapping):
            panes["editor"] = _sanitize_editor(patch["editor"], self._workspace)
        if isinstance(patch.get("terminal"), Mapping):
            panes["terminal"] = _sanitize_terminal(patch["terminal"])
        if isinstance(patch.get("files"), Mapping):
            panes["files"] = _sanitize_files(patch["files"], self._workspace)
        if isinstance(patch.get("review"), Mapping):
            panes["review"] = _sanitize_review(patch["review"], self._workspace)
        for generic_key in ("research", "dashboard", "documents", "worldview"):
            if isinstance(patch.get(generic_key), Mapping):
                panes[generic_key] = _sanitize_generic_pane(patch[generic_key])

    def dispatch_command(
        self,
        session_id: str,
        *,
        kind: str,
        payload: Mapping[str, Any] | None = None,
    ) -> tuple[WorkspaceCommandReceipt, dict[str, Any]]:
        sid = str(session_id or "").strip()
        if not sid:
            raise WorkspaceValidationError("session_id is required.")
        if callable(self._estop_checker) and self._estop_checker():
            raise WorkspaceSafetyBlockedError("Workspace UI command blocked while global E-Stop is active.")
        if kind not in VALID_WORKSPACE_COMMANDS:
            raise WorkspaceValidationError(
                f"Unknown workspace command {kind!r}; expected one of: {', '.join(sorted(VALID_WORKSPACE_COMMANDS))}"
            )
        body = dict(payload or {})
        pane, file_path, line = self._validate_command_payload(kind, body)

        with self._lock:
            cur = dict(self._sessions.get(sid) or self._default_session_state(sid))
            client_avail = bool(cur.get("client_available", False))
            cmd_id = f"wscmd_{uuid.uuid4().hex[:10]}"
            if pane is not None:
                cur["active_pane"] = pane
                open_panes = list(cur.get("open_panes") or [])
                if pane not in open_panes:
                    open_panes.append(pane)
                cur["open_panes"] = open_panes
            if file_path is not None and pane in {"editor", "review"}:
                panes = dict(cur.get("panes") or {})
                section = dict(panes.get(pane) or {})
                section["active_file"] = file_path
                if line is not None and pane == "editor":
                    section["cursor_line"] = line
                panes[pane] = section
                cur["panes"] = panes

            event_payload = {
                "command_id": cmd_id,
                "kind": kind,
                "session_id": sid,
                "pane": pane,
                "file_path": file_path,
                "line": line,
                "payload": body,
                "issued_at": round(time.time(), 3),
            }
            cur["last_command"] = event_payload
            cur["updated_at"] = event_payload["issued_at"]
            self._sessions[sid] = cur
            self._save_to_disk()

            receipt = WorkspaceCommandReceipt(
                command_id=cmd_id,
                kind=kind,
                session_id=sid,
                accepted=True,
                delivered=client_avail,
                client_available=client_avail,
                pane=pane,
                file_path=file_path,
                line=line,
                detail=(
                    "Command published to connected Nexus client."
                    if client_avail
                    else "Command saved in session state; no active Nexus client currently attached."
                ),
            )
            return receipt, event_payload

    def _validate_command_payload(
        self,
        kind: str,
        body: Mapping[str, Any],
    ) -> tuple[str | None, str | None, int | None]:
        if kind == "workspace.focusPane":
            return _sanitize_pane_name(body.get("pane"), required=True), None, None
        if kind == "workspace.focusTerminal":
            return "terminal", None, None
        if kind == "workspace.selectDiffFile":
            fpath = _safe_rel_path(body.get("path") or body.get("file_path"), self._workspace)
            if not fpath:
                raise WorkspaceValidationError("`path` is required for workspace.selectDiffFile.")
            return "review", fpath, None
        # workspace.openFile / workspace.revealLine
        fpath = _safe_rel_path(body.get("path") or body.get("file_path"), self._workspace)
        if not fpath:
            raise WorkspaceValidationError(f"`path` is required for {kind}.")
        raw_line = body.get("line")
        line: int | None = None
        if raw_line is not None:
            if not isinstance(raw_line, int) or isinstance(raw_line, bool) or raw_line < 1:
                raise WorkspaceValidationError("`line` must be a positive integer.")
            line = raw_line
        elif kind == "workspace.revealLine":
            raise WorkspaceValidationError("`line` is required for workspace.revealLine.")
        target_pane = _sanitize_pane_name(body.get("pane")) or "editor"
        return target_pane, fpath, line

    def format_volatile_workspace_note(self, session_id: str) -> str:
        """Render a compact, deterministic UI-focus summary for the volatile per-turn context suffix."""
        st = self.get_state(session_id)
        active_pane = st.get("active_pane")
        panes = st.get("panes") or {}
        if not active_pane and not panes:
            return ""
        lines = ["\nActive Nexus Workspace Context (structured Gateway state):"]
        if active_pane:
            lines.append(f"- Active pane: `{active_pane}`")
        ed = panes.get("editor")
        if isinstance(ed, Mapping) and ed.get("active_file"):
            loc = f":{ed['cursor_line']}" if ed.get("cursor_line") else ""
            diags = ed.get("diagnostics") or []
            err_n = sum(1 for d in diags if isinstance(d, Mapping) and d.get("severity") == "error")
            warn_n = sum(1 for d in diags if isinstance(d, Mapping) and d.get("severity") == "warning")
            diag_txt = f" (LSP: {err_n} errors, {warn_n} warnings)" if diags else ""
            lines.append(f"- Editor file: `{ed['active_file']}{loc}`{diag_txt}")
            if ed.get("selection_excerpt"):
                lines.append(f"  - Selection excerpt: {ed['selection_excerpt'][:360]}")
        term = panes.get("terminal")
        if isinstance(term, Mapping) and (term.get("cwd") or term.get("output_tail")):
            rc = f", last_exit={term['last_exit_code']}" if term.get("last_exit_code") is not None else ""
            lines.append(f"- Terminal: cwd=`{term.get('cwd') or ''}`{rc}")
            if term.get("output_tail"):
                lines.append(f"  - Recent output tail: {term['output_tail'][-320:]}")
        rev = panes.get("review")
        if isinstance(rev, Mapping) and rev.get("active_file"):
            lines.append(
                f"- Diff review: `{rev['active_file']}` (hunks={rev.get('hunk_count', 0)}, rejected={rev.get('rejected_hunks', 0)})"
            )
        files = panes.get("files")
        if isinstance(files, Mapping) and files.get("selected_paths"):
            sel = ", ".join(f"`{p}`" for p in list(files["selected_paths"])[:6])
            lines.append(f"- Selected files: {sel}")
        for generic_key in ("research", "dashboard", "documents"):
            sec = panes.get(generic_key)
            if isinstance(sec, Mapping) and (sec.get("title") or sec.get("summary")):
                lines.append(f"- {generic_key.capitalize()} pane: {sec.get('title') or sec.get('target_id') or ''} — {sec.get('summary') or ''}"[:240])
        return "\n".join(lines)


def ensure_workspace_intelligence(
    runtime: Any,
    *,
    state_dir: Path | None = None,
    workspace: Path | None = None,
) -> WorkspaceContextService:
    """Return or lazily attach `runtime.workspace_intelligence`."""
    existing = getattr(runtime, "workspace_intelligence", None) if runtime is not None else None
    if isinstance(existing, WorkspaceContextService):
        return existing
    eff_state = state_dir or getattr(runtime, "state_dir", None)
    if eff_state is None:
        raise RuntimeError("state_dir is required to initialize WorkspaceContextService.")
    eff_ws = workspace if workspace is not None else getattr(runtime, "workspace", None)
    gov = getattr(runtime, "governor", None) if runtime is not None else None

    def _estop_active() -> bool:
        if gov is None:
            return False
        snap_fn = getattr(gov, "snapshot", None)
        if callable(snap_fn):
            snap = snap_fn()
            if isinstance(snap, Mapping):
                return bool(snap.get("estop_active"))
        return bool(getattr(gov, "estop_active", False))

    svc = WorkspaceContextService(state_dir=Path(eff_state), workspace=eff_ws, estop_checker=_estop_active)
    if runtime is not None:
        runtime.workspace_intelligence = svc
    return svc


__all__ = [
    "VALID_WORKSPACE_COMMANDS",
    "WORKSPACE_PANE_KINDS",
    "WorkspaceCommandReceipt",
    "WorkspaceContextService",
    "WorkspaceSafetyBlockedError",
    "WorkspaceValidationError",
    "ensure_workspace_intelligence",
]
