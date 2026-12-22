"""Validation, defaults, and privacy-safe redaction helpers for Mail Steward settings & state."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_macos.mail_steward import (
    ALLOWED_TRASH_NAMES,
    FORBIDDEN_DELETE_NAMES,
    PROVIDER_ACCOUNT_TRASH_NAMES,
    PROVIDER_CLIPS,
    ExecutionMode,
    ExecutionRecord,
    MailActionType,
    OutcomeStatus,
)

MIN_CADENCE_SECONDS = 60
MAX_CADENCE_SECONDS = 86_400
MIN_MESSAGES_PER_RUN = 1
MAX_MESSAGES_PER_RUN = 100
MIN_ACTIONS_PER_RUN = 0
MAX_ACTIONS_PER_RUN = 20
MAX_ACCOUNTS = 16
MAX_RULES = 64
MAX_STR_LEN = 256

ACCOUNT_SELECTION_MODES = frozenset({"all_connected", "explicit"})
UNSUBSCRIBE_UNSUPPORTED_REASON = (
    "Safe verified unsubscribe is not supported; Jaeger never clicks body links or contacts unknown senders."
)

_CONTROL_OR_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_HEX64_RE = re.compile(r"^[a-f0-9]{64}$")

ALLOWED_SETTINGS_KEYS = frozenset({
    "enabled",
    "execution_mode",
    "cadence_seconds",
    "max_messages_per_run",
    "max_actions_per_run",
    "filing_opt_in",
    "marketing_trash_opt_in",
    "vip_plist_path",
    "account_selection_mode",
    "excluded_accounts",
    "unsubscribe_policy",
    "accounts",
    "rules",
    "live_gates",
})


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{threading.get_ident()}")
    raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).debug("Failed to unlink temporary Mail Steward file", exc_info=True)
        raise


def redact_ledger_record(record: ExecutionRecord) -> dict[str, Any]:
    """Return a privacy-safe HTTP projection omitting raw RFC Message-ID, mailboxes, and details."""
    msg_hash = sha256_hex(record.rfc_message_id)[:16]
    return {
        "timestamp_utc": record.timestamp_utc,
        "message_ref": f"sha256:{msg_hash}",
        "origin_account": record.origin_account,
        "target_account": record.target_account,
        "status": record.status.value,
        "reason": record.reason,
        "rule_id": record.rule_id,
        "phase": record.phase,
        "source_count_after": record.source_count_after,
        "destination_count_after": record.destination_count_after,
    }


def summarize_records(records: Sequence[ExecutionRecord]) -> dict[str, int]:
    return {
        "evaluated": len(records),
        "planned_read_only": sum(1 for r in records if r.status == OutcomeStatus.PLANNED_READ_ONLY),
        "held": sum(1 for r in records if r.status == OutcomeStatus.HELD),
        "held_prior_unknown": sum(1 for r in records if r.status == OutcomeStatus.HELD_PRIOR_UNKNOWN),
        "verified_moved": sum(1 for r in records if r.status == OutcomeStatus.VERIFIED_MOVED),
        "unknown": sum(1 for r in records if r.status == OutcomeStatus.UNKNOWN),
        "aborted": sum(
            1
            for r in records
            if r.status
            in (
                OutcomeStatus.ABORTED_DRIFT,
                OutcomeStatus.ABORTED_PROTECTED,
                OutcomeStatus.ABORTED_MISSING,
                OutcomeStatus.RECHECK_TIMEOUT,
            )
        ),
        "verify_failed": sum(
            1
            for r in records
            if r.status
            in (
                OutcomeStatus.VERIFY_FAILED_NOT_MOVED,
                OutcomeStatus.VERIFY_FAILED_DUPLICATE,
                OutcomeStatus.VERIFY_FAILED_MISSING,
            )
        ),
    }


def default_live_gates() -> dict[str, Any]:
    return {
        "live_tcc_verified": False,
        "live_mail_verified": False,
        "pilot_approved": False,
        "live_filing_allowed": False,
        "blocking_reasons": [],
    }


def default_capabilities() -> dict[str, Any]:
    return {
        "discovery_supported": True,
        "execute_supported": True,
        "unsubscribe_supported": False,
        "unsubscribe_policy": "disabled",
        "unsubscribe_reason": UNSUBSCRIBE_UNSUPPORTED_REASON,
        "commands": ["move", "archive", "delete", "tag", "unsubscribe"],
        "provider_clips": {
            name: {
                "provider": clip.provider,
                "account": clip.account_name,
                "clears_inbox_on_move": clip.clears_inbox_on_move,
                "category_folders_accept_moves": clip.category_folders_accept_moves,
                "verified_live": clip.verified_live,
                "unsubscribe_supported": False,
            }
            for name, clip in PROVIDER_CLIPS.items()
        },
    }


def default_settings(live_gates: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "enabled": False,
        "execution_mode": ExecutionMode.READ_ONLY.value,
        "cadence_seconds": 300,
        "max_messages_per_run": 25,
        "max_actions_per_run": 0,
        "filing_opt_in": False,
        "marketing_trash_opt_in": False,
        "vip_plist_path": "",
        "account_selection_mode": "all_connected",
        "excluded_accounts": [],
        "unsubscribe_policy": "disabled",
        "accounts": {},
        "rules": [],
        "live_gates": json.loads(json.dumps(live_gates or default_live_gates())),
    }


def default_state() -> dict[str, Any]:
    return {
        "running": False,
        "run_count": 0,
        "last_run_at": None,
        "last_run_status": "idle",
        "last_error": None,
        "last_summary": {
            "evaluated": 0,
            "planned_read_only": 0,
            "held": 0,
            "held_prior_unknown": 0,
            "verified_moved": 0,
            "unknown": 0,
            "aborted": 0,
            "verify_failed": 0,
        },
        "vip_available": False,
    }


def check_clean_str(value: Any, *, field: str, max_len: int = MAX_STR_LEN, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{field} must be a non-empty string")
    if len(cleaned) > max_len:
        raise ValueError(f"{field} exceeds maximum length of {max_len}")
    if _CONTROL_OR_BIDI_RE.search(cleaned):
        raise ValueError(f"{field} contains forbidden control or bidi characters")
    return cleaned


def check_str_list(value: Any, *, field: str, max_items: int = 32, min_items: int = 0) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list of strings")
    if len(value) < min_items or len(value) > max_items:
        raise ValueError(f"{field} must contain between {min_items} and {max_items} items")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        cleaned = check_clean_str(item, field=field)
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def check_bounded_int(value: Any, *, field: str, low: int, high: int) -> int:
    if type(value) is not int:
        raise ValueError(f"{field} must be an integer between {low} and {high}")
    if value < low or value > high:
        raise ValueError(f"{field} must be between {low} and {high}")
    return value


def check_bool(value: Any, *, field: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{field} must be a boolean")
    return value


def validate_account_entry(account_id: str, raw: Any) -> dict[str, Any]:
    clean_id = check_clean_str(account_id, field="account_id", max_len=128)
    if not isinstance(raw, Mapping):
        raise ValueError(f"account {clean_id!r} configuration must be an object")

    enabled = check_bool(raw.get("enabled", False), field=f"accounts.{clean_id}.enabled")
    sources = check_str_list(
        raw.get("allowed_source_mailboxes", ["INBOX"]),
        field=f"accounts.{clean_id}.allowed_source_mailboxes",
        min_items=1,
        max_items=16,
    )
    destinations = check_str_list(
        raw.get("allowed_filing_destinations", []),
        field=f"accounts.{clean_id}.allowed_filing_destinations",
        min_items=0,
        max_items=32,
    )
    for dst in destinations:
        if dst.lower() in FORBIDDEN_DELETE_NAMES:
            raise ValueError(f"accounts.{clean_id}: destination {dst!r} is forbidden (permanent delete)")

    raw_trash = raw.get("normal_trash_mailbox")
    trash_mailbox: str | None = None
    if raw_trash is not None and raw_trash != "":
        trash_mailbox = check_clean_str(raw_trash, field=f"accounts.{clean_id}.normal_trash_mailbox")
        if trash_mailbox.lower() in FORBIDDEN_DELETE_NAMES:
            raise ValueError(f"accounts.{clean_id}: normal_trash_mailbox {trash_mailbox!r} is forbidden")
        normalized_trash = trash_mailbox.removeprefix("[Gmail]/") if clean_id == "Google" else trash_mailbox
        if normalized_trash not in ALLOWED_TRASH_NAMES:
            raise ValueError(
                f"accounts.{clean_id}: normal_trash_mailbox {trash_mailbox!r} is not an allowed normal Trash mailbox"
            )
        expected = PROVIDER_ACCOUNT_TRASH_NAMES.get(clean_id)
        if expected and trash_mailbox not in expected:
            raise ValueError(
                f"accounts.{clean_id}: normal_trash_mailbox {trash_mailbox!r} does not match expected Trash {expected}"
            )

    raw_uid = raw.get("account_uid")
    account_uid = ""
    if raw_uid is not None and raw_uid != "":
        account_uid = check_clean_str(raw_uid, field=f"accounts.{clean_id}.account_uid", max_len=256)

    raw_identity = raw.get("account_identity")
    account_identity = ""
    if raw_identity is not None and raw_identity != "":
        account_identity = check_clean_str(
            raw_identity, field=f"accounts.{clean_id}.account_identity", max_len=64
        ).lower()
        if not _HEX64_RE.fullmatch(account_identity):
            raise ValueError(f"accounts.{clean_id}.account_identity must be a 64-char hex sha256 digest")

    if account_uid:
        expected_identity = sha256_hex(account_uid)
        if account_identity and account_identity != expected_identity:
            raise ValueError(f"accounts.{clean_id}.account_identity does not match sha256(account_uid)")
        account_identity = expected_identity

    entry: dict[str, Any] = {
        "account_id": clean_id,
        "enabled": enabled,
        "allowed_source_mailboxes": sources,
        "allowed_filing_destinations": destinations,
        "normal_trash_mailbox": trash_mailbox,
    }
    if account_uid:
        entry["account_uid"] = account_uid
    if account_identity:
        entry["account_identity"] = account_identity
    return entry


def validate_rule_entry(raw: Any, *, known_account_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("each rule must be an object")

    rule_id = check_clean_str(raw.get("rule_id"), field="rules.rule_id", max_len=128)
    account_id = check_clean_str(raw.get("account_id"), field=f"rules.{rule_id}.account_id", max_len=128)
    if account_id not in known_account_ids:
        raise ValueError(f"rule {rule_id!r} references unknown account {account_id!r}")

    category = check_clean_str(
        raw.get("category", ""),
        field=f"rules.{rule_id}.category",
        max_len=64,
        allow_empty=True,
    )
    action_raw = check_clean_str(raw.get("action"), field=f"rules.{rule_id}.action", max_len=32)
    try:
        action = MailActionType(action_raw).value
    except ValueError as exc:
        raise ValueError(f"rule {rule_id!r} has unsupported action {action_raw!r}") from exc

    raw_dest = raw.get("destination_mailbox")
    dest_mailbox: str | None = None
    if raw_dest is not None and raw_dest != "":
        dest_mailbox = check_clean_str(raw_dest, field=f"rules.{rule_id}.destination_mailbox")
        if dest_mailbox.lower() in FORBIDDEN_DELETE_NAMES:
            raise ValueError(f"rule {rule_id!r}: destination {dest_mailbox!r} is forbidden")

    enabled = check_bool(raw.get("enabled", False), field=f"rules.{rule_id}.enabled")
    sources = check_str_list(
        raw.get("allowed_source_mailboxes", ["INBOX"]),
        field=f"rules.{rule_id}.allowed_source_mailboxes",
        min_items=1,
        max_items=16,
    )
    sender_addresses = check_str_list(
        raw.get("sender_addresses", []),
        field=f"rules.{rule_id}.sender_addresses",
        max_items=64,
    )
    sender_domains = check_str_list(
        raw.get("sender_domains", []),
        field=f"rules.{rule_id}.sender_domains",
        max_items=64,
    )
    list_ids = check_str_list(
        raw.get("list_ids", []),
        field=f"rules.{rule_id}.list_ids",
        max_items=32,
    )
    subject_prefixes = check_str_list(
        raw.get("subject_prefixes", []),
        field=f"rules.{rule_id}.subject_prefixes",
        max_items=32,
    )

    raw_headers = raw.get("required_headers", [])
    if not isinstance(raw_headers, list) or len(raw_headers) > 16:
        raise ValueError(f"rules.{rule_id}.required_headers must be a list of up to 16 [name, value] pairs")
    required_headers: list[list[str]] = []
    for pair in raw_headers:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"rules.{rule_id}.required_headers entries must be [name, value] pairs")
        h_name = check_clean_str(pair[0], field=f"rules.{rule_id}.required_headers.name", max_len=128)
        h_val = check_clean_str(pair[1], field=f"rules.{rule_id}.required_headers.value", max_len=256)
        required_headers.append([h_name, h_val])

    return {
        "rule_id": rule_id,
        "account_id": account_id,
        "category": category,
        "action": action,
        "destination_mailbox": dest_mailbox,
        "enabled": enabled,
        "allowed_source_mailboxes": sources,
        "sender_addresses": sender_addresses,
        "sender_domains": sender_domains,
        "list_ids": list_ids,
        "required_headers": required_headers,
        "subject_prefixes": subject_prefixes,
        "match_unprotected": check_bool(raw.get("match_unprotected", False), field=f"rules.{rule_id}.match_unprotected"),
    }


def validate_settings_payload(
    payload: Mapping[str, Any],
    *,
    live_gates: Mapping[str, Any],
    enforce_live_gates: bool = False,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("settings payload must be a JSON object")

    gates = json.loads(json.dumps(live_gates))
    enabled = check_bool(payload.get("enabled", False), field="enabled")
    mode_raw = check_clean_str(
        payload.get("execution_mode", ExecutionMode.READ_ONLY.value),
        field="execution_mode",
        max_len=32,
    )
    if mode_raw not in (ExecutionMode.READ_ONLY.value, ExecutionMode.EXECUTE.value):
        raise ValueError("execution_mode must be 'read_only' or 'execute'")
    if enforce_live_gates and mode_raw == ExecutionMode.EXECUTE.value and not gates.get("live_filing_allowed", False):
        raise ValueError(
            "execution_mode must remain 'read_only' until live TCC/Mail verification and pilot approval are granted"
        )

    cadence_seconds = check_bounded_int(
        payload.get("cadence_seconds", 300),
        field="cadence_seconds",
        low=MIN_CADENCE_SECONDS,
        high=MAX_CADENCE_SECONDS,
    )
    max_messages = check_bounded_int(
        payload.get("max_messages_per_run", 25),
        field="max_messages_per_run",
        low=MIN_MESSAGES_PER_RUN,
        high=MAX_MESSAGES_PER_RUN,
    )
    max_actions = check_bounded_int(
        payload.get("max_actions_per_run", 0),
        field="max_actions_per_run",
        low=MIN_ACTIONS_PER_RUN,
        high=MAX_ACTIONS_PER_RUN,
    )
    filing_opt_in = check_bool(payload.get("filing_opt_in", False), field="filing_opt_in")
    marketing_trash_opt_in = check_bool(
        payload.get("marketing_trash_opt_in", False),
        field="marketing_trash_opt_in",
    )
    vip_plist_path = check_clean_str(
        payload.get("vip_plist_path", ""),
        field="vip_plist_path",
        max_len=512,
        allow_empty=True,
    )

    selection_mode = check_clean_str(
        payload.get("account_selection_mode", "all_connected"),
        field="account_selection_mode",
        max_len=32,
    )
    if selection_mode not in ACCOUNT_SELECTION_MODES:
        raise ValueError("account_selection_mode must be 'all_connected' or 'explicit'")

    excluded_accounts = check_str_list(
        payload.get("excluded_accounts", []),
        field="excluded_accounts",
        min_items=0,
        max_items=MAX_ACCOUNTS,
    )

    unsubscribe_policy = check_clean_str(
        payload.get("unsubscribe_policy", "disabled"),
        field="unsubscribe_policy",
        max_len=32,
    )
    if unsubscribe_policy != "disabled":
        raise ValueError(
            "verified unsubscribe is currently unsupported; unsubscribe_policy must remain 'disabled'"
        )

    raw_accounts = payload.get("accounts", {})
    if not isinstance(raw_accounts, Mapping):
        raise ValueError("accounts must be an object mapping account_id to account config")
    if len(raw_accounts) > MAX_ACCOUNTS:
        raise ValueError(f"accounts cannot exceed {MAX_ACCOUNTS} entries")
    validated_accounts: dict[str, dict[str, Any]] = {}
    for acc_id, acc_cfg in raw_accounts.items():
        entry = validate_account_entry(str(acc_id), acc_cfg)
        validated_accounts[entry["account_id"]] = entry

    raw_rules = payload.get("rules", [])
    if not isinstance(raw_rules, list):
        raise ValueError("rules must be a list")
    if len(raw_rules) > MAX_RULES:
        raise ValueError(f"rules cannot exceed {MAX_RULES} entries")
    validated_rules: list[dict[str, Any]] = []
    seen_rule_ids: set[str] = set()
    known_accounts = set(validated_accounts.keys())
    for rule_raw in raw_rules:
        rule_entry = validate_rule_entry(rule_raw, known_account_ids=known_accounts)
        if rule_entry["rule_id"] in seen_rule_ids:
            raise ValueError(f"duplicate rule_id: {rule_entry['rule_id']!r}")
        seen_rule_ids.add(rule_entry["rule_id"])
        validated_rules.append(rule_entry)

    return {
        "enabled": enabled,
        "execution_mode": mode_raw,
        "cadence_seconds": cadence_seconds,
        "max_messages_per_run": max_messages,
        "max_actions_per_run": max_actions,
        "filing_opt_in": filing_opt_in,
        "marketing_trash_opt_in": marketing_trash_opt_in,
        "vip_plist_path": vip_plist_path,
        "account_selection_mode": selection_mode,
        "excluded_accounts": excluded_accounts,
        "unsubscribe_policy": unsubscribe_policy,
        "accounts": validated_accounts,
        "rules": validated_rules,
        "live_gates": gates,
    }
