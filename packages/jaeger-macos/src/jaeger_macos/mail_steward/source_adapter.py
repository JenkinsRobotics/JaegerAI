"""Source-aligned Mail Steward adapter, capability contract, and Trash verification.

Fail-closed invariants:
- Never invents RFC Message-ID, headers, VIP status, or account Trash mailbox names.
- Never infers is_vip=False when VIP status is missing or unverified.
- Verifies per-account normal Trash mailbox names against known provider expectations
  and live backend verification before allowing marketing-trash prerequisites to pass.
"""

from __future__ import annotations

import logging
import re
import subprocess

logger = logging.getLogger(__name__)
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Protocol, Tuple

from .adapter import (
    MailStoreError,
    MoveTimeoutError,
    RecheckTimeoutError,
    SyncTimeoutError,
    VerifyTimeoutError,
)
from .models import ClassifierHint, MessageSnapshot
from .policy import FORBIDDEN_DELETE_NAMES
from .protection import normalize_message_id

ALLOWED_SOURCES = frozenset({"Inbox", "INBOX"})
ALLOWED_TRASH_NAMES = frozenset({"Trash", "Deleted Messages", "Deleted Items", "Bin"})
ALLOWED_JUNK_NAMES = frozenset(
    {"Spam", "Junk", "Junk E-mail", "Junk Email", "Junk E-Mail", "Bulk", "Bulk Mail"}
)

PROVIDER_ACCOUNT_TRASH_NAMES: Dict[str, Tuple[str, ...]] = {
    "Exchange": ("Deleted Items",),
    "Yahoo!": ("Trash",),
    "Google": ("Trash", "[Gmail]/Trash"),
    "iCloud": ("Deleted Messages",),
}

_BARE_MID_RE = re.compile(r"^[^\s<>@]+@[^\s<>@]+$")
_CONTROL_OR_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class BackendCapabilities:
    """Declares what a concrete Mail backend transport actually supports."""

    supports_full_headers: bool = False
    supports_vip_status: bool = False
    supports_fresh_lookup_by_mid: bool = False
    supports_count_by_mid: bool = False
    supports_account_sync: bool = False
    supports_same_account_filing_move: bool = False
    supports_same_account_trash_move: bool = False
    supports_mailbox_verify: bool = False
    supports_flag_tag: bool = False


class MailBackendTransport(Protocol):
    """Contract required from a concrete Mail backend transport."""

    def capabilities(self) -> BackendCapabilities:
        ...

    def verify_mailbox(self, account_id: str, mailbox: str) -> bool:
        ...

    def fetch_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
    ) -> Optional[Mapping[str, Any]]:
        ...

    def move_by_message_id(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        bare_mid: str,
    ) -> None:
        ...

    def sync_account(self, account_id: str) -> None:
        ...

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
    ) -> int:
        ...


@dataclass(frozen=True)
class TrashVerificationResult:
    """Result of verifying an account's normal Trash mailbox name."""

    account_id: str
    trash_mailbox: Optional[str]
    verified: bool
    reason: str


@dataclass(frozen=True)
class RowConversionResult:
    """Result of converting a raw transport row into a MessageSnapshot."""

    snapshot: Optional[MessageSnapshot]
    action_safe: bool
    missing_fields: Tuple[str, ...] = ()
    errors: Tuple[str, ...] = ()


def safe_route(account_id: str, source: str, destination: str, action: str) -> bool:
    """Validate that a route stays within allowed source/trash/junk names and never deletes."""
    if not isinstance(account_id, str) or not account_id.strip():
        return False
    if source not in ALLOWED_SOURCES:
        return False
    if not isinstance(destination, str) or not destination.strip():
        return False
    dst = destination.strip()
    if dst.lower() in FORBIDDEN_DELETE_NAMES:
        return False
    if account_id == "Google":
        dst = dst.removeprefix("[Gmail]/")
    if action == "trash":
        return dst in ALLOWED_TRASH_NAMES
    if action == "junk":
        return dst in ALLOWED_JUNK_NAMES
    return False


def apple_mid_to_rfc_message_id(raw_mid: Any) -> Optional[str]:
    """Convert Apple Mail's bare `message id` (or bracketed RFC id) to canonical `<local@domain>`."""
    if not isinstance(raw_mid, str):
        return None
    cleaned = raw_mid.strip()
    if not cleaned or len(cleaned) > 512 or _CONTROL_OR_BIDI_RE.search(cleaned):
        return None
    if cleaned.startswith("<") and cleaned.endswith(">"):
        return normalize_message_id(cleaned)
    if _BARE_MID_RE.fullmatch(cleaned):
        return normalize_message_id(f"<{cleaned}>")
    return None


def rfc_message_id_to_apple_mid(rfc_message_id: str) -> Optional[str]:
    """Convert canonical `<local@domain>` to bare `local@domain` for Apple Mail queries."""
    norm = normalize_message_id(rfc_message_id)
    if norm is None:
        return None
    return norm[1:-1]


def _extract_header_ci(headers: Mapping[str, str], target: str) -> str:
    low = target.lower()
    for k, v in headers.items():
        if k.lower() == low:
            return v
    return ""


def row_to_message_snapshot(
    account_id: str,
    mailbox: str,
    row: Mapping[str, Any],
    *,
    allow_incomplete_for_review: bool = False,
    vip_verified: bool = False,
) -> RowConversionResult:
    """Convert a raw transport row into a MessageSnapshot, failing closed on missing fields.

    NEVER infers is_vip=False when VIP status is missing or unverified.
    """
    missing: List[str] = []
    errors: List[str] = []

    if not isinstance(account_id, str) or not account_id.strip():
        errors.append("missing account_id")
    if not isinstance(mailbox, str) or not mailbox.strip():
        errors.append("missing mailbox")

    raw_mid = row.get("mid")
    norm_mid = apple_mid_to_rfc_message_id(raw_mid)
    if "mid" not in row or raw_mid is None or raw_mid == "":
        missing.append("mid")
    elif norm_mid is None:
        errors.append("invalid mid")

    sender = row.get("sender")
    if "sender" not in row or not isinstance(sender, str) or not sender.strip():
        missing.append("sender")

    subject = row.get("subject")
    if "subject" not in row or not isinstance(subject, str):
        missing.append("subject")

    flagged = row.get("flagged")
    if "flagged" not in row or type(flagged) is not bool:
        missing.append("flagged")

    read = row.get("read")
    if "read" not in row or type(read) is not bool:
        missing.append("read")

    raw_headers = row.get("headers")
    headers_valid = False
    clean_headers: Dict[str, str] = {}
    if "headers" not in row or raw_headers is None:
        missing.append("headers")
    elif not isinstance(raw_headers, Mapping):
        errors.append("headers must be a mapping")
    else:
        bad_hdr = False
        for hk, hv in raw_headers.items():
            if not isinstance(hk, str) or not isinstance(hv, str):
                bad_hdr = True
                break
            clean_headers[hk] = hv
        if bad_hdr:
            errors.append("headers keys and values must be strings")
        else:
            headers_valid = True

    is_vip = row.get("is_vip")
    if "is_vip" not in row or type(is_vip) is not bool:
        missing.append("is_vip")
    elif not vip_verified:
        missing.append("vip_source_unverified")

    core_ok = (
        not errors
        and norm_mid is not None
        and isinstance(sender, str)
        and bool(sender.strip())
        and isinstance(subject, str)
        and type(flagged) is bool
        and type(read) is bool
    )
    vip_ok = bool(vip_verified) and (type(is_vip) is bool)
    action_safe = core_ok and headers_valid and vip_ok

    if not core_ok or (not action_safe and not allow_incomplete_for_review):
        return RowConversionResult(
            snapshot=None,
            action_safe=False,
            missing_fields=tuple(missing),
            errors=tuple(errors),
        )

    in_reply_to_val = _extract_header_ci(clean_headers, "In-Reply-To").strip() or None
    refs_raw = _extract_header_ci(clean_headers, "References").strip()
    references_val = tuple(refs_raw.split()) if refs_raw else ()

    hint: Optional[ClassifierHint] = None
    if not action_safe:
        hint = ClassifierHint(
            label="ambiguous",
            source="source_adapter.missing_fields",
            is_ambiguous=True,
        )

    resolved_vip: Optional[bool]
    if is_vip is True:
        resolved_vip = True
    elif vip_ok:
        resolved_vip = False
    else:
        resolved_vip = None

    snapshot = MessageSnapshot(
        rfc_message_id=norm_mid,
        account_id=account_id,
        mailbox=mailbox,
        sender=sender,
        subject=subject,
        headers=clean_headers,
        body_preview="",
        is_flagged=flagged,
        is_unread=not read,
        is_vip=resolved_vip,
        in_reply_to=in_reply_to_val,
        references=references_val,
        classifier_hint=hint,
    )
    return RowConversionResult(
        snapshot=snapshot,
        action_safe=action_safe,
        missing_fields=tuple(missing),
        errors=tuple(errors),
    )


def verify_account_trash_name(
    account_id: str,
    routes_entry: Optional[Mapping[str, Any]],
    configured_trash: Optional[str],
    transport: Optional[MailBackendTransport],
) -> TrashVerificationResult:
    """Verify an account's normal Trash mailbox name against routes, provider expectations, and backend."""
    if not isinstance(account_id, str) or not account_id.strip():
        return TrashVerificationResult(
            account_id=str(account_id),
            trash_mailbox=configured_trash,
            verified=False,
            reason="missing account_id",
        )

    if not routes_entry or not isinstance(routes_entry, Mapping):
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=configured_trash,
            verified=False,
            reason="missing route entry for account",
        )

    source = routes_entry.get("source")
    targets = routes_entry.get("targets")
    route_trash = targets.get("trash") if isinstance(targets, Mapping) else None

    if not isinstance(route_trash, str) or not route_trash.strip():
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=configured_trash,
            verified=False,
            reason="route entry has no configured trash target for account",
        )

    if not isinstance(configured_trash, str) or not configured_trash.strip():
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=None,
            verified=False,
            reason="AccountConfig.normal_trash_mailbox is unconfigured",
        )

    if configured_trash.strip() != route_trash.strip():
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=configured_trash,
            verified=False,
            reason=f"policy trash {configured_trash!r} does not match route trash {route_trash!r}",
        )

    if not isinstance(source, str) or not safe_route(account_id, source, route_trash, "trash"):
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=route_trash,
            verified=False,
            reason=f"trash target {route_trash!r} failed safe_route for {account_id}",
        )

    expected = PROVIDER_ACCOUNT_TRASH_NAMES.get(account_id, ())
    if expected and route_trash not in expected:
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=route_trash,
            verified=False,
            reason=(
                f"trash target {route_trash!r} does not match expected account Trash "
                f"names {expected} for {account_id}"
            ),
        )

    if transport is None or not transport.capabilities().supports_mailbox_verify:
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=route_trash,
            verified=False,
            reason="backend transport cannot verify mailbox existence",
        )

    try:
        exists = bool(transport.verify_mailbox(account_id, route_trash))
    except Exception as exc:
        logger.debug("Trash mailbox verification failed for %r: %s", account_id, type(exc).__name__, exc_info=True)
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=route_trash,
            verified=False,
            reason=f"mailbox verification failed: {type(exc).__name__}: {exc}",
        )

    if not exists:
        return TrashVerificationResult(
            account_id=account_id,
            trash_mailbox=route_trash,
            verified=False,
            reason=f"mailbox {route_trash!r} not verified unambiguously on {account_id}",
        )

    return TrashVerificationResult(
        account_id=account_id,
        trash_mailbox=route_trash,
        verified=True,
        reason="verified against route, safe_route, and backend mailbox check",
    )


class SourceMailStoreAdapter:
    """MailStoreAdapter wrapping a MailBackendTransport with fail-closed translation."""

    def __init__(self, transport: MailBackendTransport) -> None:
        self._transport = transport

    def fetch_message_fresh(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Optional[MessageSnapshot]:
        bare_mid = rfc_message_id_to_apple_mid(rfc_message_id)
        if bare_mid is None:
            return None
        try:
            row = self._transport.fetch_by_message_id(account_id, mailbox, bare_mid)
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise RecheckTimeoutError(f"fresh recheck timed out: {exc}") from exc
        if row is None:
            return None

        vip_verified = bool(self._transport.capabilities().supports_vip_status)
        conv = row_to_message_snapshot(
            account_id,
            mailbox,
            row,
            allow_incomplete_for_review=True,
            vip_verified=vip_verified,
        )
        if conv.snapshot is None:
            return MessageSnapshot(
                rfc_message_id="",
                account_id=account_id,
                mailbox=mailbox,
                sender="",
                subject="",
                classifier_hint=ClassifierHint(
                    label="ambiguous",
                    source="source_adapter.invalid_fresh_row",
                    is_ambiguous=True,
                ),
            )
        return conv.snapshot

    def move_message(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        rfc_message_id: str,
    ) -> None:
        bare_mid = rfc_message_id_to_apple_mid(rfc_message_id)
        if bare_mid is None:
            raise MailStoreError("cannot move message without valid RFC Message-ID")
        if destination_mailbox.strip().lower() in FORBIDDEN_DELETE_NAMES:
            raise MailStoreError(f"forbidden delete destination: {destination_mailbox!r}")
        try:
            self._transport.move_by_message_id(
                account_id,
                source_mailbox,
                destination_mailbox,
                bare_mid,
            )
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise MoveTimeoutError(f"move timed out: {exc}") from exc

    def sync_account(self, account_id: str) -> None:
        try:
            self._transport.sync_account(account_id)
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise SyncTimeoutError(f"account sync timed out: {exc}") from exc

    def set_flag_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
        flagged: bool,
    ) -> None:
        bare_mid = rfc_message_id_to_apple_mid(rfc_message_id)
        if bare_mid is None:
            raise MailStoreError("cannot tag message without valid RFC Message-ID")
        set_flag_fn = getattr(self._transport, "set_flag_by_message_id", None)
        if not callable(set_flag_fn):
            raise MailStoreError("backend transport does not support flag tagging")
        try:
            set_flag_fn(account_id, mailbox, bare_mid, bool(flagged))
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise MoveTimeoutError(f"flag tag timed out: {exc}") from exc

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> int:
        bare_mid = rfc_message_id_to_apple_mid(rfc_message_id)
        if bare_mid is None:
            return 0
        try:
            return int(self._transport.count_by_message_id(account_id, mailbox, bare_mid))
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise VerifyTimeoutError(f"verification count timed out: {exc}") from exc

    def count_by_message_id_with_account(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Tuple[int, int]:
        bare_mid = rfc_message_id_to_apple_mid(rfc_message_id)
        if bare_mid is None:
            return 0, 0
        details_fn = getattr(self._transport, "count_by_message_id_details", None)
        try:
            if callable(details_fn):
                box_count, _other_count, acct_count = details_fn(account_id, mailbox, bare_mid)
                return int(box_count), int(acct_count)
            box_count = int(self._transport.count_by_message_id(account_id, mailbox, bare_mid))
            return box_count, box_count
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise VerifyTimeoutError(f"verification count timed out: {exc}") from exc
