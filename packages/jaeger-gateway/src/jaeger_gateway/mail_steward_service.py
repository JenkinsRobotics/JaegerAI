# health: allow JH009 -- Mail Steward add-on service landed on 0.0.9-dev; modular split tracked in docs/ROADMAP.md
"""Jaeger-owned Mail Steward add-on service: bounded settings, discovery, and opt-in execution.

Safety invariants:
- Default OFF (`enabled=False`) and safe READ_ONLY (`execution_mode="read_only"`).
- Live Mail.app invocation and execute mode remain gated behind server-side `live_gates`
  (never client-overridable via HTTP PUT /settings or settings.json).
- Isolated synthetic tests may attach a fake AppleScript subprocess runner and/or
  server-side live gates to exercise the full discovery -> scan -> verify -> write -> sync
  pipeline without ever touching live Mail.app or this Mac's installed Jaeger.
- Never infers VIP=False; duplicate/unknown operations held with zero blind retries.
- Verified unsubscribe is explicitly exposed as unsupported (`unsubscribe_supported=False`).
- Privacy: status, visible state, and HTTP ledger omit raw email bodies, sender
  addresses, subjects, raw RFC Message-IDs, and raw mailbox names. Full records
  are preserved only in the private 0600 on-disk JSONL ledger for reconciliation.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from jaeger_macos.mail_steward.adapter import MailStoreError, RecheckTimeoutError
from jaeger_macos.mail_steward.scanner import _load_vip_snapshot_fail_closed
from jaeger_macos.mail_steward.vip import DEFAULT_VIP_PLIST_PATH, diagnose_vip_source
from jaeger_macos.mail_steward import (
    AccountConfig,
    AppleMailTransport,
    DuplicateMessageIdError,
    ExecutionMode,
    FilingRule,
    InMemoryMailStore,
    JsonlLedger,
    LocalVIPSource,
    MailActionType,
    MailBackendError,
    MailBackendTimeoutError,
    MailLocalIndex,
    MailSteward,
    MailStoreAdapter,
    MessageSnapshot,
    OptInPolicy,
    SourceMailStoreAdapter,
    TCCPermissionError,
    build_account_routes,
    discover_connected_accounts,
    execute_clip_command,
    evaluate_message_eligibility,
    get_provider_clip,
    resolve_canonical_source_mailbox,
    scan_accounts_read_only,
    stable_index_key,
    resolve_effective_accounts,
    run_mail_steward_cycle,
)
from jaeger_macos.mail_steward.transport import OSASCRIPT_BIN, SubprocessRunner

from .mail_steward_schema import (
    ALLOWED_SETTINGS_KEYS,
    atomic_write_json,
    default_capabilities,
    default_live_gates,
    default_settings,
    default_state,
    redact_ledger_record,
    sha256_hex,
    summarize_records,
    utc_now_iso,
    validate_settings_payload,
)


class MailStewardAddonService:
    """Jaeger-owned Mail Steward add-on settings, account discovery, visible state, and worker."""

    def __init__(
        self,
        state_dir: Path,
        *,
        global_bus: Any = None,
        applescript_runner: SubprocessRunner | None = None,
        osascript_bin: str = OSASCRIPT_BIN,
    ) -> None:
        self._root = Path(state_dir).expanduser().resolve() / "mail_steward"
        self._settings_path = self._root / "settings.json"
        self._state_path = self._root / "state.json"
        self._ledger_path = self._root / "ledger.jsonl"
        self._global_bus = global_bus

        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        self._next_due_monotonic: float = 0.0
        self._generation: int = 0

        # Server-side-only activation gates (never writable via HTTP PUT /settings).
        self._live_gates: dict[str, Any] = default_live_gates()

        # Injectable AppleScript subprocess runner for isolated synthetic tests.
        # When None, real /usr/bin/osascript is NEVER invoked while live gates are closed.
        self._applescript_runner: SubprocessRunner | None = applescript_runner
        self._osascript_bin: str = osascript_bin

        # Legacy synthetic runtime hooks (unit tests).
        self._synthetic_fetcher: Callable[[Mapping[str, Any]], Sequence[MessageSnapshot]] | None = None
        self._synthetic_adapter: MailStoreAdapter | None = None

        self._settings: dict[str, Any] = self._load_settings()
        self._state: dict[str, Any] = self._load_state()
        self._ledger = JsonlLedger(self._ledger_path)
        self._index = MailLocalIndex(self._root / "index.sqlite3")
        self._live_indexing = False

    @property
    def root_dir(self) -> Path:
        return self._root

    def set_synthetic_runtime(
        self,
        *,
        message_fetcher: Callable[[Mapping[str, Any]], Sequence[MessageSnapshot]] | None,
        adapter: MailStoreAdapter | None,
    ) -> None:
        """Attach an isolated synthetic fetcher/adapter for unit/integration testing."""
        with self._lock:
            self._synthetic_fetcher = message_fetcher
            self._synthetic_adapter = adapter

    def set_applescript_runner(
        self,
        runner: SubprocessRunner | None,
        *,
        osascript_bin: str = OSASCRIPT_BIN,
    ) -> None:
        """Attach an isolated fake AppleScript runner to test the real transport/executor path."""
        with self._lock:
            self._applescript_runner = runner
            self._osascript_bin = osascript_bin

    def set_live_gates(
        self,
        *,
        live_tcc_verified: bool,
        live_mail_verified: bool,
        pilot_approved: bool,
        blocking_reasons: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Update server-side activation gates (never exposed to HTTP settings mutation)."""
        tcc_ok = bool(live_tcc_verified)
        mail_ok = bool(live_mail_verified)
        pilot_ok = bool(pilot_approved)
        allowed = tcc_ok and mail_ok and pilot_ok
        if blocking_reasons is not None:
            reasons = [str(r) for r in blocking_reasons if str(r).strip()]
        else:
            reasons = []
            if not (tcc_ok and mail_ok):
                reasons.append(
                    "live TCC/Mail.app read-only verification under installed Jaeger identity not completed"
                )
            if not pilot_ok:
                reasons.append("separate two-message post-sync pilot approval not granted")

        gates = {
            "live_tcc_verified": tcc_ok,
            "live_mail_verified": mail_ok,
            "pilot_approved": pilot_ok,
            "live_filing_allowed": allowed,
            "blocking_reasons": reasons,
        }
        with self._lock:
            self._live_gates = gates
            self._generation += 1
            self._settings["live_gates"] = json.loads(json.dumps(gates))
            if not allowed and self._settings.get("execution_mode") == ExecutionMode.EXECUTE.value:
                self._settings["execution_mode"] = ExecutionMode.READ_ONLY.value
            return json.loads(json.dumps(self._live_gates))

    def _probe_read_only_transport(self, *, timeout_seconds: float = 5.0) -> dict[str, Any]:
        """Run a bounded read-only probe against the active transport/runner without launching Mail.app."""
        with self._lock:
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
        active_runner = runner if runner is not None else subprocess.run
        try:
            res = discover_connected_accounts(
                timeout_seconds=timeout_seconds,
                runner=active_runner,
                osascript_bin=osascript_bin,
            )
        except OSError as exc:
            return {
                "available": False,
                "error": f"{type(exc).__name__}: {exc}",
                "tcc_denied": False,
                "account_count": 0,
            }
        err = res.error or None
        return {
            "available": bool(res.available),
            "error": err,
            "tcc_denied": bool(err and "TCCPermissionError" in err),
            "account_count": len(res.accounts),
        }

    def readiness(self) -> dict[str, Any]:
        """Actual gate/readiness snapshot. Uses bounded read-only probe; never sets execution gates."""
        with self._lock:
            gates = json.loads(json.dumps(self._live_gates))
            settings = json.loads(json.dumps(self._settings))
            has_synthetic_adapter = self._synthetic_adapter is not None
            has_synthetic = has_synthetic_adapter or self._applescript_runner is not None
        if has_synthetic_adapter and self._applescript_runner is None:
            probe = {"available": True, "error": None, "tcc_denied": False, "account_count": 0}
        else:
            probe = self._probe_read_only_transport()
        reasons = [str(r) for r in (gates.get("blocking_reasons") or []) if str(r).strip()]
        if not settings.get("enabled", False):
            reasons.append("addon_disabled")
        scan_ready = bool(has_synthetic_adapter or probe["available"])
        if not scan_ready:
            if probe.get("tcc_denied"):
                reasons.append("tcc_permission_denied")
            if probe.get("error"):
                reasons.append(str(probe["error"]))
            else:
                reasons.append("scan_unavailable")
        execute_ready = scan_ready and bool(gates.get("live_filing_allowed", False))
        return {
            "ok": True,
            "live_operation": False,
            "enabled": bool(settings.get("enabled", False)),
            "execution_mode": str(settings.get("execution_mode", ExecutionMode.READ_ONLY.value)),
            "scan_ready": scan_ready,
            "execute_ready": execute_ready,
            "synthetic_runtime": has_synthetic,
            "read_only_probe": probe,
            "live_gates": gates,
            "blocking_reasons": reasons,
            "vip_diagnostics": self.vip_diagnostics(),
            "indexing": {
                "ready": False,
                "live_indexing": False,
                "pending_reason": "live_indexing_not_started",
                "stable_key": "account_id+rfc_message_id",
                "stores_content": False,
                "cloud_content": False,
                **self._index.stats(),
            },
        }

    def vip_diagnostics(self) -> dict[str, Any]:
        """Read-only VIP probe under this process identity. No addresses."""
        configured = str(self._settings.get("vip_plist_path") or "").strip()
        return diagnose_vip_source(Path(configured) if configured else None)

    def pilot_status(self) -> dict[str, Any]:
        """Owner-facing four-provider archive pilot blockers. Never writes Mail."""
        ready = self.readiness()
        vip = dict(ready.get("vip_diagnostics") or self.vip_diagnostics())
        remaining = list(ready.get("blocking_reasons") or [])
        if not vip.get("load_ok"):
            remaining.append("vip_unavailable")
        providers = []
        for account in ("iCloud", "Yahoo!", "Google", "Exchange"):
            try:
                clip = get_provider_clip(account)
            except KeyError:
                logging.getLogger(__name__).debug("No Mail Steward provider clip registered for %s", account)
                continue
            providers.append({
                "account": clip.account_name,
                "preferred_command": "mail_archive",
                "archive_mailbox": clip.archive_box,
                "junk_mailbox": clip.junk_box,
                "trash_mailbox": clip.trash_box,
                "source_mailbox": clip.inbox,
                "permanent_delete": False,
            })
        return {
            "ok": True,
            "live_operation": False,
            "write_owner": "MailStewardAddonService.execute_command",
            "preferred_command": "mail_archive",
            "providers": providers,
            "execute_ready": bool(ready.get("execute_ready")),
            "blocking_reasons": remaining,
            "live_gates": ready.get("live_gates"),
            "vip": {
                "load_ok": vip.get("load_ok"),
                "error": vip.get("error"),
                "error_class": vip.get("error_class"),
                "mode": vip.get("mode"),
                "owner_match": vip.get("owner_match"),
                "euid": vip.get("euid"),
                "mail_dir_mode": vip.get("mail_dir_mode"),
                "mail_dir_quarantined": vip.get("mail_dir_quarantined"),
                "entry_count": vip.get("entry_count"),
            },
            "live_path": [
                "restart Jaeger so this process loads the checkout",
                "mail_vip_diagnostics then mail_pilot",
                "independently verify live_tcc + live_mail (server-side gates; not HTTP)",
                "owner enable + filing_opt_in + execution_mode execute after gates",
                "owner MCP-approve each mail_archive(account, rfc_message_id)",
                "verify via mail_list source empty / archive count",
            ],
        }

    def _with_provenance(self, payload: Mapping[str, Any], *, backend: str) -> dict[str, Any]:
        """Attach actual backend/live_operation. Never invent a live write; never force False over a live write."""
        out = dict(payload)
        out["backend"] = backend
        status = str(out.get("status") or "")
        wrote = status == "verified_moved"
        live_execute_cycle = (
            backend == "apple_mail_transport"
            and str(out.get("mode") or "") == ExecutionMode.EXECUTE.value
            and status == "completed"
        )
        out["live_operation"] = bool(backend == "apple_mail_transport" and (wrote or live_execute_cycle))
        return out

    def capabilities(self) -> dict[str, Any]:
        return default_capabilities()

    def _load_settings(self) -> dict[str, Any]:
        if not self._settings_path.is_file():
            return default_settings(self._live_gates)
        try:
            raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                candidate = dict(raw)
                return validate_settings_payload(candidate, live_gates=self._live_gates)
        except Exception:
            logging.getLogger(__name__).debug("Failed to load Mail Steward settings; using defaults", exc_info=True)
        return default_settings(self._live_gates)

    def _load_state(self) -> dict[str, Any]:
        if not self._state_path.is_file():
            return default_state()
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = default_state()
                merged.update({k: raw[k] for k in merged if k in raw})
                merged["running"] = False
                return merged
        except Exception:
            logging.getLogger(__name__).debug("Failed to load Mail Steward state; using defaults", exc_info=True)
        return default_state()

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            out = json.loads(json.dumps(self._settings))
            out["live_gates"] = json.loads(json.dumps(self._live_gates))
            return out

    def update_settings(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Safely merge a partial or full settings payload without dropping omitted fields.

        - Omitted top-level fields (including `accounts` and `rules`) retain their saved values.
        - Unknown top-level keys are rejected with ValueError.
        - `live_gates` is server-managed and never client-overridable.
        """
        if not isinstance(payload, Mapping):
            raise ValueError("settings payload must be a JSON object")
        for key in payload:
            if key not in ALLOWED_SETTINGS_KEYS:
                raise ValueError(f"unknown settings field: {key!r}")
        with self._lock:
            merged = json.loads(json.dumps(self._settings))
            for key, val in payload.items():
                if key == "live_gates":
                    continue
                merged[key] = val
            validated = validate_settings_payload(
                merged,
                live_gates=self._live_gates,
                enforce_live_gates=True,
            )
            self._settings = validated
            self._generation += 1
            if not validated["enabled"]:
                self._next_due_monotonic = 0.0
            atomic_write_json(self._settings_path, validated)
            return json.loads(json.dumps(self._settings))

    def disable(self) -> dict[str, Any]:
        """Disable the worker and reset execution_mode to read_only without removing saved config."""
        with self._lock:
            updated = json.loads(json.dumps(self._settings))
            updated["enabled"] = False
            updated["execution_mode"] = ExecutionMode.READ_ONLY.value
            updated["live_gates"] = json.loads(json.dumps(self._live_gates))
            self._settings = updated
            self._generation += 1
            self._next_due_monotonic = 0.0
            atomic_write_json(self._settings_path, self._settings)
            self._state["last_run_status"] = "disabled"
            atomic_write_json(self._state_path, self._state)
            return json.loads(json.dumps(self._settings))

    def is_enabled(self) -> bool:
        with self._lock:
            return bool(self._settings.get("enabled", False))

    def is_due(self, now_monotonic: float) -> bool:
        with self._lock:
            if not self._settings.get("enabled", False):
                return False
            return now_monotonic >= self._next_due_monotonic

    def discover_accounts(self) -> dict[str, Any]:
        """Discover connected Apple Mail accounts from Jaeger's process without fabricating accounts."""
        with self._lock:
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
            selection_mode = str(self._settings.get("account_selection_mode", "all_connected"))
            excluded = set(self._settings.get("excluded_accounts") or ())

        active_runner = runner if runner is not None else subprocess.run
        try:
            res = discover_connected_accounts(
                timeout_seconds=10.0,
                runner=active_runner,
                osascript_bin=osascript_bin,
            )
        except OSError as exc:
            return {
                "ok": False,
                "available": False,
                "accounts": [],
                "error": f"{type(exc).__name__}: {exc}",
                "account_selection_mode": selection_mode,
                "excluded_accounts": sorted(excluded),
            }
        if not res.available:
            return {
                "ok": False,
                "available": False,
                "accounts": [],
                "error": res.error or "discovery_unavailable",
                "account_selection_mode": selection_mode,
                "excluded_accounts": sorted(excluded),
            }

        accounts_out = [
            {
                "account_id": acc.account_id,
                "account_uid": acc.account_uid,
                "account_identity": acc.account_identity,
                "enabled": acc.enabled,
                "excluded": acc.account_id in excluded,
                "mailboxes": list(acc.mailboxes),
                "detected_source_mailboxes": list(acc.detected_source_mailboxes),
                "detected_trash_mailbox": acc.detected_trash_mailbox,
            }
            for acc in res.accounts
        ]
        return {
            "ok": True,
            "available": True,
            "accounts": accounts_out,
            "error": None,
            "account_selection_mode": selection_mode,
            "excluded_accounts": sorted(excluded),
        }

    def _project_message(self, msg: MessageSnapshot, *, include_content: bool) -> dict[str, Any]:
        item = {
            "message_ref": f"sha256:{sha256_hex(msg.rfc_message_id)[:16]}",
            "account": msg.account_id,
            "mailbox": msg.mailbox,
            "flagged": bool(msg.is_flagged),
            "unread": bool(msg.is_unread),
            "is_vip": msg.is_vip,
        }
        if include_content:
            item["rfc_message_id"] = msg.rfc_message_id
            item["subject"] = msg.subject
            item["sender"] = msg.sender
        return item

    def _resolve_account_for_read(
        self,
        account: str,
    ) -> tuple[dict[str, dict[str, Any]] | None, dict[str, Any] | None, dict[str, Any] | None]:
        """Discover and validate a single real account identity for bounded read-only operations."""
        clean_account = str(account or "").strip()
        if not clean_account:
            return None, None, {
                "ok": False,
                "reason": "account_required",
                "live_operation": False,
                "blocking_reasons": ["account_required"],
            }
        with self._lock:
            settings = json.loads(json.dumps(self._settings))
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
        active_runner = runner if runner is not None else subprocess.run
        try:
            disc = discover_connected_accounts(
                timeout_seconds=10.0,
                runner=active_runner,
                osascript_bin=osascript_bin,
            )
        except OSError as exc:
            err = f"{type(exc).__name__}: {exc}"
            return None, settings, {
                "ok": False,
                "reason": "scan_unavailable",
                "error": err,
                "live_operation": False,
                "blocking_reasons": [err],
            }
        if not disc.available:
            err = disc.error or "discovery_unavailable"
            reason = "tcc_permission_denied" if "TCCPermissionError" in err else "scan_unavailable"
            return None, settings, {
                "ok": False,
                "reason": reason,
                "error": err,
                "live_operation": False,
                "blocking_reasons": [err],
            }
        selection_mode = str(settings.get("account_selection_mode", "all_connected"))
        excluded = [str(a).strip() for a in (settings.get("excluded_accounts") or []) if str(a).strip()]
        if clean_account in excluded:
            return None, settings, {
                "ok": False,
                "reason": "account_excluded",
                "live_operation": False,
                "blocking_reasons": [f"account {clean_account!r} is excluded"],
            }
        effective_accounts, resolve_errors = resolve_effective_accounts(
            settings.get("accounts") or {},
            selection_mode=selection_mode,
            excluded_accounts=excluded,
            discovered_accounts=disc.accounts,
        )
        if clean_account not in effective_accounts:
            if resolve_errors:
                return None, settings, {
                    "ok": False,
                    "reason": "account_identity_mismatch",
                    "live_operation": False,
                    "blocking_reasons": list(resolve_errors),
                }
            return None, settings, {
                "ok": False,
                "reason": "account_unavailable",
                "live_operation": False,
                "blocking_reasons": [f"account {clean_account!r} not connected or disabled"],
            }
        return effective_accounts, settings, None

    def _scan_mailbox_snapshots(
        self,
        *,
        account: str,
        mailbox: str,
        limit: int,
    ) -> tuple[list[MessageSnapshot], dict[str, Any], dict[str, dict[str, Any]] | None, dict[str, Any] | None, bool | None]:
        """Load bounded MessageSnapshots from synthetic adapter or real AppleMailTransport/scanner."""
        cap = max(1, min(int(limit), 100))
        with self._lock:
            adapter = self._synthetic_adapter
            settings = json.loads(json.dumps(self._settings))
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin

        if adapter is not None:
            lister = getattr(adapter, "list_mailbox", None)
            if not callable(lister):
                ready = self.readiness()
                return [], settings, None, {
                    "ok": False,
                    "reason": "scan_unavailable",
                    "live_operation": False,
                    "blocking_reasons": list(ready.get("blocking_reasons") or []),
                }, None
            canonical = resolve_canonical_source_mailbox(account, mailbox)
            return list(lister(account, canonical))[:cap], settings, None, None, None

        effective_accounts, resolved_settings, err = self._resolve_account_for_read(account)
        if err is not None or effective_accounts is None or resolved_settings is None:
            return [], resolved_settings or settings, None, err or {"ok": False, "reason": "scan_unavailable", "live_operation": False}, None

        clean_account = str(account).strip()
        detected = tuple(
            str(s) for s in (effective_accounts[clean_account].get("allowed_source_mailboxes") or ())
            if str(s).strip()
        )
        clean_mailbox = resolve_canonical_source_mailbox(
            clean_account, mailbox, detected_sources=detected
        )
        scoped = {
            clean_account: {
                **effective_accounts[clean_account],
                "allowed_source_mailboxes": [clean_mailbox],
            }
        }
        vip_path = str(resolved_settings.get("vip_plist_path") or "").strip() or None
        active_runner = runner if runner is not None else subprocess.run
        try:
            scan_res = scan_accounts_read_only(
                scoped,
                max_messages_per_run=cap,
                page_size=min(cap, 25),
                vip_plist_path=vip_path,
                timeout_seconds=15.0,
                runner=active_runner,
                osascript_bin=osascript_bin,
            )
        except TCCPermissionError as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return [], resolved_settings, effective_accounts, {
                "ok": False,
                "reason": "tcc_permission_denied",
                "error": err_msg,
                "live_operation": False,
                "blocking_reasons": [err_msg],
            }, None
        except MailBackendTimeoutError as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return [], resolved_settings, effective_accounts, {
                "ok": False,
                "reason": "scan_timeout",
                "error": err_msg,
                "live_operation": False,
                "blocking_reasons": [err_msg],
            }, None
        except (MailBackendError, OSError, ValueError) as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return [], resolved_settings, effective_accounts, {
                "ok": False,
                "reason": "scan_unavailable",
                "error": err_msg,
                "live_operation": False,
                "blocking_reasons": [err_msg],
            }, None

        return list(scan_res.messages), resolved_settings, effective_accounts, None, scan_res.vip_available

    def list_messages(
        self,
        *,
        account: str,
        mailbox: str = "INBOX",
        include_content: bool = False,
        limit: int = 25,
    ) -> dict[str, Any]:
        """List mailbox rows. Default aggregate (no subject/sender/body) for cloud-safe results."""
        rows, _settings, _eff, err, vip_available = self._scan_mailbox_snapshots(
            account=account,
            mailbox=mailbox,
            limit=limit,
        )
        if err is not None:
            return {
                **err,
                "count": 0,
                "messages": [],
                "include_content": bool(include_content),
                "live_operation": False,
            }
        out: dict[str, Any] = {
            "ok": True,
            "count": len(rows),
            "messages": [self._project_message(m, include_content=include_content) for m in rows],
            "include_content": bool(include_content),
            "live_operation": False,
            "mailbox": rows[0].mailbox if rows else resolve_canonical_source_mailbox(account, mailbox),
        }
        if vip_available is not None:
            out["vip_available"] = vip_available
        diag = self.vip_diagnostics()
        out["vip_diagnostics"] = {
            "load_ok": diag.get("load_ok"),
            "error": diag.get("error"),
            "error_class": diag.get("error_class"),
            "mode": diag.get("mode"),
            "owner_match": diag.get("owner_match"),
            "euid": diag.get("euid"),
            "mail_dir_mode": diag.get("mail_dir_mode"),
            "mail_dir_quarantined": diag.get("mail_dir_quarantined"),
            "entry_count": diag.get("entry_count"),
        }
        if not diag.get("load_ok"):
            out["vip_available"] = False
            out["vip_unavailable_reason"] = diag.get("error") or diag.get("error_class") or "vip_unconfigured"
        elif vip_available is False:
            out["vip_unavailable_reason"] = "scan_vip_snapshot_unavailable"
        return out

    def read_message(
        self,
        *,
        account: str,
        rfc_message_id: str,
        mailbox: str = "INBOX",
        include_content: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            adapter = self._synthetic_adapter
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
        if adapter is not None:
            fresh = adapter.fetch_message_fresh(account, mailbox, rfc_message_id)
            if fresh is None:
                return {"ok": False, "reason": "missing_at_source", "live_operation": False}
            return {
                "ok": True,
                "live_operation": False,
                "include_content": bool(include_content),
                "message": self._project_message(fresh, include_content=include_content),
            }

        effective_accounts, settings, err = self._resolve_account_for_read(account)
        if err is not None or effective_accounts is None or settings is None:
            return err or {"ok": False, "reason": "scan_unavailable", "live_operation": False}

        clean_account = str(account).strip()
        detected = tuple(
            str(s) for s in (effective_accounts[clean_account].get("allowed_source_mailboxes") or ())
            if str(s).strip()
        )
        clean_mailbox = resolve_canonical_source_mailbox(
            clean_account, mailbox, detected_sources=detected
        )
        acc_uid = str(effective_accounts[clean_account].get("account_uid") or "").strip()
        vip_path = str(settings.get("vip_plist_path") or "").strip() or None
        vip_source, _, vip_available, vip_reason = _load_vip_snapshot_fail_closed(vip_path)
        active_runner = runner if runner is not None else subprocess.run
        try:
            transport = AppleMailTransport.for_read_only_accounts(
                [clean_account],
                account_uids={clean_account: acc_uid} if acc_uid else None,
                timeout_seconds=15.0,
                runner=active_runner,
                osascript_bin=osascript_bin,
                vip_source=vip_source,
            )
            fresh = SourceMailStoreAdapter(transport).fetch_message_fresh(
                clean_account, clean_mailbox, rfc_message_id
            )
        except TCCPermissionError as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "reason": "tcc_permission_denied", "error": err_msg, "live_operation": False, "blocking_reasons": [err_msg]}
        except DuplicateMessageIdError as exc:
            return {"ok": False, "reason": "duplicate_message_id", "error": f"{type(exc).__name__}: {exc}", "live_operation": False}
        except (MailBackendTimeoutError, RecheckTimeoutError) as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "reason": "scan_timeout", "error": err_msg, "live_operation": False, "blocking_reasons": [err_msg]}
        except (MailBackendError, OSError, ValueError) as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            return {"ok": False, "reason": "scan_unavailable", "error": err_msg, "live_operation": False, "blocking_reasons": [err_msg]}

        if fresh is None:
            return {"ok": False, "reason": "missing_at_source", "live_operation": False}
        return {
            "ok": True,
            "live_operation": False,
            "include_content": bool(include_content),
            "vip_available": vip_available,
            "mailbox": clean_mailbox,
            "message": self._project_message(fresh, include_content=include_content),
            **({"vip_unavailable_reason": vip_reason} if not vip_available and vip_reason else {}),
        }

    def plan_messages(
        self,
        *,
        account: str,
        mailbox: str = "INBOX",
        include_content: bool = False,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Local policy plan. Classifier labels never grant a write."""
        snapshots, settings, effective_accounts, err, vip_available = self._scan_mailbox_snapshots(
            account=account,
            mailbox=mailbox,
            limit=limit,
        )
        if err is not None:
            return {
                **err,
                "count": 0,
                "messages": [],
                "proposal_only": True,
                "proposals": [],
                "include_content": bool(include_content),
                "live_operation": False,
            }
        policy = self._build_policy(settings, effective_accounts=effective_accounts)
        proposals = []
        held = 0
        eligible = 0
        for msg in snapshots:
            decision = evaluate_message_eligibility(msg, policy)
            item = self._project_message(msg, include_content=include_content)
            item["decision"] = decision.action.value
            item["reason"] = decision.reason.value
            if decision.action.value == "hold":
                held += 1
            else:
                eligible += 1
            proposals.append(item)
        out: dict[str, Any] = {
            "ok": True,
            "proposal_only": True,
            "count": len(proposals),
            "held": held,
            "eligible": eligible,
            "proposals": proposals,
            "include_content": bool(include_content),
            "live_operation": False,
            "classifier_cannot_authorize_write": True,
        }
        if vip_available is not None:
            out["vip_available"] = vip_available
        return out

    def apply_index(
        self,
        *,
        account: str,
        mailbox: str = "INBOX",
        limit: int = 25,
    ) -> dict[str, Any]:
        """Bounded incremental upsert + reconcile from the synthetic/list adapter. Never live Mail."""
        if self._live_indexing:
            return {"ok": False, "reason": "live_indexing_forbidden_in_this_slice", "live_indexing": True}
        with self._lock:
            adapter = self._synthetic_adapter
        lister = getattr(adapter, "list_mailbox", None) if adapter is not None else None
        if not callable(lister):
            ready = self.readiness()
            return {
                "ok": False,
                "reason": "indexing_pending_scan",
                "live_indexing": False,
                "indexing_ready": False,
                "blocking_reasons": list(ready.get("blocking_reasons") or []),
            }
        snapshots = list(lister(account, mailbox))[: max(1, min(int(limit), 100))]
        rows = []
        keys = []
        for msg in snapshots:
            key = stable_index_key(msg.account_id, msg.rfc_message_id)
            if key is None:
                continue
            keys.append(key)
            proj = self._project_message(msg, include_content=False)
            rows.append({
                "account_id": msg.account_id,
                "rfc_message_id": msg.rfc_message_id,
                "mailbox": msg.mailbox,
                "message_ref": proj["message_ref"],
                "flagged": msg.is_flagged,
                "unread": msg.is_unread,
            })
        stats = self._index.upsert(rows)
        deleted = self._index.reconcile(account, mailbox, keys)
        return {
            "ok": True,
            "live_indexing": False,
            "indexing_ready": False,
            "pending_reason": "live_indexing_not_started",
            "upsert": stats,
            "deleted": deleted,
            "count": self._index.stats()["entries"],
            "stores_content": False,
        }

    def search_index(self, query: str, *, limit: int = 25) -> dict[str, Any]:
        hits = self._index.search(query, limit=limit)
        return {
            "ok": True,
            "live_indexing": False,
            "count": len(hits),
            "hits": hits,
            "stores_content": False,
            "cloud_content": False,
        }

    def _build_policy(
        self,
        settings: Mapping[str, Any],
        *,
        effective_accounts: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> OptInPolicy:
        raw_accounts = effective_accounts if effective_accounts is not None else (settings.get("accounts") or {})
        accounts: dict[str, AccountConfig] = {}
        for acc_id, acc in raw_accounts.items():
            accounts[acc_id] = AccountConfig(
                account_id=acc_id,
                enabled=bool(acc.get("enabled", False)),
                normal_trash_mailbox=acc.get("normal_trash_mailbox"),
                allowed_source_mailboxes=frozenset(acc.get("allowed_source_mailboxes") or ("INBOX",)),
                allowed_filing_destinations=frozenset(acc.get("allowed_filing_destinations") or ()),
            )
        rules: list[FilingRule] = []
        for r in settings.get("rules") or ():
            if str(r["account_id"]) not in accounts:
                continue
            rules.append(
                FilingRule(
                    rule_id=str(r["rule_id"]),
                    account_id=str(r["account_id"]),
                    action=MailActionType(str(r["action"])),
                    destination_mailbox=r.get("destination_mailbox"),
                    enabled=bool(r.get("enabled", False)),
                    category=str(r.get("category") or ""),
                    allowed_source_mailboxes=frozenset(r.get("allowed_source_mailboxes") or ("INBOX",)),
                    sender_addresses=frozenset(r.get("sender_addresses") or ()),
                    sender_domains=frozenset(r.get("sender_domains") or ()),
                    list_ids=frozenset(r.get("list_ids") or ()),
                    required_headers=tuple((str(k), str(v)) for k, v in (r.get("required_headers") or ())),
                    subject_prefixes=tuple(str(p) for p in (r.get("subject_prefixes") or ())),
                    match_unprotected=bool(r.get("match_unprotected", False)),
                )
            )
        mode = (
            ExecutionMode.EXECUTE
            if settings.get("execution_mode") == ExecutionMode.EXECUTE.value
            else ExecutionMode.READ_ONLY
        )
        return OptInPolicy(
            execution_mode=mode,
            filing_opt_in=bool(settings.get("filing_opt_in", False)),
            marketing_trash_opt_in=bool(settings.get("marketing_trash_opt_in", False)),
            accounts=accounts,
            rules=tuple(rules),
        )

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            st = json.loads(json.dumps(self._state))
            unresolved = self._ledger.unresolved_unknown_ids()
            st["enabled"] = bool(self._settings.get("enabled", False))
            st["execution_mode"] = str(self._settings.get("execution_mode", ExecutionMode.READ_ONLY.value))
            st["unresolved_unknown_count"] = len(unresolved)
            st["live_gates"] = json.loads(json.dumps(self._live_gates))
            st["capabilities"] = self.capabilities()
            return st

    def snapshot(self) -> dict[str, Any]:
        """Return a privacy-safe status snapshot without raw mailbox names or RFC Message-IDs."""
        settings = self.get_settings()
        safe_settings = {
            "enabled": settings["enabled"],
            "execution_mode": settings["execution_mode"],
            "cadence_seconds": settings["cadence_seconds"],
            "max_messages_per_run": settings["max_messages_per_run"],
            "max_actions_per_run": settings["max_actions_per_run"],
            "filing_opt_in": settings["filing_opt_in"],
            "marketing_trash_opt_in": settings["marketing_trash_opt_in"],
            "account_selection_mode": settings.get("account_selection_mode", "all_connected"),
            "excluded_account_count": len(settings.get("excluded_accounts") or []),
            "unsubscribe_policy": settings.get("unsubscribe_policy", "disabled"),
            "account_count": len(settings.get("accounts") or {}),
            "rule_count": len(settings.get("rules") or []),
            "live_gates": settings["live_gates"],
        }
        return {
            "settings": safe_settings,
            "state": self.get_state(),
            "capabilities": self.capabilities(),
        }

    def list_ledger_records(self, *, limit: int = 50) -> dict[str, Any]:
        """Return privacy-redacted HTTP ledger records; private raw ledger stays on disk."""
        cap = max(1, min(int(limit), 200))
        with self._lock:
            all_recs = self._ledger.records()
            recent = [redact_ledger_record(r) for r in all_recs[-cap:]]
            unresolved = self._ledger.unresolved_unknown_ids()
        return {
            "records": recent,
            "total_count": len(all_recs),
            "unresolved_unknown_count": len(unresolved),
        }

    def _record_held_state(
        self,
        *,
        error_code: str,
        vip_available: bool,
    ) -> dict[str, Any]:
        with self._lock:
            self._state["running"] = False
            self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
            self._state["last_run_at"] = utc_now_iso()
            self._state["last_run_status"] = "held"
            self._state["last_error"] = error_code
            self._state["vip_available"] = vip_available
            atomic_write_json(self._state_path, self._state)
            return dict(self._state["last_summary"])

    def _publish_completed(self, mode_value: str, summary: Mapping[str, int]) -> None:
        if self._global_bus is not None:
            try:
                self._global_bus.publish(
                    "mail_steward.run.completed",
                    {
                        "mode": mode_value,
                        "summary": dict(summary),
                        "unresolved_unknown_count": len(self._ledger.unresolved_unknown_ids()),
                    },
                )
            except Exception:
                logging.getLogger(__name__).debug("Failed to publish mail_steward.run.completed event", exc_info=True)

    def run_once(
        self,
        *,
        now_monotonic: float | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run one bounded Mail Steward cycle under Jaeger's process.

        `force` is ignored and can never bypass `enabled=False`.
        """
        _ = force
        now_m = time.monotonic() if now_monotonic is None else float(now_monotonic)
        with self._lock:
            settings = json.loads(json.dumps(self._settings))
            if not settings.get("enabled", False):
                return self._with_provenance(
                    {"ok": True, "skipped": True, "reason": "disabled"}, backend="none"
                )
            fetcher = self._synthetic_fetcher
            adapter = self._synthetic_adapter
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
            gates = json.loads(json.dumps(self._live_gates))
            run_generation = self._generation

        @contextmanager
        def _write_guard() -> Iterator[None]:
            with self._lock:
                if (
                    self._generation != run_generation
                    or not self._settings.get("enabled", False)
                ):
                    raise MailStoreError("mail_automation_disabled")
                yield

        if not self._run_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "already_running"}

        try:
            with self._lock:
                self._state["running"] = True
                self._next_due_monotonic = now_m + float(settings["cadence_seconds"])

            vip_available = False
            vip_path = str(settings.get("vip_plist_path") or "").strip()
            if vip_path:
                try:
                    vip_available = LocalVIPSource(Path(vip_path)).is_available()
                except Exception:
                    logging.getLogger(__name__).debug("VIP availability probe failed", exc_info=True)
                    vip_available = False

            # Path 1: Legacy synthetic fetcher hook (unit tests)
            if fetcher is not None:
                policy = self._build_policy(settings)
                active_adapter: MailStoreAdapter = adapter if adapter is not None else InMemoryMailStore()
                steward = MailSteward(policy, active_adapter, ledger=self._ledger)
                raw_messages = list(fetcher(settings))
                bounded_messages = raw_messages[: int(settings["max_messages_per_run"])]
                records = steward.process_messages(
                    bounded_messages,
                    max_actions=int(settings["max_actions_per_run"]),
                )
                summary = summarize_records(records)
                with self._lock:
                    self._state["running"] = False
                    self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
                    self._state["last_run_at"] = utc_now_iso()
                    self._state["last_run_status"] = "completed"
                    self._state["last_error"] = None
                    self._state["last_summary"] = summary
                    self._state["vip_available"] = vip_available
                    atomic_write_json(self._state_path, self._state)
                self._publish_completed(policy.execution_mode.value, summary)
                return self._with_provenance(
                    {
                        "ok": True,
                        "mode": policy.execution_mode.value,
                        "status": "completed",
                        "summary": summary,
                    },
                    backend="synthetic",
                )

            # Path 2: Fail closed when live transport is unverified and no test runner is attached
            if runner is None and not (
                gates.get("live_tcc_verified", False) and gates.get("live_mail_verified", False)
            ):
                last_summary = self._record_held_state(
                    error_code="live_mail_transport_unverified",
                    vip_available=vip_available,
                )
                return {
                    "ok": True,
                    "mode": ExecutionMode.READ_ONLY.value,
                    "status": "held",
                    "reason": "live_mail_transport_unverified",
                    "summary": last_summary,
                }

            # Path 3: Real Jaeger-owned AppleMailTransport -> scanner -> executor -> MailSteward
            active_runner = runner if runner is not None else subprocess.run
            selection_mode = str(settings.get("account_selection_mode", "all_connected"))
            excluded_accounts = list(settings.get("excluded_accounts") or [])
            saved_accounts = settings.get("accounts") or {}

            discovered_tuple = ()
            if selection_mode == "all_connected":
                disc = discover_connected_accounts(
                    runner=active_runner,
                    osascript_bin=osascript_bin,
                )
                if not disc.available:
                    last_summary = self._record_held_state(
                        error_code="account_discovery_failed",
                        vip_available=vip_available,
                    )
                    return {
                        "ok": True,
                        "mode": ExecutionMode.READ_ONLY.value,
                        "status": "held",
                        "reason": "account_discovery_failed",
                        "blocking_reasons": [disc.error or "account discovery failed"],
                        "summary": last_summary,
                    }
                discovered_tuple = disc.accounts

            effective_accounts, resolve_errors = resolve_effective_accounts(
                saved_accounts,
                selection_mode=selection_mode,
                excluded_accounts=excluded_accounts,
                discovered_accounts=discovered_tuple,
            )
            if resolve_errors:
                last_summary = self._record_held_state(
                    error_code="account_identity_mismatch",
                    vip_available=vip_available,
                )
                return {
                    "ok": True,
                    "mode": ExecutionMode.READ_ONLY.value,
                    "status": "held",
                    "reason": "account_identity_mismatch",
                    "blocking_reasons": list(resolve_errors),
                    "summary": last_summary,
                }

            policy = self._build_policy(settings, effective_accounts=effective_accounts)
            cycle = run_mail_steward_cycle(
                policy,
                effective_accounts,
                ledger=self._ledger,
                max_messages_per_run=int(settings["max_messages_per_run"]),
                max_actions_per_run=int(settings["max_actions_per_run"]),
                vip_plist_path=vip_path or None,
                runner=active_runner,
                osascript_bin=osascript_bin,
                write_guard=_write_guard,
            )
            summary = summarize_records(cycle.records)

            with self._lock:
                self._state["running"] = False
                self._state["run_count"] = int(self._state.get("run_count", 0)) + 1
                self._state["last_run_at"] = utc_now_iso()
                still_enabled = bool(self._settings.get("enabled", False))
                self._state["last_run_status"] = (
                    cycle.status if still_enabled else "disabled"
                )
                self._state["last_error"] = (
                    "execute_readiness_failed" if cycle.status == "held" else None
                )
                self._state["last_summary"] = summary
                self._state["vip_available"] = cycle.vip_available
                atomic_write_json(self._state_path, self._state)

            if cycle.status == "completed" and still_enabled:
                self._publish_completed(cycle.mode.value, summary)

            return self._with_provenance(
                {
                    "ok": True,
                    "mode": cycle.mode.value,
                    "status": cycle.status,
                    "summary": summary,
                    "accounts_scanned": cycle.accounts_scanned,
                    "pages_fetched": cycle.pages_fetched,
                    "truncated": cycle.truncated,
                    "blocking_reasons": list(cycle.blocking_reasons),
                },
                backend="synthetic" if (fetcher is not None or adapter is not None or runner is not None) else "apple_mail_transport",
            )
        except Exception as exc:
            logging.getLogger(__name__).warning("Mail Steward cycle failed: %s", type(exc).__name__, exc_info=True)
            with self._lock:
                self._state["running"] = False
                self._state["last_run_at"] = utc_now_iso()
                self._state["last_run_status"] = "error"
                self._state["last_error"] = f"{type(exc).__name__}"
                atomic_write_json(self._state_path, self._state)
            return {
                "ok": False,
                "status": "error",
                "error": f"{type(exc).__name__}",
            }
        finally:
            self._run_lock.release()

    def execute_command(
        self,
        command: str,
        *,
        provider_or_account: str,
        rfc_message_id: str,
        source: str | None = None,
        destination: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        """Execute one shared Mail Steward command (move/archive/delete/tag/unsubscribe)."""
        clip = get_provider_clip(provider_or_account)
        with self._lock:
            settings = json.loads(json.dumps(self._settings))
            adapter = self._synthetic_adapter
            runner = self._applescript_runner
            osascript_bin = self._osascript_bin
            run_generation = self._generation

        @contextmanager
        def _write_guard() -> Iterator[None]:
            with self._lock:
                if (
                    self._generation != run_generation
                    or not self._settings.get("enabled", False)
                ):
                    raise MailStoreError("mail_automation_disabled")
                yield

        if not self._run_lock.acquire(blocking=False):
            return {"ok": False, "skipped": True, "reason": "already_running"}

        try:
            if (command or "").strip().lower() == "unsubscribe":
                policy = self._build_policy(settings)
                return self._with_provenance(
                    execute_clip_command(
                        "unsubscribe",
                        provider_or_account=clip.provider,
                        rfc_message_id=rfc_message_id,
                        policy=policy,
                        adapter=adapter if adapter is not None else InMemoryMailStore(),
                        ledger=self._ledger,
                    ),
                    backend="synthetic" if adapter is not None else "none",
                )

            if adapter is not None:
                policy = self._build_policy(settings)
                return self._with_provenance(
                    execute_clip_command(
                        command,
                        provider_or_account=clip.provider,
                        rfc_message_id=rfc_message_id,
                        source=source,
                        destination=destination,
                        tag=tag,
                        policy=policy,
                        adapter=adapter,
                        ledger=self._ledger,
                        write_guard=_write_guard,
                    ),
                    backend="synthetic",
                )

            # Fail closed before invoking live Apple Mail transport when disabled or unverified.
            if not settings.get("enabled", False):
                return self._with_provenance(
                    {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "disabled",
                    },
                    backend="none",
                )
            if not self._live_gates.get("live_filing_allowed", False):
                return self._with_provenance(
                    {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "live_mail_transport_unverified",
                    },
                    backend="none",
                )

            # Explicit owner-enabled command path uses the live Jaeger transport.
            # Read-only discovery has already been exercised under this process;
            # eligibility and post-move checks remain in execute_clip_command.
            active_runner = runner if runner is not None else subprocess.run
            selection_mode = str(settings.get("account_selection_mode", "all_connected"))
            excluded_accounts = list(settings.get("excluded_accounts") or [])
            saved_accounts = settings.get("accounts") or {}

            discovered_tuple = ()
            if selection_mode == "all_connected":
                disc = discover_connected_accounts(
                    runner=active_runner,
                    osascript_bin=osascript_bin,
                )
                if not disc.available:
                    return {
                        "ok": False,
                        "provider": clip.provider,
                        "account": clip.account_name,
                        "command": command,
                        "status": "held",
                        "reason": "account_discovery_failed",
                    }
                discovered_tuple = disc.accounts

            effective_accounts, resolve_errors = resolve_effective_accounts(
                saved_accounts,
                selection_mode=selection_mode,
                excluded_accounts=excluded_accounts,
                discovered_accounts=discovered_tuple,
            )
            if resolve_errors:
                return {
                    "ok": False,
                    "provider": clip.provider,
                    "account": clip.account_name,
                    "command": command,
                    "status": "held",
                    "reason": "account_identity_mismatch",
                }

            routes, route_errors = build_account_routes(effective_accounts)
            if route_errors or clip.account_name not in routes:
                return {
                    "ok": False,
                    "provider": clip.provider,
                    "account": clip.account_name,
                    "command": command,
                    "status": "held",
                    "reason": "account_route_unavailable",
                }

            vip_path = str(settings.get("vip_plist_path") or "").strip()
            vip_source = LocalVIPSource(Path(vip_path) if vip_path else DEFAULT_VIP_PLIST_PATH)

            transport = AppleMailTransport(
                routes,
                runner=active_runner,
                osascript_bin=osascript_bin,
                vip_source=vip_source,
            )
            src_adapter = SourceMailStoreAdapter(transport)
            policy = self._build_policy(settings, effective_accounts=effective_accounts)
            return self._with_provenance(
                execute_clip_command(
                    command,
                    provider_or_account=clip.provider,
                    rfc_message_id=rfc_message_id,
                    source=source,
                    destination=destination,
                    tag=tag,
                    policy=policy,
                    adapter=src_adapter,
                    ledger=self._ledger,
                    write_guard=_write_guard,
                ),
                backend="apple_mail_transport",
            )
        finally:
            self._run_lock.release()
