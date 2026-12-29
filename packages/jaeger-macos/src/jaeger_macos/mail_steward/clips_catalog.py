"""Provider clip catalog and canonical mailbox resolution for Mail Steward."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from .adapter import MailStoreAdapter
from .ledger import LedgerStore
from .models import (
    DecisionReason,
    ExecutionMode,
    ExecutionRecord,
    OutcomeStatus,
)
from .policy import FORBIDDEN_DELETE_NAMES
from .source_adapter import ALLOWED_TRASH_NAMES

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ProviderClip:
    """Canonical provider-to-Apple-Mail mailbox mapping and safety capability flags."""

    provider: str
    account_name: str
    inbox: str = "INBOX"
    archive_box: str = "Archive"
    trash_box: str = "Trash"
    junk_box: str = "Junk"
    clears_inbox_on_move: bool = True
    category_folders_accept_moves: bool = True
    verified_live: bool = True

    def capabilities(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "account": self.account_name,
            "commands": ["move", "archive", "delete", "unsubscribe", "tag"],
            "move": self.clears_inbox_on_move,
            "archive": True,
            "delete": "recoverable_trash_only",
            "unsubscribe": False,
            "tag": ["flagged", "unflagged"],
            "inbox": self.inbox,
            "archive_box": self.archive_box,
            "trash_box": self.trash_box,
            "junk_box": self.junk_box,
            "clears_inbox_on_move": self.clears_inbox_on_move,
            "category_folders_accept_moves": self.category_folders_accept_moves,
            "verified_live": self.verified_live,
        }


PROVIDER_CLIPS: Dict[str, ProviderClip] = {
    "icloud": ProviderClip(
        provider="icloud",
        account_name="iCloud",
        inbox="INBOX",
        archive_box="Archive",
        trash_box="Deleted Messages",
        junk_box="Junk",
        clears_inbox_on_move=True,
        category_folders_accept_moves=True,
        verified_live=True,
    ),
    "yahoo": ProviderClip(
        provider="yahoo",
        account_name="Yahoo!",
        inbox="INBOX",
        archive_box="Archive",
        trash_box="Trash",
        junk_box="Bulk",
        clears_inbox_on_move=True,
        category_folders_accept_moves=True,
        verified_live=False,
    ),
    "gmail": ProviderClip(
        provider="gmail",
        account_name="Google",
        inbox="INBOX",
        archive_box="All Mail",
        trash_box="Trash",
        junk_box="Spam",
        clears_inbox_on_move=False,
        category_folders_accept_moves=True,
        verified_live=True,
    ),
    "exchange": ProviderClip(
        provider="exchange",
        account_name="Exchange",
        inbox="Inbox",
        archive_box="Archive",
        trash_box="Deleted Items",
        junk_box="Junk Email",
        clears_inbox_on_move=True,
        category_folders_accept_moves=False,
        verified_live=True,
    ),
}

ACCOUNT_TO_PROVIDER: Dict[str, str] = {
    clip.account_name.lower(): clip.provider for clip in PROVIDER_CLIPS.values()
}


def get_provider_clip(provider_or_account: str) -> ProviderClip:
    """Resolve a ProviderClip by provider key (`icloud`, `gmail`, ...) or account name (`iCloud`, `Google`, ...)."""
    if not isinstance(provider_or_account, str) or not provider_or_account.strip():
        raise KeyError("unknown provider ''; choose from icloud, yahoo, gmail, exchange")
    key = provider_or_account.strip().lower()
    if key in PROVIDER_CLIPS:
        return PROVIDER_CLIPS[key]
    if key in ACCOUNT_TO_PROVIDER:
        return PROVIDER_CLIPS[ACCOUNT_TO_PROVIDER[key]]
    raise KeyError(
        f"unknown provider {provider_or_account!r}; choose from {', '.join(PROVIDER_CLIPS)}"
    )


_INBOX_ALIAS = "inbox"


def resolve_canonical_source_mailbox(
    account_id: str,
    mailbox: str | None,
    *,
    detected_sources: Tuple[str, ...] = (),
) -> str:
    """Map default/INBOX aliases to the account's exact source mailbox.

    Uses provider clip inbox plus discovered mailbox names. Never invents
    accounts. Ambiguous case-folded hits keep the requested string.
    """
    requested = str(mailbox or "").strip()
    detected = tuple(str(s).strip() for s in detected_sources if str(s).strip())
    if requested:
        if requested in detected:
            return requested
        folded = requested.casefold()
        hits = [name for name in detected if name.casefold() == folded]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return requested
    clip = None
    try:
        clip = get_provider_clip(account_id)
    except KeyError:
        clip = None
    want_inbox = (not requested) or requested.casefold() == _INBOX_ALIAS
    if want_inbox and clip is not None:
        if clip.inbox in detected:
            return clip.inbox
        folded_inbox = [name for name in detected if name.casefold() == clip.inbox.casefold()]
        if len(folded_inbox) == 1:
            return folded_inbox[0]
        inboxish = [name for name in detected if name.casefold() == _INBOX_ALIAS]
        if len(inboxish) == 1:
            return inboxish[0]
        return clip.inbox
    if want_inbox and detected:
        inboxish = [name for name in detected if name.casefold() == _INBOX_ALIAS]
        if len(inboxish) == 1:
            return inboxish[0]
    return requested or "INBOX"


def _record_and_return(
    ledger: LedgerStore,
    *,
    clock: Callable[[], str],
    clip: ProviderClip,
    command: str,
    rfc_message_id: str,
    source: str,
    destination: Optional[str],
    status: OutcomeStatus,
    reason: str,
    ok: bool,
    details: Tuple[str, ...] = (),
    phase: Optional[str] = None,
    source_count_after: Optional[int] = None,
    destination_count_after: Optional[int] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    rec = ExecutionRecord(
        timestamp_utc=clock(),
        rfc_message_id=rfc_message_id,
        origin_account=clip.account_name,
        origin_mailbox=source,
        target_account=clip.account_name if ok else None,
        target_mailbox=destination if ok else None,
        status=status,
        reason=reason,
        rule_id=f"clip:{clip.provider}:{command}",
        details=details,
        phase=phase,
        source_count_after=source_count_after,
        destination_count_after=destination_count_after,
    )
    ledger.append(rec)
    out: Dict[str, Any] = {
        "ok": ok,
        "provider": clip.provider,
        "account": clip.account_name,
        "command": command,
        "status": status.value,
        "reason": reason,
        "source": source,
        "destination": destination,
        "rfc_message_id": rfc_message_id,
        "verified_live": clip.verified_live,
    }
    if extra:
        out.update(extra)
    return out


def _count_with_account(
    adapter: MailStoreAdapter,
    account_id: str,
    mailbox: str,
    rfc_message_id: str,
) -> Tuple[int, Optional[int]]:
    with_acct = getattr(adapter, "count_by_message_id_with_account", None)
    if callable(with_acct):
        box_count, acct_count = with_acct(account_id, mailbox, rfc_message_id)
        return int(box_count), int(acct_count)
    return int(adapter.count_by_message_id(account_id, mailbox, rfc_message_id)), None

