"""Bounded, account-scoped read-only Mail Steward scanner.

Safety invariants:
- Strictly read-only: NEVER calls move_by_message_id or sync_account.
- Account-scoped: scans only explicitly enabled accounts and their
  allowed_source_mailboxes.
- Bounded: pages up to `max_messages_per_run` total messages per run.
- Honest VIP: reuses LocalVIPSource when configured; NEVER infers is_vip=False
  when VIPs.plist is unconfigured, missing, unsafe, or sender is malformed.
- Zero Mail.app invocation when no enabled accounts are configured.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .adapter import MailStoreError
from .models import ClassifierHint, MessageSnapshot
from .policy import FORBIDDEN_DELETE_NAMES
from .source_adapter import (
    ALLOWED_SOURCES,
    ALLOWED_TRASH_NAMES,
    PROVIDER_ACCOUNT_TRASH_NAMES,
    row_to_message_snapshot,
)
from .transport import (
    DEFAULT_TIMEOUT_SECONDS,
    OSASCRIPT_BIN,
    AppleMailTransport,
    MailBackendError,
    SubprocessRunner,
)
from .vip import DEFAULT_VIP_PLIST_PATH, LocalVIPSource, VIPSnapshot, VIPSourceError

DEFAULT_SCAN_PAGE_SIZE = 25
MAX_SCAN_PAGE_SIZE = 100


@dataclass(frozen=True)
class DiscoveredAccount:
    """Exact connected Apple Mail account identity discovered via Jaeger's transport."""

    account_id: str
    account_uid: str
    account_identity: str
    enabled: bool
    mailboxes: Tuple[str, ...]
    detected_source_mailboxes: Tuple[str, ...]
    detected_trash_mailbox: Optional[str]


@dataclass(frozen=True)
class AccountDiscoveryResult:
    """Result of Apple Mail account discovery. Never fabricates accounts on failure."""

    available: bool
    accounts: Tuple[DiscoveredAccount, ...] = ()
    error: Optional[str] = None


def _detect_source_mailboxes(mailboxes: Sequence[str]) -> Tuple[str, ...]:
    found: List[str] = []
    for mb in mailboxes:
        if mb in ALLOWED_SOURCES and mb not in found:
            found.append(mb)
    return tuple(found)


def _detect_trash_mailbox(account_id: str, mailboxes: Sequence[str]) -> Optional[str]:
    """Return an unambiguous normal recoverable Trash mailbox name, or None."""
    expected = PROVIDER_ACCOUNT_TRASH_NAMES.get(account_id)
    candidates: List[str] = []
    for mb in mailboxes:
        if mb.strip().lower() in FORBIDDEN_DELETE_NAMES:
            continue
        if expected is not None:
            if mb in expected and mb not in candidates:
                candidates.append(mb)
        else:
            normalized = mb.removeprefix("[Gmail]/") if account_id == "Google" else mb
            if normalized in ALLOWED_TRASH_NAMES and mb not in candidates:
                candidates.append(mb)
    return candidates[0] if len(candidates) == 1 else None


def discover_connected_accounts(
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    runner: SubprocessRunner = subprocess.run,
    osascript_bin: str = OSASCRIPT_BIN,
) -> AccountDiscoveryResult:
    """Discover real connected Apple Mail accounts without fabricating any entries."""
    try:
        raw_accounts = AppleMailTransport.discover_accounts(
            timeout_seconds=timeout_seconds,
            runner=runner,
            osascript_bin=osascript_bin,
        )
    except (MailBackendError, ValueError, TypeError) as exc:
        return AccountDiscoveryResult(
            available=False,
            accounts=(),
            error=f"{type(exc).__name__}: {exc}",
        )

    discovered: List[DiscoveredAccount] = []
    for item in raw_accounts:
        acc_id = str(item["account_id"])
        mbs = tuple(str(m) for m in item["mailboxes"])
        discovered.append(
            DiscoveredAccount(
                account_id=acc_id,
                account_uid=str(item["account_uid"]),
                account_identity=str(item["account_identity"]),
                enabled=bool(item["enabled"]),
                mailboxes=mbs,
                detected_source_mailboxes=_detect_source_mailboxes(mbs),
                detected_trash_mailbox=_detect_trash_mailbox(acc_id, mbs),
            )
        )
    return AccountDiscoveryResult(available=True, accounts=tuple(discovered), error=None)


def resolve_effective_accounts(
    saved_accounts: Mapping[str, Mapping[str, Any]],
    *,
    selection_mode: str = "all_connected",
    excluded_accounts: Iterable[str] = (),
    discovered_accounts: Sequence[DiscoveredAccount] = (),
) -> Tuple[Dict[str, Dict[str, Any]], Tuple[str, ...]]:
    """Resolve effective account configs for scanning/execution without fabricating accounts.

    - `all_connected`: starts from enabled discovered accounts, excludes `excluded_accounts`
      and any account explicitly disabled in `saved_accounts`, merges saved overrides, and
      attaches exact `account_uid` and `account_identity` from discovery (rejecting identity
      mismatch against saved config).
    - `explicit`: uses only `saved_accounts` (excluding `excluded_accounts`), enriching with
      discovered `account_uid`/`account_identity` when available and failing closed on mismatch.
    """
    excluded = {str(a).strip() for a in excluded_accounts if isinstance(a, str) and a.strip()}
    discovered_by_id = {d.account_id: d for d in discovered_accounts}
    effective: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    if selection_mode == "all_connected":
        for disc in discovered_accounts:
            if not disc.enabled or disc.account_id in excluded:
                continue
            saved = saved_accounts.get(disc.account_id)
            if isinstance(saved, Mapping) and saved.get("enabled") is False:
                continue

            if isinstance(saved, Mapping):
                saved_uid = str(saved.get("account_uid") or "").strip()
                saved_ident = str(saved.get("account_identity") or "").strip().lower()
                if saved_uid and saved_uid != disc.account_uid:
                    errors.append(
                        f"account {disc.account_id!r} saved account_uid does not match discovered account"
                    )
                    continue
                if saved_ident and saved_ident != disc.account_identity:
                    errors.append(
                        f"account {disc.account_id!r} saved account_identity does not match discovered account"
                    )
                    continue
                sources = list(saved.get("allowed_source_mailboxes") or disc.detected_source_mailboxes)
                dests = list(saved.get("allowed_filing_destinations") or [])
                trash = saved.get("normal_trash_mailbox")
                if trash is None:
                    trash = disc.detected_trash_mailbox
            else:
                sources = list(disc.detected_source_mailboxes)
                dests = []
                trash = disc.detected_trash_mailbox

            effective[disc.account_id] = {
                "account_id": disc.account_id,
                "account_uid": disc.account_uid,
                "account_identity": disc.account_identity,
                "enabled": True,
                "allowed_source_mailboxes": sources,
                "allowed_filing_destinations": dests,
                "normal_trash_mailbox": trash,
            }
        return effective, tuple(errors)

    # Explicit account selection mode
    for acc_id in sorted(saved_accounts.keys()):
        if acc_id in excluded:
            continue
        saved = saved_accounts[acc_id]
        if not isinstance(saved, Mapping) or not bool(saved.get("enabled", False)):
            continue
        entry = dict(saved)
        disc = discovered_by_id.get(acc_id)
        if disc is not None:
            saved_uid = str(saved.get("account_uid") or "").strip()
            saved_ident = str(saved.get("account_identity") or "").strip().lower()
            if saved_uid and saved_uid != disc.account_uid:
                errors.append(f"account {acc_id!r} saved account_uid does not match discovered account")
                continue
            if saved_ident and saved_ident != disc.account_identity:
                errors.append(
                    f"account {acc_id!r} saved account_identity does not match discovered account"
                )
                continue
            entry["account_uid"] = disc.account_uid
            entry["account_identity"] = disc.account_identity
        effective[acc_id] = entry

    return effective, tuple(errors)


@dataclass(frozen=True)
class ReadOnlyScanResult:
    """Result of one bounded, account-scoped read-only scan."""

    messages: Tuple[MessageSnapshot, ...]
    vip_available: bool
    accounts_scanned: int
    pages_fetched: int
    truncated: bool
    vip_unavailable_reason: Optional[str] = None


class ReadOnlyMailStoreAdapter:
    """Defense-in-depth MailStoreAdapter that hard-forbids any mutation or sync."""

    def fetch_message_fresh(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Optional[MessageSnapshot]:
        raise MailStoreError("read_only_adapter_forbids_fresh_recheck_for_execute")

    def move_message(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        rfc_message_id: str,
    ) -> None:
        raise MailStoreError("read_only_adapter_forbids_move")

    def sync_account(self, account_id: str) -> None:
        raise MailStoreError("read_only_adapter_forbids_sync")

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> int:
        raise MailStoreError("read_only_adapter_forbids_count")


def _load_vip_snapshot_fail_closed(
    vip_plist_path: Optional[str],
) -> Tuple[Optional[LocalVIPSource], Optional[VIPSnapshot], bool, Optional[str]]:
    raw_path = str(vip_plist_path or "").strip() or str(
        Path.home() / "Library" / "Mail" / "V10" / "MailData" / "VIPs.plist"
    )
    try:
        vip_source = LocalVIPSource(Path(raw_path))
        snapshot = vip_source.load_fresh()
        return vip_source, snapshot, True, None
    except (ValueError, VIPSourceError) as exc:
        return None, None, False, str(exc)


def scan_accounts_read_only(
    accounts: Mapping[str, Mapping[str, Any]],
    *,
    max_messages_per_run: int = 25,
    page_size: int = DEFAULT_SCAN_PAGE_SIZE,
    vip_plist_path: Optional[str] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    runner: SubprocessRunner = subprocess.run,
    osascript_bin: str = OSASCRIPT_BIN,
) -> ReadOnlyScanResult:
    """Scan enabled accounts' allowed source mailboxes in bounded read-only pages."""
    if type(max_messages_per_run) is not int or max_messages_per_run < 1:
        raise ValueError("max_messages_per_run must be a positive integer")
    if type(page_size) is not int or page_size < 1 or page_size > MAX_SCAN_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_SCAN_PAGE_SIZE}")

    vip_source, vip_snapshot, vip_available, vip_unavailable_reason = _load_vip_snapshot_fail_closed(vip_plist_path)

    enabled_entries: List[Tuple[str, Tuple[str, ...]]] = []
    account_uids: dict[str, str] = {}
    for acc_id in sorted(accounts.keys()):
        cfg = accounts[acc_id]
        if not isinstance(cfg, Mapping) or not bool(cfg.get("enabled", False)):
            continue
        raw_sources = cfg.get("allowed_source_mailboxes") or ()
        sources = tuple(str(mb).strip() for mb in raw_sources if isinstance(mb, str) and mb.strip())
        if sources:
            enabled_entries.append((str(acc_id), sources))
            raw_uid = str(cfg.get("account_uid") or "").strip()
            if raw_uid:
                account_uids[str(acc_id)] = raw_uid

    if not enabled_entries:
        return ReadOnlyScanResult(
            messages=(),
            vip_available=vip_available,
            accounts_scanned=0,
            pages_fetched=0,
            truncated=False,
        )

    transport = AppleMailTransport.for_read_only_accounts(
        [acc_id for acc_id, _ in enabled_entries],
        account_uids=account_uids or None,
        timeout_seconds=timeout_seconds,
        runner=runner,
        osascript_bin=osascript_bin,
        vip_source=vip_source,
    )

    collected: List[MessageSnapshot] = []
    remaining = max_messages_per_run
    pages_fetched = 0
    accounts_scanned = 0
    truncated = False

    for acc_id, sources in enabled_entries:
        if remaining <= 0:
            truncated = True
            break
        accounts_scanned += 1
        for mailbox in sources:
            if remaining <= 0:
                truncated = True
                break
            offset = 0
            while remaining > 0:
                req_limit = min(page_size, remaining)
                page = transport.list_mailbox_page(
                    acc_id,
                    mailbox,
                    offset=offset,
                    limit=req_limit,
                    vip_snapshot=vip_snapshot,
                )
                pages_fetched += 1
                rows = page["rows"]
                vip_verified = bool(page.get("vip_verified", False))

                for row in rows:
                    conv = row_to_message_snapshot(
                        acc_id,
                        mailbox,
                        row,
                        allow_incomplete_for_review=True,
                        vip_verified=vip_verified,
                    )
                    if conv.snapshot is not None:
                        collected.append(conv.snapshot)
                    else:
                        collected.append(
                            MessageSnapshot(
                                rfc_message_id=str(row.get("mid") or ""),
                                account_id=acc_id,
                                mailbox=mailbox,
                                sender=str(row.get("sender") or ""),
                                subject=str(row.get("subject") or ""),
                                is_vip=None,
                                classifier_hint=ClassifierHint(
                                    label="ambiguous",
                                    source="read_only_scanner.incomplete_row",
                                    is_ambiguous=True,
                                ),
                            )
                        )

                remaining = max_messages_per_run - len(collected)
                has_more = bool(page.get("has_more", False))
                if not rows:
                    break
                if has_more and remaining <= 0:
                    truncated = True
                    break
                if not has_more:
                    break
                offset += len(rows)

    return ReadOnlyScanResult(
        messages=tuple(collected[:max_messages_per_run]),
        vip_available=vip_available,
        accounts_scanned=accounts_scanned,
        pages_fetched=pages_fetched,
        truncated=truncated,
        vip_unavailable_reason=None if vip_available else vip_unavailable_reason,
    )
