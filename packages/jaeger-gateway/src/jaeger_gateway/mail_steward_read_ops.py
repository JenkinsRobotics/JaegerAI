"""Mail Steward read, scan, plan, and local-index operations mixin."""

from __future__ import annotations

import json
import subprocess
from typing import Any, Mapping

from jaeger_macos.mail_steward.adapter import RecheckTimeoutError
from jaeger_macos.mail_steward.scanner import _load_vip_snapshot_fail_closed
from jaeger_macos.mail_steward import (
    AccountConfig,
    AppleMailTransport,
    DuplicateMessageIdError,
    ExecutionMode,
    FilingRule,
    MailActionType,
    MailBackendError,
    MailBackendTimeoutError,
    MessageSnapshot,
    OptInPolicy,
    SourceMailStoreAdapter,
    TCCPermissionError,
    discover_connected_accounts,
    evaluate_message_eligibility,
    resolve_canonical_source_mailbox,
    scan_accounts_read_only,
    stable_index_key,
    resolve_effective_accounts,
)

from .mail_steward_schema import (
    sha256_hex,
)


class _MailStewardReadMixin:
    """Discovery, read-only scan, message read, planning, and indexing operations."""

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

