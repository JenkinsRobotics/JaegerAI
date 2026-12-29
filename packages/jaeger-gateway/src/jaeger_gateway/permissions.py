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
from typing import Any, Iterable, Mapping
import logging
logger = logging.getLogger(__name__)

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

# These tools require a fresh owner decision even in Full Access.
_EXTERNAL_EFFECT_TOOLS = frozenset({
    "send_email",
    "email_send",
    "mail_send",
    "mail_move",
    "mail_archive",
    "mail_delete",
    "mail_tag",
    "send_message",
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


def is_external_effect_tool(
    tool_name: str, tier: str = "", *, source: str = "",
) -> bool:
    tool = str(tool_name or "").strip().lower()
    if str(tier or "").strip().lower() == "external_effect":
        return True
    # The built-in outbox stages a local, redacted draft with approved=False.
    # Only its separate owner-local approve_delivery route can send that draft.
    if tool == "channel_send" and source == "jaeger-channels":
        return False
    return tool in _EXTERNAL_EFFECT_TOOLS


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



_POSITIVE_APPROVAL_DECISIONS = frozenset({
    "approve",
    "approved",
    "allow",
    "allow_once",
    "allow_session",
    "session",
    "allow_always",
    "always",
    "yes",
})

_NON_RULE_TOOLS = frozenset({"schedule-proposal"})
_ACTION_LINE_RE = re.compile(r"Action:\s*([A-Za-z0-9_.-]+)\((.*)\)\s*$", re.DOTALL)
_HOST_FIELD_RE = re.compile(r"""['"]?(?:host|alias|target)['"]?\s*[:=]\s*['"]([A-Za-z0-9._-]+)['"]""", re.IGNORECASE)
_CMD_FIELD_RE = re.compile(r"""['"]?(?:command|cmd)['"]?\s*[:=]\s*['"]([^'"]{1,240})['"]""", re.IGNORECASE)
_PATH_FIELD_RE = re.compile(r"""['"]?(?:path|file_path|target_path|TargetFile)['"]?\s*[:=]\s*['"]([^'"]{1,240})['"]""", re.IGNORECASE)


def _extract_approval_arguments(tool_name: str, prompt: str) -> dict[str, Any]:
    """Best-effort extraction of tool arguments from an approval prompt string."""
    tool = str(tool_name or "").strip().lower()
    text = str(prompt or "").strip()
    m = _ACTION_LINE_RE.search(text)
    preview = m.group(2).strip() if m else ""
    if not preview:
        return {}
    if tool == "remote_exec":
        hm = _HOST_FIELD_RE.search(preview)
        cm = _CMD_FIELD_RE.search(preview)
        out: dict[str, Any] = {}
        if hm:
            out["host"] = hm.group(1)
        if cm:
            out["command"] = cm.group(1)
        return out
    if tool in ("shell", "run_command"):
        if preview.startswith("{"):
            cm = _CMD_FIELD_RE.search(preview)
            if cm:
                return {"command": cm.group(1)}
            return {}
        return {"command": preview}
    if tool in ("write_file", "edit_file", "delete_file"):
        if preview.startswith("{"):
            pm = _PATH_FIELD_RE.search(preview)
            if pm:
                return {"path": pm.group(1)}
            return {}
        return {"path": preview}
    return {}


class OwnerPermissionAllowlist:
    """Atomic JSON-backed owner allowlist store (`<state_dir>/permission_rules.json`)."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._path = self._dir / "permission_rules.json"
        self._lock = threading.RLock()
        self._session_rules: dict[str, list[dict[str, Any]]] = {}
        self._daily_spend: dict[str, list[tuple[float, float]]] = {}

    def _load(self) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            rules = raw.get("rules") if isinstance(raw, Mapping) else raw
            if isinstance(rules, list):
                return [dict(r) for r in rules if isinstance(r, Mapping)]
        except (OSError, ValueError):
            logger.debug("Suppressed exception", exc_info=True)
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
        effect: str = "allow",
    ) -> dict[str, Any]:
        tool = str(tool_name or "tool").strip().lower()
        clean_effect = "block" if str(effect or "allow").strip().lower() in ("block", "deny") else "allow"
        derived_pattern, derived_label = derive_permission_pattern(tool, arguments)
        pat = str(pattern or derived_pattern).strip().lower()
        label = str(summary or derived_label).strip()[:180]
        with self._lock:
            rules = self._load()
            for existing in rules:
                if str(existing.get("pattern") or "").lower() == pat:
                    existing["effect"] = clean_effect
                    existing["label"] = label
                    existing["updated_at"] = time.time()
                    self._save(rules)
                    return dict(existing)
            rec = {
                "rule_id": f"perm_{uuid.uuid4().hex[:8]}",
                "tool_name": tool,
                "pattern": pat,
                "effect": clean_effect,
                "label": label,
                "created_at": time.time(),
            }
            rules.append(rec)
            self._save(rules[-100:])
            return dict(rec)

    def add_session_rule(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        pattern: str = "",
    ) -> dict[str, Any]:
        """In-memory 'Allow for this session' grant (OpenMausBot pattern; not persisted to disk)."""
        sid = str(session_id or "default").strip() or "default"
        tool = str(tool_name or "tool").strip().lower()
        derived_pattern, derived_label = derive_permission_pattern(tool, arguments)
        pat = str(pattern or derived_pattern).strip().lower()
        rec = {
            "rule_id": f"sess_{uuid.uuid4().hex[:8]}",
            "tool_name": tool,
            "pattern": pat,
            "effect": "allow",
            "label": derived_label,
            "session_id": sid,
            "created_at": time.time(),
        }
        with self._lock:
            bucket = self._session_rules.setdefault(sid, [])
            if not any(str(r.get("pattern") or "").lower() == pat for r in bucket):
                bucket.append(rec)
        return dict(rec)

    def clear_session_rules(self, session_id: str) -> None:
        with self._lock:
            self._session_rules.pop(str(session_id or "").strip(), None)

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

    def update_rule(
        self,
        rule_id: str,
        *,
        pattern: str | None = None,
        summary: str | None = None,
        effect: str | None = None,
    ) -> dict[str, Any] | None:
        """Edit an existing persistent permission rule's pattern, label, or effect."""
        rid = str(rule_id or "").strip()
        if not rid:
            return None
        clean_effect: str | None = None
        if effect is not None:
            raw_eff = str(effect).strip().lower()
            if raw_eff == "allow":
                clean_effect = "allow"
            elif raw_eff in ("block", "deny"):
                clean_effect = "block"
            else:
                raise ValueError("effect must be 'allow' or 'block'")
        clean_pat: str | None = None
        if pattern is not None:
            clean_pat = str(pattern).strip().lower()[:180]
            if not clean_pat:
                raise ValueError("pattern cannot be empty")
        with self._lock:
            rules = self._load()
            target: dict[str, Any] | None = None
            for r in rules:
                if str(r.get("rule_id") or "") == rid:
                    target = r
                    break
            if target is None:
                return None
            if clean_pat is not None:
                for other in rules:
                    if str(other.get("rule_id") or "") != rid and str(other.get("pattern") or "").lower() == clean_pat:
                        raise ValueError(f"duplicate pattern: {clean_pat}")
                target["pattern"] = clean_pat
                if ":" in clean_pat:
                    prefix = clean_pat.split(":", 1)[0].strip()
                    if prefix:
                        target["tool_name"] = prefix
            if clean_effect is not None:
                target["effect"] = clean_effect
            if summary is not None:
                clean_label = str(summary).strip()[:180]
                if not clean_label:
                    raise ValueError("label cannot be empty")
                target["label"] = clean_label
            target["updated_at"] = time.time()
            self._save(rules)
            return dict(target)

    def mine_approval_suggestions(
        self,
        approvals: Iterable[Mapping[str, Any]],
        *,
        min_count: int = 2,
    ) -> list[dict[str, Any]]:
        """Mine repeated past approvals into candidate allowlist rules not yet covered."""
        threshold = max(1, min(50, int(min_count)))
        existing_patterns = {str(r.get("pattern") or "").strip().lower() for r in self.list_rules()}
        buckets: dict[str, dict[str, Any]] = {}
        for row in approvals:
            status = str(row.get("status") or "").strip().lower()
            decision = str(row.get("decision") or "").strip().lower()
            if status != "approved" or (decision and decision not in _POSITIVE_APPROVAL_DECISIONS):
                continue
            tool = str(row.get("tool_name") or "").strip().lower()
            if not tool or tool in _NON_RULE_TOOLS or is_external_effect_tool(tool):
                continue
            prompt = str(row.get("prompt") or "")
            raw_args = row.get("arguments")
            args = dict(raw_args) if isinstance(raw_args, Mapping) else _extract_approval_arguments(tool, prompt)
            if is_catastrophic_action(tool, args):
                continue
            pat, label = derive_permission_pattern(tool, args)
            pat_key = pat.strip().lower()
            if not pat_key or pat_key in existing_patterns:
                continue
            ts = float(row.get("resolved_at") or row.get("created_at") or 0.0)
            entry = buckets.get(pat_key)
            if entry is None:
                entry = {
                    "tool_name": tool,
                    "pattern": pat_key,
                    "label": label,
                    "effect": "allow",
                    "approved_count": 0,
                    "last_approved_at": ts,
                    "sample_prompts": [],
                }
                buckets[pat_key] = entry
            entry["approved_count"] += 1
            if ts > entry["last_approved_at"]:
                entry["last_approved_at"] = ts
            snippet = " ".join(prompt.split())[:140]
            if snippet and snippet not in entry["sample_prompts"] and len(entry["sample_prompts"]) < 3:
                entry["sample_prompts"].append(snippet)
        results = [item for item in buckets.values() if item["approved_count"] >= threshold]
        results.sort(key=lambda item: (-item["approved_count"], -item["last_approved_at"], item["pattern"]))
        return results

    def check_spending_limit(
        self,
        *,
        scope_key: str,
        amount_usd: float,
        limit_usd: float | None,
        record: bool = False,
    ) -> tuple[bool, float]:
        """Check cumulative 24h spend against `limit_usd` (Rakazo spending limit pattern)."""
        amt = max(0.0, float(amount_usd or 0.0))
        now = time.time()
        cutoff = now - 86400.0
        key = str(scope_key or "global").strip().lower()
        with self._lock:
            entries = [(ts, val) for ts, val in self._daily_spend.get(key, []) if ts >= cutoff]
            spent = sum(val for _, val in entries)
            if limit_usd is not None and (spent + amt) > float(limit_usd):
                self._daily_spend[key] = entries
                return False, round(spent, 4)
            if record and amt > 0.0:
                entries.append((now, amt))
            self._daily_spend[key] = entries
            return True, round(spent + (amt if record else 0.0), 4)

    @staticmethod
    def _rule_matches(r: Mapping[str, Any], tool: str, derived_pattern: str, args: Mapping[str, Any]) -> bool:
        pat = str(r.get("pattern") or "").strip().lower()
        if not pat:
            return False
        if pat == derived_pattern or pat == f"{tool}:*":
            return True
        if tool in ("write_file", "edit_file", "delete_file") and pat.startswith(f"{tool}:"):
            prefix = pat.split(":", 1)[1]
            raw_path = str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip()
            if prefix and raw_path:
                resolved = str(Path(raw_path).expanduser()).lower()
                if resolved == prefix or resolved.startswith(prefix.rstrip("/") + "/"):
                    return True
        return False

    def match_block(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """Return matching explicit Block rule (wins in EVERY mode, including Full access)."""
        tool = str(tool_name or "").strip().lower()
        derived_pattern, _ = derive_permission_pattern(tool, arguments)
        args = dict(arguments or {})
        with self._lock:
            rules = self._load()
        for r in rules:
            if str(r.get("effect") or "allow").strip().lower() != "block":
                continue
            if self._rule_matches(r, tool, derived_pattern, args):
                return dict(r)
        return None

    def matches(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        session_id: str = "",
    ) -> dict[str, Any] | None:
        """Return matching allow rule (disk or in-memory session) if not catastrophic and not blocked."""
        if is_catastrophic_action(tool_name, arguments):
            return None
        if self.match_block(tool_name, arguments) is not None:
            return None
        tool = str(tool_name or "").strip().lower()
        derived_pattern, _ = derive_permission_pattern(tool, arguments)
        args = dict(arguments or {})
        with self._lock:
            rules = self._load()
            sess_rules = list(self._session_rules.get(str(session_id or "").strip(), ())) if session_id else []
        for r in (*sess_rules, *rules):
            if str(r.get("effect") or "allow").strip().lower() == "block":
                continue
            if self._rule_matches(r, tool, derived_pattern, args):
                return dict(r)
        return None
