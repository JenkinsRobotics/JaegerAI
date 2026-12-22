"""Mail store adapter protocol, typed exceptions, and synthetic in-memory store for testing.

Zero Mail.app, AppleScript, or network dependencies.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Callable, Dict, List, Optional, Protocol, Tuple

from .models import MessageSnapshot
from .protection import normalize_message_id


class MailStoreError(Exception):
    """Base error for mail store adapter operations."""


class DuplicateMessageIdError(MailStoreError):
    """Raised when a Message-ID appears more than once in a mailbox or across mailboxes."""


class TCCPermissionError(MailStoreError):
    """Raised when macOS TCC denies Automation permission for Mail.app."""


class RecheckTimeoutError(MailStoreError, TimeoutError):
    """Raised when the fresh pre-move recheck times out."""


class MoveTimeoutError(MailStoreError, TimeoutError):
    """Raised when the move command times out (outcome is unknown)."""


class SyncTimeoutError(MailStoreError, TimeoutError):
    """Raised when post-move sync times out (outcome is unknown)."""


class VerifyTimeoutError(MailStoreError, TimeoutError):
    """Raised when post-sync verification times out (outcome is unknown)."""


class MailStoreAdapter(Protocol):
    """Abstract interface between MailSteward and any mail backend."""

    def fetch_message_fresh(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Optional[MessageSnapshot]:
        """Re-fetch the current live snapshot of a message from source mailbox."""
        ...

    def move_message(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        rfc_message_id: str,
    ) -> None:
        """Move a single message within the SAME origin account."""
        ...

    def sync_account(self, account_id: str) -> None:
        """Trigger/wait for post-move sync before verifying absence/presence."""
        ...

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> int:
        """Count messages with exact normalized RFC Message-ID in mailbox."""
        ...


class InMemoryMailStore:
    """Deterministic synthetic mail store with fault/drift/timeout injection."""

    def __init__(self) -> None:
        self._mailboxes: Dict[Tuple[str, str], List[MessageSnapshot]] = {}
        self.move_calls: List[Tuple[str, str, str, str]] = []
        self.tag_calls: List[Tuple[str, str, str, bool]] = []
        self.sync_calls: List[str] = []
        self.recheck_calls: List[Tuple[str, str, str]] = []
        self.verify_calls: List[Tuple[str, str, str]] = []

        self.on_before_recheck: Optional[Callable[[str, str, str], None]] = None
        self.on_before_move: Optional[Callable[[str, str, str, str], None]] = None
        self.on_before_sync: Optional[Callable[[str], None]] = None
        self.on_before_verify: Optional[Callable[[str, str, str], None]] = None

        self.move_fault_mode: str = "normal"

    def add_message(self, msg: MessageSnapshot) -> None:
        key = (msg.account_id, msg.mailbox)
        self._mailboxes.setdefault(key, []).append(msg)

    def list_mailbox(self, account_id: str, mailbox: str) -> List[MessageSnapshot]:
        return list(self._mailboxes.get((account_id, mailbox), []))

    def update_message(self, msg: MessageSnapshot) -> None:
        norm = normalize_message_id(msg.rfc_message_id)
        key = (msg.account_id, msg.mailbox)
        bucket = self._mailboxes.get(key, [])
        for idx, existing in enumerate(bucket):
            if normalize_message_id(existing.rfc_message_id) == norm:
                bucket[idx] = msg
                return
        raise KeyError(f"Message {msg.rfc_message_id} not found in {key}")

    def remove_message(self, account_id: str, mailbox: str, rfc_message_id: str) -> None:
        norm = normalize_message_id(rfc_message_id)
        key = (account_id, mailbox)
        bucket = self._mailboxes.get(key, [])
        self._mailboxes[key] = [
            m for m in bucket if normalize_message_id(m.rfc_message_id) != norm
        ]

    def _account_message_id_counts(self, account_id: str, norm_id: str) -> Tuple[int, Dict[str, int]]:
        per_mailbox: Dict[str, int] = {}
        total = 0
        for (acct, mb), bucket in self._mailboxes.items():
            if acct != account_id:
                continue
            cnt = sum(1 for msg in bucket if normalize_message_id(msg.rfc_message_id) == norm_id)
            if cnt > 0:
                per_mailbox[mb] = cnt
                total += cnt
        return total, per_mailbox

    def fetch_message_fresh(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Optional[MessageSnapshot]:
        self.recheck_calls.append((account_id, mailbox, rfc_message_id))
        if self.on_before_recheck is not None:
            self.on_before_recheck(account_id, mailbox, rfc_message_id)
        norm = normalize_message_id(rfc_message_id)
        if norm is None:
            return None
        matches = [
            msg
            for msg in self._mailboxes.get((account_id, mailbox), [])
            if normalize_message_id(msg.rfc_message_id) == norm
        ]
        if len(matches) > 1:
            raise DuplicateMessageIdError(
                f"duplicate RFC Message-ID {norm} in {account_id!r}/{mailbox!r}: count={len(matches)}"
            )
        if not matches:
            return None
        total, per_mailbox = self._account_message_id_counts(account_id, norm)
        if total > 1:
            raise DuplicateMessageIdError(
                f"duplicate RFC Message-ID {norm} across mailboxes in {account_id!r}: {per_mailbox}"
            )
        return matches[0]

    def move_message(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        rfc_message_id: str,
    ) -> None:
        self.move_calls.append((account_id, source_mailbox, destination_mailbox, rfc_message_id))
        if self.on_before_move is not None:
            self.on_before_move(account_id, source_mailbox, destination_mailbox, rfc_message_id)

        norm = normalize_message_id(rfc_message_id)
        src_key = (account_id, source_mailbox)
        dst_key = (account_id, destination_mailbox)
        src_bucket = self._mailboxes.get(src_key, [])

        target_idx: Optional[int] = None
        for idx, msg in enumerate(src_bucket):
            if normalize_message_id(msg.rfc_message_id) == norm:
                target_idx = idx
                break

        if target_idx is None:
            return

        if self.move_fault_mode == "noop":
            return

        if self.move_fault_mode == "duplicate":
            copied = replace(src_bucket[target_idx], mailbox=destination_mailbox)
            self._mailboxes.setdefault(dst_key, []).append(copied)
            return

        if self.move_fault_mode == "vanish":
            src_bucket.pop(target_idx)
            return

        moved = replace(src_bucket.pop(target_idx), mailbox=destination_mailbox)
        self._mailboxes.setdefault(dst_key, []).append(moved)

    def sync_account(self, account_id: str) -> None:
        self.sync_calls.append(account_id)
        if self.on_before_sync is not None:
            self.on_before_sync(account_id)

    def set_flag_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
        flagged: bool,
    ) -> None:
        self.tag_calls.append((account_id, mailbox, rfc_message_id, bool(flagged)))
        norm = normalize_message_id(rfc_message_id)
        if norm is None:
            raise MailStoreError("cannot tag message without valid RFC Message-ID")
        bucket = self._mailboxes.get((account_id, mailbox), [])
        for idx, msg in enumerate(bucket):
            if normalize_message_id(msg.rfc_message_id) == norm:
                bucket[idx] = replace(msg, is_flagged=bool(flagged))
                return
        raise MailStoreError(f"Message {rfc_message_id} not found in {(account_id, mailbox)}")

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> int:
        self.verify_calls.append((account_id, mailbox, rfc_message_id))
        if self.on_before_verify is not None:
            self.on_before_verify(account_id, mailbox, rfc_message_id)
        norm = normalize_message_id(rfc_message_id)
        if norm is None:
            return 0
        return sum(
            1
            for msg in self._mailboxes.get((account_id, mailbox), [])
            if normalize_message_id(msg.rfc_message_id) == norm
        )

    def count_by_message_id_with_account(
        self,
        account_id: str,
        mailbox: str,
        rfc_message_id: str,
    ) -> Tuple[int, int]:
        box_count = self.count_by_message_id(account_id, mailbox, rfc_message_id)
        norm = normalize_message_id(rfc_message_id)
        if norm is None:
            return 0, 0
        total, _per_mailbox = self._account_message_id_counts(account_id, norm)
        return box_count, total
