"""Persistent owner permission allowlist (Claude Code / OpenClaw allow-rule pattern).

Stores owner-approved reusable rules in `<state_dir>/permission_rules.json` so clicking
"Always allow" on a chat approval card permanently authorizes that narrow tool/command/host
pattern without weakening hard non-overridable safety guardrails (catastrophic root/home
wipes, secret stores, E-Stop, or untrusted actors).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

__all__ = ["OwnerPermissionAllowlist", "derive_permission_pattern", "is_catastrophic_action"]

# Commands that MUST NEVER be auto-approved even by Full Access or Always Allow rules.
_CATASTROPHIC_CMD_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo\s+)?"
    r"(?:"
    r"rm\s+(?:-[a-zA-Z]*[rf][a-zA-Z]*\s+)+(?:/|/\*|~|~/\*|\$HOME|\$HOME/\*|/Users|/System|/Library|/Applications)(?:\s|$)"
    r"|(?:mkfs|wipefs|fdisk|diskutil\s+eraseDisk|dd\s+.*of=/dev/|shutdown|reboot|halt)\b"
    r"|curl\b[^|]*\|\s*(?:env\s+)?(?:sh|bash|zsh)\b"
    r"|wget\b[^|]*\|\s*(?:env\s+)?(?:sh|bash|zsh)\b"
    r")",
    re.IGNORECASE,
)

_SECRET_STORE_RE = re.compile(
    r"(?:\.ssh/|\.aws/|\.gnupg/|\.kube/|/\.jaeger/(?:caller_tokens|secrets\.env|authorized_grants\.json|webui_remote_password))",
    re.IGNORECASE,
)

# External side-effect tools that stay owner-gated even in Full Access unless explicitly allowlisted
_EXTERNAL_EFFECT_TOOLS = frozenset({
    "send_email",
    "email_send",
    "channel_send",
    "youtube_publish",
    "youtube_upload",
    "social_post",
    "spend_money",
    "record_business_spend",
})

_ENV_PREFIX_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*\s+")


def is_catastrophic_action(tool_name: str, arguments: Mapping[str, Any] | None = None) -> bool:
    """True when an action is catastrophic or targets secret stores (never auto-approved)."""
    args = dict(arguments or {})
    tool = str(tool_name or "").strip().lower()
    if tool in ("shell", "remote_exec", "run_command"):
        cmd = str(args.get("command") or args.get("cmd") or "").strip()
        if _CATASTROPHIC_CMD_RE.search(cmd) or _SECRET_STORE_RE.search(cmd):
            return True
    for k in ("path", "file_path", "target_path", "TargetFile"):
        val = str(args.get(k) or "").strip()
        if val and _SECRET_STORE_RE.search(val):
            return True
    return False


def is_external_effect_tool(tool_name: str, tier: str = "") -> bool:
    tool = str(tool_name or "").strip().lower()
    return tool in _EXTERNAL_EFFECT_TOOLS or str(tier or "").strip().lower() == "external_effect"


def _extract_shell_verb(command: str) -> str:
    cmd = str(command or "").strip()
    while True:
        m = _ENV_PREFIX_RE.match(cmd)
        if not m:
            break
        cmd = cmd[m.end():].lstrip()
    # Skip leading `cd ... && ` prefix so we classify the real command verb
    cd_m = re.match(r"^cd\s+\S+\s*&&\s*(.+)$", cmd)
    if cd_m:
        cmd = cd_m.group(1).strip()
    tok = cmd.split(None, 1)[0] if cmd else ""
    tok = os.path.basename(tok.strip("'\"`\\"))
    return tok.lower()[:40]


def derive_permission_pattern(tool_name: str, arguments: Mapping[str, Any] | None = None) -> tuple[str, str]:
    """Return `(pattern, human_label)` for an 'Always allow' rule derived from a tool call."""
    tool = str(tool_name or "tool").strip().lower()
    args = dict(arguments or {})
    if tool == "remote_exec":
        host = str(args.get("host") or args.get("alias") or args.get("target") or "*").strip().lower()
        return f"remote_exec:{host}", f"SSH commands on {host}"
    if tool in ("shell", "run_command"):
        cmd = str(args.get("command") or args.get("cmd") or "")
        verb = _extract_shell_verb(cmd) or "*"
        return f"shell:{verb}", f"Local `{verb}` shell commands"
    if tool in ("write_file", "edit_file", "delete_file"):
        raw_path = str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip()
        if raw_path:
            parent = str(Path(raw_path).expanduser().parent)
            return f"{tool}:{parent}", f"`{tool}` under {parent}"
        return f"{tool}:*", f"`{tool}` actions"
    return f"{tool}:*", f"`{tool}` actions"


class OwnerPermissionAllowlist:
    """Atomic JSON-backed owner allowlist store (`<state_dir>/permission_rules.json`)."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "permission_rules.json"
        self._lock = threading.RLock()

    def _load(self) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            rules = raw.get("rules") if isinstance(raw, Mapping) else raw
            if isinstance(rules, list):
                return [dict(r) for r in rules if isinstance(r, Mapping)]
        except (OSError, ValueError):
            pass
        return []

    def _save(self, rules: list[dict[str, Any]]) -> None:
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"version": 1, "updated_at": time.time(), "rules": rules}, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._path)

    def list_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load()

    def add_rule(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        pattern: str = "",
        summary: str = "",
    ) -> dict[str, Any]:
        tool = str(tool_name or "tool").strip().lower()
        derived_pattern, derived_label = derive_permission_pattern(tool, arguments)
        pat = str(pattern or derived_pattern).strip().lower()
        label = str(summary or derived_label).strip()[:180]
        with self._lock:
            rules = self._load()
            for existing in rules:
                if str(existing.get("pattern") or "").lower() == pat:
                    existing["updated_at"] = time.time()
                    self._save(rules)
                    return dict(existing)
            rec = {
                "rule_id": f"perm_{uuid.uuid4().hex[:8]}",
                "tool_name": tool,
                "pattern": pat,
                "label": label,
                "created_at": time.time(),
            }
            rules.append(rec)
            self._save(rules[-100:])
            return dict(rec)

    def remove_rule(self, rule_id: str) -> bool:
        rid = str(rule_id or "").strip()
        if not rid:
            return False
        with self._lock:
            rules = self._load()
            kept = [r for r in rules if str(r.get("rule_id") or "") != rid]
            if len(kept) == len(rules):
                return False
            self._save(kept)
            return True

    def matches(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """Return the matching rule dict if this tool call is pre-approved (and not catastrophic)."""
        if is_catastrophic_action(tool_name, arguments):
            return None
        tool = str(tool_name or "").strip().lower()
        derived_pattern, _ = derive_permission_pattern(tool, arguments)
        args = dict(arguments or {})
        with self._lock:
            rules = self._load()
        for r in rules:
            pat = str(r.get("pattern") or "").strip().lower()
            if not pat:
                continue
            if pat == derived_pattern or pat == f"{tool}:*":
                return dict(r)
            if tool in ("write_file", "edit_file", "delete_file") and pat.startswith(f"{tool}:"):
                prefix = pat.split(":", 1)[1]
                raw_path = str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip()
                if prefix and raw_path:
                    resolved = str(Path(raw_path).expanduser()).lower()
                    if resolved == prefix or resolved.startswith(prefix.rstrip("/") + "/"):
                        return dict(r)
        return None
